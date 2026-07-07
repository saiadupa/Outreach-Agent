"""Job-board scrapers — Greenhouse + Lever public boards.

Many startups host their careers page on Greenhouse (boards.greenhouse.io)
or Lever (jobs.lever.co). Both expose public JSON APIs.

Job postings = intent signals. A company hiring a CISO, Security Engineer,
or DevOps lead is actively buying / shopping for security and IT tooling.
"""
from __future__ import annotations

import re
from typing import Any

import httpx

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.jobs")

GREENHOUSE_API = "https://api.greenhouse.io/v1/boards/{slug}/jobs"
LEVER_API = "https://api.lever.co/v0/postings/{slug}"

SECURITY_KEYWORDS = re.compile(
    r"\b(security|ciso|cyber|infosec|soc analyst|grc|compliance|"
    r"vulnerability|pentest|penetration test|red team|blue team|"
    r"siem|appsec|cloud security|identity|iam|zero trust)\b",
    re.IGNORECASE,
)
IT_KEYWORDS = re.compile(
    r"\b(devops|sre|platform engineer|systems administrator|sysadmin|"
    r"network engineer|infrastructure|cloud engineer|aws|azure|gcp|"
    r"kubernetes|it director|cto|chief technology|head of engineering|"
    r"vp engineering|technical lead)\b",
    re.IGNORECASE,
)
# AI/ML hiring is a strong signal a company is investing in AI services
AI_KEYWORDS = re.compile(
    r"\b(machine learning|artificial intelligence|ai engineer|ml engineer|"
    r"data scientist|nlp|computer vision|llm|generative ai|gen ai|"
    r"prompt engineer|ai/ml|deep learning|ai researcher|mlops|"
    r"ai product|ai platform|recommendation engine|foundation model|"
    r"vector database|rag pipeline|fine.?tuning)\b",
    re.IGNORECASE,
)


def _fetch_json(url: str, timeout: float = 12.0) -> Any:
    try:
        with httpx.Client(timeout=timeout,
                          headers={"User-Agent": "OutreachAgentBot/0.1"}) as c:
            r = c.get(url)
        if r.status_code != 200:
            return None
        return r.json()
    except Exception as e:
        log.debug("jobs.fetch_error", url=url, error=str(e)[:120])
        return None


def _company_slug_guesses(company_name: str, domain: str) -> list[str]:
    """Guess common slug forms for Greenhouse/Lever board names."""
    candidates: list[str] = []
    base = (company_name or "").lower()
    base = re.sub(r"[^a-z0-9]", "", base)
    if base:
        candidates.append(base)
    if domain:
        host_part = domain.split(".")[0]
        candidates.append(host_part.lower())
    # dedupe
    return list(dict.fromkeys(c for c in candidates if c))


def search_greenhouse(slug: str) -> dict[str, Any]:
    url = GREENHOUSE_API.format(slug=slug)
    data = _fetch_json(url)
    if not data or "jobs" not in data:
        return {"found": False, "slug": slug}
    jobs = data.get("jobs") or []
    return _summarize(slug, "greenhouse", jobs, lambda j: {
        "title": j.get("title"),
        "location": (j.get("location") or {}).get("name"),
        "url": j.get("absolute_url"),
        "department": ", ".join(d.get("name", "") for d in (j.get("departments") or [])),
        "id": j.get("id"),
    })


def search_lever(slug: str) -> dict[str, Any]:
    url = LEVER_API.format(slug=slug)
    data = _fetch_json(url)
    if not isinstance(data, list):
        return {"found": False, "slug": slug}
    return _summarize(slug, "lever", data, lambda j: {
        "title": j.get("text"),
        "location": (j.get("categories") or {}).get("location"),
        "department": (j.get("categories") or {}).get("department"),
        "url": j.get("hostedUrl"),
        "id": j.get("id"),
    })


def _summarize(slug: str, board: str, jobs: list[dict],
               extractor) -> dict[str, Any]:
    rows = [extractor(j) for j in jobs]
    security_jobs = [r for r in rows if SECURITY_KEYWORDS.search(r.get("title") or "")]
    it_jobs = [r for r in rows if IT_KEYWORDS.search(r.get("title") or "")]
    ai_jobs = [r for r in rows if AI_KEYWORDS.search(r.get("title") or "")]
    return {
        "found": True,
        "board": board,
        "slug": slug,
        "total_open_roles": len(rows),
        "security_roles_count": len(security_jobs),
        "it_roles_count": len(it_jobs),
        "ai_roles_count": len(ai_jobs),
        "security_roles": security_jobs[:10],
        "it_roles": it_jobs[:10],
        "ai_roles": ai_jobs[:10],
        "sample_titles": [r.get("title") for r in rows[:15]],
    }


def search_company_jobs(company_name: str, domain: str) -> dict[str, Any]:
    """Try Greenhouse + Lever with common slug guesses."""
    for slug in _company_slug_guesses(company_name, domain):
        gh = search_greenhouse(slug)
        if gh.get("found"):
            return gh
        lv = search_lever(slug)
        if lv.get("found"):
            return lv
    return {"found": False, "tried_slugs": _company_slug_guesses(company_name, domain)}
