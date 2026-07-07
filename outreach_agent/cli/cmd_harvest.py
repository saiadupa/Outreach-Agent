"""`outreach_agent harvest` — find contacts for verified companies."""
from __future__ import annotations

import typer
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn

console = Console()


def register(app: typer.Typer) -> None:
    @app.command("harvest")
    def harvest_cmd(
        pending: bool = typer.Option(True, "--pending/--all"),
        limit: int = typer.Option(20, "--limit"),
        company_id: int = typer.Option(0, "--company-id"),
    ) -> None:
        """Harvest contacts for verified companies."""
        from outreach_agent.db.session import session_scope
        from outreach_agent.db import models
        from outreach_agent.harvest.pipeline import harvest_company

        with session_scope() as s:
            q = s.query(models.Company)
            if company_id:
                q = q.filter(models.Company.id == company_id)
            elif pending:
                q = q.filter(models.Company.status == "verified")
            companies = q.limit(limit).all()
            ids = [c.id for c in companies]

        if not ids:
            console.print("[yellow]No verified companies waiting for harvest.[/]")
            return

        total_contacts = 0
        with Progress(SpinnerColumn(), TextColumn("{task.description}"), transient=True) as progress:
            t = progress.add_task("Harvesting contacts...", total=len(ids))
            for cid in ids:
                n = harvest_company(cid)
                total_contacts += n
                progress.advance(t)

        console.print(f"[green]✓ harvested {total_contacts} contacts across {len(ids)} companies.[/]")
