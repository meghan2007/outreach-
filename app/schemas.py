from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, Field, HttpUrl


class PostIn(BaseModel):
    post_url: HttpUrl
    post_text: str = Field(min_length=10, max_length=12000)
    posted_at: datetime
    country: str = Field(default="US", max_length=80)
    recruiter_name: str = Field(default="", max_length=160)
    company: str = Field(default="", max_length=160)
    recruiter_email: str = Field(default="", max_length=320)


class PostEvaluateIn(BaseModel):
    post_text: str = Field(min_length=1, max_length=12000)
    country: str = Field(default="US", max_length=80)
    candidate_id: str | None = None
    strict_filter: bool = True


class BatchImportIn(BaseModel):
    posts: list[PostIn] = Field(min_length=1, max_length=200)
    candidate_id: str | None = None
    strict_filter: bool = True
    skip_rejected: bool = False


class CsvImportIn(BaseModel):
    csv_text: str = Field(min_length=1, max_length=500000)
    default_country: str = Field(default="US", max_length=80)
    candidate_id: str | None = None
    strict_filter: bool = True
    skip_rejected: bool = False


class CustomizeResumeIn(BaseModel):
    candidate_id: str | None = None
    post_id: str | None = None
    job_description: str = Field(default="", max_length=15000)
    template_path: str | None = None
    dry_run: bool = False
    compile_pdf: bool = True


class OutreachSendIn(BaseModel):
    recruiter_email: str = Field(default="", max_length=320)
    recruiter_name: str = Field(default="", max_length=160)
    role: str = Field(default="Java Developer", max_length=160)
    post_id: str | None = None
    post_url: str = Field(default="", max_length=500)
    job_description: str = Field(default="", max_length=15000)
    candidate_id: str | None = None
    attachment_path: str | None = None
    attachment_base64: str | None = None
    attachment_filename: str | None = None
    cc_emails: list[str] = Field(default_factory=list)
    bcc_emails: list[str] = Field(default_factory=list)
    subject_override: str | None = None
    body_override: str | None = None
    test_mode: bool = True
    delay_seconds: float = Field(default=0.0, ge=0.0, le=15.0)


class SyncRepliesIn(BaseModel):
    lookback_days: int = Field(default=30, ge=1, le=365)
    batch_size: int = Field(default=100, ge=1, le=500)


class FollowupSendIn(BaseModel):
    days_since_sent: int = Field(default=7, ge=0, le=365)
    exact_days_only: bool = False
    candidate_id: str | None = None
    attachment_path: str | None = None
    attachment_base64: str | None = None
    attachment_filename: str | None = None
    cc_emails: list[str] = Field(default_factory=list)
    bcc_emails: list[str] = Field(default_factory=list)
    use_ai: bool = True
    test_mode: bool = True
    limit: int = Field(default=20, ge=1, le=100)
    delay_seconds: float = Field(default=0.0, ge=0.0, le=15.0)
