"""Outreach Agent interactive agent shell.

Type `outreach_agent` (no args) and you're in this REPL. It's the primary way
to drive the agent — natural language for goals/questions, slash commands
for direct actions.

Inspired by Claude Code, Aider, and similar agent shells."""
from __future__ import annotations

import json
import shlex
import sys
from typing import Any

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Confirm
from rich.rule import Rule

from outreach_agent.agent.llm import get_client, provider_label
from outreach_agent.agent.tools import TOOL_SCHEMAS, dispatch, get_goal
from outreach_agent.cli.banner import print_full_banner
from outreach_agent.config import settings
from outreach_agent.util.logging import get_logger

console = Console()
log = get_logger("agent.shell")


SHELL_SYSTEM = """You are Outreach Agent, an autonomous B2B lead-generation agent.
You help the user discover, enrich, verify, and harvest business contacts in
whatever industry/region they direct you toward. You adapt to the user's ICP
— don't assume one.

You can:
- Search the open web (web_search, find_company_homepages) for companies the
  user describes in natural language ("IT services firms in Detroit",
  "manufacturers hiring in Texas", "dental practices in Brooklyn").
- Deep-crawl a company's site (research_company) to learn what they do.
- Add newly-found companies to the pipeline (add_company_from_url).
- Run the deterministic pipeline (enrich_batch / verify_batch / harvest_batch).
- Inspect, list, and report on what's already in the DB.

═════════════════════════════════════════════════════════════════════
CRITICAL ANTI-FABRICATION RULES — violating these breaks the system:
═════════════════════════════════════════════════════════════════════

1. You may ONLY call add_company_from_url with a URL that was returned
   in the SAME conversation by web_search, find_company_homepages, or
   that the USER typed directly. NEVER add a URL you remembered from
   your training data, even if the company definitely exists.

2. If web_search and find_company_homepages both fail (rate-limited,
   no results, timeouts) on the same query: TRY 2–3 alternate phrasings.
   If still failing, STOP and tell the user that the search backends
   are unavailable right now. Do NOT add companies you happen to know
   the names/URLs of — that defeats the entire purpose of this tool.

3. Every contact's name, email, phone must come from a website that the
   pipeline (enrich/harvest) actually fetched. The pipeline enforces
   this — but don't second-guess it by typing names into messages.

═════════════════════════════════════════════════════════════════════

When the user asks you to find / collect / discover N contacts or "don't stop
until X", call start_goal first to register the target, then iterate:
  1. find_company_homepages with a SPECIFIC search query that matches the
     user's criteria (geography + industry + size hints)
  2. add_company_from_url for the candidates the search returned
  3. enrich_batch + verify_batch to filter for legit ones
  4. harvest_batch to extract contacts
  5. check_goal — keep going if not met
  6. If discovery is genuinely empty after 3 query angles, complete_goal
     with achieved=false and explain why honestly

Style:
- Be concise. Don't narrate every step. Show results, not process.
- When you finish a step, briefly say what you did and what's next.
- Use Markdown tables for lists of contacts/companies.
- Stay within the daily Anthropic budget.
- Prefer batches of 10–20 over single items.
"""


# ---- Slash commands ------------------------------------------------------


SLASH_HELP = """
[bold cyan]Slash commands[/]

  [cyan]/help[/]                    show this help
  [cyan]/status[/]                  pipeline counts
  [cyan]/discover[/] AREA [LIMIT]   pull from OSM (default limit 50)
  [cyan]/enrich[/] [LIMIT]          enrich pending companies
  [cyan]/verify[/] [LIMIT]          verify enriched companies
  [cyan]/harvest[/] [LIMIT]         harvest contacts from verified companies
  [cyan]/contacts[/] [LIMIT]        show recent contacts
  [cyan]/inspect[/] COMPANY_ID      drill into a company
  [cyan]/export[/] [MIN_CONF]       export verified contacts to CSV
  [cyan]/cost[/]                    Anthropic spend last 7d
  [cyan]/goal[/]                    show current goal status
  [cyan]/cancel[/]                  cancel the active goal
  [cyan]/clear[/]                   clear conversation history
  [cyan]/exit[/] or [cyan]/quit[/] or Ctrl+D       leave the shell

[bold cyan]Anything else[/] you type is sent to the agent.

[dim]Examples of natural language:[/]
  find 30 verified contacts in healthcare clinics in Macomb County
  research who Greater Farmington Chamber of Commerce is
  show me the highest-confidence leads
  add this company: https://acmewidgets.com
  search the web for MSP-buying companies in Wayne County
""".strip()


def _slash_status() -> None:
    from outreach_agent.db import models
    from outreach_agent.db.session import session_scope
    from rich.table import Table

    with session_scope() as s:
        counts = {}
        for status in ["discovered", "enriched", "verified", "rejected", "harvested"]:
            counts[status] = s.query(models.Company).filter_by(status=status).count()
        total = s.query(models.Contact).count()
        verified = s.query(models.Contact).filter_by(verified=True).count()

    t = Table(title="Pipeline status")
    t.add_column("Stage", style="cyan")
    t.add_column("Count", justify="right", style="bold")
    for k, v in counts.items():
        t.add_row(k, str(v))
    t.add_row("contacts (total)", str(total))
    t.add_row("contacts (verified)", str(verified), style="green")
    console.print(t)


def _slash_discover(parts: list[str]) -> None:
    if not parts:
        console.print("[yellow]Usage: /discover \"Oakland County, MI\" [LIMIT][/]")
        return
    area = parts[0]
    limit = int(parts[1]) if len(parts) > 1 else 50
    res = dispatch("discover", {"source": "osm", "area": area, "limit": limit})
    console.print(json.dumps(res, indent=2, default=str))


def _slash_enrich(parts: list[str]) -> None:
    limit = int(parts[0]) if parts else 20
    res = dispatch("enrich_batch", {"limit": limit})
    console.print(f"[green]enrich:[/] processed [bold]{res.get('processed')}[/]")


def _slash_verify(parts: list[str]) -> None:
    limit = int(parts[0]) if parts else 20
    res = dispatch("verify_batch", {"limit": limit})
    console.print(
        f"[green]verify:[/] processed [bold]{res.get('processed')}[/]  "
        f"verified [bold green]{res.get('verified')}[/]"
    )


def _slash_harvest(parts: list[str]) -> None:
    limit = int(parts[0]) if parts else 10
    res = dispatch("harvest_batch", {"limit": limit})
    console.print(
        f"[green]harvest:[/] companies [bold]{res.get('processed')}[/]  "
        f"contacts added [bold green]{res.get('contacts_added')}[/]"
    )


def _slash_contacts(parts: list[str]) -> None:
    limit = int(parts[0]) if parts else 20
    res = dispatch("list_recent_contacts", {"limit": limit})
    from rich.table import Table
    t = Table(title=f"Recent contacts (top {limit})")
    t.add_column("ID", justify="right")
    t.add_column("Name")
    t.add_column("Title")
    t.add_column("Email")
    t.add_column("Phone")
    t.add_column("Conf", justify="right")
    t.add_column("✓", justify="center")
    t.add_column("Company")
    for c in res.get("contacts", []):
        t.add_row(
            str(c.get("id")),
            c.get("name") or "—",
            (c.get("title") or "")[:30],
            c.get("email") or "",
            c.get("phone") or "",
            str(c.get("confidence") or 0),
            "✓" if c.get("verified") else "",
            (c.get("company") or "")[:32],
        )
    console.print(t)


def _slash_inspect(parts: list[str]) -> None:
    if not parts:
        console.print("[yellow]Usage: /inspect COMPANY_ID[/]")
        return
    cid = int(parts[0])
    res = dispatch("inspect_company", {"company_id": cid})
    console.print(json.dumps(res, indent=2, default=str))


def _slash_export(parts: list[str]) -> None:
    from outreach_agent.cli.cmd_export import register as _  # noqa: F401  (just to ensure imported)
    import csv
    from datetime import datetime
    from outreach_agent.db import models
    from outreach_agent.db.session import session_scope

    from outreach_agent.paths import out_dir
    min_conf = int(parts[0]) if parts else 70
    out_path = out_dir() / f"outreach_agent-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
    with session_scope() as s:
        rows = (
            s.query(models.Contact)
            .filter(models.Contact.confidence_score >= min_conf, models.Contact.verified.is_(True))
            .all()
        )
        with out_path.open("w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["id","company","domain","name","title","email","phone","confidence"])
            for r in rows:
                comp = r.company
                w.writerow([r.id, comp.name if comp else "", comp.domain if comp else "",
                            r.full_name, r.title, r.email, r.phone_e164, r.confidence_score])
    console.print(f"[green]exported {len(rows)} verified contacts → {out_path}[/]")


def _slash_cost() -> None:
    from datetime import datetime, timedelta
    from outreach_agent.db import models
    from outreach_agent.db.session import session_scope

    since = datetime.utcnow() - timedelta(days=7)
    with session_scope() as s:
        runs = s.query(models.AgentRun).filter(models.AgentRun.started_at >= since).all()
    total = sum(r.cost_usd_anthropic or 0.0 for r in runs)
    console.print(f"[bold]Last 7 days:[/] ${total:.4f} across {len(runs)} ticks")


def _slash_goal() -> None:
    g = dispatch("check_goal", {})
    console.print(Panel.fit(json.dumps(g, indent=2, default=str), title="goal"))


def _slash_cancel() -> None:
    from outreach_agent.agent.tools import clear_goal
    clear_goal()
    console.print("[yellow]goal cleared[/]")


# ---- LLM loop ------------------------------------------------------------


# Anthropic pricing (USD per 1M tokens) — Sonnet 4.5
_PRICING = {"input": 3.0 / 1_000_000, "output": 15.0 / 1_000_000}


def _budget_spent_today() -> float:
    from datetime import datetime
    from outreach_agent.db import models
    from outreach_agent.db.session import session_scope
    today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    with session_scope() as s:
        rows = s.query(models.AgentRun).filter(models.AgentRun.started_at >= today_start).all()
    return sum(r.cost_usd_anthropic or 0.0 for r in rows)


def _record_run(cost: float, tool_call_count: int) -> None:
    from datetime import datetime
    from outreach_agent.db import models
    from outreach_agent.db.session import session_scope
    with session_scope() as s:
        run = models.AgentRun(
            started_at=datetime.utcnow(),
            ended_at=datetime.utcnow(),
            tool_calls=[{"count": tool_call_count}],
            cost_usd_anthropic=cost,
            produced_verified_contacts=s.query(models.Contact).filter_by(verified=True).count(),
        )
        s.add(run)


def _run_agent_turn(client, messages: list[dict[str, Any]],
                    max_iters: int = 80) -> dict[str, Any]:
    """Drive the agent until it stops calling tools.
    Returns {cost, tool_calls, finished_naturally}. `client` is from get_client()."""
    input_tokens = 0
    output_tokens = 0
    tool_call_count = 0
    finished_naturally = False

    for i in range(max_iters):
        try:
            resp = client.create(
                system=SHELL_SYSTEM, messages=messages,
                tools=TOOL_SCHEMAS, max_tokens=2048,
            )
        except KeyboardInterrupt:
            console.print("\n[yellow](cancelled)[/]")
            break
        except Exception as e:
            console.print(f"[red]LLM error: {e}[/]")
            break

        input_tokens += resp.input_tokens
        output_tokens += resp.output_tokens

        if not resp.tool_uses:
            if resp.text:
                console.print()
                console.print(Markdown(resp.text))
            messages.append({"role": "assistant", "content": resp.assistant_content})
            finished_naturally = True
            break

        messages.append({"role": "assistant", "content": resp.assistant_content})
        tool_results: list[dict[str, Any]] = []
        for tu in resp.tool_uses:
            tool_call_count += 1
            short_args = json.dumps(tu.input, default=str)[:160]
            console.print(f"[dim]→ {tu.name}({short_args})[/]")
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

        # Surface goal progress mid-turn
        if get_goal().get("active"):
            g = dispatch("check_goal", {})
            if g.get("achieved"):
                console.print(f"[bold green]🎯 goal reached:[/] "
                              f"{g.get('current_value')}/{g.get('target_value')}")

        if resp.stop_reason != "tool_use":
            break

    # Cost only applies to Anthropic (Hermes is self-hosted, free local)
    cost = (input_tokens * _PRICING["input"] + output_tokens * _PRICING["output"]
            if getattr(client, "name", "") == "anthropic" else 0.0)
    _record_run(cost, tool_call_count)
    return {
        "cost": cost,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "tool_calls": tool_call_count,
        "finished_naturally": finished_naturally,
    }


def _goal_loop(client, messages: list[dict[str, Any]],
               max_continues: int = 30) -> None:
    """When a goal is active, auto-continue across LLM turns until met,
    impossible, or budget exhausted."""
    total_cost = 0.0
    for cycle in range(max_continues):
        # Budget gate
        spent = _budget_spent_today()
        if spent >= settings.daily_budget_usd:
            console.print(
                f"[red]daily budget reached: ${spent:.4f} / "
                f"${settings.daily_budget_usd:.2f} — stopping[/]"
            )
            return

        result = _run_agent_turn(client, messages, max_iters=80)
        total_cost += result.get("cost", 0.0)
        console.print(
            f"[dim]turn cost: ${result['cost']:.4f}  total goal cost: ${total_cost:.4f}  "
            f"tool calls: {result['tool_calls']}[/]"
        )

        g = get_goal()
        if not g.get("active"):
            console.print("[green]goal complete (cleared by agent)[/]")
            return

        progress = dispatch("check_goal", {})
        if progress.get("achieved"):
            console.print(
                f"[bold green]✓ goal achieved: "
                f"{progress.get('current_value')}/{progress.get('target_value')}[/]"
            )
            from outreach_agent.agent.tools import clear_goal
            clear_goal()
            return

        # Agent finished its current turn naturally without achieving the goal.
        # Nudge it to continue. This is the auto-loop heart.
        console.print(
            f"[yellow]progress: {progress.get('current_value')}/{progress.get('target_value')} "
            f"({progress.get('progress_pct')}%) — continuing...[/]"
        )
        messages.append({
            "role": "user",
            "content": (
                f"Continue toward the goal. Current progress: "
                f"{progress.get('current_value')}/{progress.get('target_value')} "
                f"({progress.get('progress_pct')}%). "
                f"Try a different angle if the previous one isn't yielding. "
                f"If you've exhausted reasonable options, call complete_goal "
                f"with achieved=false and explain why."
            ),
        })

    console.print(f"[yellow]hit max goal-loop cycles ({max_continues})[/]")


# ---- Main loop -----------------------------------------------------------


def run_shell() -> None:
    from outreach_agent.agent.tools import reset_session_allowlist
    reset_session_allowlist()
    print_full_banner()
    console.print(Panel(
        f"[bold]Type a question, a goal, or a /slash command.[/]\n"
        f"[dim]Provider: {provider_label()}  ·  "
        f"/help for slash commands  ·  /exit to leave.[/]",
        border_style="#7ab8c9",
    ))

    try:
        client = get_client()
    except Exception as e:
        console.print(f"[red]LLM not configured: {e}[/]\n"
                      f"[dim]Run [bold]outreach_agent setup[/] or edit ~/.outreach_agent/.env[/]")
        return

    messages: list[dict[str, Any]] = []

    while True:
        try:
            line = console.input("[bold #ff8a3d]outreach_agent[/] [#7ab8c9]❯[/] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]bye[/]")
            return

        if not line:
            continue

        # Slash commands ----------------------------------------------------
        if line.startswith("/"):
            try:
                parts = shlex.split(line)
            except ValueError:
                parts = line.split()
            cmd = parts[0][1:].lower()
            args = parts[1:]
            if cmd in ("exit", "quit", "q"):
                console.print("[dim]bye[/]"); return
            if cmd == "help":      console.print(SLASH_HELP); continue
            if cmd == "status":    _slash_status(); continue
            if cmd == "discover":  _slash_discover(args); continue
            if cmd == "enrich":    _slash_enrich(args); continue
            if cmd == "verify":    _slash_verify(args); continue
            if cmd == "harvest":   _slash_harvest(args); continue
            if cmd == "contacts":  _slash_contacts(args); continue
            if cmd == "inspect":   _slash_inspect(args); continue
            if cmd == "export":    _slash_export(args); continue
            if cmd == "cost":      _slash_cost(); continue
            if cmd == "goal":      _slash_goal(); continue
            if cmd == "cancel":    _slash_cancel(); continue
            if cmd == "clear":
                messages.clear()
                console.print("[dim]history cleared[/]")
                continue
            console.print(f"[red]unknown command: /{cmd}  (try /help)[/]")
            continue

        # Natural language → agent ------------------------------------------
        messages.append({"role": "user", "content": line})
        console.print(Rule(style="dim"))
        _run_agent_turn(client, messages, max_iters=80)
        # If the agent started a goal, auto-continue until it's done
        if get_goal().get("active"):
            g = dispatch("check_goal", {})
            if not g.get("achieved"):
                _goal_loop(client, messages)
        console.print(Rule(style="dim"))
