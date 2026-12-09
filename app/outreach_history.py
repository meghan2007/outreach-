from __future__ import annotations

import csv
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from supabase import Client

IS_VERCEL = bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV"))
CSV_HISTORY_PATH = (
    Path(tempfile.gettempdir()) / "recruiter_outreach_data" / "email_sent_history.csv"
    if IS_VERCEL
    else Path(__file__).resolve().parent.parent / "email_sent_history.csv"
)

HISTORY_FIELDS = [
    "recruiter_name", "recruiter_email", "role", "post_url", "candidate",
    "email_sent_status", "timestamp", "subject", "message_id",
    "followup_count", "last_followup_at", "replied", "job_description",
]


def _use_supabase(db: Client | None) -> bool:
    if db is None:
        return False
    try:
        db.table("outreach_history").select("id").limit(1).execute()
        return True
    except Exception:
        return False


def _read_csv() -> list[dict[str, Any]]:
    if not CSV_HISTORY_PATH.exists():
        return []
    with open(CSV_HISTORY_PATH, "r", newline="", encoding="utf-8") as f:
        return [
            {
                **{k: raw.get(k, "") for k in HISTORY_FIELDS},
                "followup_count": int(raw.get("followup_count") or 0),
                "replied": int(raw.get("replied") or 0),
            }
            for raw in csv.DictReader(f)
        ]


def _write_csv(rows: list[dict[str, Any]]) -> None:
    CSV_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(CSV_HISTORY_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=HISTORY_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in HISTORY_FIELDS})


def parse_history_timestamp(raw: str | None) -> datetime | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except ValueError:
        return None


def list_outreach_history(db: Client | None = None, limit: int = 500) -> tuple[str, list[dict[str, Any]]]:
    """Return (backend_name, rows) from Supabase outreach_history or CSV fallback."""
    if _use_supabase(db):
        res = db.table("outreach_history").select("*").order("timestamp", desc=True).limit(limit).execute()  # type: ignore[union-attr]
        return "supabase", (res.data or [])
    rows = sorted(_read_csv(), key=lambda r: str(r.get("timestamp", "")), reverse=True)
    return "csv", rows[:limit]


def has_sent_to_recruiter(recruiter_email: str, candidate_name: str, db: Client | None = None) -> bool:
    target_email = (recruiter_email or "").strip().lower()
    target_cand = (candidate_name or "").strip().lower()
    if not target_email:
        return False
    _, rows = list_outreach_history(db=db, limit=2000)
    return any(
        str(r.get("recruiter_email", "")).strip().lower() == target_email
        and str(r.get("email_sent_status", "")).strip().lower() == "sent"
        and (not target_cand or str(r.get("candidate", "")).strip().lower() == target_cand)
        for r in rows
    )


def record_outreach_event(entry: dict[str, Any], db: Client | None = None) -> tuple[str, dict[str, Any]]:
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    row = {
        "recruiter_name": str(entry.get("recruiter_name", "")).strip(),
        "recruiter_email": str(entry.get("recruiter_email", "")).strip().lower(),
        "role": str(entry.get("role", "")).strip(),
        "post_url": str(entry.get("post_url", "")).strip(),
        "candidate": str(entry.get("candidate", "")).strip(),
        "email_sent_status": str(entry.get("email_sent_status", "sent")).strip(),
        "timestamp": str(entry.get("timestamp") or now_iso),
        "subject": str(entry.get("subject", "")).strip(),
        "message_id": str(entry.get("message_id", "")).strip(),
        "followup_count": int(entry.get("followup_count") or 0),
        "last_followup_at": entry.get("last_followup_at") or "",
        "replied": int(entry.get("replied") or 0),
        "job_description": str(entry.get("job_description", ""))[:4000],
    }

    if _use_supabase(db):
        payload = {**row, "last_followup_at": row["last_followup_at"] or None}
        res = db.table("outreach_history").insert(payload).execute()  # type: ignore[union-attr]
        return "supabase", (res.data or [payload])[0]

    rows = _read_csv()
    rows.append(row)
    _write_csv(rows)
    return "csv", row


def get_oldest_unreplied_timestamp(db: Client | None = None) -> datetime | None:
    _, rows = list_outreach_history(db=db, limit=2000)
    dates = [
        parse_history_timestamp(str(r.get("timestamp", "")))
        for r in rows
        if str(r.get("email_sent_status", "")).strip().lower() == "sent"
        and int(r.get("replied") or 0) == 0
    ]
    valid = [d for d in dates if d is not None]
    return min(valid) if valid else None


def mark_replied_by_emails(sender_emails: set[str], db: Client | None = None) -> dict[str, Any]:
    senders = {e.strip().lower() for e in sender_emails if e and e.strip()}
    if not senders:
        return {"backend": "supabase" if _use_supabase(db) else "csv", "updated": 0, "matched_emails": []}

    if _use_supabase(db):
        res = db.table("outreach_history").select("id,recruiter_email").eq("email_sent_status", "sent").eq("replied", 0).execute()  # type: ignore[union-attr]
        matched = [r for r in (res.data or []) if str(r.get("recruiter_email", "")).strip().lower() in senders]
        if matched:
            db.table("outreach_history").update({"replied": 1}).in_("id", [r["id"] for r in matched]).execute()  # type: ignore[union-attr]
        return {"backend": "supabase", "updated": len(matched), "matched_emails": sorted({r["recruiter_email"].lower() for r in matched})}

    rows = _read_csv()
    matched_emails: set[str] = set()
    updated = 0
    for row in rows:
        addr = str(row.get("recruiter_email", "")).strip().lower()
        if str(row.get("email_sent_status", "")).strip().lower() == "sent" and int(row.get("replied") or 0) == 0 and addr in senders:
            row["replied"] = 1
            updated += 1
            matched_emails.add(addr)
    if updated:
        _write_csv(rows)
    return {"backend": "csv", "updated": updated, "matched_emails": sorted(matched_emails)}


def update_followup_record(recruiter_email: str, candidate_name: str, db: Client | None = None) -> dict[str, Any] | None:
    target_email = (recruiter_email or "").strip().lower()
    target_cand = (candidate_name or "").strip().lower()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    if _use_supabase(db):
        res = db.table("outreach_history").select("*").eq("email_sent_status", "sent").execute()  # type: ignore[union-attr]
        for row in res.data or []:
            if str(row.get("recruiter_email", "")).strip().lower() == target_email and (not target_cand or str(row.get("candidate", "")).strip().lower() == target_cand):
                upd = db.table("outreach_history").update({"followup_count": int(row.get("followup_count") or 0) + 1, "last_followup_at": now_iso}).eq("id", row["id"]).execute()  # type: ignore[union-attr]
                return (upd.data or [row])[0]
        return None

    rows = _read_csv()
    for row in rows:
        if str(row.get("email_sent_status", "")).strip().lower() == "sent" and str(row.get("recruiter_email", "")).strip().lower() == target_email and (not target_cand or str(row.get("candidate", "")).strip().lower() == target_cand):
            row["followup_count"] = int(row.get("followup_count") or 0) + 1
            row["last_followup_at"] = now_iso
            _write_csv(rows)
            return row
    return None
