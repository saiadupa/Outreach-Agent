"""Tests for the 4 new info-collection tools (LinkedIn enrich, role
search, cross-platform bridge, Reddit/HN intent)."""
from unittest.mock import patch


# ---- LinkedIn enrichment ----

def test_aggregate_snippets_picks_title_and_company():
    from outreach_agent.harvest.linkedin_enrich import _aggregate_snippets
    snippets = [
        {"title": "Patrick Collison - Co-founder and CEO at Stripe - LinkedIn",
         "snippet": "Patrick is the CEO of Stripe based in San Francisco Bay Area"},
    ]
    r = _aggregate_snippets(snippets)
    assert r["name"] == "Patrick Collison"
    assert "ceo" in (r["title"] or "").lower() or "co-founder" in (r["title"] or "").lower()
    assert "stripe" in (r["company"] or "").lower()
    assert "bay area" in (r["location"] or "").lower()


def test_enrich_profile_calls_search_with_slug():
    from outreach_agent.harvest import linkedin_enrich
    fake_search_results = [
        {"url": "https://linkedin.com/in/test-user",
         "title": "Test User - CEO at Acme - LinkedIn",
         "snippet": "Test User is the CEO of Acme."},
    ]
    with patch("outreach_agent.harvest.linkedin_enrich.search",
               return_value=fake_search_results):
        r = linkedin_enrich.enrich_profile("https://www.linkedin.com/in/test-user")
    assert r["ok"] is True
    assert r["slug"] == "test-user"
    assert r["name"] == "Test User"
    assert "acme" in (r.get("company") or "").lower()


def test_enrich_profile_rejects_non_profile_url():
    from outreach_agent.harvest import linkedin_enrich
    r = linkedin_enrich.enrich_profile("https://linkedin.com/company/stripe")
    assert r["ok"] is False
    assert r["error"] == "not_a_profile_url"


def test_find_by_role_filters_to_role_keyword():
    from outreach_agent.harvest import linkedin_enrich
    fake = [
        {"url": "https://linkedin.com/in/jane-cto",
         "title": "Jane Smith - CTO at Acme Inc - LinkedIn",
         "snippet": "Jane is CTO at Acme Inc"},
        {"url": "https://linkedin.com/in/bob-intern",
         "title": "Bob - Intern at Acme - LinkedIn",
         "snippet": "Bob is an intern"},
    ]
    with patch("outreach_agent.harvest.linkedin_enrich.search", return_value=fake):
        r = linkedin_enrich.find_by_role("Acme", "CTO", limit=5)
    assert r["ok"] is True
    assert r["count"] == 1
    assert r["profiles"][0]["profile_url"].endswith("jane-cto")


# ---- Cross-platform identity ----

def test_find_everywhere_returns_per_platform_lists():
    from outreach_agent.enrich import person_everywhere
    fake_search_results = [
        {"url": "https://linkedin.com/in/jane-smith",
         "title": "Jane Smith - CTO at Acme - LinkedIn", "snippet": "Jane Smith Acme"},
        {"url": "https://twitter.com/janesmith",
         "title": "Jane Smith (@janesmith)", "snippet": "CTO at Acme."},
        {"url": "https://github.com/janesmith",
         "title": "janesmith (Jane Smith) GitHub", "snippet": "Jane Smith Acme code"},
    ]
    with patch("outreach_agent.enrich.person_everywhere.search",
               return_value=fake_search_results):
        r = person_everywhere.find_everywhere("Jane Smith", "Acme")
    assert r["ok"] is True
    assert "linkedin" in r["summary"]
    assert "twitter" in r["summary"]


def test_find_everywhere_filters_low_confidence():
    """A result that doesn't mention the name OR company should be rejected."""
    from outreach_agent.enrich import person_everywhere
    fake = [
        {"url": "https://linkedin.com/in/someone-else",
         "title": "Unrelated Person - CEO at OtherCo - LinkedIn",
         "snippet": "Nothing to do with our target."},
    ]
    with patch("outreach_agent.enrich.person_everywhere.search", return_value=fake):
        r = person_everywhere.find_everywhere("Jane Smith", "Acme")
    # All platforms should be empty since the snippet doesn't match
    for p, lst in r["by_platform"].items():
        assert lst == [], f"{p} should be empty but got {lst}"


# ---- Reddit ----

def test_reddit_slim_post_format():
    from outreach_agent.enrich.reddit import _slim_post
    raw = {
        "data": {
            "title": "Looking for an MSP in Michigan",
            "selftext": "Our 30-person law firm needs IT support",
            "author": "biz_owner_42",
            "subreddit": "smallbusiness",
            "permalink": "/r/smallbusiness/comments/abc/looking_for_msp/",
            "url": "https://reddit.com/r/smallbusiness/comments/abc/",
            "score": 12, "num_comments": 8,
            "created_utc": 1700000000, "id": "abc",
        },
    }
    s = _slim_post(raw)
    assert s["title"] == "Looking for an MSP in Michigan"
    assert s["author"] == "biz_owner_42"
    assert s["subreddit"] == "smallbusiness"
    assert "reddit.com" in s["permalink"]


def test_reddit_search_intent_returns_posts():
    from outreach_agent.enrich import reddit
    fake_resp = {
        "data": {"children": [
            {"data": {"title": "Need MSP recommendations", "author": "u1",
                      "subreddit": "msp", "permalink": "/r/msp/comments/1/",
                      "url": "x", "score": 5, "num_comments": 2,
                      "created_utc": 1700000000, "id": "1"}},
        ]},
    }
    with patch("outreach_agent.enrich.reddit._fetch", return_value=fake_resp):
        r = reddit.search_intent("MSP recommendations", subreddits=["msp"])
    assert r["count"] >= 1
    assert r["posts"][0]["author"] == "u1"


# ---- Hacker News ----

def test_hn_search_returns_hits():
    from outreach_agent.enrich import hackernews
    fake = {
        "hits": [
            {"objectID": "abc1", "title": "Show HN: AI agent for lead-gen",
             "author": "founder42", "points": 50,
             "num_comments": 30, "url": "https://example.com",
             "created_at": "2026-01-01"},
        ]
    }
    class R:
        status_code = 200
        def json(self): return fake
    class C:
        def __init__(self,*a,**k): pass
        def __enter__(self): return self
        def __exit__(self,*a): return None
        def get(self,*a,**k): return R()
    with patch("httpx.Client", C):
        r = hackernews.search("AI lead-gen")
    assert r["count"] == 1
    assert r["hits"][0]["author"] == "founder42"


def test_hn_search_handles_failure():
    from outreach_agent.enrich import hackernews
    class R:
        status_code = 500
        def json(self): return {}
    class C:
        def __init__(self,*a,**k): pass
        def __enter__(self): return self
        def __exit__(self,*a): return None
        def get(self,*a,**k): return R()
    with patch("httpx.Client", C):
        r = hackernews.search("anything")
    assert r["count"] == 0
    assert "error" in r


# ---- Tools wired ----

def test_new_tools_in_schemas():
    from outreach_agent.agent.tools import TOOL_SCHEMAS
    names = {t["name"] for t in TOOL_SCHEMAS}
    expected = {
        "linkedin_enrich_profile", "linkedin_find_by_role",
        "find_person_everywhere",
        "reddit_intent_search", "reddit_user_recent",
        "hackernews_intent_search",
    }
    missing = expected - names
    assert not missing, f"missing tools: {missing}"


def test_all_new_tools_dispatch_safely():
    """Every new tool dispatches without crashing on safe args."""
    from outreach_agent.agent.tools import dispatch
    from unittest.mock import patch
    # Patch network calls so no real requests fire
    with patch("outreach_agent.harvest.linkedin_enrich.search", return_value=[]):
        r = dispatch("linkedin_enrich_profile",
                     {"profile_url": "https://linkedin.com/in/test"})
        assert isinstance(r, dict)
    with patch("outreach_agent.harvest.linkedin_enrich.search", return_value=[]):
        r = dispatch("linkedin_find_by_role",
                     {"company_name": "Acme", "role": "CEO"})
        assert isinstance(r, dict)
    with patch("outreach_agent.enrich.person_everywhere.search", return_value=[]):
        r = dispatch("find_person_everywhere", {"name": "Test Person"})
        assert isinstance(r, dict)
    with patch("outreach_agent.enrich.reddit._fetch", return_value=None):
        r = dispatch("reddit_intent_search", {"query": "test"})
        assert isinstance(r, dict)
    with patch("outreach_agent.enrich.reddit._fetch", return_value=None):
        r = dispatch("reddit_user_recent", {"username": "test"})
        assert isinstance(r, dict)
    class R:
        status_code = 200
        def json(self): return {"hits": []}
    class C:
        def __init__(self,*a,**k): pass
        def __enter__(self): return self
        def __exit__(self,*a): return None
        def get(self,*a,**k): return R()
    with patch("httpx.Client", C):
        r = dispatch("hackernews_intent_search", {"query": "ai"})
        assert isinstance(r, dict)
