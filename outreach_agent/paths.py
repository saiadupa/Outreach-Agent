"""Canonical filesystem paths for Outreach Agent.

A single user-level directory holds config + database + output, so the tool
works the same way no matter which directory you launch it from.

Lookup priority for every artifact:
  1. $OUTREACH_AGENT_HOME (if set)
  2. ~/.outreach_agent/   (default)
  3. ./               (current working directory — back-compat / per-project override)

For .env and outreach_agent.yaml: cwd values OVERRIDE home values (per-project beats global).
For the database + output: home wins unless cwd has an existing file (no surprises moving data).
"""
from __future__ import annotations

import os
from pathlib import Path


def outreach_agent_home() -> Path:
    """The canonical user-level directory for Outreach Agent state.

    Lookup order:
      1. $OUTREACH_AGENT_HOME (explicit override)
      2. $RAILWAY_VOLUME_MOUNT_PATH (Railway-mounted volume, e.g. /data)
      3. ~/.outreach_agent/ (local default)
    """
    override = os.environ.get("OUTREACH_AGENT_HOME")
    if override:
        p = Path(override).expanduser().resolve()
    elif os.environ.get("RAILWAY_VOLUME_MOUNT_PATH"):
        p = Path(os.environ["RAILWAY_VOLUME_MOUNT_PATH"]).resolve() / "outreach_agent"
    else:
        p = Path.home() / ".outreach_agent"
    p.mkdir(parents=True, exist_ok=True)
    return p


def env_files() -> list[Path]:
    """Returns .env paths in load order (later wins).

    Home file is loaded first (your global defaults), then cwd .env (project
    override). Files that don't exist are filtered out by the caller."""
    return [outreach_agent_home() / ".env", Path.cwd() / ".env"]


def existing_env_files() -> list[Path]:
    return [p for p in env_files() if p.exists()]


def yaml_file() -> Path | None:
    """Returns the first found outreach_agent.yaml: cwd takes priority over home
    (you may want a project-specific config), home is the global default."""
    for candidate in [Path.cwd() / "outreach_agent.yaml", outreach_agent_home() / "outreach_agent.yaml"]:
        if candidate.exists():
            return candidate
    return None


def db_path() -> Path:
    """Default DB file. Back-compat: if ./outreach_agent.db exists in cwd, use it."""
    cwd_db = Path.cwd() / "outreach_agent.db"
    if cwd_db.exists():
        return cwd_db
    return outreach_agent_home() / "outreach_agent.db"


def out_dir() -> Path:
    d = outreach_agent_home() / "out"
    d.mkdir(parents=True, exist_ok=True)
    return d


def data_dir() -> Path:
    d = outreach_agent_home() / "data"
    d.mkdir(parents=True, exist_ok=True)
    return d


def log_path() -> Path:
    return outreach_agent_home() / "outreach_agent.log"
