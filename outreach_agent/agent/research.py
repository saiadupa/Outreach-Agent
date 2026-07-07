"""Web-savvy research tools for the agent.

These let Claude go beyond the structured enrichment pipeline:
- search the web for company info
- deeply crawl + LLM-summarize what a company does
- semantically discover companies matching a free-form description
"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from selectolax.parser import HTMLParser

from outreach_agent.config import settings
from outreach_agent.db import models
from outreach_agent.db.session import session_scope
from outreach_agent.sources.duckduckgo import search as ddg_search
from outreach_agent.util.logging import get_logger
from outreach_agent.util.normalize import normalize_domain

log = get_logger("agent.research")


DEEP_PROBE_PATHS = [
    "/", "/about", "/about-us", "/services", "/what-we-do", "/solutions",
    "/products", "/team", "/leadership", "/customers", "/clients",
    "/case-studies", "/industries", "/contact", "/contact-us",
    "/careers", "/jobs", "/news", "/press",
]


def _fetch(url: str, timeout: float = 12.0) -> tuple[int, str, str] | None:
    headers = {"User-Agent": settings.user_agent, "Accept": "text/html,*/*;q=0.8"}
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as c:
            r = c.get(url)
        return r.status_code, str(r.url), r.text or ""
    except Exception as e:
        log.debug("research.fetch_error", url=url, error=str(e)[:120])
        return None


def _extract_text(html: str, limit: int = 4000) -> str:
    try:
        tree = HTMLParser(html)
        for sel in ("script", "style", "noscript"):
            for n in tree.css(sel):
                n.decompose()
        body = tree.body or tree.root
        if not body:
            return ""
        text = body.text(separator=" ", strip=True) or ""
        text = re.sub(r"\s+", " ", text)
        return text[:limit]
    except Exception:
        return ""


def deep_crawl(domain: str, max_pages: int = 8) -> dict[str, Any]:
    """Crawl ~8 representative pages on a domain. Returns clean text per page."""
    base = f"https://{domain}"
    primary = _fetch(base)
    if not primary:
        primary = _fetch(f"http://{domain}")
    if not primary:
        return {"ok": False, "error": "unreachable", "domain": domain}

    _, final_url, _ = primary
    origin = f"{urlparse(final_url).scheme}://{urlparse(final_url).netloc}"

    pages: dict[str, dict[str, Any]] = {}
    for path in DEEP_PROBE_PATHS[:max_pages]:
        url = urljoin(origin, path)
        fetched = _fetch(url)
        if not fetched:
            continue
        status, real_url, html = fetched
        if status != 200 or len(html) < 256:
            continue
        title_match = re.search(r"<title[^>]*>([^<]+)</title>", html, re.IGNORECASE)
        pages[path] = {
            "status": status,
            "url": real_url,
            "title": (title_match.group(1).strip() if title_match else None),
            "text": _extract_text(html, limit=3000),
        }

    return {"ok": True, "domain": domain, "origin": origin, "pages": pages}


def web_search(query: str, limit: int = 10) -> dict[str, Any]:
    """Free-form web search via DuckDuckGo HTML."""
    results = ddg_search(query, limit=limit)
    return {"query": query, "count": len(results), "results": results}


def find_company_homepages(query: str, limit: int = 15) -> dict[str, Any]:
    """Search the web, return likely company homepages + domains.

    Used by the agent when the user says e.g. 'find IT consulting in Detroit'.
    """
    results = ddg_search(query, limit=limit * 2)
    seen: set[str] = set()
    candidates: list[dict[str, Any]] = []
    for r in results:
        url = r.get("url", "")
        host = (urlparse(url).hostname or "").lower()
        if not host or host in seen:
            continue
        # Skip aggregators / directories
        if any(bad in host for bad in [
            "yelp.com", "yellowpages.com", "bbb.org", "facebook.com",
            "linkedin.com", "indeed.com", "glassdoor.com", "google.com",
            "wikipedia.org", "twitter.com", "x.com", "instagram.com",
            "youtube.com", "manta.com", "trustpilot.com", "thumbtack.com",
        ]):
            continue
        seen.add(host)
        domain = normalize_domain(url) or host
        candidates.append({
            "domain": domain,
            "title": r.get("title", ""),
            "url": url,
            "snippet": r.get("snippet", ""),
        })
        if len(candidates) >= limit:
            break
    return {"query": query, "count": len(candidates), "candidates": candidates}


def research_company(
    *,
    company_id: int | None = None,
    domain: str | None = None,
    max_pages: int = 8,
) -> dict[str, Any]:
    """Deep-crawl a company's site and persist a research enrichment row.

    Returns the raw crawl + extracted summary fields (best-effort heuristics).
    The agent can then call Claude with the returned text to write a real
    one-paragraph "what they do" summary if desired."""
    if not domain and company_id:
        with session_scope() as s:
            c = s.get(models.Company, company_id)
            if not c or not c.domain:
                return {"ok": False, "error": "company_or_domain_missing"}
            domain = c.domain

    if not domain:
        return {"ok": False, "error": "domain_required"}

    crawl = deep_crawl(domain, max_pages=max_pages)
    if not crawl.get("ok"):
        return crawl

    # Best-effort field extraction across all crawled text
    all_text_parts: list[str] = []
    for path, p in (crawl.get("pages") or {}).items():
        all_text_parts.append(f"\n\n=== {path} ({p.get('title') or ''}) ===\n{p.get('text') or ''}")
    full_text = "".join(all_text_parts)[:20_000]

    # Heuristic signals — cheap to compute, useful even before LLM summary
    text_low = full_text.lower()
    signals = {
        "mentions_managed_services": "managed services" in text_low or "managed it" in text_low,
        "mentions_hiring_it": bool(re.search(r"hiring (it|information technology)", text_low)),
        "mentions_security_concerns": any(k in text_low for k in
            ["cybersecurity", "ransomware", "data breach", "phishing"]),
        "mentions_compliance": any(k in text_low for k in
            ["hipaa", "pci dss", "soc 2", "soc2", "iso 27001", "compliance"]),
        "industry_hints": [k for k in ["healthcare", "manufacturing", "legal",
            "accounting", "construction", "retail", "automotive", "logistics",
            "real estate", "financial services", "insurance", "education",
            "non-profit", "nonprofit"] if k in text_low],
    }

    # Persist as an enrichment row for audit
    if company_id is None:
        with session_scope() as s:
            existing = (
                s.query(models.Company)
                .filter(models.Company.domain == domain).first()
            )
            if existing:
                company_id = existing.id

    if company_id is not None:
        with session_scope() as s:
            s.add(models.Enrichment(
                company_id=company_id,
                kind="research",
                data={
                    "pages_count": len(crawl.get("pages") or {}),
                    "signals": signals,
                    "text_chars": len(full_text),
                    "page_titles": {p: v.get("title") for p, v in (crawl.get("pages") or {}).items()},
                },
                success=True,
            ))

    return {
        "ok": True,
        "domain": domain,
        "company_id": company_id,
        "pages_crawled": list((crawl.get("pages") or {}).keys()),
        "signals": signals,
        "full_text_preview": full_text[:2500],
        "full_text_chars": len(full_text),
    }
