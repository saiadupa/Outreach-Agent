"""Interactive `outreach_agent chat` REPL.

Same tools as the autonomous loop, but driven by typed prompts.
Uses the configured LLM provider (Anthropic by default; Hermes if
OUTREACH_AGENT_LLM_PROVIDER=hermes)."""
from __future__ import annotations

import json
from typing import Any

from rich.console import Console
from rich.markdown import Markdown
from rich.prompt import Prompt

from outreach_agent.agent.llm import get_client, provider_label
from outreach_agent.agent.tools import TOOL_SCHEMAS, dispatch
from outreach_agent.config import settings
from outreach_agent.util.logging import get_logger

console = Console()
log = get_logger("agent.chat")


SYSTEM = """You are Outreach Agent's assistant. You have tools to discover, enrich, verify,
and harvest leads. Use them to answer the user's questions and act on requests.
NEVER invent data — every claim must come from a tool result. Be concise and
direct."""


def run_chat() -> None:
    try:
        client = get_client()
    except Exception as e:
        console.print(f"[red]LLM not configured: {e}[/]")
        console.print("[dim]Run [bold]outreach_agent setup[/] or edit ~/.outreach_agent/.env[/]")
        return

    messages: list[dict[str, Any]] = []
    console.print(f"[bold cyan]Outreach Agent chat[/] · provider: [bold]{provider_label()}[/] · "
                  "type 'exit' to quit.")

    while True:
        try:
            user_input = Prompt.ask("[bold green]you[/]")
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]bye[/]")
            return
        if user_input.strip().lower() in {"exit", "quit", ":q"}:
            return

        messages.append({"role": "user", "content": user_input})

        for _ in range(20):
            try:
                resp = client.create(
                    system=SYSTEM, messages=messages,
                    tools=TOOL_SCHEMAS, max_tokens=2048,
                )
            except Exception as e:
                console.print(f"[red]LLM error: {e}[/]")
                break

            if not resp.tool_uses:
                if resp.text:
                    console.print()
                    console.print(Markdown(resp.text))
                messages.append({"role": "assistant", "content": resp.assistant_content})
                break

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
