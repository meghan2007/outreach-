from __future__ import annotations

import html
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from supabase import Client

from app.followup_sender import find_eligible_followups
from app.lock_util import SCRATCH_DIR
from app.outreach_history import list_outreach_history

BASE_DIR = Path(__file__).resolve().parent
REPORT_PATH = SCRATCH_DIR / "analytics_report.html"


def compute_outreach_analytics(
    total_saved_posts: int,
    posts_matching_filters: int,
    posts_with_email: int,
    db: Client | None = None,
) -> dict[str, Any]:
    """Compute combined pipeline and outreach statistics."""
    backend, history_rows = list_outreach_history(db=db, limit=2000)

    emails_sent = 0
    emails_failed = 0
    replies_received = 0
    followups_sent = 0
    by_candidate: dict[str, dict[str, int]] = {}

    for row in history_rows:
        status = str(row.get("email_sent_status", "")).strip().lower()
        cand = str(row.get("candidate", "")).strip() or "Unassigned"
        replied = int(row.get("replied") or 0)
        f_count = int(row.get("followup_count") or 0)

        bucket = by_candidate.setdefault(
            cand, {"sent": 0, "failed": 0, "replied": 0, "followups": 0}
        )
        if status == "sent":
            emails_sent += 1
            bucket["sent"] += 1
            if replied:
                replies_received += 1
                bucket["replied"] += 1
            followups_sent += f_count
            bucket["followups"] += f_count
        elif status == "failed":
            emails_failed += 1
            bucket["failed"] += 1

    eligible_followups = len(find_eligible_followups(days_since_sent=7, db=db))
    reply_rate_pct = round((replies_received / emails_sent) * 100, 1) if emails_sent else 0.0

    return {
        "total_saved_posts": total_saved_posts,
        "posts_matching_filters": posts_matching_filters,
        "posts_with_email": posts_with_email,
        "outreach_backend": backend,
        "emails_sent": emails_sent,
        "emails_failed": emails_failed,
        "replies_received": replies_received,
        "reply_rate_pct": reply_rate_pct,
        "followups_sent": followups_sent,
        "eligible_followups": eligible_followups,
        "by_candidate": by_candidate,
        "recent_outreach": history_rows[:25],
    }


def render_dark_analytics_html(analytics: dict[str, Any]) -> str:
    """Render a standalone dark-themed analytics HTML report."""
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    cards = [
        ("Saved Posts", analytics["total_saved_posts"]),
        ("Matching Posts (24h US)", analytics["posts_matching_filters"]),
        ("Posts With Email", analytics["posts_with_email"]),
        ("Emails Sent", analytics["emails_sent"]),
        ("Replies Received", analytics["replies_received"]),
        ("Reply Rate", f"{analytics['reply_rate_pct']}%"),
        ("Follow-Ups Sent", analytics["followups_sent"]),
        ("Eligible Follow-Ups", analytics["eligible_followups"]),
    ]
    cards_html = "\n".join(
        f'<div class="card"><div class="label">{html.escape(str(k))}</div>'
        f'<div class="value">{html.escape(str(v))}</div></div>'
        for k, v in cards
    )

    cand_rows = ""
    for cand, metrics in analytics.get("by_candidate", {}).items():
        cand_rows += (
            f"<tr><td>{html.escape(cand)}</td><td>{metrics['sent']}</td>"
            f"<td>{metrics['replied']}</td><td>{metrics['followups']}</td>"
            f"<td>{metrics['failed']}</td></tr>"
        )
    if not cand_rows:
        cand_rows = '<tr><td colspan="5" class="muted">No outreach records yet.</td></tr>'

    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>RecruiterConnect Analytics Report</title>
  <style>
    body {{ margin: 0; font-family: Inter, Segoe UI, Arial, sans-serif; background: #0b1120; color: #e2e8f0; }}
    .wrap {{ max-width: 1100px; margin: 0 auto; padding: 32px 20px; }}
    h1 {{ margin: 0 0 6px; font-size: 26px; color: #f8fafc; }}
    .muted {{ color: #94a3b8; font-size: 13px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 14px; margin: 24px 0; }}
    .card {{ background: #111c33; border: 1px solid #1e293b; border-radius: 12px; padding: 18px; }}
    .label {{ color: #94a3b8; font-size: 13px; }}
    .value {{ font-size: 28px; font-weight: 700; margin-top: 8px; color: #38bdf8; }}
    table {{ width: 100%; border-collapse: collapse; background: #111c33; border: 1px solid #1e293b; border-radius: 12px; overflow: hidden; }}
    th, td {{ padding: 12px 14px; text-align: left; border-bottom: 1px solid #1e293b; font-size: 14px; }}
    th {{ background: #16223d; color: #cbd5e1; }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1>RecruiterConnect Outreach Analytics</h1>
    <div class="muted">Generated {html.escape(generated_at)} · History backend: {html.escape(str(analytics.get("outreach_backend", "csv")))}</div>
    <section class="grid">{cards_html}</section>
    <h2>Candidate Breakdown</h2>
    <table>
      <thead><tr><th>Candidate</th><th>Sent</th><th>Replied</th><th>Follow-Ups</th><th>Failed</th></tr></thead>
      <tbody>{cand_rows}</tbody>
    </table>
  </div>
</body>
</html>
"""


def export_analytics_report(analytics: dict[str, Any]) -> Path:
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(render_dark_analytics_html(analytics), encoding="utf-8")
    return REPORT_PATH
