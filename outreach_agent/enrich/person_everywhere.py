"""Cross-platform identity bridging.

Given a person's name + company, search for their presence on every
public platform we can find:
  - LinkedIn
  - Twitter / X
  - GitHub
  - Personal website (if any)
  - Speaker/conference bios
  - News mentions

All via search engines — we never log into any platform.
Returns a single dict listing every URL we found, with confidence
that it's actually the same person.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

from outreach_agent.sources.duckduckgo import search
from outreach_agent.util.logging import get_logger

log = get_logger("enrich.person_everywhere")


def _extract_handle_from_url(url: str, host_suffix: str, prefix: str) -> str | None:
    try:
        p = urlparse(url)
        if not p.netloc.endswith(host_suffix):
            return None
        path = p.path.strip("/")
        if not path.startswith(prefix):
            return None
        # path is like "in/jane-smith" -> "jane-smith"
        remainder = path[len(prefix):].strip("/").split("/")[0].split("?")[0]
        return remainder or None
    except Exception:
        return None


def _confidence_score(snippet_text: str, name: str, company: str) -> int:
    """How likely is this result actually the right person?"""
    score = 0
    low = snippet_text.lower()
    if name and name.lower() in low:
        score += 40
    # Match by tokens too (handles "Jane Smith" vs "Smith, Jane")
    if name:
        parts = [p.lower() for p in name.split() if p]
        if all(p in low for p in parts):
            score += 20
    if company and company.lower() in low:
        score += 35
    return min(score, 100)


def find_everywhere(name: str, company: str | None = None,
                    *, limit_per_platform: int = 3) -> dict[str, Any]:
    """Search for this person across every public platform."""
    if not name:
        return {"ok": False, "error": "name_required"}

    queries = {
        "linkedin": (
            f'site:linkedin.com/in "{name}"' + (f' "{company}"' if company else ""),
            "linkedin.com", "in/",
        ),
        "twitter": (
            f'site:twitter.com OR site:x.com "{name}"'
            + (f' "{company}"' if company else ""),
            "twitter.com", "",  # handle is the first path segment
        ),
        "github": (
            f'site:github.com "{name}"' + (f' "{company}"' if company else ""),
            "github.com", "",
        ),
        "personal_site": (
            f'"{name}"' + (f' "{company}"' if company else "")
            + " (personal site OR blog OR portfolio)",
            "", "",
        ),
        "conference": (
            f'"{name}" speaker OR keynote' + (f' "{company}"' if company else ""),
            "", "",
        ),
        "news": (
            f'"{name}"' + (f' "{company}"' if company else "") + " (announced OR appointed OR joins)",
            "", "",
        ),
    }

    results_by_platform: dict[str, list[dict[str, Any]]] = {}

    for platform, (query, host, prefix) in queries.items():
        hits = search(query, limit=limit_per_platform * 2, sleep_s=0.4)
        out: list[dict[str, Any]] = []
        for h in hits:
            url = (h.get("url") or "").split("?")[0]
            title = h.get("title") or ""
            snippet = h.get("snippet") or ""

            # Platform-specific gating
            if platform in ("linkedin", "twitter", "github") and host:
                try:
                    pu = urlparse(url)
                    if not pu.netloc.endswith(host):
                        continue
                except Exception:
                    continue
                # X.com counts as Twitter
                if platform == "twitter" and pu.netloc.endswith("x.com"):
                    pass  # OK

            conf = _confidence_score(title + " " + snippet, name, company or "")
            if conf < 40:
                continue

            entry = {
                "url": url,
                "title": title[:200],
                "snippet": snippet[:300],
                "confidence": conf,
            }
            if platform == "linkedin":
                entry["handle"] = _extract_handle_from_url(url, "linkedin.com", "in/")
            elif platform == "twitter":
                entry["handle"] = _extract_handle_from_url(url, "twitter.com", "") \
                                  or _extract_handle_from_url(url, "x.com", "")
            elif platform == "github":
                entry["handle"] = _extract_handle_from_url(url, "github.com", "")

            out.append(entry)
            if len(out) >= limit_per_platform:
                break

        # Sort by confidence
        out.sort(key=lambda r: -r["confidence"])
        results_by_platform[platform] = out

    # Single summary
    summary = {}
    for p in ("linkedin", "twitter", "github"):
        if results_by_platform.get(p):
            summary[p] = results_by_platform[p][0]

    return {
        "ok": True,
        "name": name,
        "company": company,
        "summary": summary,
        "by_platform": results_by_platform,
    }
