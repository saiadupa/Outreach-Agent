"""Wikidata SPARQL enrichment — for companies that have a Wikidata entry.

Returns structured facts: official name, industry, founded year, headquarters,
employee count, parent org, official website, social handles. Free, no auth.
Most useful for established / well-known companies.
"""
from __future__ import annotations

from typing import Any

import httpx

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.wikidata")

ENDPOINT = "https://query.wikidata.org/sparql"


def _headers() -> dict[str, str]:
    # Wikidata's bot policy requires a meaningful User-Agent.
    # See: https://meta.wikimedia.org/wiki/User-Agent_policy
    # Override via env if you want to identify your own deployment.
    import os
    ua = os.environ.get(
        "OUTREACH_AGENT_WIKIDATA_UA",
        "OutreachAgent/0.1 (B2B lead-gen agent; https://github.com/outreach-agent) httpx/Python",
    )
    return {
        "Accept": "application/sparql-results+json",
        "User-Agent": ua,
    }


def _q(sparql: str, timeout: float = 20.0) -> list[dict[str, Any]]:
    try:
        with httpx.Client(timeout=timeout, headers=_headers()) as c:
            r = c.get(ENDPOINT, params={"query": sparql, "format": "json"})
        if r.status_code == 403:
            log.warning("wikidata.blocked_by_ua_policy",
                        note="set OUTREACH_AGENT_WIKIDATA_UA to a real contact")
            return []
        if r.status_code == 429:
            log.warning("wikidata.rate_limited")
            return []
        if r.status_code != 200:
            log.warning("wikidata.bad_status", status=r.status_code)
            return []
        bindings = (r.json().get("results") or {}).get("bindings") or []
        return bindings
    except Exception as e:
        log.debug("wikidata.error", error=str(e)[:120])
        return []


def lookup_by_domain(domain: str) -> dict[str, Any]:
    """Find a company by its official website domain → Wikidata QID + facts.

    Wikidata stores P856 (official website) as the exact URL. We try every
    common URL variant via the VALUES clause (fast, index-friendly)."""
    if not domain:
        return {}
    bare = domain.lower()
    if bare.startswith("www."):
        bare = bare[4:]
    # Cover all common shapes of the same URL.
    variants = [
        f"https://{bare}/", f"http://{bare}/",
        f"https://{bare}",  f"http://{bare}",
        f"https://www.{bare}/", f"http://www.{bare}/",
        f"https://www.{bare}",  f"http://www.{bare}",
    ]
    values = " ".join(f'"{v}"' for v in variants)
    sparql = f"""
    SELECT ?item ?itemLabel ?industryLabel ?inception ?employees
           ?countryLabel ?hqLabel ?parentLabel ?revenue ?logo WHERE {{
      VALUES ?site {{ {values} }}
      ?item wdt:P856 ?site .
      OPTIONAL {{ ?item wdt:P452 ?industry. }}
      OPTIONAL {{ ?item wdt:P571 ?inception. }}
      OPTIONAL {{ ?item wdt:P1128 ?employees. }}
      OPTIONAL {{ ?item wdt:P17 ?country. }}
      OPTIONAL {{ ?item wdt:P159 ?hq. }}
      OPTIONAL {{ ?item wdt:P749 ?parent. }}
      OPTIONAL {{ ?item wdt:P2139 ?revenue. }}
      OPTIONAL {{ ?item wdt:P154 ?logo. }}
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
    }}
    LIMIT 1
    """
    rows = _q(sparql, timeout=25.0)
    if not rows:
        return {"matched": False}
    b = rows[0]

    def g(key: str) -> str | None:
        v = b.get(key)
        return v.get("value") if v else None

    return {
        "matched": True,
        "qid": (g("item") or "").rsplit("/", 1)[-1],
        "name": g("itemLabel"),
        "industry": g("industryLabel"),
        "inception": g("inception"),
        "employees": g("employees"),
        "country": g("countryLabel"),
        "headquarters": g("hqLabel"),
        "parent_org": g("parentLabel"),
        "annual_revenue_usd": g("revenue"),
        "logo_url": g("logo"),
    }
