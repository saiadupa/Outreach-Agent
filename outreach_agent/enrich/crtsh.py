"""crt.sh — certificate transparency logs.

Returns every TLS cert ever issued for a domain, which reveals subdomains
even if the company doesn't expose them publicly. Free, no auth.
Useful for finding things like vpn.example.com, mail.acme.com, jira.foo.com.
"""
from __future__ import annotations

import json
from typing import Any

import httpx

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.crtsh")


def query(domain: str, *, timeout: float = 45.0, retries: int = 1) -> dict[str, Any]:
    """Returns {subdomains: [...], cert_count: N, issuers: [...]}.
    crt.sh is free + comprehensive but can be slow — default timeout 45s
    with one retry on transient failures."""
    if not domain:
        return {"subdomains": [], "cert_count": 0, "issuers": []}
    url = f"https://crt.sh/?q=%25.{domain}&output=json"
    last_error: str | None = None
    rows = None
    for attempt in range(retries + 1):
        try:
            with httpx.Client(timeout=timeout,
                              headers={"User-Agent": "OutreachAgentBot/0.1"}) as c:
                r = c.get(url)
            if r.status_code != 200:
                last_error = f"http {r.status_code}"
                log.warning("crtsh.bad_status", status=r.status_code,
                            domain=domain, attempt=attempt + 1)
                continue
            body = r.text.strip()
            if not body or body.startswith("<"):
                last_error = "non_json"
                continue
            rows = json.loads(body)
            break
        except Exception as e:
            last_error = str(e)[:120]
            log.debug("crtsh.error", domain=domain, attempt=attempt + 1,
                      error=last_error)
    if rows is None:
        return {"subdomains": [], "cert_count": 0, "issuers": [],
                "error": last_error or "unknown"}

    subs: set[str] = set()
    issuers: dict[str, int] = {}
    for row in rows or []:
        name = (row.get("name_value") or "").strip().lower()
        for line in name.split("\n"):
            line = line.strip().lstrip("*.")
            if line and ("." in line) and not line.startswith(("xn--",)):
                subs.add(line)
        issuer = (row.get("issuer_name") or "")[:80]
        if issuer:
            issuers[issuer] = issuers.get(issuer, 0) + 1

    # Keep only same-org subs (must end with the registrable domain)
    own = sorted(s for s in subs if s == domain or s.endswith("." + domain))
    top_issuers = sorted(issuers.items(), key=lambda kv: -kv[1])[:5]
    return {
        "subdomains": own[:200],
        "subdomain_count": len(own),
        "cert_count": len(rows or []),
        "issuers": [{"name": n, "count": c} for n, c in top_issuers],
    }
