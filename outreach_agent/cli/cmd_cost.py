"""`outreach_agent cost` — Anthropic spend report."""
from __future__ import annotations

from datetime import datetime, timedelta

import typer
from rich.console import Console
from rich.table import Table

console = Console()


def register(app: typer.Typer) -> None:
    @app.command("cost")
    def cost_cmd(
        window: str = typer.Option("7d", "--window", help="e.g. 1d, 7d, 30d"),
    ) -> None:
        """Show Anthropic spend over a window."""
        from outreach_agent.db.session import session_scope
        from outreach_agent.db import models

        days = int(window.rstrip("d"))
        since = datetime.utcnow() - timedelta(days=days)

        with session_scope() as s:
            runs = (
                s.query(models.AgentRun)
                .filter(models.AgentRun.started_at >= since)
                .all()
            )

        total = sum(r.cost_usd_anthropic or 0.0 for r in runs)
        ticks = len(runs)
        produced = sum(r.produced_verified_contacts or 0 for r in runs)

        t = Table(title=f"Anthropic spend — last {window}")
        t.add_column("Metric")
        t.add_column("Value", justify="right")
        t.add_row("Ticks", str(ticks))
        t.add_row("Total cost (USD)", f"${total:.4f}")
        t.add_row("Verified contacts", str(produced))
        if produced:
            t.add_row("Cost per verified contact", f"${total/produced:.4f}")
        console.print(t)
