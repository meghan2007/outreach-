from __future__ import annotations

import base64
import os
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path
from typing import Any

from supabase import Client

from app.lock_util import SCRATCH_DIR
from app.outreach_history import has_sent_to_recruiter, record_outreach_event

PROJECT_ROOT = Path(__file__).resolve().parent.parent

JD_KEYWORDS = (
    "Java", "Spring Boot", "Spring Cloud", "Spring MVC", "Microservices", "REST API",
    "GraphQL", "Kafka", "RabbitMQ", "AWS", "Azure", "GCP", "Docker", "Kubernetes",
    "OpenShift", "Terraform", "Jenkins", "GitHub Actions", "CI/CD", "PostgreSQL",
    "MySQL", "Oracle", "SQL Server", "MongoDB", "Redis", "Cassandra", "Elasticsearch",
    "Hibernate", "JPA", "JDBC", "Maven", "Gradle", "JUnit", "Mockito", "TestNG",
    "React", "Angular", "TypeScript", "JavaScript", "Node.js", "Next.js", "HTML5",
    "CSS3", "Python", "Django", "FastAPI", "Flask", "Pandas", "PySpark", "Spark",
    "Snowflake", "Databricks", "Airflow", "ETL", "SQL", "NoSQL", "Linux", "Git",
    "Agile", "Scrum", "OAuth2", "JWT", "SAML", "WebSockets", "gRPC",
)


class GmailSenderError(Exception):
    pass


class GmailConfigError(GmailSenderError):
    pass


def extract_jd_hooks(job_description: str, limit: int = 3) -> list[str]:
    lower = (job_description or "").lower()
    hooks: list[str] = []
    for kw in JD_KEYWORDS:
        if re.search(r"\b" + re.escape(kw.lower()) + r"\b", lower) or (len(kw) <= 3 and kw.lower() in lower):
            hooks.append(kw)
        if len(hooks) >= limit:
            break
    return hooks


def build_outreach_content(
    recruiter_name: str,
    role: str,
    job_description: str,
    candidate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    name = (recruiter_name or "").strip() or "Hiring Team"
    role_title = (role or "").strip() or "Java Developer"
    hooks = extract_jd_hooks(job_description, limit=3)

    if len(hooks) >= 2:
        hook_phrase = f"{', '.join(hooks[:-1])}, and {hooks[-1]}"
    else:
        hook_phrase = hooks[0] if hooks else f"{role_title} architecture and delivery"

    hook_sentence = f"My hands-on experience with {hook_phrase} maps directly to what you are looking for in this {role_title} requirement."

    cand = candidate or {}
    cand_name = cand.get("name") or "[Your Name]"
    details = [
        f"- {label}: {val}"
        for label, val in (
            ("Experience", cand.get("experience")),
            ("Location", cand.get("location")),
            ("Work Authorization", cand.get("work_auth")),
            ("Availability", cand.get("availability") or ("Immediate" if cand else "")),
        )
        if val
    ]
    details_block = ("\n" + "\n".join(details) + "\n") if details else "\n"
    sig = "\n".join(v for v in (cand_name, cand.get("phone"), cand.get("email"), cand.get("linkedin")) if v)

    return {
        "subject": f"Application for {role_title} (C2C) - {cand_name}",
        "body": (
            f"Hi {name},\n\nI came across your post regarding the {role_title} opportunity. {hook_sentence}\n"
            f"{details_block}\nPlease find the tailored resume attached for your review. Let me know a good time to connect.\n\n"
            f"Best regards,\n{sig}"
        ),
        "hooks_used": hooks,
        "hook_sentence": hook_sentence,
    }


def _resolve_attachment(attachment_path: str | None) -> Path | None:
    if not attachment_path:
        return None
    raw = Path(attachment_path)
    if not raw.is_absolute() and raw.parts and raw.parts[0] == "scratch":
        target = (SCRATCH_DIR / Path(*raw.parts[1:])).resolve()
    else:
        target = (raw if raw.is_absolute() else PROJECT_ROOT / raw).resolve()
    allowed_roots = (PROJECT_ROOT.resolve(), SCRATCH_DIR.resolve())
    if not any(r in target.parents or target == r for r in allowed_roots):
        raise GmailSenderError("Attachment path must reside within the project workspace or scratch directory.")
    if not target.is_file():
        raise GmailSenderError(f"Attachment file not found: {attachment_path}")
    return target


def _compose_message(
    sender_email: str,
    recipient_email: str,
    subject: str,
    body: str,
    candidate_name: str,
    cc_list: list[str] | None = None,
    bcc_list: list[str] | None = None,
    attachment: Path | None = None,
    extra_headers: dict[str, str] | None = None,
    attachment_bytes: bytes | None = None,
    attachment_ext: str = ".pdf",
) -> tuple[EmailMessage, str, str | None]:
    msg = EmailMessage()
    message_id = make_msgid(domain="gmail.com")
    msg["Message-ID"], msg["From"], msg["To"], msg["Subject"] = message_id, sender_email, recipient_email, subject
    if cc_list:
        msg["Cc"] = ", ".join(cc_list)
    if bcc_list:
        msg["Bcc"] = ", ".join(bcc_list)
    for k, v in (extra_headers or {}).items():
        if v:
            msg[k] = v
    msg.set_content(body)

    attached_name = None
    raw_bytes = attachment.read_bytes() if attachment is not None else attachment_bytes
    if raw_bytes is not None:
        ext = (attachment.suffix.lower() if attachment is not None else attachment_ext.lower()) or ".pdf"
        if not ext.startswith("."):
            ext = f".{ext}"
        safe_cand = re.sub(r"[^A-Za-z0-9_-]+", "_", candidate_name or "Candidate").strip("_") or "Candidate"
        attached_name = f"{safe_cand}_Resume_{int(time.time())}{ext}"
        subtype = "pdf" if ext == ".pdf" else "octet-stream"
        msg.add_attachment(raw_bytes, maintype="application", subtype=subtype, filename=attached_name)
    return msg, message_id, attached_name


def _send_via_gmail_smtp(gmail_email: str, app_password: str, msg: EmailMessage) -> str:
    ctx = ssl.create_default_context()
    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=20) as srv:
            srv.ehlo(); srv.starttls(context=ctx); srv.ehlo()
            srv.login(gmail_email, app_password)
            srv.send_message(msg)
        return "starttls:587"
    except (smtplib.SMTPException, OSError, TimeoutError) as exc_587:
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20, context=ctx) as srv:
                srv.login(gmail_email, app_password)
                srv.send_message(msg)
            return "ssl:465"
        except Exception as exc_465:
            raise GmailSenderError(f"Gmail SMTP failed on 587 ({exc_587}) and 465 ({exc_465}).")


def dispatch_outreach(
    recruiter_email: str,
    recruiter_name: str,
    role: str,
    job_description: str,
    post_url: str = "",
    candidate: dict[str, Any] | None = None,
    attachment_path: str | None = None,
    attachment_base64: str | None = None,
    attachment_filename: str | None = None,
    cc_emails: list[str] | None = None,
    bcc_emails: list[str] | None = None,
    subject_override: str | None = None,
    body_override: str | None = None,
    test_mode: bool = True,
    delay_seconds: float = 0.0,
    db: Client | None = None,
) -> dict[str, Any]:
    cand_name = (candidate or {}).get("name") or "Default Candidate"
    if has_sent_to_recruiter(recruiter_email, cand_name, db=db):
        return {"status": "skipped_duplicate", "recruiter_email": recruiter_email, "candidate": cand_name, "detail": "Recruiter already contacted by this candidate."}

    content = build_outreach_content(recruiter_name, role, job_description, candidate)
    subject = (subject_override or "").strip() or content["subject"]
    body = (body_override or "").strip() or content["body"]
    cc_clean = [e.strip() for e in (cc_emails or []) if e and e.strip()]
    bcc_clean = [e.strip() for e in (bcc_emails or []) if e and e.strip()]

    gmail_email = os.getenv("GMAIL_EMAIL", "").strip()
    gmail_password = os.getenv("GMAIL_APP_PASSWORD", "").strip()
    att_bytes: bytes | None = None
    att_ext = Path(attachment_filename).suffix.lower() if attachment_filename else ".pdf"
    resolved_att: Path | None = None
    if attachment_base64:
        try:
            att_bytes = base64.b64decode(attachment_base64)
        except Exception as exc:
            raise GmailSenderError(f"Invalid attachment_base64 payload: {exc}")
    elif attachment_path:
        resolved_att = _resolve_attachment(attachment_path)

    msg, message_id, attached_name = _compose_message(
        gmail_email or "preview@local", recruiter_email, subject, body, cand_name,
        cc_clean, bcc_clean, resolved_att,
        attachment_bytes=att_bytes, attachment_ext=att_ext,
    )

    if test_mode:
        return {
            "status": "test_preview", "recruiter_email": recruiter_email, "candidate": cand_name,
            "subject": subject, "body": body, "hooks_used": content["hooks_used"],
            "message_id": message_id, "attached_filename": attached_name, "cc": cc_clean, "bcc": bcc_clean,
        }
    if not gmail_email or not gmail_password:
        raise GmailConfigError("GMAIL_EMAIL and GMAIL_APP_PASSWORD must be set in .env when test_mode=false.")
    if delay_seconds > 0:
        time.sleep(min(delay_seconds, 15.0))

    event_base = {
        "recruiter_name": recruiter_name, "recruiter_email": recruiter_email, "role": role,
        "post_url": post_url, "candidate": cand_name, "subject": subject,
        "message_id": message_id, "job_description": job_description,
    }
    try:
        transport = _send_via_gmail_smtp(gmail_email, gmail_password, msg)
        backend, saved = record_outreach_event({**event_base, "email_sent_status": "sent"}, db=db)
        return {"status": "sent", "transport": transport, "history_backend": backend, "message_id": message_id, "attached_filename": attached_name, "record": saved}
    except Exception as exc:
        record_outreach_event({**event_base, "email_sent_status": "failed"}, db=db)
        raise GmailSenderError(str(exc))
