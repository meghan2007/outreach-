from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
CLIENTS_DIR = BASE_DIR.parent / "clients"
BUNDLED_CANDIDATES_PATH = CLIENTS_DIR / "candidates.json"
IS_VERCEL = bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV"))
CANDIDATES_STORE_PATH = (
    Path(tempfile.gettempdir()) / "recruiter_outreach_data" / "candidates.json"
    if IS_VERCEL
    else BUNDLED_CANDIDATES_PATH
)

DEFAULT_CANDIDATE_ROLES: dict[str, dict[str, Any]] = {
    "java_c2c_default": {
        "primary_role": "Java Developer",
        "search_roles": [
            "Java Developer",
            "Senior Java Developer",
            "Java Full Stack Developer",
            "Java Backend Developer",
            "Spring Boot Developer",
        ],
        "exclusion_keywords": [
            "hotlist",
            "available consultants",
            "on my bench",
            "marketing my consultant",
        ],
    }
}

DEFAULT_CLIENTS: dict[str, dict[str, Any]] = {
    "java_c2c_default": {
        "name": "Default Java C2C Candidate",
        "email": "",
        "phone": "",
        "linkedin": "",
        "location": "United States",
        "relocation": "Yes",
        "work_auth": "USC / GC / H1B",
        "availability": "Immediate",
        "experience": "7+ Years",
        "resume_candidates": [],
    }
}


class CandidateRoleConfig(BaseModel):
    primary_role: str = Field(min_length=2, max_length=120)
    search_roles: list[str] = Field(default_factory=list)
    exclusion_keywords: list[str] = Field(default_factory=list)


class CandidateProfileIn(BaseModel):
    candidate_id: str = Field(
        min_length=2,
        max_length=64,
        pattern=r"^[a-zA-Z0-9_-]+$",
    )
    name: str = Field(min_length=1, max_length=160)
    email: str = Field(default="", max_length=320)
    phone: str = Field(default="", max_length=60)
    linkedin: str = Field(default="", max_length=300)
    location: str = Field(default="United States", max_length=120)
    relocation: str = Field(default="Yes", max_length=40)
    work_auth: str = Field(default="", max_length=80)
    availability: str = Field(default="Immediate", max_length=80)
    experience: str = Field(default="", max_length=80)
    resume_candidates: list[str] = Field(default_factory=list)
    roles: CandidateRoleConfig


def _read_json_dict(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _load_stored_candidates() -> dict[str, dict[str, Any]]:
    merged = _read_json_dict(BUNDLED_CANDIDATES_PATH) if CANDIDATES_STORE_PATH != BUNDLED_CANDIDATES_PATH else {}
    merged.update(_read_json_dict(CANDIDATES_STORE_PATH))
    return merged


def _save_stored_candidates(data: dict[str, dict[str, Any]]) -> None:
    CANDIDATES_STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    CANDIDATES_STORE_PATH.write_text(
        json.dumps(data, indent=2),
        encoding="utf-8",
    )


def list_candidates() -> dict[str, dict[str, Any]]:
    """Return merged default and persisted candidate profiles keyed by candidate_id."""
    merged: dict[str, dict[str, Any]] = {}
    for cid, profile in DEFAULT_CLIENTS.items():
        merged[cid] = {
            "candidate_id": cid,
            **profile,
            "roles": DEFAULT_CANDIDATE_ROLES.get(cid, {}),
            "is_default": True,
        }

    for cid, entry in _load_stored_candidates().items():
        merged[cid] = {
            "candidate_id": cid,
            **entry,
            "is_default": False,
        }
    return merged


def get_candidate(candidate_id: str) -> dict[str, Any] | None:
    return list_candidates().get(candidate_id)


def upsert_candidate(payload: CandidateProfileIn) -> dict[str, Any]:
    """Create or update a candidate profile in clients/candidates.json."""
    stored = _load_stored_candidates()
    record = payload.model_dump()
    cid = record.pop("candidate_id")
    stored[cid] = record
    _save_stored_candidates(stored)
    return {"candidate_id": cid, **record, "is_default": False}


def delete_candidate(candidate_id: str) -> bool:
    """Delete a stored candidate override. Returns True if removed."""
    stored = _load_stored_candidates()
    if candidate_id not in stored:
        return False
    del stored[candidate_id]
    _save_stored_candidates(stored)
    return True
