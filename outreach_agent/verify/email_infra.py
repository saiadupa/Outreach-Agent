"""Email-infrastructure verification — domain-level facts that gate any
contact's email verification (no email address yet)."""
from __future__ import annotations

from typing import Any

from outreach_agent.verify.base import Check, StageReport, score_from_checks


def _last(rows: list, kind: str) -> dict[str, Any]:
    for r in reversed(rows):
        if r.kind == kind and r.data:
            return r.data
    return {}


def verify_email_infra(domain: str | None, enrichments: list) -> StageReport:
    """The domain-level half of Stage 5 (contact)."""
    dns = _last(enrichments, "dns")
    checks: list[Check] = []

    if not domain:
        checks.append(Check("has_domain", passed=False, weight=10, hard_fail=True))
        score, passed, reasons = score_from_checks(checks)
        return StageReport("email_infra", passed, score, checks, reasons)

    checks.append(Check(
        "mx_resolves", passed=bool(dns.get("has_mx")), weight=5, hard_fail=True,
        evidence={"mx": dns.get("mx", [])},
    ))
    checks.append(Check(
        "spf_published", passed=bool(dns.get("has_spf")), weight=2,
        hard_fail=False,
    ))
    checks.append(Check(
        "dmarc_published", passed=bool(dns.get("has_dmarc")), weight=2,
        hard_fail=False,
    ))
    checks.append(Check(
        "dkim_detected", passed=bool(dns.get("has_dkim")), weight=1,
        hard_fail=False,
    ))

    score, passed, reasons = score_from_checks(checks)
    return StageReport("email_infra", passed, score, checks, reasons)
