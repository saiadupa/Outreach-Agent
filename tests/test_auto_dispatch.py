"""Tests for the auto-fallback source dispatch."""
import importlib
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest


@pytest.fixture()
def temp_db(monkeypatch):
    tmp = Path(tempfile.mkdtemp()) / "auto.db"
    monkeypatch.setenv("OUTREACH_AGENT_DB_URL", f"sqlite:///{tmp}")
    from outreach_agent import config as cfg
    importlib.reload(cfg)
    from outreach_agent.db import session
    importlib.reload(session)
    session.init_db()
    return session


def test_auto_skips_google_places_without_key(temp_db, monkeypatch):
    """If GOOGLE_PLACES_KEY is empty, the auto chain skips google_places
    silently."""
    monkeypatch.setenv("GOOGLE_PLACES_KEY", "")
    from outreach_agent import config as cfg
    importlib.reload(cfg)
    from outreach_agent.sources import dispatch
    importlib.reload(dispatch)
    assert dispatch._source_is_usable("google_places") is False
    assert dispatch._source_is_usable("osm") is True
    assert dispatch._source_is_usable("duckduckgo") is True


def test_auto_falls_through_when_first_source_empty():
    """When osm returns no records, auto should try duckduckgo next."""
    from outreach_agent.sources import dispatch
    from outreach_agent.sources.base import DiscoveredCompany

    osm_call_count = [0]
    ddg_call_count = [0]

    class FakeOsm:
        name = "osm"
        def discover(self, **kw):
            osm_call_count[0] += 1
            return []                     # empty — should trigger fallback

    class FakeDDG:
        name = "duckduckgo"
        def discover(self, **kw):
            ddg_call_count[0] += 1
            return [DiscoveredCompany(
                source="duckduckgo", source_record_id="acme.com",
                name="Acme", domain="acme.com",
            )]

    def fake_loader(n):
        return {"osm": FakeOsm(), "duckduckgo": FakeDDG()}[n]

    with patch("outreach_agent.sources.dispatch._load_source", side_effect=fake_loader), \
         patch("outreach_agent.sources.dispatch._source_is_usable",
               side_effect=lambda n: n != "google_places"):
        result = dispatch.run_source_auto(
            area="test", naics=[], categories=[], limit=5)
    assert osm_call_count[0] == 1, "osm should have been tried"
    assert ddg_call_count[0] == 1, "duckduckgo should have been tried as fallback"
    assert result.inserted >= 1


def test_auto_returns_first_successful_source():
    """If the first source returns real results, the second shouldn't be tried."""
    from outreach_agent.sources import dispatch
    from outreach_agent.sources.base import DiscoveredCompany

    osm_call_count = [0]
    ddg_call_count = [0]

    class FakeOsm:
        def discover(self, **kw):
            osm_call_count[0] += 1
            return [DiscoveredCompany(
                source="osm", source_record_id="node/1",
                name="Real Co", domain="real.com",
            )]

    class FakeDDG:
        def discover(self, **kw):
            ddg_call_count[0] += 1
            return []

    def fake_loader(n):
        return {"osm": FakeOsm(), "duckduckgo": FakeDDG()}[n]

    with patch("outreach_agent.sources.dispatch._load_source", side_effect=fake_loader), \
         patch("outreach_agent.sources.dispatch._source_is_usable",
               side_effect=lambda n: n != "google_places"):
        result = dispatch.run_source_auto(
            area="test", naics=[], categories=[], limit=5)
    assert osm_call_count[0] == 1
    assert ddg_call_count[0] == 0, "should NOT fall through when osm succeeds"
    assert result.inserted >= 1


def test_auto_handles_exception_in_one_source():
    """If a source raises, auto should catch and try the next."""
    from outreach_agent.sources import dispatch
    from outreach_agent.sources.base import DiscoveredCompany

    class CrashOsm:
        def discover(self, **kw):
            raise RuntimeError("Overpass timed out")

    class GoodDDG:
        def discover(self, **kw):
            return [DiscoveredCompany(
                source="duckduckgo", source_record_id="x.com",
                name="X Co", domain="x.com",
            )]

    def fake_loader(n):
        return {"osm": CrashOsm(), "duckduckgo": GoodDDG()}[n]

    with patch("outreach_agent.sources.dispatch._load_source", side_effect=fake_loader), \
         patch("outreach_agent.sources.dispatch._source_is_usable",
               side_effect=lambda n: n != "google_places"):
        # Should NOT raise — the auto wrapper catches per-source errors
        result = dispatch.run_source_auto(
            area="test", naics=[], categories=[], limit=5)
    assert result.inserted >= 1


def test_run_source_with_source_equals_auto_routes_to_chain():
    """run_source('auto', ...) must call run_source_auto under the hood."""
    from outreach_agent.sources import dispatch
    with patch("outreach_agent.sources.dispatch.run_source_auto") as mock_auto:
        from outreach_agent.sources.base import IngestResult
        mock_auto.return_value = IngestResult(inserted=3)
        result = dispatch.run_source("auto", area="x", naics=[],
                                     categories=[], limit=5)
    assert mock_auto.called
    assert result.inserted == 3
