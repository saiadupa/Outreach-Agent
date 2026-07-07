"""DNS + email-auth enrichment (A/AAAA/MX/SPF/DMARC/DKIM)."""
from __future__ import annotations

from typing import Any

import dns.exception
import dns.resolver

from outreach_agent.util.logging import get_logger

log = get_logger("enrich.dns")

_RESOLVER = dns.resolver.Resolver()
_RESOLVER.lifetime = 5.0
_RESOLVER.timeout = 3.0


def _query(name: str, rdtype: str) -> list[str]:
    try:
        ans = _RESOLVER.resolve(name, rdtype, raise_on_no_answer=False)
        return [r.to_text() for r in ans] if ans.rrset is not None else []
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer,
            dns.resolver.NoNameservers, dns.exception.Timeout):
        return []
    except Exception as e:
        log.debug("dns.query_error", name=name, rdtype=rdtype, error=str(e))
        return []


def resolve_dns(domain: str) -> dict[str, Any]:
    """Return A/AAAA/MX/TXT records + SPF/DMARC/DKIM presence."""
    a = _query(domain, "A")
    aaaa = _query(domain, "AAAA")
    mx_records = _query(domain, "MX")
    txt = _query(domain, "TXT")
    dmarc_txt = _query(f"_dmarc.{domain}", "TXT")

    spf_records = [t for t in txt if "v=spf1" in t.lower()]
    dmarc_records = [t for t in dmarc_txt if "v=dmarc1" in t.lower()]

    # Best-effort DKIM presence: try a few common selectors
    dkim_found: list[str] = []
    for sel in ("default", "google", "selector1", "selector2", "k1", "s1"):
        recs = _query(f"{sel}._domainkey.{domain}", "TXT")
        if any("v=dkim1" in r.lower() for r in recs):
            dkim_found.append(sel)

    return {
        "a": a,
        "aaaa": aaaa,
        "mx": mx_records,
        "has_mx": bool(mx_records),
        "txt": txt,
        "spf": spf_records,
        "has_spf": bool(spf_records),
        "dmarc": dmarc_records,
        "has_dmarc": bool(dmarc_records),
        "dkim_selectors_found": dkim_found,
        "has_dkim": bool(dkim_found),
    }
