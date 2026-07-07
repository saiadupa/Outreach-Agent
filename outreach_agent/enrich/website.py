"""Website fetch + content analysis."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin

import httpx
from selectolax.parser import HTMLParser

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.website")

# Signatures that suggest a parked / under-construction / placeholder site
PARKED_SIGNATURES = [
    "domain is for sale", "buy this domain", "this domain is parked",
    "this domain may be for sale", "register this domain",
    "site coming soon", "coming soon", "under construction",
    "default web site page", "iis windows server",
    "apache2 ubuntu default page", "nginx default page",
    "wordpress installation", "godaddy parked",
    "namecheap parking", "sedo", "afternic", "dan.com",
]

# Paths we probe to assess web presence
PROBE_PATHS = ["/", "/about", "/about-us", "/contact", "/contact-us",
               "/team", "/leadership", "/services", "/products"]

EMAIL_REGEX = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_REGEX = re.compile(
    r"(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}"
)


@dataclass
class FetchedPage:
    url: str
    status: int
    final_url: str
    title: str | None
    content_bytes: int
    text: str
    emails: list[str]
    phones: list[str]
    server_header: str | None
    powered_by: str | None
    has_robots: bool = False


def _extract_text(html: str) -> str:
    try:
        tree = HTMLParser(html)
        for sel in ("script", "style", "noscript"):
            for node in tree.css(sel):
                node.decompose()
        body = tree.body or tree.root
        return (body.text(separator=" ", strip=True) if body else "")[:200_000]
    except Exception:
        return ""


def _extract_title(html: str) -> str | None:
    try:
        tree = HTMLParser(html)
        node = tree.css_first("title")
        if node:
            return (node.text() or "").strip() or None
    except Exception:
        pass
    return None


def is_parked(text: str) -> bool:
    low = text.lower()
    return any(sig in low for sig in PARKED_SIGNATURES)


def fetch(url: str, *, timeout: float = 15.0, user_agent: str = "OutreachAgentBot/0.1") -> FetchedPage | None:
    headers = {"User-Agent": user_agent, "Accept": "text/html,*/*;q=0.8"}
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers, verify=True) as c:
            resp = c.get(url)
    except Exception as e:
        log.debug("website.fetch_error", url=url, error=str(e))
        return None

    html = resp.text or ""
    text = _extract_text(html)
    emails = sorted({m.lower() for m in EMAIL_REGEX.findall(html) if "@" in m})
    phones = sorted(set(PHONE_REGEX.findall(html)))
    return FetchedPage(
        url=url,
        status=resp.status_code,
        final_url=str(resp.url),
        title=_extract_title(html),
        content_bytes=len(html.encode("utf-8", errors="ignore")),
        text=text,
        emails=emails,
        phones=phones,
        server_header=resp.headers.get("server"),
        powered_by=resp.headers.get("x-powered-by"),
    )


def probe_site(domain: str, *, user_agent: str = "OutreachAgentBot/0.1") -> dict[str, Any]:
    """Probe a domain — fetch root, look for typical pages, detect parked."""
    base = f"https://{domain}"
    primary = fetch(base, user_agent=user_agent)
    if primary is None:
        # try plain http fallback
        primary = fetch(f"http://{domain}", user_agent=user_agent)

    paths_found: dict[str, dict[str, Any]] = {}
    all_emails: set[str] = set()
    all_phones: set[str] = set()
    parked = False
    tiny = False
    title = None
    server = None
    powered = None

    if primary:
        title = primary.title
        server = primary.server_header
        powered = primary.powered_by
        parked = is_parked(primary.text or primary.title or "")
        tiny = primary.content_bytes < 1024
        all_emails.update(primary.emails)
        all_phones.update(primary.phones)
        paths_found["/"] = {
            "status": primary.status,
            "final_url": primary.final_url,
            "bytes": primary.content_bytes,
            "title": primary.title,
        }
        # Probe additional paths
        for path in PROBE_PATHS[1:]:
            url = urljoin(primary.final_url, path)
            page = fetch(url, user_agent=user_agent)
            if not page:
                continue
            if page.status == 200 and page.content_bytes > 256:
                paths_found[path] = {
                    "status": page.status,
                    "bytes": page.content_bytes,
                    "title": page.title,
                }
                all_emails.update(page.emails)
                all_phones.update(page.phones)

    has_contact_or_about = any(p in paths_found for p in ("/about", "/about-us", "/contact", "/contact-us", "/team"))

    return {
        "reachable": primary is not None and primary.status in (200, 301, 302),
        "primary_status": primary.status if primary else None,
        "title": title,
        "server": server,
        "powered_by": powered,
        "parked": parked,
        "tiny": tiny,
        "paths_found": paths_found,
        "has_contact_or_about": has_contact_or_about,
        "emails_found": sorted(all_emails)[:50],
        "phones_found": sorted(all_phones)[:30],
        "byte_total": primary.content_bytes if primary else 0,
    }
