from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from pathlib import Path
import re
import sqlite3

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, EmailStr, HttpUrl

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "outreach.db"

KEYWORDS = [
    "java developer", "c2c", "bench", "sales",
    "w2", "full-time", "full time", "hotlist"
]
US_TERMS = [
    "united states", "usa", "u.s.", "us-based", "remote - us",
    "new york", "california", "texas", " florida", "new jersey",
    "illinois", "georgia", "massachusetts", "washington", "virginia",
    "north carolina", "ohio", "pennsylvania", "arizona", "colorado"
]
EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)

app = FastAPI(title="Recruiter Outreach API", version="1.0.0")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


def connect():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with connect() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                post_url TEXT NOT NULL UNIQUE,
                post_text TEXT NOT NULL,
                posted_at TEXT NOT NULL,
                country TEXT NOT NULL DEFAULT '',
                recruiter_name TEXT NOT NULL DEFAULT '',
                company TEXT NOT NULL DEFAULT '',
                recruiter_email TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
        """)


init_db()


class PostIn(BaseModel):
    post_url: HttpUrl
    post_text: str = Field(min_length=10, max_length=12000)
    posted_at: datetime
    country: str = Field(default="US", max_length=80)
    recruiter_name: str = Field(default="", max_length=160)
    company: str = Field(default="", max_length=160)
    recruiter_email: str = Field(default="", max_length=320)


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        # Treat timezone-naive timestamps as UTC; clients should send ISO-8601 offsets.
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def detect_email(text: str) -> str:
    matches = EMAIL_RE.findall(text or "")
    return matches[0] if matches else ""


def keyword_matches(text: str):
    lower = text.lower()
    return [word for word in KEYWORDS if word in lower]


def is_us_post(country: str, text: str) -> bool:
    c = (country or "").strip().lower()
    if c in {"us", "usa", "u.s.", "united states", "united states of america"}:
        return True
    combined = f"{c} {text}".lower()
    return any(term.strip() in combined for term in US_TERMS)


@app.get("/")
def dashboard():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "recruiter-outreach-api"}


@app.post("/api/posts")
def add_post(post: PostIn):
    posted = as_utc(post.posted_at)
    text = post.post_text
    email = post.recruiter_email.strip() or detect_email(text)
    if email:
        email = parseaddr(email)[1]
    now = datetime.now(timezone.utc).isoformat()
    try:
        with connect() as con:
            cur = con.execute("""
                INSERT INTO posts
                (post_url, post_text, posted_at, country, recruiter_name,
                 company, recruiter_email, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                str(post.post_url), text, posted.isoformat(), post.country,
                post.recruiter_name.strip(), post.company.strip(), email, now
            ))
            post_id = cur.lastrowid
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="This post URL is already saved.")
    return {"id": post_id, "message": "Post saved", "detected_email": email}


@app.get("/api/posts")
def list_posts(last_24_hours: bool = True, us_only: bool = True):
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=24)
    with connect() as con:
        rows = con.execute("SELECT * FROM posts ORDER BY posted_at DESC").fetchall()

    results = []
    for row in rows:
        item = dict(row)
        posted = datetime.fromisoformat(item["posted_at"])
        if posted.tzinfo is None:
            posted = posted.replace(tzinfo=timezone.utc)
        if last_24_hours and not (cutoff <= posted <= now):
            continue
        if us_only and not is_us_post(item["country"], item["post_text"]):
            continue
        matches = keyword_matches(item["post_text"])
        if not matches:
            continue
        item["matched_keywords"] = matches
        item["has_recruiter_email"] = bool(item["recruiter_email"])
        results.append(item)
    return {"count": len(results), "items": results}


@app.get("/api/stats")
def stats():
    with connect() as con:
        total = con.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
        emails = con.execute(
            "SELECT COUNT(*) FROM posts WHERE recruiter_email <> ''"
        ).fetchone()[0]
    filtered = list_posts(last_24_hours=True, us_only=True)
    return {
        "total_saved_posts": total,
        "posts_matching_filters": filtered["count"],
        "posts_with_email": emails
    }


@app.post("/api/email-preview")
def email_preview(payload: dict):
    # Preview only. Sending is intentionally not implemented in this starter.
    recipient = str(payload.get("email", "")).strip()
    name = str(payload.get("recruiter_name", "")).strip() or "Recruiter"
    role = str(payload.get("role", "Java Developer")).strip()
    if not EMAIL_RE.fullmatch(recipient):
        raise HTTPException(status_code=400, detail="Enter a valid recruiter email.")
    subject = f"{role} opportunity – candidate introduction"
    body = (
        f"Hi {name},\n\n"
        f"I came across your post regarding {role} opportunities. "
        "I would appreciate the opportunity to learn more about the requirement "
        "and the application process.\n\n"
        "Please let me know if you are accepting relevant profiles.\n\n"
        "Thank you,\n[Your name]\n[Your contact details]"
    )
    return {"to": recipient, "subject": subject, "body": body,
            "status": "preview_only"}
