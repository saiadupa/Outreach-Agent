"""`outreach_agent goal "<target>"` — one-shot goal-driven run."""
from __future__ import annotations

from typing import Any

import typer
from rich.console import Console

console = Console()


def register(app: typer.Typer) -> None:
    @app.command("goal")
    def goal_cmd(
        target: list[str] = typer.Argument(..., help="Natural-language goal"),
    ) -> None:
        """Start a goal-driven autonomous run that doesn't stop until done."""
        from outreach_agent.agent.llm import get_client
        from outreach_agent.agent.shell import _goal_loop, _run_agent_turn
        from outreach_agent.agent.tools import get_goal

        goal_text = " ".join(target).strip()
        if not goal_text:
            console.print("[red]Empty goal.[/]")
            raise typer.Exit(1)

        try:
            client = get_client()
        except Exception as e:
            console.print(f"[red]LLM not configured: {e}[/]")
            raise typer.Exit(1)

        console.print(f"[bold cyan]Goal:[/] {goal_text}")
        messages: list[dict[str, Any]] = [{
            "role": "user",
            "content": (
                f"{goal_text}\n\n"
                "Register this as a goal (start_goal) before you begin. "
                "Don't stop until the goal is achieved or you've exhausted "
                "reasonable strategies; in either case call complete_goal."
            ),
        }]

        _run_agent_turn(client, messages, max_iters=80)
        if get_goal().get("active"):
            _goal_loop(client, messages)
