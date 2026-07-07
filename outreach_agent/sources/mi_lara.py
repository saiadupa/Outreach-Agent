"""Michigan LARA (Department of Licensing and Regulatory Affairs) — Business
Entity Search scraper.

NOTE: LARA's site uses ASP.NET with viewstate and rate-limits aggressively.
We provide a basic scaffold; in production this needs to be hardened with
selectors-as-config and a session-replay flow. v1 returns empty until that
is built — never fabricate data.
"""
from __future__ import annotations

from outreach_agent.sources.base import DiscoveredCompany
from outreach_agent.util.logging import get_logger

log = get_logger("source.mi_lara")


class MiLaraSource:
    name = "mi_lara"

    def discover(self, *, area: str, naics: list[str], categories: list[str],
                 limit: int) -> list[DiscoveredCompany]:
        log.warning("mi_lara.not_implemented",
                    note="LARA scraper requires session/viewstate handling. "
                         "Stub returns empty rather than fabricate data.")
        return []
