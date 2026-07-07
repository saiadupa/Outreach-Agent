"""`outreach_agent ask "<question>"` — one-shot question to the agent."""
from __future__ import annotations

import json
from typing import Any

import typer
from rich.console import Console
from rich.markdown import Markdown

console = Console()


def register(app: typer.Typer) -> None:
    @app.command("ask")
    def ask_cmd(
        question: list[str] = typer.Argument(..., help="The question to ask"),
    ) -> None:
        """Ask the Outreach Agent a single question."""
        from outreach_agent.agent.llm import get_client
        from outreach_agent.agent.tools import TOOL_SCHEMAS, dispatch

        text = " ".join(question).strip()
        if not text:
            console.print("[red]Empty question.[/]")
            raise typer.Exit(1)

        try:
            client = get_client()
        except Exception as e:
            console.print(f"[red]LLM not configured: {e}[/]")
            raise typer.Exit(1)

        system = (
            "You are Outreach Agent's assistant. Answer the user's question using your "
            "tools. NEVER invent data — every fact must come from a tool result. "
            "Be concise and direct."
        )
        messages: list[dict[str, Any]] = [{"role": "user", "content": text}]

        for _ in range(20):
            try:
                resp = client.create(
                    system=system, messages=messages,
                    tools=TOOL_SCHEMAS, max_tokens=2048,
                )
            except Exception as e:
                console.print(f"[red]LLM error: {e}[/]")
                raise typer.Exit(1)

            if not resp.tool_uses:
                if resp.text:
                    console.print()
                    console.print(Markdown(resp.text))
                return

            messages.append({"role": "assistant", "content": resp.assistant_content})
            tool_results: list[dict[str, Any]] = []
            for tu in resp.tool_uses:
                console.print(f"[dim]→ {tu.name}({tu.input})[/]")
                try:
                    result = dispatch(tu.name, tu.input)
                except Exception as e:
                    result = {"error": str(e)}
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": tu.id,
                    "content": json.dumps(result, default=str),
                })
            messages.append({"role": "user", "content": tool_results})

            if resp.stop_reason != "tool_use":
                break
