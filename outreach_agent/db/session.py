"""Database engine + session management."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from outreach_agent.config import settings
from outreach_agent.db.models import Base


def _make_engine(url: str) -> Engine:
    kwargs: dict = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    eng = create_engine(url, future=True, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _):
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()
    return eng


engine: Engine = _make_engine(settings.db_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def init_db() -> None:
    """Create all tables (idempotent — safe to call repeatedly)."""
    Base.metadata.create_all(bind=engine)


_AUTO_INITIALIZED = False


def _ensure_schema() -> None:
    """Auto-create tables if they're missing.

    Lets the CLI work from any directory without requiring an explicit
    `outreach_agent init` first. Runs once per process."""
    global _AUTO_INITIALIZED
    if _AUTO_INITIALIZED:
        return
    try:
        insp = inspect(engine)
        if not insp.has_table("companies"):
            Base.metadata.create_all(bind=engine)
    except Exception:
        # Best-effort — if this fails, the actual query will raise a clearer error.
        pass
    _AUTO_INITIALIZED = True


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional session scope."""
    _ensure_schema()
    s = SessionLocal()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()
