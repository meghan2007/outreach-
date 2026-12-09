from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from supabase import Client

from app.gmail_sender import (
    GmailConfigError,
    GmailSenderError,
    _compose_message,
    _resolve_attachment,
    _send_via_gmail_smtp,
    extract_jd_hooks,
)
from app.outreach_history import list_outreach_history, parse_history_timestamp, update_followup_record


def find_eligible_followups(
    days_since_sent: int = 7,
    exact_days_only: bool = False,
    candidate_name: str | None = None,
    db: Client | None = None,
) -> list[dict[str, Any]]:
    _, rows = list_outreach_history(db=db, limit=2000)
    now = datetime.now(timezone.utc)
    target_cand = (candidate_name or "").strip().lower()
    eligible: list[dict[str, Any]] = []

    for row in rows:
        if str(row.get("email_sent_status", "")).strip().lower() != "sent":
            continue
        if int(row.get("followup_count") or 0) != 0 or int(row.get("replied") or 0) != 0:
            continue
        if target_cand and str(row.get("candidate", "")).strip().lower() != target_cand:
            continue
        sent_dt = parse_history_timestamp(str(row.get("timestamp", "")))
        if sent_dt is None:
            continue
        age_days = (now - sent_dt).days
        if (exact_days_only and age_days != days_since_sent) or (not exact_days_only and sent_dt > now - timedelta(days=days_since_sent)):
            continue
        eligible.append({**row, "age_days": age_days})
    return eligible


def _value_proposition(role: str, jd: str, candidate: dict[str, Any] | None, use_ai: bool) -> tuple[str, str]:
    hooks = extract_jd_hooks(jd, limit=3)
    skills_str = ", ".join(hooks) if hooks else (role or "Java development")
    exp = (candidate or {}).get("experience") or "strong hands-on"

    if use_ai and (or_key := os.getenv("OPENROUTER_API_KEY", "").strip()):
        model = os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free").strip()
        try:
            with httpx.Client(timeout=25.0) as client:
                resp = client.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers={"Authorization": f"Bearer {or_key}", "Content-Type": "application/json"},
                    json={
                        "model": model, "temperature": 0.3,
                        "messages": [{"role": "user", "content": f"Write a 1-2 sentence follow-up pitch for a {role} candidate ({exp}) matching skills ({skills_str}) to:\n{jd[:2000]}"}],
                    },
                )
                resp.raise_for_status()
                text = resp.json()["choices"][0]["message"]["content"].strip()
                if text:
                    return text, f"openrouter:{model}"
        except Exception:
            pass

    return f"With {exp} experience across {skills_str}, I can contribute immediately to your {role or 'engineering'} team.", "deterministic_hook"


def dispatch_followups(
    days_since_sent: int = 7,
    exact_days_only: bool = False,
    candidate: dict[str, Any] | None = None,
    attachment_path: str | None = None,
    cc_emails: list[str] | None = None,
    bcc_emails: list[str] | None = None,
    use_ai: bool = True,
    test_mode: bool = True,
    limit: int = 20,
    delay_seconds: float = 0.0,
    db: Client | None = None,
) -> dict[str, Any]:
    eligible = find_eligible_followups(days_since_sent, exact_days_only, (candidate or {}).get("name"), db=db)[: max(1, min(limit, 100))]
    attachment = _resolve_attachment(attachment_path)
    gmail_email = os.getenv("GMAIL_EMAIL", "").strip()
    gmail_password = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    if not test_mode and (not gmail_email or not gmail_password):
        raise GmailConfigError("GMAIL_EMAIL and GMAIL_APP_PASSWORD must be set in .env when test_mode=false.")

    cc_clean = [e.strip() for e in (cc_emails or []) if e and e.strip()]
    bcc_clean = [e.strip() for e in (bcc_emails or []) if e and e.strip()]
    results, sent_count = [], 0

    for idx, rec in enumerate(eligible):
        orig_subj = str(rec.get("subject", "")).strip() or f"Application for {rec.get('role') or 'Developer'}"
        subject = orig_subj if orig_subj.lower().startswith("re:") else f"Re: {orig_subj}"
        orig_msg_id = str(rec.get("message_id", "")).strip()
        role = str(rec.get("role", "")).strip() or "Java Developer"
        cand_name = (candidate or {}).get("name") or str(rec.get("candidate", "")) or "Candidate"
        recruiter_name = str(rec.get("recruiter_name", "")).strip() or "Hiring Team"
        pitch, prop_src = _value_proposition(role, str(rec.get("job_description", "")), candidate, use_ai)

        body = (
            f"Hi {recruiter_name},\n\nI wanted to follow up briefly on my earlier application for the {role} role. {pitch}\n\n"
            f"I have re-attached my updated resume for your convenience. Please let me know if this requirement is still open.\n\n"
            f"Best regards,\n{cand_name}"
        )
        headers = {"In-Reply-To": orig_msg_id, "References": orig_msg_id} if orig_msg_id else {}
        msg, new_msg_id, attached_name = _compose_message(
            gmail_email or "preview@local", str(rec.get("recruiter_email", "")), subject, body,
            cand_name, cc_clean, bcc_clean, attachment, headers,
        )

        if test_mode:
            results.append({
                "status": "test_preview", "recruiter_email": rec.get("recruiter_email"), "candidate": cand_name,
                "subject": subject, "in_reply_to": orig_msg_id, "references": orig_msg_id,
                "value_prop_source": prop_src, "attached_filename": attached_name, "body": body,
            })
            continue

        if idx > 0 and delay_seconds > 0:
            time.sleep(min(delay_seconds, 15.0))
        try:
            transport = _send_via_gmail_smtp(gmail_email, gmail_password, msg)
            update_followup_record(str(rec.get("recruiter_email", "")), cand_name, db=db)
            sent_count += 1
            results.append({"status": "sent", "transport": transport, "recruiter_email": rec.get("recruiter_email"), "candidate": cand_name, "subject": subject, "in_reply_to": orig_msg_id, "new_message_id": new_msg_id})
        except GmailSenderError as exc:
            results.append({"status": "error", "recruiter_email": rec.get("recruiter_email"), "detail": str(exc)})

    return {"eligible_count": len(eligible), "test_mode": test_mode, "sent_count": sent_count, "items": results}
