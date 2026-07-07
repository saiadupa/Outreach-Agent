"""`outreach_agent run` — start the autonomous agent loop."""
from __future__ import annotations

import typer
from rich.console import Console

console = Console()


def register(app: typer.Typer) -> None:
    @app.command("run")
    def run_cmd(
        once: bool = typer.Option(False, "--once", help="Run a single tick then exit"),
        area: str = typer.Option("", "--area", help="Default area for discovery (overrides outreach_agent.yaml)"),
    ) -> None:
        """Run the autonomous Outreach Agent."""
        from outreach_agent.agent.loop import run_agent
        from outreach_agent import config_file as cfg

        if not area:
            area = (cfg.areas() or ["Oakland County, MI"])[0]

        console.print(f"[bold cyan]Starting Outreach Agent[/] (default area: [bold]{area}[/])")
        run_agent(once=once, default_area=area)
