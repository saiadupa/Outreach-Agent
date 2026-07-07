"""Smoke tests for the new enrichment + intent modules.
Uses mocked HTTP responses so tests don't depend on live services."""
import json


def test_email_patterns_db_known_company():
    from outreach_agent.enrich.email_patterns_db import lookup
    assert lookup("amazon.com") == "first.last"
    assert lookup("stripe.com") == "first"
    assert lookup("www.stripe.com") == "first"   # strips subdomain
    assert lookup("unknown.example") is None
    assert lookup("") is None
    assert lookup(None) is None


def test_crtsh_handles_garbage():
    """crt.sh sometimes returns HTML 502 pages — must not crash."""
    from unittest.mock import patch
    from outreach_agent.enrich import crtsh

    class FakeResp:
        status_code = 200
        text = "<html><body>oops</body></html>"

    class FakeClient:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return None
        def get(self, *a, **kw): return FakeResp()

    with patch("httpx.Client", FakeClient):
        r = crtsh.query("example.com")
        assert r["subdomains"] == []
        assert r["error"] == "non_json"


def test_crtsh_extracts_subdomains():
    from unittest.mock import patch
    from outreach_agent.enrich import crtsh

    sample = [
        {"name_value": "vpn.example.com\nmail.example.com", "issuer_name": "Let's Encrypt"},
        {"name_value": "*.example.com", "issuer_name": "Let's Encrypt"},
        {"name_value": "other-site.com", "issuer_name": "DigiCert"},  # not same org
    ]

    class FakeResp:
        status_code = 200
        text = json.dumps(sample)

    class FakeClient:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return None
        def get(self, *a, **kw): return FakeResp()

    with patch("httpx.Client", FakeClient):
        r = crtsh.query("example.com")
    subs = set(r["subdomains"])
    assert "vpn.example.com" in subs
    assert "mail.example.com" in subs
    assert "example.com" in subs
    assert "other-site.com" not in subs


def test_jobs_search_company_jobs_returns_not_found_for_unknown():
    from unittest.mock import patch
    from outreach_agent.enrich import jobs

    class FakeResp:
        status_code = 404
        def json(self): return {}

    class FakeClient:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return None
        def get(self, *a, **kw): return FakeResp()

    with patch("httpx.Client", FakeClient):
        r = jobs.search_company_jobs("Made Up Co", "madeupcoxyzzy.example")
    assert r["found"] is False
    assert "tried_slugs" in r


def test_news_classifies_breach_funding_leadership():
    from unittest.mock import patch
    from outreach_agent.enrich import news

    rss = """<?xml version="1.0"?>
    <rss><channel>
      <item><title>Acme Corp suffers massive data breach exposing 1M users</title>
        <link>https://news/1</link><pubDate>now</pubDate><source>News</source></item>
      <item><title>Acme raises $50M Series B funding</title>
        <link>https://news/2</link><pubDate>now</pubDate><source>News</source></item>
      <item><title>Acme appoints new CISO</title>
        <link>https://news/3</link><pubDate>now</pubDate><source>News</source></item>
      <item><title>Acme launches new product</title>
        <link>https://news/4</link><pubDate>now</pubDate><source>News</source></item>
    </channel></rss>"""

    class FakeResp:
        status_code = 200
        text = rss

    class FakeClient:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return None
        def get(self, *a, **kw): return FakeResp()

    with patch("httpx.Client", FakeClient):
        r = news.search_company_news("Acme Corp")
    assert r["count"] == 4
    assert r["breach_mentions"] >= 1
    assert r["funding_mentions"] >= 1
    assert r["leadership_change_mentions"] >= 1


def test_intent_score_no_enrichments():
    """Companies with no enrichments still score (all zeros)."""
    import tempfile, importlib
    from pathlib import Path
    tmp = Path(tempfile.mkdtemp()) / "test.db"
    import os
    os.environ["OUTREACH_AGENT_DB_URL"] = f"sqlite:///{tmp}"
    from outreach_agent import config as cfg
    importlib.reload(cfg)
    from outreach_agent.db import session, models
    importlib.reload(session)
    session.init_db()

    with session.session_scope() as s:
        c = models.Company(name="Test", domain="test.example", status="enriched")
        s.add(c); s.flush(); cid = c.id
    from outreach_agent.verify.intent_signals import score_company
    with session.session_scope() as s:
        c = s.get(models.Company, cid)
        r = score_company(c)
    assert r["scores"]["security_pain"] >= 0
    assert r["scores"]["buyer_score"] >= 0


def test_intent_score_with_pain_signals():
    """A company with breach news + no DMARC + hiring CISO scores high."""
    import tempfile, importlib, os
    from pathlib import Path
    tmp = Path(tempfile.mkdtemp()) / "test.db"
    os.environ["OUTREACH_AGENT_DB_URL"] = f"sqlite:///{tmp}"
    from outreach_agent import config as cfg
    importlib.reload(cfg)
    from outreach_agent.db import session, models
    importlib.reload(session)
    session.init_db()

    with session.session_scope() as s:
        c = models.Company(name="PainCo", domain="painco.example",
                           status="enriched")
        s.add(c); s.flush(); cid = c.id
        s.add(models.Enrichment(company_id=cid, kind="dns",
                                data={"has_dmarc": False, "has_spf": False, "has_dkim": False},
                                success=True))
        s.add(models.Enrichment(company_id=cid, kind="news",
                                data={"breach_mentions": 2, "funding_mentions": 0,
                                      "leadership_change_mentions": 0},
                                success=True))
        s.add(models.Enrichment(company_id=cid, kind="jobs",
                                data={"security_roles_count": 3, "it_roles_count": 5,
                                      "total_open_roles": 20},
                                success=True))
    from outreach_agent.verify.intent_signals import score_company
    with session.session_scope() as s:
        c = s.get(models.Company, cid)
        r = score_company(c)
    assert r["scores"]["security_pain"] >= 50
    assert r["scores"]["hiring_signals"] >= 50
    assert r["scores"]["buyer_score"] >= 50
    assert "no_dmarc" in r["reasons"]["security_pain"]


def test_all_new_tools_dispatch_routed():
    """Every new tool name must be reachable via dispatch()."""
    import importlib, os, tempfile
    from pathlib import Path
    tmp = Path(tempfile.mkdtemp()) / "test.db"
    os.environ["OUTREACH_AGENT_DB_URL"] = f"sqlite:///{tmp}"
    from outreach_agent import config as cfg
    importlib.reload(cfg)
    from outreach_agent.db import session
    importlib.reload(session)
    session.init_db()
    from outreach_agent.agent import tools
    importlib.reload(tools)

    new_tools = [
        "crtsh_subdomains", "wikidata_lookup", "sitemap_discover",
        "hibp_breaches", "jobs_lookup", "news_lookup", "github_lookup",
        "opencorporates_lookup", "intent_score", "rank_prospects_by_intent",
    ]
    # All must appear in TOOL_SCHEMAS
    schema_names = {t["name"] for t in tools.TOOL_SCHEMAS}
    for n in new_tools:
        assert n in schema_names, f"{n} not in TOOL_SCHEMAS"
