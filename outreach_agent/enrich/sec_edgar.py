"""SEC EDGAR — public US company officers + filings.

For any US-listed public company, EDGAR exposes:
- A CIK lookup by company name (full-text search)
- A submissions JSON with recent filings
- 10-K/10-Q filings list names of officers + directors
- A 'companyfacts' JSON with structured financial data

Free + no auth. Required header: User-Agent with email contact.
"""
from __future__ import annotations

import re
from typing import Any

import httpx

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.sec_edgar")

EDGAR_TICKER_LOOKUP = "https://www.sec.gov/cgi-bin/browse-edgar"
EDGAR_SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik}.json"
EDGAR_COMPANY_TICKERS = "https://www.sec.gov/files/company_tickers.json"

# SEC requires a contact email in the UA.
SEC_UA = "OutreachAgent/0.1 (research; contact: outreach-agent@example.com)"


def _headers() -> dict[str, str]:
    return {"User-Agent": SEC_UA, "Accept": "application/json"}


_TICKERS_CACHE: dict[str, dict] | None = None


def _load_tickers() -> dict[str, dict]:
    """Pull SEC's master ticker -> CIK list (cached in-process)."""
    global _TICKERS_CACHE
    if _TICKERS_CACHE is not None:
        return _TICKERS_CACHE
    try:
        with httpx.Client(timeout=15.0, headers=_headers()) as c:
            r = c.get(EDGAR_COMPANY_TICKERS)
        if r.status_code != 200:
            return {}
        data = r.json() or {}
        # data is {"0": {"cik_str":..., "ticker":..., "title":...}, ...}
        _TICKERS_CACHE = {str(v["ticker"]).upper(): v for v in data.values()}
        # Also index by lowercase title for name lookup
        for v in data.values():
            _TICKERS_CACHE.setdefault("BY_NAME:" + str(v["title"]).lower(), v)
        return _TICKERS_CACHE
    except Exception as e:
        log.debug("edgar.tickers_error", error=str(e)[:120])
        return {}


def find_cik(company_name_or_ticker: str) -> dict[str, Any]:
    """Resolve a company name or ticker to a CIK + canonical SEC name."""
    if not company_name_or_ticker:
        return {"found": False}
    tickers = _load_tickers()
    if not tickers:
        return {"found": False, "error": "tickers_unavailable"}

    q = company_name_or_ticker.strip()
    # Exact ticker match first
    if q.upper() in tickers and not q.upper().startswith("BY_NAME:"):
        v = tickers[q.upper()]
        return {"found": True, "cik": str(v["cik_str"]).zfill(10),
                "ticker": v["ticker"], "name": v["title"]}
    # Name match (loose)
    name_key = q.lower()
    if "BY_NAME:" + name_key in tickers:
        v = tickers["BY_NAME:" + name_key]
        return {"found": True, "cik": str(v["cik_str"]).zfill(10),
                "ticker": v["ticker"], "name": v["title"]}
    # Substring match — pick first
    for k, v in tickers.items():
        if k.startswith("BY_NAME:") and name_key in k.replace("BY_NAME:", ""):
            return {"found": True, "cik": str(v["cik_str"]).zfill(10),
                    "ticker": v["ticker"], "name": v["title"]}
    return {"found": False, "queried": q}


def fetch_company_info(cik: str) -> dict[str, Any]:
    """Get the SEC's submissions JSON for a company — includes their address,
    SIC code, recent filings list."""
    cik = cik.zfill(10)
    try:
        with httpx.Client(timeout=15.0, headers=_headers()) as c:
            r = c.get(EDGAR_SUBMISSIONS.format(cik=cik))
        if r.status_code != 200:
            return {"error": f"http {r.status_code}"}
        data = r.json() or {}
    except Exception as e:
        return {"error": str(e)[:120]}

    addr = (data.get("addresses") or {}).get("business") or {}
    filings = (data.get("filings") or {}).get("recent") or {}
    forms = filings.get("form") or []
    dates = filings.get("filingDate") or []
    accession_nums = filings.get("accessionNumber") or []

    # 10-K and 10-Q are where officer info typically lives
    important = []
    for i, form in enumerate(forms[:30]):
        if form in {"10-K", "10-Q", "DEF 14A", "8-K"}:
            important.append({
                "form": form,
                "date": dates[i] if i < len(dates) else None,
                "accession": accession_nums[i] if i < len(accession_nums) else None,
            })

    return {
        "cik": cik,
        "name": data.get("name"),
        "tickers": data.get("tickers"),
        "exchanges": data.get("exchanges"),
        "sic": data.get("sic"),
        "sic_description": data.get("sicDescription"),
        "address": {
            "street": (addr.get("street1") or "").strip(),
            "city": addr.get("city"),
            "state": addr.get("stateOrCountry"),
            "zip": addr.get("zipCode"),
        },
        "website": data.get("website"),
        "phone": data.get("phone"),
        "fiscal_year_end": data.get("fiscalYearEnd"),
        "recent_filings": important[:10],
    }


def lookup_public_company(company_name_or_ticker: str) -> dict[str, Any]:
    """One-shot — find the company on EDGAR and pull its info."""
    cik_info = find_cik(company_name_or_ticker)
    if not cik_info.get("found"):
        return {"found": False, **cik_info}
    info = fetch_company_info(cik_info["cik"])
    return {"found": True, **cik_info, **info}
