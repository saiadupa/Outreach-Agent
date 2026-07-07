"""`outreach_agent status` — show queues, counts, recent activity."""
from __future__ import annotations

import typer
from rich.console import Console
from rich.table import Table

console = Console()


def register(app: typer.Typer) -> None:
    @app.command("status")
    def status_cmd() -> None:
        """Show current pipeline status."""
        from outreach_agent.db.session import session_scope
        from outreach_agent.db import models

        with session_scope() as s:
            counts: dict[str, int] = {}
            for status in [
                "discovered",
                "enriched",
                "verified",
                "rejected",
                "harvested",
            ]:
                counts[status] = (
                    s.query(models.Company).filter_by(status=status).count()
                )
            contacts_total = s.query(models.Contact).count()
            contacts_verified = (
                s.query(models.Contact).filter_by(verified=True).count()
            )

        table = Table(title="Outreach Agent — pipeline status")
        table.add_column("Stage", style="cyan")
        table.add_column("Count", justify="right", style="bold")
        for k, v in counts.items():
            table.add_row(k, str(v))
        table.add_row("contacts (total)", str(contacts_total))
        table.add_row("contacts (verified)", str(contacts_verified))
        console.print(table)
