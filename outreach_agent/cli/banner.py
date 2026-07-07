"""Animated startup banner for the Outreach Agent CLI.

Prints a large ANSI banner + live stats. Skipped when stdout isn't a TTY
(so CSV export and other piped output stays clean)."""
from __future__ import annotations

import os
import sys
import time
from datetime import datetime, timedelta

from rich.align import Align
from rich.console import Console, Group
from rich.panel import Panel
from rich.text import Text

from outreach_agent import __version__

# Full banner — OUTREACH AGENT (~115 cols)
BANNER = r"""
 ██████╗ ██╗   ██╗████████╗██████╗ ███████╗ █████╗  ██████╗██╗  ██╗     █████╗  ██████╗ ███████╗███╗   ██╗████████╗
██╔═══██╗██║   ██║╚══██╔══╝██╔══██╗██╔════╝██╔══██╗██╔════╝██║  ██║    ██╔══██╗██╔════╝ ██╔════╝████╗  ██║╚══██╔══╝
██║   ██║██║   ██║   ██║   ██████╔╝█████╗  ███████║██║     ███████║    ███████║██║  ███╗█████╗  ██╔██╗ ██║   ██║
██║   ██║██║   ██║   ██║   ██╔══██╗██╔══╝  ██╔══██║██║     ██╔══██║    ██╔══██║██║   ██║██╔══╝  ██║╚██╗██║   ██║
╚██████╔╝╚██████╔╝   ██║   ██║  ██║███████╗██║  ██║╚██████╗██║  ██║    ██║  ██║╚██████╔╝███████╗██║ ╚████║   ██║
 ╚═════╝  ╚═════╝    ╚═╝   ╚═╝  ╚═╝╚══════╝╚═╝  ╚═╝ ╚═════╝╚═╝  ╚═╝    ╚═╝  ╚═╝ ╚═════╝ ╚══════╝╚═╝  ╚═══╝   ╚═╝
"""

# Narrower fallback — OUTREACH (~67 cols)
BANNER_NARROW = r"""
 ██████╗ ██╗   ██╗████████╗██████╗ ███████╗ █████╗  ██████╗██╗  ██╗
██╔═══██╗██║   ██║╚══██╔══╝██╔══██╗██╔════╝██╔══██╗██╔════╝██║  ██║
██║   ██║██║   ██║   ██║   ██████╔╝█████╗  ███████║██║     ███████║
██║   ██║██║   ██║   ██║   ██╔══██╗██╔══╝  ██╔══██║██║     ██╔══██║
╚██████╔╝╚██████╔╝   ██║   ██║  ██║███████╗██║  ██║╚██████╗██║  ██║
 ╚═════╝  ╚═════╝    ╚═╝   ╚═╝  ╚═╝╚══════╝╚═╝  ╚═╝ ╚═════╝╚═╝  ╚═╝
"""

# Compact one-liner for sub-commands that don't deserve the full banner
COMPACT = "▸ [bold cyan]Outreach Agent[/] [dim]v{version}[/] · [bold]autonomous lead-gen agent[/]"

# Banner gradient (orange → cyan)
GRADIENT = [
    "#ff8a3d",  # orange-bright
    "#ff7a2e",
    "#fb6a25",
    "#ee5b1f",
    "#cf6a3a",
    "#7ab8c9",
]


_PRINTED = False  # ensure we print at most once per process


def _supports_color() -> bool:
    if os.environ.get("OUTREACH_AGENT_NO_BANNER"):
        return False
    if os.environ.get("OUTREACH_AGENT_FORCE_BANNER"):
        return True
    # No banner when piping/redirecting (keeps CSV/JSON output clean)
    if not sys.stdout.isatty():
        return False
    if os.environ.get("NO_COLOR"):
        return False
    return True


def _gradient_banner() -> Text:
    lines = [ln for ln in BANNER.splitlines() if ln.strip()]
    out = Text()
    for i, ln in enumerate(lines):
        color = GRADIENT[min(i, len(GRADIENT) - 1)]
        out.append(ln + "\n", style=color)
    return out


def _stats_block(console: Console) -> Text | None:
    """Best-effort live stats. Returns None if DB isn't reachable yet."""
    try:
        from outreach_agent.config import settings
        from outreach_agent.db import models
        from outreach_agent.db.session import session_scope

        with session_scope() as s:
            discovered = s.query(models.Company).filter_by(status="discovered").count()
            enriched   = s.query(models.Company).filter_by(status="enriched").count()
            verified   = s.query(models.Company).filter_by(status="verified").count()
            harvested  = s.query(models.Company).filter_by(status="harvested").count()
            rejected   = s.query(models.Company).filter_by(status="rejected").count()
            contacts_total    = s.query(models.Contact).count()
            contacts_verified = s.query(models.Contact).filter_by(verified=True).count()

            today = datetime.utcnow().date()
            start = datetime.combine(today, datetime.min.time())
            spent_today = sum(
                (r.cost_usd_anthropic or 0.0)
                for r in s.query(models.AgentRun)
                          .filter(models.AgentRun.started_at >= start).all()
            )
            last_run = (
                s.query(models.AgentRun)
                .order_by(models.AgentRun.started_at.desc()).first()
            )
            last_tick_at = last_run.started_at if last_run else None

        budget = settings.daily_budget_usd
        remaining = max(0.0, budget - spent_today)

        def col(label, value, accent="cyan"):
            t = Text()
            t.append(f"{label} ", style="dim")
            t.append(str(value), style=f"bold {accent}")
            return t

        if last_tick_at:
            age = datetime.utcnow() - last_tick_at
            mins = int(age.total_seconds() // 60)
            tick_str = f"{mins}m ago" if mins < 60 else f"{mins//60}h ago"
        else:
            tick_str = "never"

        pipeline = Text()
        pipeline.append("pipeline  ", style="dim")
        pipeline.append(f"{discovered}", style="bold #ffb86c")
        pipeline.append("→", style="dim")
        pipeline.append(f"{enriched}", style="bold #ff8a3d")
        pipeline.append("→", style="dim")
        pipeline.append(f"{verified}", style="bold #7ab8c9")
        pipeline.append("→", style="dim")
        pipeline.append(f"{harvested}", style="bold green")
        pipeline.append(f"  ✗{rejected}", style="dim red")

        contacts = Text()
        contacts.append("contacts  ", style="dim")
        contacts.append(f"{contacts_verified}", style="bold green")
        contacts.append(f" / {contacts_total} total", style="dim")

        budget_line = Text()
        budget_line.append("budget    ", style="dim")
        budget_line.append(f"${remaining:.2f}", style="bold #7ab8c9")
        budget_line.append(f" left of ${budget:.2f}/day", style="dim")
        budget_line.append(f"   last tick {tick_str}", style="dim")

        info = Text()
        info.append(pipeline)
        info.append("\n")
        info.append(contacts)
        info.append("\n")
        info.append(budget_line)
        return info
    except Exception:
        # DB probably not initialized yet
        hint = Text("Run ", style="dim")
        hint.append("outreach_agent init", style="bold cyan")
        hint.append(" to initialize the database.", style="dim")
        return hint


def _animate_in(console: Console, lines: list[str], delay: float = 0.015) -> None:
    """Reveal the banner line by line with a tiny delay (skippable)."""
    fast = os.environ.get("OUTREACH_AGENT_BANNER_FAST") == "1"
    for i, ln in enumerate(lines):
        color = GRADIENT[min(i, len(GRADIENT) - 1)]
        console.print(Text(ln, style=color))
        if not fast:
            try:
                time.sleep(delay)
            except KeyboardInterrupt:
                return


def print_full_banner() -> None:
    """Big animated banner — used for `outreach_agent` (no args), `init`, `run`,
    `chat`, and `status` commands."""
    global _PRINTED
    if _PRINTED:
        return
    _PRINTED = True
    if not _supports_color():
        return

    console = Console()
    # Pick a banner that fits the terminal width
    try:
        width = console.size.width
    except Exception:
        width = 80
    art = BANNER if width >= 117 else BANNER_NARROW
    lines = [ln for ln in art.splitlines() if ln.strip()]
    _animate_in(console, lines)

    tagline = Text()
    tagline.append("Autonomous B2B lead-generation agent", style="bold #ff8a3d")
    tagline.append("  ·  ", style="dim")
    tagline.append(f"v{__version__}", style="dim")
    console.print(Align.center(tagline))
    console.print()

    stats = _stats_block(console)
    if stats is not None:
        console.print(Panel(
            stats,
            border_style="#ff8a3d",
            padding=(0, 2),
            title="[dim]status[/]",
            title_align="left",
        ))
    console.print()


def print_compact_banner() -> None:
    """Tiny one-liner — for commands where the big banner would be noise."""
    global _PRINTED
    if _PRINTED:
        return
    _PRINTED = True
    if not _supports_color():
        return
    console = Console()
    console.print(COMPACT.format(version=__version__))
