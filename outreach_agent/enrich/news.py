"""Google News RSS — recent news mentions for a company.

Activity signal: companies with frequent press mentions (funding rounds,
breaches, partnerships, product launches) are more dynamic and more
likely to be actively buying. Free, no key."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote_plus

import httpx
from selectolax.parser import HTMLParser

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.news")

# Signals we care about that often appear in headlines
BREACH_RE = re.compile(r"\b(breach|hack|ransomware|leaked|stolen data|"
                       r"data leak|cyberattack|cyber attack)\b", re.IGNORECASE)
FUNDING_RE = re.compile(r"\b(raises|raised|funding|series [a-z]|seed round|"
                        r"acquires|acquisition|ipo|public offering)\b",
                        re.IGNORECASE)
LEADERSHIP_RE = re.compile(r"\b(appoints|hires|names new|joins as|"
                           r"new ceo|new cto|new ciso|new vp)\b",
                           re.IGNORECASE)
AI_RE = re.compile(
    r"\b(launches ai|ai-powered|adopts ai|ai initiative|ai partnership|"
    r"machine learning|gpt|generative ai|llm|chatbot|automation|"
    r"artificial intelligence|ai strategy|ai transformation)\b",
    re.IGNORECASE,
)
CYBER_RE = re.compile(
    r"\b(cybersecurity|cyber security|security awareness|zero trust|"
    r"compliance|hipaa|pci dss|soc 2|iso 27001|cmmc|nist|"
    r"phishing|incident response|security audit|vciso)\b",
    re.IGNORECASE,
)


def _fetch_rss(url: str, timeout: float = 12.0) -> str | None:
    try:
        with httpx.Client(timeout=timeout,
                          headers={"User-Agent": "OutreachAgentBot/0.1"}) as c:
            r = c.get(url)
        if r.status_code != 200:
            return None
        return r.text
    except Exception as e:
        log.debug("news.error", error=str(e)[:120])
        return None


def search_company_news(query: str, *, when: str = "30d", limit: int = 25) -> dict[str, Any]:
    """`when`: '7d' / '30d' / '90d' — last N days."""
    q = quote_plus(f"{query} when:{when}")
    url = f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
    body = _fetch_rss(url)
    if not body:
        return {"query": query, "count": 0, "items": []}
    try:
        tree = HTMLParser(body)
    except Exception:
        return {"query": query, "count": 0, "items": []}

    items: list[dict[str, Any]] = []
    for it in tree.css("item")[: limit * 2]:
        title_n = it.css_first("title")
        link_n = it.css_first("link")
        pub_n = it.css_first("pubDate")
        src_n = it.css_first("source")
        title = (title_n.text() or "").strip() if title_n else ""
        items.append({
            "title": title,
            "url": (link_n.text() or "").strip() if link_n else "",
            "published": (pub_n.text() or "").strip() if pub_n else "",
            "source": (src_n.text() or "").strip() if src_n else "",
            "is_breach": bool(BREACH_RE.search(title)),
            "is_funding": bool(FUNDING_RE.search(title)),
            "is_leadership_change": bool(LEADERSHIP_RE.search(title)),
            "is_ai_mention": bool(AI_RE.search(title)),
            "is_cyber_mention": bool(CYBER_RE.search(title)),
        })
        if len(items) >= limit:
            break

    breach_count = sum(1 for i in items if i["is_breach"])
    funding_count = sum(1 for i in items if i["is_funding"])
    leadership_count = sum(1 for i in items if i["is_leadership_change"])
    ai_count = sum(1 for i in items if i["is_ai_mention"])
    cyber_count = sum(1 for i in items if i["is_cyber_mention"])
    return {
        "query": query,
        "window": when,
        "count": len(items),
        "items": items,
        "breach_mentions": breach_count,
        "funding_mentions": funding_count,
        "leadership_change_mentions": leadership_count,
        "ai_mentions": ai_count,
        "cyber_mentions": cyber_count,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }
