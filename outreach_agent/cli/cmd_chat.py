"""`outreach_agent chat` — interactive Claude session with tools."""
from __future__ import annotations

import typer
from rich.console import Console

console = Console()


def register(app: typer.Typer) -> None:
    @app.command("chat")
    def chat_cmd() -> None:
        """Interactive REPL — same tools as the autonomous agent."""
        from outreach_agent.agent.chat import run_chat

        run_chat()
