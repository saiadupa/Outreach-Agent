"""`outreach_agent verify` — run the legitimacy ladder."""
from __future__ import annotations

import typer
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn

console = Console()


def register(app: typer.Typer) -> None:
    @app.command("verify")
    def verify_cmd(
        stage: str = typer.Option("all", "--stage", help="domain | business | web | person | contact | all"),
        pending: bool = typer.Option(True, "--pending/--all"),
        limit: int = typer.Option(50, "--limit"),
        company_id: int = typer.Option(0, "--company-id"),
    ) -> None:
        """Run verification on companies (and their contacts when applicable)."""
        from outreach_agent.db.session import session_scope
        from outreach_agent.db import models
        from outreach_agent.verify.pipeline import verify_company

        with session_scope() as s:
            q = s.query(models.Company)
            if company_id:
                q = q.filter(models.Company.id == company_id)
            elif pending:
                q = q.filter(models.Company.status == "enriched")
            companies = q.limit(limit).all()
            ids = [c.id for c in companies]

        if not ids:
            console.print("[yellow]No companies to verify.[/]")
            return

        with Progress(SpinnerColumn(), TextColumn("{task.description}"), transient=True) as progress:
            t = progress.add_task(f"Verifying ({stage})...", total=len(ids))
            for cid in ids:
                verify_company(cid, only_stage=None if stage == "all" else stage)
                progress.advance(t)

        console.print(f"[green]✓ verified {len(ids)} company(ies).[/]")
