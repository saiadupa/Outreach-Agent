"""Lightweight tech-stack fingerprinting from HTML + headers.

A minimal first-pass; we can swap in python-Wappalyzer later, but for v1
a curated rule set is more reliable and zero-dep.
"""
from __future__ import annotations

import re
from typing import Any

import httpx

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.tech")


RULES = [
    # (name, header_check_fn, html_regex)
    ("WordPress", None, r"wp-content|wp-includes"),
    ("Drupal", None, r"sites/all/(?:modules|themes)|drupal-settings-json"),
    ("Joomla", None, r"/templates/|joomla-script-options"),
    ("Shopify", None, r"cdn\.shopify\.com|shopify\.theme"),
    ("Squarespace", None, r"static\.squarespace\.com|squarespace-cdn"),
    ("Wix", None, r"static\.wixstatic\.com|wix-warmup-data"),
    ("Webflow", None, r"webflow\.com|data-wf-page"),
    ("Cloudflare", lambda h: "cloudflare" in (h.get("server") or "").lower(), None),
    ("AWS CloudFront", lambda h: "cloudfront" in (h.get("x-amz-cf-id") or h.get("via") or "").lower(), None),
    ("Nginx", lambda h: "nginx" in (h.get("server") or "").lower(), None),
    ("Apache", lambda h: "apache" in (h.get("server") or "").lower(), None),
    ("IIS", lambda h: "iis" in (h.get("server") or "").lower(), None),
    ("Google Analytics", None, r"www\.google-analytics\.com|gtag\('config'|googletagmanager\.com"),
    ("Facebook Pixel", None, r"connect\.facebook\.net/.*fbevents\.js"),
    ("HubSpot", None, r"js\.hs-scripts\.com|hubspot\.com"),
    ("React", None, r"__REACT|react-dom|react\.production"),
    ("Vue", None, r"vue\.runtime|__VUE__"),
    ("Bootstrap", None, r"bootstrap(\.min)?\.css"),
    ("jQuery", None, r"jquery(?:\.min)?\.js"),
    ("Microsoft 365 / Outlook", lambda h: (h.get("x-outlook-routekey") or "") != "", None),
    ("Office 365", None, r"office\.com|outlook\.office\.com"),
]


def detect(url: str, *, timeout: float = 15.0, user_agent: str = "OutreachAgentBot/0.1") -> dict[str, Any]:
    headers = {"User-Agent": user_agent, "Accept": "text/html,*/*;q=0.8"}
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers, verify=True) as c:
            resp = c.get(url)
    except Exception as e:
        return {"error": str(e), "technologies": []}

    html = resp.text or ""
    h = {k.lower(): v for k, v in resp.headers.items()}
    found: list[str] = []
    for name, header_fn, regex in RULES:
        try:
            if header_fn and header_fn(h):
                found.append(name)
                continue
            if regex and re.search(regex, html, re.IGNORECASE):
                found.append(name)
        except Exception:
            continue

    # Dedupe preserve-order
    seen, ordered = set(), []
    for f in found:
        if f not in seen:
            seen.add(f)
            ordered.append(f)
    return {
        "technologies": ordered,
        "server": h.get("server"),
        "powered_by": h.get("x-powered-by"),
        "via": h.get("via"),
    }
