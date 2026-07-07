"""Optional `outreach_agent.yaml` config (defaults for area/categories/batch sizes).

Lookup order:
  1. ./outreach_agent.yaml          (per-project override, if you're inside a workspace)
  2. ~/.outreach_agent/outreach_agent.yaml   (global default)

CLI flags override file values; file values override hard-coded defaults."""
from __future__ import annotations

from typing import Any

import yaml

from outreach_agent.paths import yaml_file
from outreach_agent.util.logging import get_logger

log = get_logger("config_file")

_CACHE: dict[str, Any] | None = None


def load() -> dict[str, Any]:
    """Load outreach_agent.yaml from the first location it's found, else {}."""
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    p = yaml_file()
    if p is None:
        _CACHE = {}
        return _CACHE
    try:
        with p.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        if not isinstance(data, dict):
            log.warning("config_file.bad_shape", path=str(p))
            data = {}
        _CACHE = data
        log.info("config_file.loaded", path=str(p), keys=list(data.keys()))
        return _CACHE
    except Exception as e:
        log.warning("config_file.error", error=str(e))
        _CACHE = {}
        return _CACHE


def get(key: str, default: Any = None) -> Any:
    return load().get(key, default)


def areas() -> list[str]:
    """Discovery areas to cycle through, with a sane MI default."""
    raw = get("areas") or [get("default_area") or "Oakland County, MI"]
    return [str(a).strip() for a in raw if a]


def osm_categories() -> list[str]:
    return list(get("osm_categories") or [])


def discover_limit() -> int:
    return int(get("discover_limit") or 50)


def batch(name: str, default: int) -> int:
    key = f"{name}_batch"
    val = get(key)
    return int(val) if val is not None else default
