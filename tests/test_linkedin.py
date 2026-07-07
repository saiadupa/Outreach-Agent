"""Tests for LinkedIn profile discovery (search-snippet based)."""
from unittest.mock import patch


def test_name_from_slug_typical():
    from outreach_agent.harvest.linkedin import _name_from_slug
    assert _name_from_slug("https://www.linkedin.com/in/patrick-collison") == "Patrick Collison"
    assert _name_from_slug("https://www.linkedin.com/in/jane-smith-12345") == "Jane Smith"
    assert _name_from_slug("https://www.linkedin.com/in/william-gaybrick-5730347") == "William Gaybrick"


def test_name_from_slug_rejects_unparseable():
    from outreach_agent.harvest.linkedin import _name_from_slug
    # Single token slugs (just a username) -- can't be parsed as a name
    assert _name_from_slug("https://www.linkedin.com/in/jdoe") is None
    assert _name_from_slug("https://www.linkedin.com/in/x") is None
    # Random non-li URL
    assert _name_from_slug("https://example.com/in/foo") is None


def test_parse_li_snippet_name_title_company():
    from outreach_agent.harvest.linkedin import _parse_li_snippet
    r = _parse_li_snippet(
        "Jane Smith - Chief Executive Officer at Acme - LinkedIn",
        "Jane is the CEO of Acme...",
    )
    assert r is not None
    assert r["name"] == "Jane Smith"
    assert "chief executive officer" in (r["title"] or "").lower()


def test_parse_li_snippet_name_only():
    from outreach_agent.harvest.linkedin import _parse_li_snippet
    r = _parse_li_snippet("Jane Smith - LinkedIn", "")
    assert r is not None
    assert r["name"] == "Jane Smith"


def test_find_profiles_uses_slug_fallback():
    """When DDG returns just URLs with sparse titles, we should still
    produce names from the URL slug."""
    from outreach_agent.harvest import linkedin
    fake_results = [
        {"url": "https://www.linkedin.com/in/patrick-collison",
         "title": "patrick-collison", "snippet": ""},
        {"url": "https://www.linkedin.com/in/jane-smith-123",
         "title": "", "snippet": ""},
        # Should be skipped — not a profile URL
        {"url": "https://example.com/about",
         "title": "Acme About", "snippet": ""},
    ]
    with patch("outreach_agent.harvest.linkedin.search", return_value=fake_results):
        r = linkedin.find_profiles_for_company("Stripe", limit=10)
    assert r["count"] >= 2
    names = [p["name"] for p in r["profiles"] if p.get("name")]
    assert "Patrick Collison" in names
    assert "Jane Smith" in names


def test_find_profiles_filters_non_profile_urls():
    from outreach_agent.harvest import linkedin
    fake = [
        {"url": "https://www.linkedin.com/company/stripe", "title": "Stripe", "snippet": ""},
        {"url": "https://www.linkedin.com/in/patrick-collison", "title": "", "snippet": ""},
    ]
    with patch("outreach_agent.harvest.linkedin.search", return_value=fake):
        r = linkedin.find_profiles_for_company("Stripe", limit=5)
    urls = [p["profile_url"] for p in r["profiles"]]
    # Company page must NOT appear
    assert not any("/company/" in u for u in urls)
    # In-profile URL must appear
    assert any("/in/patrick-collison" in u for u in urls)


def test_new_tools_in_schemas():
    from outreach_agent.agent.tools import TOOL_SCHEMAS
    names = {t["name"] for t in TOOL_SCHEMAS}
    expected = {
        "linkedin_find_profiles", "linkedin_find_company_page",
        "sec_edgar_lookup", "github_user_search",
        "hunter_domain_search", "hunter_email_finder",
        "email_reputation", "wayback_historical_emails",
        "find_people_everywhere",
    }
    missing = expected - names
    assert not missing, f"missing tools: {missing}"
