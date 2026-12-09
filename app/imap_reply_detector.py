from __future__ import annotations

import imaplib
import os
from datetime import datetime, timedelta, timezone
from email import message_from_bytes
from email.utils import parseaddr
from typing import Any

from supabase import Client

from app.outreach_history import get_oldest_unreplied_timestamp, mark_replied_by_emails


class ImapReplyError(Exception):
    """Base error for IMAP reply detection."""


class ImapConfigError(ImapReplyError):
    """Raised when Gmail IMAP credentials are missing."""


def _compute_since_date(lookback_days: int, db: Client | None = None) -> datetime:
    oldest = get_oldest_unreplied_timestamp(db=db)
    if oldest is not None:
        return oldest
    return datetime.now(timezone.utc) - timedelta(days=max(1, lookback_days))


def _extract_sender_emails_from_imap(
    gmail_email: str,
    app_password: str,
    since_dt: datetime,
    batch_size: int = 100,
) -> tuple[int, set[str]]:
    since_str = since_dt.strftime("%d-%b-%Y")
    sender_emails: set[str] = set()
    scanned = 0

    conn = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=20)
    try:
        conn.login(gmail_email, app_password)
        status, _ = conn.select("INBOX", readonly=True)
        if status != "OK":
            raise ImapReplyError("Could not select INBOX in read-only mode.")

        status, data = conn.search(None, "SINCE", since_str)
        if status != "OK" or not data or not data[0]:
            return 0, sender_emails

        msg_ids = data[0].split()
        for start in range(0, len(msg_ids), batch_size):
            batch = msg_ids[start : start + batch_size]
            id_set = b",".join(batch).decode("ascii")
            fetch_status, fetched = conn.fetch(
                id_set, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT IN-REPLY-TO REFERENCES)])"
            )
            if fetch_status != "OK" or not fetched:
                continue

            for item in fetched:
                if not isinstance(item, tuple) or len(item) < 2:
                    continue
                raw_bytes = item[1]
                if not isinstance(raw_bytes, (bytes, bytearray)):
                    continue
                msg = message_from_bytes(bytes(raw_bytes))
                _, addr = parseaddr(msg.get("From", ""))
                cleaned = addr.strip().lower()
                if cleaned:
                    sender_emails.add(cleaned)
                    scanned += 1
    finally:
        try:
            conn.close()
        except Exception:
            pass
        try:
            conn.logout()
        except Exception:
            pass

    return scanned, sender_emails


def sync_gmail_replies(
    lookback_days: int = 30,
    batch_size: int = 100,
    db: Client | None = None,
) -> dict[str, Any]:
    """Scan Gmail INBOX since oldest unreplied email and mark matched recruiters as replied=1."""
    gmail_email = os.getenv("GMAIL_EMAIL", "").strip()
    app_password = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    if not gmail_email or not app_password:
        raise ImapConfigError(
            "GMAIL_EMAIL and GMAIL_APP_PASSWORD must be set in .env to sync IMAP replies."
        )

    since_dt = _compute_since_date(lookback_days=lookback_days, db=db)
    try:
        scanned_count, sender_emails = _extract_sender_emails_from_imap(
            gmail_email=gmail_email,
            app_password=app_password,
            since_dt=since_dt,
            batch_size=max(1, min(batch_size, 500)),
        )
    except ImapReplyError:
        raise
    except Exception as exc:
        raise ImapReplyError(f"IMAP sync failed: {exc}")

    update_summary = mark_replied_by_emails(sender_emails, db=db)
    return {
        "since_date": since_dt.strftime("%d-%b-%Y"),
        "messages_scanned": scanned_count,
        "unique_senders": len(sender_emails),
        "history_backend": update_summary["backend"],
        "records_marked_replied": update_summary["updated"],
        "matched_emails": update_summary["matched_emails"],
    }
