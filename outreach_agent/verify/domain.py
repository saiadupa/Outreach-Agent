"""Stage 1 — Domain Legitimacy.

Reads pre-fetched enrichment rows (whois, dns, wayback) and applies checks.
"""
from __future__ import annotations

from typing import Any

import disposable_email_domains

from outreach_agent.verify.base import Check, StageReport, score_from_checks


def _last(rows: list, kind: str) -> dict[str, Any]:
    for r in reversed(rows):
        if r.kind == kind and r.data:
            return r.data
    return {}


def verify_domain(domain: str | None, enrichments: list) -> StageReport:
    """enrichments = list of Enrichment rows for this company."""
    checks: list[Check] = []

    if not domain:
        checks.append(Check(
            "has_domain", passed=False, weight=10, hard_fail=True,
            note="company has no domain",
        ))
        score, passed, reasons = score_from_checks(checks)
        return StageReport("domain", passed, score, checks, reasons)

    dns_data = _last(enrichments, "dns")
    whois_data = _last(enrichments, "whois")
    wayback_data = _last(enrichments, "wayback")

    # --- Hard fails ---
    checks.append(Check(
        "dns_a_records", passed=bool(dns_data.get("a")), weight=4, hard_fail=True,
        evidence={"count": len(dns_data.get("a", []))},
    ))
    checks.append(Check(
        "dns_mx_records", passed=bool(dns_data.get("has_mx")), weight=3, hard_fail=True,
        evidence={"mx_count": len(dns_data.get("mx", []))},
    ))

    # Disposable domain (rare for businesses but covers obvious garbage)
    is_disposable = domain in disposable_email_domains.blocklist
    checks.append(Check(
        "not_disposable", passed=not is_disposable, weight=4, hard_fail=True,
        evidence={"domain": domain},
    ))

    # WHOIS age
    age_days = whois_data.get("age_days")
    young = age_days is not None and age_days < 90
    checks.append(Check(
        "whois_age_90d+", passed=(age_days is None or age_days >= 90),
        weight=3, hard_fail=False,
        evidence={"age_days": age_days},
        note=("very young domain" if young else None),
    ))

    # WHOIS status: pending delete / clienthold / serverhold
    status_list = [s.lower() for s in (whois_data.get("status") or [])]
    bad_states = [s for s in status_list if any(b in s for b in
                  ("pendingdelete", "clienthold", "serverhold", "redemption"))]
    checks.append(Check(
        "whois_status_clean", passed=not bad_states, weight=3, hard_fail=True,
        evidence={"bad_states": bad_states},
    ))

    # Wayback first capture > 180 days (soft signal of established presence)
    wb_age = wayback_data.get("age_days") if wayback_data else None
    checks.append(Check(
        "wayback_180d+", passed=(wb_age is None or wb_age >= 180),
        weight=2, hard_fail=False,
        evidence={"age_days": wb_age},
    ))

    # SPF/DMARC presence — bonus
    checks.append(Check(
        "has_spf", passed=bool(dns_data.get("has_spf")), weight=1,
        hard_fail=False,
    ))
    checks.append(Check(
        "has_dmarc", passed=bool(dns_data.get("has_dmarc")), weight=1,
        hard_fail=False,
    ))

    score, passed, reasons = score_from_checks(checks)
    return StageReport("domain", passed, score, checks, reasons)
