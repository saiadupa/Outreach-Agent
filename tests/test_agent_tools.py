"""Tests for the agent's deterministic tool surface (no LLM calls)."""
import importlib
import os
import tempfile
from pathlib import Path

import pytest


@pytest.fixture()
def temp_env(monkeypatch):
    """Fresh DB + fresh module state for each test."""
    tmp = Path(tempfile.mkdtemp()) / "test.db"
    monkeypatch.setenv("OUTREACH_AGENT_DB_URL", f"sqlite:///{tmp}")
    monkeypatch.setenv("OUTREACH_AGENT_PASSWORD", "")
    # Reload config + session to pick up the override
    from outreach_agent import config as cfg_mod
    importlib.reload(cfg_mod)
    from outreach_agent.db import session as sess_mod
    importlib.reload(sess_mod)
    sess_mod.init_db()
    # Also reload tools so its session_scope reference is fresh
    from outreach_agent.agent import tools as tools_mod
    importlib.reload(tools_mod)
    return tools_mod, sess_mod


def _seed_company(sess_mod, name, domain, status="enriched", **enrichments):
    from outreach_agent.db import models
    with sess_mod.session_scope() as s:
        c = models.Company(name=name, domain=domain, status=status,
                           naics_text=enrichments.pop("naics_text", None))
        s.add(c)
        s.flush()
        for kind, data in enrichments.items():
            s.add(models.Enrichment(
                company_id=c.id, kind=kind, data=data, success=True,
            ))
        return c.id


def test_list_companies_by_status(temp_env):
    tools, sess = temp_env
    _seed_company(sess, "Acme", "acme.com", status="discovered")
    _seed_company(sess, "Beta", "beta.com", status="verified")
    _seed_company(sess, "Charlie", "charlie.com", status="verified")
    out = tools.tool_list_companies(status="verified", limit=10)
    assert out["count"] == 2
    domains = {c["domain"] for c in out["companies"]}
    assert domains == {"beta.com", "charlie.com"}


def test_find_companies_missing_dmarc(temp_env):
    tools, sess = temp_env
    _seed_company(sess, "Bad", "bad.com",
                  dns={"has_dmarc": False, "has_spf": True, "has_dkim": False})
    _seed_company(sess, "Good", "good.com",
                  dns={"has_dmarc": True, "has_spf": True, "has_dkim": True})
    out = tools.tool_find_companies_missing_dmarc(limit=10)
    domains = {c["domain"] for c in out["companies"]}
    assert "bad.com" in domains
    assert "good.com" not in domains


def test_find_companies_with_pain_industry(temp_env):
    tools, sess = temp_env
    _seed_company(sess, "Dental Co", "dent.com",
                  status="verified",
                  naics_text="Healthcare clinic",
                  dns={"has_dmarc": True, "has_spf": True, "has_dkim": True})
    out = tools.tool_find_companies_with_pain(limit=10,
                                              require_any=["high_risk_industry"])
    domains = [c["domain"] for c in out["companies"]]
    assert "dent.com" in domains
    assert "high_risk_industry" in out["companies"][0]["signals"]


def test_add_company_from_url_rejects_unsourced(temp_env):
    """The anti-fabrication guard: URLs must come from a tool result first."""
    tools, _ = temp_env
    tools.reset_session_allowlist()
    out = tools.tool_add_company_from_url(url="https://random-from-memory.com")
    assert out.get("ok") is False
    assert "not_from_search" in (out.get("error") or "").lower() or \
           "search" in (out.get("message") or "").lower()


def test_add_company_from_url_allows_after_search(temp_env):
    tools, _ = temp_env
    tools.reset_session_allowlist()
    # Simulate a search result registering the URL
    tools._record_search_result_urls([{"url": "https://acme.com", "domain": "acme.com"}])
    out = tools.tool_add_company_from_url(url="https://acme.com", name="Acme")
    assert out.get("ok") is True
    assert out.get("domain") == "acme.com"


def test_dispatch_routes_new_tools(temp_env):
    """Every new tool name should be reachable via dispatch()."""
    tools, _ = temp_env
    for name in [
        "list_companies",
        "find_companies_missing_dmarc",
        "find_companies_with_pain",
    ]:
        # Provide minimal valid args
        args = {"status": "verified"} if name == "list_companies" else {}
        try:
            result = tools.dispatch(name, args)
        except Exception as e:
            pytest.fail(f"dispatch({name}) raised: {e}")
        assert "error" not in result or result.get("error") != f"unknown_tool: {name}", \
            f"{name} not registered"
