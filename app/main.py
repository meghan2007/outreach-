from dotenv import load_dotenv

load_dotenv()
import csv
import io
import os
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from supabase import Client, create_client

from app.analytics import compute_outreach_analytics, export_analytics_report
from app.client_config import (
    CandidateProfileIn,
    delete_candidate,
    get_candidate,
    list_candidates,
    upsert_candidate,
)
from app.filters import EMAIL_RE, detect_email, evaluate_post
from app.followup_sender import dispatch_followups, find_eligible_followups
from app.gmail_sender import (
    GmailConfigError,
    GmailSenderError,
    build_outreach_content,
    dispatch_outreach,
)
from app.imap_reply_detector import ImapConfigError, ImapReplyError, sync_gmail_replies
from app.outreach_history import list_outreach_history
from app.resume_customizer import (
    CLIENTS_DIR,
    SCRATCH_DIR,
    ResumeCustomizerConfigError,
    ResumeCustomizerError,
    customize_resume,
)
from app.schemas import (
    BatchImportIn,
    CsvImportIn,
    CustomizeResumeIn,
    FollowupSendIn,
    OutreachSendIn,
    PostEvaluateIn,
    PostIn,
    SyncRepliesIn,
)

BASE_DIR = Path(__file__).resolve().parent
app = FastAPI(title="RecruiterConnect API", version="2.0.0")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
supabase: Client | None = None


def get_db() -> Client:
    global supabase
    if supabase is None:
        url = os.getenv("SUPABASE_URL")
        key = os.getenv("SUPABASE_SECRET_KEY") or os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        if not url or not key:
            raise HTTPException(status_code=503, detail="Supabase environment variables are missing.")
        try:
            supabase = create_client(url, key)
        except Exception:
            raise HTTPException(status_code=503, detail="Could not connect to Supabase.")
    return supabase


def as_utc(value: datetime) -> datetime:
    return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value).astimezone(timezone.utc)


def parse_iso_datetime(raw: str | datetime | None) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return as_utc(raw)
    text = str(raw).strip()
    if not text:
        return None
    try:
        return as_utc(datetime.fromisoformat(text.replace("Z", "+00:00")))
    except ValueError:
        return None


def _candidate_or_404(candidate_id: str | None) -> dict[str, Any] | None:
    if not candidate_id:
        return None
    cand = get_candidate(candidate_id)
    if cand is None:
        raise HTTPException(status_code=404, detail=f"Candidate '{candidate_id}' not found.")
    return cand


def _post_or_404(db: Client, post_id: str) -> dict[str, Any]:
    try:
        rows = db.table("posts").select("*").eq("id", post_id).limit(1).execute().data or []
    except Exception:
        raise HTTPException(status_code=500, detail="Could not fetch post from Supabase.")
    if not rows:
        raise HTTPException(status_code=404, detail="Post not found.")
    return rows[0]


def _save_post(db: Client, post: PostIn, roles: dict[str, Any] | None = None) -> dict[str, Any]:
    email = post.recruiter_email.strip() or detect_email(post.post_text)
    if email:
        email = parseaddr(email)[1]
    if email and not EMAIL_RE.fullmatch(email):
        raise HTTPException(status_code=400, detail="Invalid recruiter email.")

    ev = evaluate_post(post.country, post.post_text, candidate_roles=roles, strict_filter=True)
    post_data = {
        "post_url": str(post.post_url),
        "post_text": post.post_text,
        "posted_at": as_utc(post.posted_at).isoformat(),
        "country": post.country,
        "matched_keywords": ev["matched_keywords"],
    }
    try:
        post_id = db.table("posts").insert(post_data).execute().data[0]["id"]
    except Exception as exc:
        if getattr(exc, "code", None) == "23505":
            raise HTTPException(status_code=409, detail="This post URL is already saved.")
        raise HTTPException(status_code=500, detail="Could not save post to database.")

    if post.recruiter_name or post.company or email:
        try:
            db.table("recruiters").insert({
                "post_id": post_id,
                "name": post.recruiter_name.strip(),
                "company": post.company.strip(),
                "email": email,
                "profile_url": None,
            }).execute()
        except Exception:
            raise HTTPException(status_code=500, detail="Post was saved, but recruiter details could not be saved.")

    return {
        "id": post_id,
        "message": "Post saved successfully",
        "detected_email": email,
        "matched_keywords": ev["matched_keywords"],
        "filter_evaluation": {k: ev[k] for k in ("passed", "is_us", "is_bench_spam", "is_domain_mismatch", "rejection_reasons")},
    }


def _import_batch(db: Client, posts: list[PostIn], roles: dict[str, Any] | None, strict: bool, skip_rejected: bool) -> dict[str, Any]:
    counts = {"inserted": 0, "duplicates": 0, "skipped_by_filter": 0, "errors": 0}
    results: list[dict[str, Any]] = []
    for post in posts:
        ev = evaluate_post(post.country, post.post_text, candidate_roles=roles, strict_filter=strict)
        if skip_rejected and not ev["passed"]:
            counts["skipped_by_filter"] += 1
            results.append({"post_url": str(post.post_url), "status": "skipped_by_filter", "reasons": ev["rejection_reasons"]})
            continue
        try:
            saved = _save_post(db, post, roles=roles)
            counts["inserted"] += 1
            results.append({"post_url": str(post.post_url), "status": "inserted", "id": saved["id"], "detected_email": saved["detected_email"]})
        except HTTPException as exc:
            key = "duplicates" if exc.status_code == 409 else "errors"
            counts[key] += 1
            results.append({"post_url": str(post.post_url), "status": "duplicate" if exc.status_code == 409 else "error", "detail": exc.detail})
    return {"total_received": len(posts), **counts, "results": results}


def _analytics_summary(db: Client) -> dict[str, Any]:
    total = len(db.table("posts").select("id").execute().data or [])
    emails = sum(bool(r.get("email")) for r in (db.table("recruiters").select("email").execute().data or []))
    matching = list_posts(last_24_hours=True, us_only=True)["count"]
    return compute_outreach_analytics(total, matching, emails, db=db)


# --- Core & Candidate Routes ---

@app.get("/")
def dashboard():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "RecruiterConnect API", "database": "Supabase"}


@app.get("/api/candidates")
def get_candidates():
    items = list(list_candidates().values())
    return {"count": len(items), "items": items}


@app.get("/api/candidates/{candidate_id}")
def get_single_candidate(candidate_id: str):
    return _candidate_or_404(candidate_id)


@app.post("/api/candidates")
def save_candidate(payload: CandidateProfileIn):
    return {"message": "Candidate profile saved.", "candidate": upsert_candidate(payload)}


@app.delete("/api/candidates/{candidate_id}")
def remove_candidate(candidate_id: str):
    if not delete_candidate(candidate_id):
        raise HTTPException(status_code=404, detail="Stored candidate override not found.")
    return {"message": "Candidate removed.", "candidate_id": candidate_id}


# --- Posts & Filtering Routes ---

@app.post("/api/posts/evaluate")
def evaluate_post_endpoint(payload: PostEvaluateIn):
    cand = _candidate_or_404(payload.candidate_id)
    return evaluate_post(payload.country, payload.post_text, cand.get("roles") if cand else None, payload.strict_filter)


@app.post("/api/posts")
def add_post(post: PostIn):
    return _save_post(get_db(), post)


@app.post("/api/posts/import")
def import_posts(payload: BatchImportIn):
    cand = _candidate_or_404(payload.candidate_id)
    return _import_batch(get_db(), payload.posts, cand.get("roles") if cand else None, payload.strict_filter, payload.skip_rejected)


@app.post("/api/posts/import-csv")
def import_posts_csv(payload: CsvImportIn):
    cand = _candidate_or_404(payload.candidate_id)
    reader = csv.DictReader(io.StringIO(payload.csv_text))
    if not reader.fieldnames:
        raise HTTPException(status_code=400, detail="CSV header row is missing.")

    posts, parse_errors = [], []
    for idx, row in enumerate(reader, start=2):
        norm = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        ts = parse_iso_datetime(norm.get("posted_at") or norm.get("timestamp")) or datetime.now(timezone.utc)
        try:
            posts.append(PostIn(
                post_url=norm.get("post_url", ""),
                post_text=norm.get("post_text") or norm.get("job_description", ""),
                posted_at=ts,
                country=norm.get("country") or payload.default_country,
                recruiter_name=norm.get("recruiter_name", ""),
                company=norm.get("company", ""),
                recruiter_email=norm.get("recruiter_email", ""),
            ))
        except Exception as exc:
            parse_errors.append({"row": idx, "error": str(exc)})

    summary = _import_batch(get_db(), posts, cand.get("roles") if cand else None, payload.strict_filter, payload.skip_rejected)
    summary["parse_errors"] = parse_errors
    return summary


@app.get("/api/posts")
def list_posts(last_24_hours: bool = True, us_only: bool = True, strict_filter: bool = True, candidate_id: str | None = None):
    cand = _candidate_or_404(candidate_id)
    roles = cand.get("roles") if cand else None
    db = get_db()

    try:
        rows = db.table("posts").select("*").order("posted_at", desc=True).limit(1000).execute().data or []
        post_ids = [r["id"] for r in rows]
        rec_map: dict[Any, list[dict[str, Any]]] = {}
        if post_ids:
            for rec in (db.table("recruiters").select("*").in_("post_id", post_ids).execute().data or []):
                rec_map.setdefault(rec["post_id"], []).append(rec)
    except Exception:
        raise HTTPException(status_code=500, detail="Could not retrieve posts from Supabase.")

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=24)
    results = []

    for row in rows:
        item = dict(row)
        posted = parse_iso_datetime(item.get("posted_at")) or parse_iso_datetime(item.get("created_at"))
        if last_24_hours and (posted is None or not (cutoff <= posted <= now)):
            continue

        ev = evaluate_post(item.get("country") or "", item.get("post_text") or "", candidate_roles=roles, strict_filter=strict_filter)
        if not ev["matched_keywords"] or (us_only and not ev["is_us"]):
            continue
        if strict_filter and (ev["is_bench_spam"] or ev["is_domain_mismatch"]):
            continue

        recs = rec_map.get(item["id"], [])
        item["matched_keywords"] = ev["matched_keywords"]
        item["recruiters"] = recs
        item["recruiter_name"] = recs[0].get("name", "") if recs else ""
        item["company"] = recs[0].get("company", "") if recs else ""
        item["recruiter_email"] = recs[0].get("email", "") if recs else ""
        item["has_recruiter_email"] = any(bool(r.get("email")) for r in recs)
        results.append(item)

    return {"count": len(results), "items": results}


# --- Stats & Analytics Routes ---

@app.get("/api/stats")
def stats():
    try:
        s = _analytics_summary(get_db())
        return {k: s[k] for k in ("total_saved_posts", "posts_matching_filters", "posts_with_email", "emails_sent", "replies_received", "reply_rate_pct", "followups_sent", "eligible_followups")}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Could not retrieve statistics.")


@app.get("/api/analytics")
def get_analytics():
    try:
        return _analytics_summary(get_db())
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Could not retrieve analytics.")


@app.get("/api/analytics/report")
def get_analytics_report():
    try:
        return FileResponse(export_analytics_report(_analytics_summary(get_db())), media_type="text/html")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Could not generate analytics report.")


# --- Resume Customization Routes ---

@app.get("/api/resumes/templates")
def list_resume_templates():
    if not CLIENTS_DIR.exists():
        return {"count": 0, "items": []}
    items = [
        {"filename": p.name, "relative_path": f"clients/{p.name}", "size_bytes": p.stat().st_size}
        for p in sorted(CLIENTS_DIR.iterdir())
        if p.is_file() and p.suffix.lower() in {".docx", ".pdf"}
    ]
    return {"count": len(items), "items": items}


@app.post("/api/resumes/customize")
def customize_resume_endpoint(payload: CustomizeResumeIn):
    cand = _candidate_or_404(payload.candidate_id)
    cand_name = (cand.get("name") or payload.candidate_id) if cand else "Candidate"
    tpl = payload.template_path or ((cand.get("resume_candidates") or [None])[0] if cand else None)
    if not tpl and CLIENTS_DIR.exists():
        first_tpl = next(
            (f"clients/{p.name}" for p in sorted(CLIENTS_DIR.iterdir()) if p.is_file() and p.suffix.lower() in {".docx", ".pdf"}),
            None,
        )
        tpl = first_tpl
    if not tpl:
        raise HTTPException(status_code=400, detail="Provide template_path or configure resume_candidates for the selected candidate.")

    jd = payload.job_description.strip()
    if not jd and payload.post_id:
        jd = (_post_or_404(get_db(), payload.post_id).get("post_text") or "").strip()
    if len(jd) < 10:
        raise HTTPException(status_code=400, detail="Provide job_description (at least 10 chars) or a valid post_id.")

    try:
        res = customize_resume(tpl, jd, candidate_name=cand_name, dry_run=payload.dry_run, compile_pdf=payload.compile_pdf)
    except ResumeCustomizerConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ResumeCustomizerError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    res["docx_download_url"] = f"/api/resumes/download/{res['docx_filename']}"
    res["pdf_download_url"] = f"/api/resumes/download/{res['pdf_filename']}" if res.get("pdf_filename") else None
    return res


@app.get("/api/resumes/download/{filename}")
def download_customized_resume(filename: str):
    if "/" in filename or "\\" in filename or Path(filename).name != filename:
        raise HTTPException(status_code=400, detail="Invalid filename.")
    target = (SCRATCH_DIR / filename).resolve()
    if target.parent != SCRATCH_DIR.resolve() or not target.is_file():
        raise HTTPException(status_code=404, detail="Customized resume file not found.")
    if target.suffix.lower() not in {".docx", ".pdf"}:
        raise HTTPException(status_code=400, detail="Unsupported file type.")
    return FileResponse(target, filename=target.name)


# --- Outreach, Reply Sync & Follow-Up Routes ---

@app.post("/api/email-preview")
def email_preview(payload: dict):
    recipient = str(payload.get("email", "")).strip()
    if not EMAIL_RE.fullmatch(recipient):
        raise HTTPException(status_code=400, detail="Enter a valid recruiter email.")
    cand = get_candidate(payload.get("candidate_id")) if payload.get("candidate_id") else None
    content = build_outreach_content(
        str(payload.get("recruiter_name", "")).strip() or "Recruiter",
        str(payload.get("role", "Java Developer")).strip(),
        str(payload.get("job_description", "")).strip(),
        candidate=cand,
    )
    return {"to": recipient, "subject": content["subject"], "body": content["body"], "hooks_used": content["hooks_used"], "status": "preview_only"}


@app.get("/api/outreach/history")
def get_outreach_history(limit: int = 200):
    backend, items = list_outreach_history(db=get_db(), limit=max(1, min(limit, 1000)))
    return {"backend": backend, "count": len(items), "items": items}


@app.post("/api/outreach/send")
def send_outreach_endpoint(payload: OutreachSendIn):
    cand = _candidate_or_404(payload.candidate_id)
    db = get_db()
    jd, post_url = payload.job_description.strip(), payload.post_url.strip()
    rec_email = payload.recruiter_email.strip()

    if payload.post_id:
        row = _post_or_404(db, payload.post_id)
        jd = jd or (row.get("post_text") or "").strip()
        post_url = post_url or str(row.get("post_url") or "")
        rec_email = rec_email or detect_email(jd)

    if not EMAIL_RE.fullmatch(rec_email):
        raise HTTPException(status_code=400, detail="Enter a valid recruiter email (or pass a post containing one).")

    role = payload.role.strip()
    if cand and (not role or role == "Java Developer"):
        role = (cand.get("roles") or {}).get("primary_role") or role

    try:
        return dispatch_outreach(
            rec_email, payload.recruiter_name.strip(), role, jd, post_url=post_url, candidate=cand,
            attachment_path=payload.attachment_path, attachment_base64=payload.attachment_base64,
            attachment_filename=payload.attachment_filename, cc_emails=payload.cc_emails, bcc_emails=payload.bcc_emails,
            subject_override=payload.subject_override, body_override=payload.body_override,
            test_mode=payload.test_mode, delay_seconds=payload.delay_seconds, db=db,
        )
    except GmailConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except GmailSenderError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/outreach/sync-replies")
def sync_replies_endpoint(payload: SyncRepliesIn | None = None):
    req = payload or SyncRepliesIn()
    try:
        return sync_gmail_replies(lookback_days=req.lookback_days, batch_size=req.batch_size, db=get_db())
    except ImapConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ImapReplyError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/outreach/followups/eligible")
def get_eligible_followups(days_since_sent: int = 7, exact_days_only: bool = False, candidate_id: str | None = None):
    cand = _candidate_or_404(candidate_id)
    items = find_eligible_followups(max(0, days_since_sent), exact_days_only, cand.get("name") if cand else None, db=get_db())
    return {"count": len(items), "items": items}


@app.post("/api/outreach/followups/send")
def send_followups_endpoint(payload: FollowupSendIn):
    cand = _candidate_or_404(payload.candidate_id)
    try:
        return dispatch_followups(
            payload.days_since_sent, payload.exact_days_only, cand, payload.attachment_path,
            payload.cc_emails, payload.bcc_emails, payload.use_ai, payload.test_mode,
            payload.limit, payload.delay_seconds, db=get_db(),
        )
    except GmailConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except GmailSenderError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
