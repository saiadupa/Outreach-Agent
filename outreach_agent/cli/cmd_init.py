"""`outreach_agent init` — initialize database."""
from __future__ import annotations

import typer
from rich.console import Console

console = Console()


def register(app: typer.Typer) -> None:
    @app.command("init")
    def init_cmd() -> None:
        """Create the SQLite database and run migrations."""
        from outreach_agent.db.session import init_db

        console.print("[bold cyan]Initializing Outreach Agent database...[/]")
        init_db()
        console.print("[bold green]✓ Database initialized.[/]")
