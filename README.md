# RecruiterConnect — Recruiter Outreach Automation

A FastAPI + Supabase dashboard for filtering US C2C/W2 recruiter posts, customizing candidate resumes with AI (or local dry-run), previewing/sending Gmail outreach with attachments, tracking IMAP replies, dispatching follow-ups, and generating analytics reports.

## Requirements
- Python 3.10+ (Windows `venv314` is included in this workspace; Windows + Microsoft Word required for DOCX → PDF COM export)
- Supabase project (`SUPABASE_URL`, `SUPABASE_SECRET_KEY` in `.env`)
- Optional for live AI & Gmail sending:
  - `GEMINI_API_KEY`, `GROQ_API_KEY`, or `OPENROUTER_API_KEY`
  - `GMAIL_EMAIL` and `GMAIL_APP_PASSWORD`
  - Run [supabase_schema.sql](supabase_schema.sql) in Supabase to store outreach history in Postgres (otherwise it falls back automatically to `email_sent_history.csv`).

## Setup & Run (Windows PowerShell)

```powershell
cd recruiter_outreach_starter
.\venv314\Scripts\Activate.ps1
uvicorn app.main:app --reload
```

If creating a fresh environment:
```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open:
- **Dashboard:** http://127.0.0.1:8000
- **API Docs (Swagger):** http://127.0.0.1:8000/docs
- **Analytics Report:** http://127.0.0.1:8000/api/analytics/report
- **Health Check:** http://127.0.0.1:8000/api/health

## Key Features
- **Strict Post Filtering (`app/filters.py`):** Matches target role & contract keywords, enforces US location while rejecting non-US hubs, blocks bench-sales/hotlist spam, flags domain mismatches, and auto-extracts recruiter emails.
- **Candidate Profiles (`app/client_config.py`):** Manage candidate roles, work authorization, and linked resume templates via the **Candidates** tab or `/api/candidates`.
- **Resume Customizer (`app/resume_customizer.py`):** Parses `.docx`/`.pdf` templates in `clients/`, tailors Summary/Experience/Skills via Gemini → Groq → OpenRouter (or `dry_run=true` locally), and exports `.docx` + `.pdf` to `scratch/`.
- **Outreach, Reply Sync & Follow-ups (`app/gmail_sender.py`, `app/imap_reply_detector.py`, `app/followup_sender.py`):** Supports **Safe Test Mode** (`test_mode=true`) email previews, duplicate-contact guards, Gmail SMTP dispatch, IMAP reply detection, and 7+ day follow-ups.
- **Analytics (`app/analytics.py`):** Live dashboard counters and a standalone dark-themed HTML report (`/api/analytics/report`).

## Running Tests

```powershell
.\venv314\Scripts\python.exe -m unittest discover -s tests -v
```
