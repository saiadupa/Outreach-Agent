"""Smoke test: tables create, basic insert+query works."""
import tempfile
from pathlib import Path

import pytest


@pytest.fixture()
def temp_db(monkeypatch):
    tmp = Path(tempfile.mkdtemp()) / "test.db"
    monkeypatch.setenv("OUTREACH_AGENT_DB_URL", f"sqlite:///{tmp}")
    # Force re-import config + session against the override
    import importlib
    from outreach_agent import config as cfg_mod
    importlib.reload(cfg_mod)
    from outreach_agent.db import session as sess_mod
    importlib.reload(sess_mod)
    sess_mod.init_db()
    return sess_mod


def test_insert_company_and_dedupe(temp_db):
    from outreach_agent.db import models
    from outreach_agent.db.dedupe import register_dedup_key

    with temp_db.session_scope() as s:
        c = models.Company(name="Acme", domain="acme.com")
        s.add(c)
        s.flush()
        register_dedup_key(s, kind="domain", key_norm="acme.com", company_id=c.id)
        assert c.id is not None

    with temp_db.session_scope() as s:
        existing = s.query(models.Company).filter_by(domain="acme.com").all()
        assert len(existing) == 1
