from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import client_config, main
from app.analytics import compute_outreach_analytics, export_analytics_report, render_dark_analytics_html
from app.filters import detect_email, evaluate_post
from app.gmail_sender import _resolve_attachment
from app.outreach_history import record_outreach_event
from app.resume_customizer import _compile_docx_to_pdf_pure_python


class RecruiterConnectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(main.app)

    def test_health_and_templates(self) -> None:
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")

        templates = self.client.get("/api/resumes/templates")
        self.assertEqual(templates.status_code, 200)
        names = [item["filename"] for item in templates.json()["items"]]
        self.assertIn("sample_java_resume.docx", names)

    def test_filter_rules(self) -> None:
        good = evaluate_post(
            "US",
            "Senior Java Developer C2C in Dallas, TX. Spring Boot & Kafka. Email hr@acme.com",
            strict_filter=True,
        )
        self.assertTrue(good["passed"])
        self.assertEqual(good["detected_email"], "hr@acme.com")

        spam = evaluate_post(
            "US",
            "Available consultants on my bench for Java roles hotlist",
            strict_filter=True,
        )
        self.assertFalse(spam["passed"])
        self.assertTrue(spam["is_bench_spam"])

        non_us = evaluate_post(
            "US",
            "Java Developer C2C opportunity in Hyderabad, India",
            strict_filter=True,
        )
        self.assertFalse(non_us["passed"])
        self.assertFalse(non_us["is_us"])

        self.assertEqual(detect_email("Contact mailto:recruiter@firm.io today"), "recruiter@firm.io")

    def test_evaluate_endpoint_and_candidate_crud(self) -> None:
        resp = self.client.post(
            "/api/posts/evaluate",
            json={"country": "US", "post_text": "Java Developer C2C in Austin TX", "strict_filter": True},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["passed"])

        cid = "unit_test_candidate"
        try:
            create_resp = self.client.post(
                "/api/candidates",
                json={
                    "candidate_id": cid,
                    "name": "Test Candidate",
                    "email": "test@example.com",
                    "roles": {"primary_role": "Java Developer", "search_roles": ["Java Developer"]},
                },
            )
            self.assertEqual(create_resp.status_code, 200)
            get_resp = self.client.get(f"/api/candidates/{cid}")
            self.assertEqual(get_resp.status_code, 200)
            self.assertEqual(get_resp.json()["name"], "Test Candidate")
        finally:
            self.client.delete(f"/api/candidates/{cid}")

    def test_resume_dry_run_and_download(self) -> None:
        resp = self.client.post(
            "/api/resumes/customize",
            json={
                "candidate_id": "arjun_java_c2c",
                "template_path": "clients/sample_java_resume.docx",
                "job_description": "Looking for Senior Java Developer with Spring Boot, Kafka, AWS, Docker, Kubernetes.",
                "dry_run": True,
                "compile_pdf": False,
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["provider"], "dry_run")
        self.assertGreaterEqual(data["paragraphs_updated"], 1)
        self.assertTrue(data["docx_base64"])

        dl = self.client.get(data["docx_download_url"])
        self.assertEqual(dl.status_code, 200)
        Path(data["docx_path"]).unlink(missing_ok=True)

    def test_pure_python_pdf_fallback_and_base64_attachment(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_out = Path(tmpdir) / "fallback.pdf"
            _compile_docx_to_pdf_pure_python(Path("clients/sample_java_resume.docx"), pdf_out)
            self.assertTrue(pdf_out.is_file())
            self.assertTrue(pdf_out.read_bytes().startswith(b"%PDF"))

            import base64
            b64_pdf = base64.b64encode(pdf_out.read_bytes()).decode("ascii")
            resp = self.client.post(
                "/api/outreach/send",
                json={
                    "recruiter_email": "hr@acme.com",
                    "recruiter_name": "Sarah",
                    "job_description": "Java Developer C2C with Kafka and AWS",
                    "candidate_id": "arjun_java_c2c",
                    "attachment_base64": b64_pdf,
                    "attachment_filename": "Arjun_Resume.pdf",
                    "test_mode": True,
                },
            )
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.json()["attached_filename"].endswith(".pdf"))

    def test_outreach_preview_with_attachment(self) -> None:
        preview = self.client.post(
            "/api/email-preview",
            json={
                "email": "hr@acme.com",
                "recruiter_name": "Sarah",
                "role": "Senior Java Developer",
                "job_description": "Need Java, Spring Boot, and AWS microservices experience.",
                "candidate_id": "arjun_java_c2c",
            },
        )
        self.assertEqual(preview.status_code, 200)
        self.assertIn("Spring Boot", preview.json()["body"])

        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "history.csv"
            with patch("app.outreach_history.CSV_HISTORY_PATH", csv_path):
                send_resp = self.client.post(
                    "/api/outreach/send",
                    json={
                        "recruiter_email": "hr@acme.com",
                        "recruiter_name": "Sarah",
                        "job_description": "Java Developer C2C with Kafka and AWS",
                        "candidate_id": "arjun_java_c2c",
                        "attachment_path": "clients/sample_java_resume.docx",
                        "test_mode": True,
                    },
                )
        self.assertEqual(send_resp.status_code, 200)
        self.assertEqual(send_resp.json()["status"], "test_preview")
        self.assertTrue(send_resp.json()["attached_filename"].endswith(".docx"))

    def test_analytics_csv_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "history.csv"
            with patch("app.outreach_history.CSV_HISTORY_PATH", csv_path):
                record_outreach_event(
                    {
                        "recruiter_email": "lead@staffing.com",
                        "candidate": "Arjun Mehta",
                        "role": "Java Developer",
                        "email_sent_status": "sent",
                        "replied": 1,
                    },
                    db=None,
                )
                summary = compute_outreach_analytics(10, 4, 3, db=None)
                html_doc = render_dark_analytics_html(summary)

        self.assertEqual(summary["emails_sent"], 1)
        self.assertEqual(summary["replies_received"], 1)
        self.assertEqual(summary["reply_rate_pct"], 100.0)
        self.assertIn("Arjun Mehta", html_doc)

    def test_vercel_temp_scratch_and_candidate_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_scratch = Path(tmpdir) / "scratch_tmp"
            tmp_scratch.mkdir()
            sample = tmp_scratch / "tailored.docx"
            sample.write_bytes(b"docx-bytes")
            with patch("app.gmail_sender.SCRATCH_DIR", tmp_scratch):
                resolved = _resolve_attachment("scratch/tailored.docx")
                self.assertEqual(resolved, sample.resolve())

            tmp_report = tmp_scratch / "analytics_report.html"
            with patch("app.analytics.REPORT_PATH", tmp_report):
                summary = compute_outreach_analytics(2, 1, 1, db=None)
                out = export_analytics_report(summary)
                self.assertTrue(out.is_file())

            tmp_cands = Path(tmpdir) / "candidates.json"
            with patch.object(client_config, "CANDIDATES_STORE_PATH", tmp_cands):
                cands = client_config.list_candidates()
                self.assertIn("arjun_java_c2c", cands)


if __name__ == "__main__":
    unittest.main()
