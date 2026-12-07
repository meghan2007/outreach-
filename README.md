# Recruiter Outreach Automation – Starter

A local FastAPI + SQLite starter for saving permitted LinkedIn post references,
filtering posts by keywords, US location and the last 24 hours, and organizing
public recruiter contact details.

## Requirements
- Python 3.10+
- Windows, macOS or Linux

## Windows setup (PowerShell or Git Bash)

```bash
cd recruiter_outreach_starter
python -m venv venv
```

Activate the environment:

PowerShell:
```powershell
.\venv\Scripts\Activate.ps1
```

Git Bash:
```bash
source venv/Scripts/activate
```

Install and run:
```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open:
- Dashboard: http://127.0.0.1:8000
- API documentation: http://127.0.0.1:8000/docs
- Health check: http://127.0.0.1:8000/api/health

## How to test
1. Open the dashboard.
2. Paste a public post URL and its text that you are permitted to use.
3. Set the post date/time. The browser converts it to UTC.
4. Enter `US` as country.
5. Save the post and check Matching posts.

The filter currently matches any of these phrases:
`Java Developer`, `C2C`, `Bench`, `Sales`, `W2`, `Full-Time`, `Full Time`, `Hotlist`.

A post is shown only if it has a matching keyword, is within the last 24 hours,
and is identified as US-based.

## Important limitations
- No LinkedIn username/password login automation or scraping is included.
- LinkedIn post discovery must use an authorized integration or user-provided
  post links/text. Do not bypass platform controls or access private data.
- Email addresses are detected only from the text you provide. Verify the
  address and recruiter identity before contacting anyone.
- Email sending is not implemented. The next phase can add a team-approved
  template and a reviewable draft workflow through an authorized mail provider.
- This is a learning starter, not a production deployment. Add authentication,
  rate limiting, stronger validation, migrations, logging and secure secrets
  management before hosting it publicly.
