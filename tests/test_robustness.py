"""Bad-input and edge-case tests for every public-facing module.

These verify that Outreach Agent NEVER crashes on:
- empty strings, None values
- malformed domains/URLs/emails
- network failures (we mock those)
- missing optional fields
"""
import importlib
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest


# ---- Normalize edge cases ----

def test_normalize_handles_garbage_consistently():
    from outreach_agent.util.normalize import (
        normalize_domain, normalize_email, normalize_phone, normalize_name, normalize_url,
    )
    for fn in (normalize_domain, normalize_email, normalize_phone,
               normalize_name, normalize_url):
        assert fn(None) is None
        assert fn("") is None
        assert fn("   ") is None
        assert fn("\n\t") is None


def test_normalize_domain_strips_aggressively():
    from outreach_agent.util.normalize import normalize_domain
    assert normalize_domain("HTTPS://WWW.Acme.COM:8080/foo?x=1") == "acme.com"
    assert normalize_domain("http://acme.com/") == "acme.com"
    assert normalize_domain("sub.deep.acme.co.uk") == "acme.co.uk"


def test_normalize_phone_intl_formats():
    from outreach_agent.util.normalize import normalize_phone
    assert normalize_phone("+44 20 7946 0958", region="GB") == "+442079460958"
    assert normalize_phone("248.658.0828") == "+12486580828"
    assert normalize_phone("12345") is None  # too short


# ---- Search backends handle failures ----

def test_search_returns_empty_on_all_backend_failures():
    """If every backend errors, search() returns [], doesn't crash."""
    from outreach_agent.sources import duckduckgo

    with patch.object(duckduckgo, "_brave", return_value=[]):
        with patch.object(duckduckgo, "_mojeek", return_value=[]):
            with patch.object(duckduckgo, "_ddg_lite", return_value=[]):
                with patch.object(duckduckgo, "_ddg_html", return_value=[]):
                    with patch.object(duckduckgo, "_bing", return_value=[]):
                        result = duckduckgo.search("anything", limit=5, sleep_s=0)
    assert result == []


def test_find_company_homepages_filters_aggregators():
    from outreach_agent.agent.research import find_company_homepages
    fake_results = [
        {"url": "https://www.yelp.com/biz/acme", "title": "Acme on Yelp", "snippet": ""},
        {"url": "https://www.bbb.org/us/acme", "title": "Acme BBB", "snippet": ""},
        {"url": "https://acme-real.com", "title": "Acme Inc", "snippet": ""},
        {"url": "https://www.linkedin.com/company/acme", "title": "Acme on LinkedIn", "snippet": ""},
        {"url": "https://acme-real.com/about", "title": "About Acme", "snippet": ""},
    ]
    with patch("outreach_agent.agent.research.ddg_search", return_value=fake_results):
        r = find_company_homepages("Acme Inc", limit=10)
    domains = [c["domain"] for c in r["candidates"]]
    assert "acme-real.com" in domains
    assert "yelp.com" not in domains
    assert "linkedin.com" not in domains
    assert "bbb.org" not in domains


# ---- Enrichers handle bad inputs without crashing ----

def test_crtsh_empty_domain():
    from outreach_agent.enrich import crtsh
    r = crtsh.query("")
    assert r["subdomains"] == []


def test_wikidata_empty_domain():
    from outreach_agent.enrich import wikidata
    r = wikidata.lookup_by_domain("")
    assert r == {}


def test_sitemap_unreachable_domain_returns_empty():
    from outreach_agent.enrich import sitemap
    with patch.object(sitemap, "_fetch", return_value=None):
        r = sitemap.discover("nonexistent-xyz-1234.example")
    assert r["total_pages"] == 0
    assert r["people_pages"] == []


def test_hibp_handles_404():
    from outreach_agent.enrich import hibp
    class FakeResp:
        status_code = 404
        def json(self): return []
    class FakeClient:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): return None
        def get(self, *a, **kw): return FakeResp()
    with patch("httpx.Client", FakeClient):
        r = hibp.list_domain_breaches("clean.example")
    assert r["matched"] is False
    assert r["breaches"] == []


def test_jobs_handles_empty_inputs():
    from outreach_agent.enrich import jobs
    r = jobs.search_company_jobs("", "")
    assert r["found"] is False


def test_news_handles_empty_query():
    from outreach_agent.enrich import news
    with patch.object(news, "_fetch_rss", return_value=None):
        r = news.search_company_news("")
    assert r["count"] == 0
    assert r["items"] == []


def test_github_handles_unknown_org():
    from outreach_agent.enrich import github_org
    with patch.object(github_org, "_get_json", return_value=None):
        r = github_org.fetch_org("nonexistent-xyz-org-1234")
    assert r["found"] is False


def test_opencorporates_handles_no_results():
    from outreach_agent.enrich import opencorporates
    with patch.object(opencorporates, "_get", return_value=None):
        r = opencorporates.search_company("Nonexistent ZZZ Corp")
    assert r["matches"] == []


# ---- Email patterns ----

def test_email_patterns_db_known():
    from outreach_agent.enrich.email_patterns_db import lookup
    assert lookup("amazon.com") == "first.last"
    assert lookup("STRIPE.COM") == "first"
    assert lookup("api.stripe.com") == "first"
    assert lookup("totally-unknown-co.xyz") is None


# ---- Intent scoring edge cases ----

@pytest.fixture()
def temp_db(monkeypatch):
    tmp = Path(tempfile.mkdtemp()) / "test.db"
    monkeypatch.setenv("OUTREACH_AGENT_DB_URL", f"sqlite:///{tmp}")
    from outreach_agent import config as cfg
    importlib.reload(cfg)
    from outreach_agent.db import session
    importlib.reload(session)
    session.init_db()
    return session


def test_intent_score_handles_company_with_zero_enrichments(temp_db):
    from outreach_agent.db import models
    from outreach_agent.verify.intent_signals import score_company
    with temp_db.session_scope() as s:
        c = models.Company(name="Empty", domain="empty.example", status="discovered")
        s.add(c); s.flush()
        cid = c.id
    with temp_db.session_scope() as s:
        c = s.get(models.Company, cid)
        r = score_company(c)
    # Should not crash; all scores zero
    for k in ("security_pain", "growth_signals", "tech_signals",
              "risk_signals", "hiring_signals", "buyer_score"):
        assert r["scores"][k] == 0


def test_intent_score_handles_malformed_enrichment(temp_db):
    """An enrichment with weird data shape should not crash scoring."""
    from outreach_agent.db import models
    from outreach_agent.verify.intent_signals import score_company
    with temp_db.session_scope() as s:
        c = models.Company(name="X", domain="x.example", status="enriched")
        s.add(c); s.flush()
        cid = c.id
        # Intentionally weird data: missing keys, None, wrong types
        s.add(models.Enrichment(company_id=cid, kind="dns", data=None, success=True))
        s.add(models.Enrichment(company_id=cid, kind="news", data={}, success=True))
        s.add(models.Enrichment(company_id=cid, kind="jobs",
                                data={"total_open_roles": None}, success=True))
    with temp_db.session_scope() as s:
        c = s.get(models.Company, cid)
        r = score_company(c)
    assert isinstance(r["scores"]["buyer_score"], int)


# ---- LLM dispatch ----

def test_dispatch_unknown_tool_returns_error_not_crash():
    from outreach_agent.agent.tools import dispatch
    r = dispatch("totally_made_up_tool", {"foo": "bar"})
    assert "error" in r
    assert "unknown" in r["error"].lower()


def test_dispatch_empty_args():
    """Tools that accept no args should run without args."""
    from outreach_agent.agent.tools import dispatch
    r = dispatch("queue_stats", {})
    assert "queues" in r


def test_anti_fabrication_guard_resets_per_session():
    from outreach_agent.agent.tools import (
        _record_search_result_urls, _url_was_in_search_results, reset_session_allowlist,
    )
    _record_search_result_urls([{"url": "https://acme.com", "domain": "acme.com"}])
    assert _url_was_in_search_results("https://acme.com") is True
    reset_session_allowlist()
    assert _url_was_in_search_results("https://acme.com") is False


# ---- LLM translators ----

def test_translator_handles_assistant_with_only_tool_call_no_text():
    """An assistant message with only a tool_use block, no preceding text."""
    from outreach_agent.agent.llm import _anth_msgs_to_openai
    canonical = [
        {"role": "user", "content": "do x"},
        {"role": "assistant", "content": [
            {"type": "tool_use", "id": "t1", "name": "foo", "input": {"a": 1}},
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "ok"},
        ]},
    ]
    oai = _anth_msgs_to_openai(canonical, system="s")
    # Should not crash. assistant content can be None when only tool_calls.
    assistant_msg = next(m for m in oai if m["role"] == "assistant")
    assert assistant_msg.get("tool_calls")
    assert assistant_msg.get("content") is None


def test_translator_handles_blocks_as_sdk_objects():
    """Anthropic SDK objects have .type/.text/.id attrs, not dict keys."""
    from outreach_agent.agent.llm import _anth_msgs_to_openai

    class TextBlock:
        type = "text"; text = "hello"

    class ToolUseBlock:
        type = "tool_use"; id = "t1"; name = "foo"; input = {"a": 1}

    canonical = [{"role": "assistant", "content": [TextBlock(), ToolUseBlock()]}]
    oai = _anth_msgs_to_openai(canonical, system="s")
    # No crash; message contains both content and tool_calls
    msg = next(m for m in oai if m["role"] == "assistant")
    assert "hello" in (msg.get("content") or "")
    assert msg.get("tool_calls")[0]["function"]["name"] == "foo"


# ---- Harvest tightening ----

def test_is_people_page_correctness():
    from outreach_agent.harvest.website import _is_people_page
    # Real people pages
    assert _is_people_page("https://x.com/team/", None) is True
    assert _is_people_page("https://x.com/about-us/leadership", None) is True
    assert _is_people_page("https://x.com/meet-the-team", None) is True
    assert _is_people_page("https://x.com/random", "Our Leadership Team") is True
    # Definitely not people pages
    assert _is_people_page("https://x.com/locations/troy/", None) is False
    assert _is_people_page("https://x.com/privacy", None) is False
    assert _is_people_page("https://x.com/", None) is False
    assert _is_people_page("https://x.com/blog/2024", "New Product Launch") is False


def test_name_stopwords_reject_section_labels():
    from outreach_agent.harvest.website import _looks_like_name
    bad = [
        "Privacy Overview", "Quick Links", "Plant Production",
        "Crew Member", "Real Estate", "Guest Service", "Troy Catering",
        "Consumer Relations", "West Bloomfield", "International Presence",
        "Recent Awards",
        # Surfaced in Macomb County production run (Jun 2026):
        "Work Number", "Fax Number", "Phone Number",
        "Bloomfield Group", "Dental Group", "Insurance Agency",
        "Smith Associates", "Acme Holdings", "ABC Corp",
        "Main Office", "Office Hours", "Direct Line",
    ]
    for label in bad:
        assert _looks_like_name(label) is None, f"{label!r} should be rejected"
    # Real names should still pass
    real = ["Susan Arlin", "Erica Lewis", "Alex Mott", "Phil Klein"]
    for n in real:
        assert _looks_like_name(n) is not None, f"{n!r} should be accepted"


# ---- DB session is concurrency-safe ----

def test_session_scope_rolls_back_on_error(temp_db):
    from outreach_agent.db import models
    from sqlalchemy.exc import IntegrityError
    with pytest.raises(Exception):
        with temp_db.session_scope() as s:
            c = models.Company(name="A", domain="a.example")
            s.add(c)
            s.flush()
            # Force an integrity error
            d = models.DedupKey(kind="domain", key_norm="dup")
            e = models.DedupKey(kind="domain", key_norm="dup")
            s.add(d); s.add(e); s.flush()
    # After rollback, the company should NOT have persisted
    with temp_db.session_scope() as s:
        n = s.query(models.Company).filter_by(domain="a.example").count()
    assert n == 0


def test_dedup_helpers_normalize_keys(temp_db):
    """Dedup keys should be canonical (case-insensitive email lookup)."""
    from outreach_agent.db.dedupe import (
        existing_contact_by_email, register_dedup_key,
    )
    from outreach_agent.db import models
    with temp_db.session_scope() as s:
        # Contact requires a company_id (NOT NULL FK).
        c = models.Company(name="Co", domain="example.com")
        s.add(c); s.flush()
        ct = models.Contact(company_id=c.id, email="susan@example.com",
                            full_name="Susan")
        s.add(ct); s.flush()
        register_dedup_key(s, kind="email", key_norm="susan@example.com",
                           contact_id=ct.id)
    with temp_db.session_scope() as s:
        # Different case should still find it
        found = existing_contact_by_email(s, "SUSAN@EXAMPLE.COM")
        assert found is not None
