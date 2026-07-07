"""Composite intent/pain signal scoring.

Looks at every enrichment we've gathered for a company and produces a
multi-dimensional intent score:

  - security_pain:   no DMARC + no DKIM + breaches + weak SSL + Critical CVEs
  - growth_signals:  recent funding mentions + active job postings + new exec
  - tech_signals:    cloud tech detected + active GH commits + modern stack
  - risk_signals:    recent breach mentions + expiring SSL + dissolved status
  - hiring_signals:  security/IT roles open + total open roles

The agent uses this for "find buyers" type queries instead of running
the full pipeline blindly.
"""
from __future__ import annotations

from typing import Any

from outreach_agent.db import models


def _latest(enrichments: list, kind: str) -> dict[str, Any]:
    for e in reversed(enrichments):
        if e.kind == kind and isinstance(e.data, dict):
            return e.data
    return {}


def score_company(company: models.Company) -> dict[str, Any]:
    """Return a structured intent / pain score for one company."""
    ens = list(company.enrichments)

    dns       = _latest(ens, "dns")
    web       = _latest(ens, "website")
    tech      = _latest(ens, "tech")
    wayback   = _latest(ens, "wayback")
    news      = _latest(ens, "news")
    jobs      = _latest(ens, "jobs")
    gh        = _latest(ens, "github")
    crtsh     = _latest(ens, "crtsh")
    wd        = _latest(ens, "wikidata")
    oc        = _latest(ens, "opencorporates")
    research  = _latest(ens, "research")

    security_pain = 0
    pain_reasons: list[str] = []
    if dns and not dns.get("has_dmarc"):
        security_pain += 25; pain_reasons.append("no_dmarc")
    if dns and not dns.get("has_spf"):
        security_pain += 15; pain_reasons.append("no_spf")
    if dns and not dns.get("has_dkim"):
        security_pain += 10; pain_reasons.append("no_dkim")
    if news.get("breach_mentions"):
        security_pain += 40; pain_reasons.append(
            f"breach_in_news({news.get('breach_mentions')})")
    if (research or {}).get("signals", {}).get("mentions_security_concerns"):
        security_pain += 15; pain_reasons.append("mentions_security_concerns")
    if (research or {}).get("signals", {}).get("mentions_compliance"):
        security_pain += 10; pain_reasons.append("compliance_pressure")

    def _safe_int(v) -> int:
        try:
            return int(v) if v is not None else 0
        except (TypeError, ValueError):
            return 0

    growth_signals = 0
    growth_reasons: list[str] = []
    if _safe_int(news.get("funding_mentions")):
        growth_signals += 30; growth_reasons.append(
            f"funding_news({news.get('funding_mentions')})")
    if _safe_int(news.get("leadership_change_mentions")):
        growth_signals += 20; growth_reasons.append("new_leadership")
    open_roles = _safe_int(jobs.get("total_open_roles"))
    if open_roles >= 10:
        growth_signals += 25; growth_reasons.append(f"{open_roles}_open_roles")

    tech_signals = 0
    tech_reasons: list[str] = []
    if gh.get("found"):
        tech_signals += 30
        tech_reasons.append(f"github_org({gh.get('org')})")
        if _safe_int(gh.get("public_repos")) >= 20:
            tech_signals += 15; tech_reasons.append("active_repos")
    techs = (tech.get("technologies") or [])
    cloud_techs = [t for t in techs if t in {"Cloudflare", "AWS CloudFront",
                                              "Office 365", "Microsoft 365 / Outlook"}]
    if cloud_techs:
        tech_signals += 10; tech_reasons.append(f"cloud:{cloud_techs}")
    if _safe_int(crtsh.get("subdomain_count")) >= 50:
        tech_signals += 10; tech_reasons.append(
            f"infra({crtsh.get('subdomain_count')}_subs)")

    risk_signals = 0
    risk_reasons: list[str] = []
    if _safe_int(news.get("breach_mentions")):
        risk_signals += 50; risk_reasons.append("breach_in_news")
    if oc.get("matches") and any((m.get("status") or "").lower() == "dissolved"
                                  for m in oc.get("matches", [])):
        risk_signals += 80; risk_reasons.append("dissolved")
    wb_age = wayback.get("age_days")
    if isinstance(wb_age, (int, float)) and wb_age < 365:
        risk_signals += 20; risk_reasons.append("very_young_site")

    hiring_signals = 0
    hiring_reasons: list[str] = []
    sec_count = _safe_int(jobs.get("security_roles_count"))
    it_count = _safe_int(jobs.get("it_roles_count"))
    ai_count = _safe_int(jobs.get("ai_roles_count"))
    if sec_count > 0:
        hiring_signals += 50; hiring_reasons.append(f"security_roles({sec_count})")
    if it_count > 0:
        hiring_signals += 30; hiring_reasons.append(f"it_roles({it_count})")
    if ai_count > 0:
        hiring_signals += 40; hiring_reasons.append(f"ai_ml_roles({ai_count})")

    # ===== Service-specific buyer scores =====

    # SECURITY buyer score — likely to buy cybersecurity / MSP-security services
    security_buyer: int = security_pain                            # missing DMARC/SPF/DKIM, breaches, compliance
    security_reasons = list(pain_reasons)
    if sec_count > 0:
        security_buyer += sec_count * 8
        security_reasons.append(f"hiring_{sec_count}_sec_roles")
    if _safe_int(news.get("cyber_mentions")):
        security_buyer += 20
        security_reasons.append(f"cyber_news({news.get('cyber_mentions')})")
    if _safe_int(news.get("breach_mentions")):
        security_buyer += 30
        security_reasons.append("recent_breach")
    if (research or {}).get("signals", {}).get("mentions_compliance"):
        security_buyer += 15
    security_buyer = min(100, security_buyer)

    # AI buyer score — likely to buy AI/ML implementation, automation, GenAI services
    ai_buyer: int = 0
    ai_reasons: list[str] = []
    if ai_count > 0:
        ai_buyer += ai_count * 12
        ai_reasons.append(f"hiring_{ai_count}_ai_ml_roles")
    if _safe_int(news.get("ai_mentions")):
        ai_buyer += 25
        ai_reasons.append(f"ai_news({news.get('ai_mentions')})")
    # Funding indicates capital → AI investment likely
    if _safe_int(news.get("funding_mentions")):
        ai_buyer += 15
        ai_reasons.append("funded_recently")
    # Tech-savvy = open to AI tooling
    if gh.get("found") and _safe_int(gh.get("public_repos")) >= 5:
        ai_buyer += 15
        ai_reasons.append("active_engineering_team")
    techs_lower = [t.lower() for t in (tech.get("technologies") or [])]
    if any(k in " ".join(techs_lower) for k in
           ["react", "vue", "python", "wordpress", "hubspot"]):
        ai_buyer += 5
    ai_buyer = min(100, ai_buyer)

    # Combined "buyer score" for security/IT services prospects (back-compat)
    buyer_score = min(100, security_pain + hiring_signals // 2 + growth_signals // 4)

    return {
        "company_id": company.id,
        "domain": company.domain,
        "name": company.name,
        "scores": {
            "security_pain": min(100, security_pain),
            "growth_signals": min(100, growth_signals),
            "tech_signals": min(100, tech_signals),
            "risk_signals": min(100, risk_signals),
            "hiring_signals": min(100, hiring_signals),
            "buyer_score": buyer_score,
            "security_buyer_score": security_buyer,
            "ai_buyer_score": ai_buyer,
        },
        "reasons": {
            "security_pain": pain_reasons,
            "growth_signals": growth_reasons,
            "tech_signals": tech_reasons,
            "risk_signals": risk_reasons,
            "hiring_signals": hiring_reasons,
            "security_buyer": security_reasons,
            "ai_buyer": ai_reasons,
        },
    }
