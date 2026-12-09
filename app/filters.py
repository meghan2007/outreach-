from __future__ import annotations

import re
from typing import Any

KEYWORDS = [
    "java developer", "c2c", "bench", "sales",
    "w2", "full-time", "full time", "hotlist",
]

US_TERMS = (
    "united states", "united states of america", "usa", "u.s.", "us-based",
    "us only", "remote - us", "remote us", "new york", "california", "texas",
    "florida", "new jersey", "illinois", "georgia", "massachusetts", "washington",
    "virginia", "north carolina", "ohio", "pennsylvania", "arizona", "colorado",
    "dallas", "austin", "houston", "chicago", "atlanta", "seattle", "boston",
    "san francisco", "san jose", "charlotte", "phoenix", "denver",
)

US_STATE_RE = re.compile(
    r"(?:,\s*|\b)(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|IA|ID|IL|IN|KS|KY|LA|MA|MD|"
    r"MI|MN|MO|MS|MT|NC|ND|NE|NH|NJ|NM|NV|NY|OH|OK|PA|RI|SC|SD|TN|TX|UT|VA|VT|WA|WI|WV|WY)\b"
)

NON_USA_INDICATORS = (
    "india", "pune", "noida", "hyderabad", "bangalore", "bengaluru", "chennai",
    "mumbai", "delhi", "new delhi", "gurgaon", "gurugram", "kolkata", "ahmedabad",
    "canada", "toronto", "vancouver", "montreal", "ontario", "calgary", "ottawa",
    "united kingdom", "london", "manchester", "uk", "dubai", "uae", "abu dhabi",
    "singapore", "australia", "sydney", "melbourne", "germany", "berlin", "munich",
    "ireland", "dublin", "philippines", "manila", "mexico", "latam", "apac", "emea",
)

NON_USA_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(t) for t in NON_USA_INDICATORS) + r")\b", re.I
)

BENCH_SPAM_PHRASES = (
    "on my bench", "candidate available", "candidates available",
    "available consultants", "consultant available", "marketing my consultant",
    "marketing our consultant", "bench sales", "benchsales", "hotlist",
    "hot list", "looking for c2c projects for my",
    "share your direct client requirements for my consultant",
)

DOMAIN_KEYWORDS = {
    "java": ("java", "spring boot", "j2ee", "hibernate", "microservices"),
    "frontend": ("react", "angular", "vue", "frontend", "front-end", "ui developer"),
    "python_data": ("data scientist", "machine learning", "ml engineer", "python developer", "data engineer"),
    "devops": ("devops", "sre", "site reliability", "terraform", "kubernetes admin", "platform engineer"),
    "qa": ("qa ", "quality assurance", "sdet", "selenium", "automation tester", "manual tester", "qa engineer"),
    "salesforce": ("salesforce", "apex", "sfdc"),
    "sap": ("sap ", "sap abap", "sap fico", "sap hana", "s/4hana"),
    "workday": ("workday",),
    "dotnet": (".net", "c#", "asp.net"),
    "ba_pm": ("business analyst", "scrum master", "project manager", "product owner"),
}

MAILTO_RE = re.compile(r"mailto:([A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})", re.I)
EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)


def detect_email(text: str) -> str:
    """Extract first email address, checking mailto: links before plain text."""
    if not text:
        return ""
    found = MAILTO_RE.findall(text) or EMAIL_RE.findall(text)
    return found[0] if found else ""


def keyword_matches(text: str, keywords: list[str] | None = None) -> list[str]:
    lower = (text or "").lower()
    return [w for w in (keywords or KEYWORDS) if w.lower() in lower]


def find_non_usa_matches(country: str, text: str) -> list[str]:
    return list(dict.fromkeys(m.group(0).lower() for m in NON_USA_RE.finditer(f"{country} {text}")))


def is_us_post(country: str, text: str, reject_non_usa: bool = True) -> bool:
    """Return True if post targets the US and (when strict) lacks non-US indicators."""
    c = (country or "").strip().lower()
    if reject_non_usa and find_non_usa_matches(country, text):
        return False
    if c in {"us", "usa", "u.s.", "united states", "united states of america"}:
        return True
    if any(term in f"{c} {text}".lower() for term in US_TERMS):
        return True
    return bool(US_STATE_RE.search(f"{country} {text}"))


def find_bench_spam(text: str, extra_exclusions: list[str] | None = None) -> list[str]:
    lower = (text or "").lower()
    phrases = list(BENCH_SPAM_PHRASES) + [
        e.strip().lower() for e in (extra_exclusions or []) if e and e.strip()
    ]
    return [p for p in dict.fromkeys(phrases) if p in lower]


def find_domain_mismatches(text: str, candidate_roles: dict[str, Any] | None = None) -> list[str]:
    """Flag headline domains that conflict with the candidate's target roles."""
    head = " ".join([line.strip() for line in (text or "").splitlines() if line.strip()][:5]).lower()
    if not head:
        return []

    role_text = " ".join(
        [candidate_roles.get("primary_role", ""), *candidate_roles.get("search_roles", [])]
        if candidate_roles else ["java"]
    ).lower()
    target_domains = {d for d, kws in DOMAIN_KEYWORDS.items() if any(k in role_text for k in kws)} or {"java"}

    if any(k in head for d in target_domains for k in DOMAIN_KEYWORDS[d]):
        return []
    return [d for d, kws in DOMAIN_KEYWORDS.items() if d not in target_domains and any(k in head for k in kws)]


def evaluate_post(
    country: str,
    text: str,
    candidate_roles: dict[str, Any] | None = None,
    strict_filter: bool = False,
) -> dict[str, Any]:
    """Run keyword, US location, bench-spam, and domain-mismatch checks on a post."""
    pool = list(KEYWORDS)
    extra_exclusions: list[str] = []
    if candidate_roles:
        for r in [candidate_roles.get("primary_role", ""), *candidate_roles.get("search_roles", [])]:
            if r and r.strip().lower() not in pool:
                pool.append(r.strip().lower())
        extra_exclusions = list(candidate_roles.get("exclusion_keywords", []))

    matches = keyword_matches(text, pool)
    non_usa = find_non_usa_matches(country, text)
    us_ok = is_us_post(country, text, reject_non_usa=strict_filter)
    bench = find_bench_spam(text, extra_exclusions if strict_filter else None)
    mismatch = find_domain_mismatches(text, candidate_roles) if strict_filter else []

    reasons: list[str] = []
    if not matches:
        reasons.append("no_matching_keywords")
    if not us_ok:
        reasons.append(f"non_us_or_missing_us_location:{','.join(non_usa)}" if non_usa else "not_us")
    if strict_filter and bench:
        reasons.append(f"bench_spam:{','.join(bench)}")
    if strict_filter and mismatch:
        reasons.append(f"domain_mismatch:{','.join(mismatch)}")

    return {
        "matched_keywords": matches,
        "is_us": us_ok,
        "non_usa_matches": non_usa,
        "is_bench_spam": bool(bench),
        "bench_spam_matches": bench,
        "is_domain_mismatch": bool(mismatch),
        "domain_mismatches": mismatch,
        "detected_email": detect_email(text),
        "passed": not reasons,
        "rejection_reasons": reasons,
    }
