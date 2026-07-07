"""`outreach_agent enrich` — enrich pending companies."""
from __future__ import annotations

import typer
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn

console = Console()


def register(app: typer.Typer) -> None:
    @app.command("enrich")
    def enrich_cmd(
        pending: bool = typer.Option(True, "--pending/--all"),
        limit: int = typer.Option(50, "--limit"),
        company_id: int = typer.Option(0, "--company-id", help="Enrich only this company"),
    ) -> None:
        """Run the enrichment pipeline."""
        from outreach_agent.db.session import session_scope
        from outreach_agent.db import models
        from outreach_agent.enrich.pipeline import enrich_company

        with session_scope() as s:
            q = s.query(models.Company)
            if company_id:
                q = q.filter(models.Company.id == company_id)
            elif pending:
                q = q.filter(models.Company.status == "discovered")
            companies = q.limit(limit).all()
            ids = [c.id for c in companies]

        if not ids:
            console.print("[yellow]No companies to enrich.[/]")
            return

        with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), transient=True) as progress:
            t = progress.add_task("Enriching...", total=len(ids))
            for cid in ids:
                enrich_company(cid)
                progress.advance(t)

        console.print(f"[green]✓ enriched {len(ids)} company(ies).[/]")
