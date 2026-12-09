from __future__ import annotations

import base64
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from docx import Document

from app.lock_util import SCRATCH_DIR, word_com_lock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CLIENTS_DIR = PROJECT_ROOT / "clients"

SUMMARY_HEADERS = {"professional summary", "summary", "executive summary", "career summary", "profile"}
EXPERIENCE_HEADERS = {"professional experience", "work experience", "experience", "project experience", "projects", "relevant experience"}
SKILLS_HEADERS = {"technical skills", "skills", "core competencies", "technologies", "technical proficiencies"}
OTHER_HEADERS = {"education", "certifications", "certification", "awards", "publications", "references", "academic background"}

TECH_KEYWORDS = (
    "Java", "Spring Boot", "Spring Cloud", "Microservices", "REST API", "Kafka",
    "AWS", "Azure", "GCP", "Docker", "Kubernetes", "PostgreSQL", "MySQL",
    "Oracle", "MongoDB", "Redis", "Hibernate", "JPA", "Maven", "Gradle",
    "CI/CD", "Jenkins", "Git", "React", "Angular", "TypeScript", "Python",
    "SQL", "GraphQL", "JUnit", "Mockito", "Terraform", "Agile", "Scrum",
)


class ResumeCustomizerError(Exception):
    pass


class ResumeCustomizerConfigError(ResumeCustomizerError):
    pass


@dataclass
class ParagraphSlot:
    location: str
    paragraph_index: int
    table_index: int | None = None
    row_index: int | None = None
    col_index: int | None = None
    text: str = ""


def _safe_resolve_template(path_str: str) -> Path:
    raw = Path(path_str)
    resolved = (raw if raw.is_absolute() else PROJECT_ROOT / raw).resolve()
    roots = (CLIENTS_DIR.resolve(), SCRATCH_DIR.resolve(), PROJECT_ROOT.resolve())
    if not any(resolved == r or r in resolved.parents for r in roots):
        raise ResumeCustomizerError("Template path must reside within the project workspace.")
    if not resolved.is_file():
        raise ResumeCustomizerError(f"Resume template not found: {path_str}")
    return resolved


def _prepare_working_docx(template_path: Path, stem: str) -> Path:
    SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
    out = SCRATCH_DIR / f"{stem}_{int(time.time() * 1000)}.docx"
    suffix = template_path.suffix.lower()

    if suffix == ".docx":
        Document(str(template_path)).save(str(out))
        return out
    if suffix == ".pdf":
        try:
            from pdf2docx import Converter  # type: ignore
            cv = Converter(str(template_path))
            try:
                cv.convert(str(out))
            finally:
                cv.close()
        except ImportError:
            from pypdf import PdfReader
            doc = Document()
            for page in PdfReader(str(template_path)).pages:
                for line in (page.extract_text() or "").splitlines():
                    if line.strip():
                        doc.add_paragraph(line.strip())
            doc.save(str(out))
        return out
    raise ResumeCustomizerError(f"Unsupported resume format '{suffix}'. Use .docx or .pdf.")


def extract_resume_structure(doc: Document) -> dict[str, list[ParagraphSlot]]:
    """Extract editable summary, experience, and skills paragraphs from a DOCX."""
    sections: dict[str, list[ParagraphSlot]] = {"summary": [], "experience": [], "skills": []}
    current: str | None = None

    for idx, para in enumerate(doc.paragraphs):
        text = para.text.strip()
        if not text:
            continue
        heading = re.sub(r"\s+", " ", re.sub(r"[:\-–—_]+$", "", text)).lower()
        if heading in SUMMARY_HEADERS:
            current = "summary"
        elif heading in EXPERIENCE_HEADERS:
            current = "experience"
        elif heading in SKILLS_HEADERS:
            current = "skills"
        elif heading in OTHER_HEADERS:
            current = None
        elif current:
            sections[current].append(ParagraphSlot("body", idx, text=text))

    for t_idx, table in enumerate(doc.tables):
        is_skills = False
        for r_idx, row in enumerate(table.rows):
            for c_idx, cell in enumerate(row.cells):
                for p_idx, para in enumerate(cell.paragraphs):
                    text = para.text.strip()
                    if not text:
                        continue
                    heading = re.sub(r"\s+", " ", re.sub(r"[:\-–—_]+$", "", text)).lower()
                    if heading in SKILLS_HEADERS:
                        is_skills = True
                    elif is_skills or (not sections["skills"] and ":" in text and len(text) < 240):
                        sections["skills"].append(ParagraphSlot("table", p_idx, t_idx, r_idx, c_idx, text))
    return sections


def _parse_json_object(raw: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.S).strip()
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("LLM response was not a JSON object.")
    return data


def _call_gemini(prompt: str) -> dict[str, Any]:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    model = os.getenv("GEMINI_MODEL", "gemini-2.0-flash").strip() or "gemini-2.0-flash"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.3,
            "responseMimeType": "application/json",
            "responseSchema": {
                "type": "OBJECT",
                "properties": {
                    "rewritten_summary": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "rewritten_paragraphs": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "rewritten_skills": {"type": "ARRAY", "items": {"type": "STRING"}},
                },
                "required": ["rewritten_summary", "rewritten_paragraphs", "rewritten_skills"],
            },
        },
    }
    with httpx.Client(timeout=45.0) as client:
        resp = client.post(url, params={"key": key}, json=body)
        resp.raise_for_status()
        parsed = _parse_json_object(resp.json()["candidates"][0]["content"]["parts"][0]["text"])
    parsed["_provider"] = f"gemini:{model}"
    return parsed


def _call_openai_chat(url: str, key: str, model: str, label: str, prompt: str) -> dict[str, Any]:
    with httpx.Client(timeout=45.0) as client:
        resp = client.post(
            url,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "temperature": 0.3,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": "Return only valid JSON matching the requested schema."},
                    {"role": "user", "content": prompt},
                ],
            },
        )
        resp.raise_for_status()
        parsed = _parse_json_object(resp.json()["choices"][0]["message"]["content"])
    parsed["_provider"] = f"{label}:{model}"
    return parsed


def tailor_sections_with_llm(
    job_description: str,
    summary: list[str],
    experience: list[str],
    skills: list[str],
    dry_run: bool = False,
) -> dict[str, Any]:
    """Align resume sections to a JD via Gemini -> Groq -> OpenRouter, or dry_run."""
    if dry_run:
        kws = [k for k in TECH_KEYWORDS if k.lower() in job_description.lower()][:5]
        new_sum = list(summary)
        if new_sum:
            new_sum[0] = f"{new_sum[0].rstrip('.')} with targeted expertise in {', '.join(kws) or 'enterprise Java'}."
        new_skills = list(skills)
        if new_skills and kws:
            missing = [k for k in kws if k.lower() not in new_skills[0].lower()]
            if missing:
                new_skills[0] = f"{new_skills[0].rstrip(', ')}, {', '.join(missing)}"
        return {"rewritten_summary": new_sum, "rewritten_paragraphs": list(experience), "rewritten_skills": new_skills, "_provider": "dry_run"}

    prompt = (
        "Align the candidate's resume sections to this JD while keeping history/dates truthful and exact array lengths.\n"
        "Return JSON with keys: rewritten_summary, rewritten_paragraphs, rewritten_skills.\n\n"
        f"JD:\n{job_description[:5000]}\n\n"
        f"SECTIONS:\n{json.dumps({'summary': summary, 'experience': experience, 'skills': skills}, ensure_ascii=False)}"
    )

    providers = []
    if os.getenv("GEMINI_API_KEY", "").strip():
        providers.append(("gemini", lambda: _call_gemini(prompt)))
    if os.getenv("GROQ_API_KEY", "").strip():
        providers.append(("groq", lambda: _call_openai_chat(
            "https://api.groq.com/openai/v1/chat/completions",
            os.getenv("GROQ_API_KEY", "").strip(),
            os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip(),
            "groq", prompt,
        )))
    if os.getenv("OPENROUTER_API_KEY", "").strip():
        providers.append(("openrouter", lambda: _call_openai_chat(
            "https://openrouter.ai/api/v1/chat/completions",
            os.getenv("OPENROUTER_API_KEY", "").strip(),
            os.getenv("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free").strip(),
            "openrouter", prompt,
        )))

    if not providers:
        raise ResumeCustomizerConfigError(
            "No AI API key configured. Set GEMINI_API_KEY, GROQ_API_KEY, or OPENROUTER_API_KEY in .env (or pass dry_run=true)."
        )

    errors = []
    for name, call in providers:
        try:
            return call()
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    raise ResumeCustomizerError("All LLM providers failed: " + "; ".join(errors))


def _rewrite_paragraph_runs(para: Any, new_text: str) -> None:
    runs = para.runs
    if not runs:
        para.text = new_text
        return
    if len(runs) >= 2 and runs[0].text.strip().endswith(":") and ":" in new_text:
        prefix, rest = new_text.split(":", 1)
        runs[0].text, runs[1].text = prefix + ":", rest
        for r in runs[2:]:
            r.text = ""
        return
    runs[0].text = new_text
    for r in runs[1:]:
        r.text = ""


def apply_tailored_content(doc: Document, structure: dict[str, list[ParagraphSlot]], tailored: dict[str, Any]) -> int:
    updated = 0
    for sec_key, out_key in (("summary", "rewritten_summary"), ("experience", "rewritten_paragraphs"), ("skills", "rewritten_skills")):
        items = tailored.get(out_key, [])
        if not isinstance(items, list):
            continue
        for slot, val in zip(structure.get(sec_key, []), items):
            cleaned = str(val).strip()
            if not cleaned or cleaned == slot.text:
                continue
            para = doc.paragraphs[slot.paragraph_index] if slot.location == "body" else doc.tables[slot.table_index].rows[slot.row_index].cells[slot.col_index].paragraphs[slot.paragraph_index]  # type: ignore[index]
            _rewrite_paragraph_runs(para, cleaned)
            updated += 1
    return updated


def _pdf_safe_text(text: str) -> str:
    replacements = {
        "\u2022": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u00a0": " ",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    return text.encode("latin-1", "replace").decode("latin-1")


def _compile_docx_to_pdf_pure_python(docx_path: Path, pdf_path: Path) -> Path:
    from fpdf import FPDF  # type: ignore

    doc = Document(str(docx_path))
    pdf = FPDF()
    pdf.set_margins(14, 14, 14)
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    section_headers = SUMMARY_HEADERS | EXPERIENCE_HEADERS | SKILLS_HEADERS | OTHER_HEADERS
    for idx, para in enumerate(doc.paragraphs):
        raw = para.text.strip()
        if not raw:
            pdf.ln(3)
            continue
        cleaned = _pdf_safe_text(raw)
        norm = re.sub(r"\s+", " ", re.sub(r"[:\-–—_]+$", "", raw)).lower()
        is_heading = norm in section_headers or (idx == 0 and len(raw) < 90)
        pdf.set_font("Helvetica", "B" if is_heading else "", 12 if idx == 0 else (11 if is_heading else 10))
        if is_heading and idx > 0:
            pdf.ln(2)
        pdf.set_x(pdf.l_margin)
        pdf.multi_cell(pdf.epw, 5.5, cleaned)

    for table in doc.tables:
        for row in table.rows:
            line = " | ".join(c.text.strip() for c in row.cells if c.text.strip())
            if line:
                pdf.set_font("Helvetica", "", 10)
                pdf.set_x(pdf.l_margin)
                pdf.multi_cell(pdf.epw, 5.5, _pdf_safe_text(line))

    pdf.output(str(pdf_path))
    if not pdf_path.exists():
        raise ResumeCustomizerError("Pure-Python PDF compilation produced no output file.")
    return pdf_path


def compile_docx_to_pdf(docx_path: Path, pdf_path: Path) -> Path:
    if os.name == "nt":
        try:
            import pythoncom  # type: ignore
            import win32com.client  # type: ignore

            with word_com_lock():
                pythoncom.CoInitialize()
                word = doc = None
                try:
                    word = win32com.client.DispatchEx("Word.Application")
                    word.Visible, word.DisplayAlerts = False, 0
                    doc = word.Documents.Open(str(docx_path.resolve()), ReadOnly=True)
                    doc.SaveAs(str(pdf_path.resolve()), FileFormat=17)
                finally:
                    if doc:
                        try:
                            doc.Close(False)
                        except Exception:
                            pass
                    if word:
                        try:
                            word.Quit()
                        except Exception:
                            pass
                    pythoncom.CoUninitialize()
            if pdf_path.exists():
                return pdf_path
        except Exception:
            pass

    return _compile_docx_to_pdf_pure_python(docx_path, pdf_path)


def customize_resume(
    template_path: str,
    job_description: str,
    candidate_name: str = "Candidate",
    dry_run: bool = False,
    compile_pdf: bool = True,
) -> dict[str, Any]:
    resolved = _safe_resolve_template(template_path)
    safe_name = re.sub(r"[^A-Za-z0-9_-]+", "_", candidate_name).strip("_") or "Candidate"
    working_docx = _prepare_working_docx(resolved, f"{safe_name}_Resume")

    doc = Document(str(working_docx))
    structure = extract_resume_structure(doc)
    texts = {k: [s.text for s in slots] for k, slots in structure.items()}
    if not any(texts.values()):
        raise ResumeCustomizerError("Could not detect Summary, Experience, or Skills sections in template.")

    tailored = tailor_sections_with_llm(job_description, texts["summary"], texts["experience"], texts["skills"], dry_run=dry_run)
    updated_count = apply_tailored_content(doc, structure, tailored)
    doc.save(str(working_docx))

    pdf_path: Path | None = None
    pdf_error: str | None = None
    if compile_pdf:
        try:
            pdf_path = compile_docx_to_pdf(working_docx, working_docx.with_suffix(".pdf"))
        except Exception as exc:
            pdf_error = str(exc)

    return {
        "provider": tailored.get("_provider", "unknown"),
        "dry_run": dry_run,
        "template_used": str(resolved.relative_to(PROJECT_ROOT)),
        "docx_filename": working_docx.name,
        "docx_path": str(working_docx),
        "docx_base64": base64.b64encode(working_docx.read_bytes()).decode("ascii"),
        "pdf_filename": pdf_path.name if pdf_path else None,
        "pdf_path": str(pdf_path) if pdf_path else None,
        "pdf_base64": base64.b64encode(pdf_path.read_bytes()).decode("ascii") if pdf_path else None,
        "pdf_error": pdf_error,
        "sections_detected": {f"{k}_paragraphs": len(v) for k, v in texts.items()},
        "paragraphs_updated": updated_count,
        "rewritten_summary": tailored.get("rewritten_summary", []),
        "rewritten_skills": tailored.get("rewritten_skills", []),
    }
