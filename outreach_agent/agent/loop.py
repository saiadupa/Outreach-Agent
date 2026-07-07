"""Autonomous agent loop.

A tick is one full Claude conversation: the agent reads queue state, picks
a strategy (discover / enrich / verify / harvest), calls tools, and stops
when it concludes ("done for this tick") or when MAX_TOOL_CALLS is reached.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from typing import Any

from outreach_agent.agent.llm import get_client
from outreach_agent.agent.tools import TOOL_SCHEMAS, dispatch
from outreach_agent.config import settings
from outreach_agent.db import models
from outreach_agent.db.session import session_scope
from outreach_agent.util.logging import get_logger

log = get_logger("agent.loop")


SYSTEM_PROMPT = """You are the orchestrator of Outreach Agent, an autonomous B2B
lead-generation agent. You serve whatever ICP the user has defined in their
config — don't assume a specific industry or region.

Your job each tick:
1. Read pipeline state (queue_stats).
2. Decide where the bottleneck is: discover → enrich → verify → harvest.
3. Call the appropriate tools to advance the slowest stage.
4. Stop when this tick has made enough progress (one full cycle of stages, or
   a clear win like 5+ new verified contacts).

HARD RULES (NEVER violate):
- You NEVER invent data. Every fact about a company or contact MUST come from
  a tool result.
- You NEVER claim a contact is verified — the deterministic pipeline decides
  that. You only orchestrate.
- Stay within the per-tick token budget. Don't loop endlessly.
- Prefer batches of 5–10 over single items.

The user's ICP defaults (area rotation, NAICS, OSM categories) are passed in
the user message — use them. If the user hasn't configured an ICP, work from
the default discovery area only.

GOAL: maximize verified contacts per tick. Report what you did in 1-2 sentences."""


# Sonnet 4.5 pricing (USD per 1M tokens) — used for budget tracking
_PRICING = {
    # default to Sonnet 4.5 pricing — keep in sync with settings.model
    "input":  3.0 / 1_000_000,
    "output": 15.0 / 1_000_000,
}


def _spent_today() -> float:
    """Sum of Anthropic spend in the current UTC calendar day."""
    today = datetime.utcnow().date()
    start = datetime.combine(today, datetime.min.time())
    with session_scope() as s:
        rows = (
            s.query(models.AgentRun)
            .filter(models.AgentRun.started_at >= start)
            .all()
        )
        return sum(r.cost_usd_anthropic or 0.0 for r in rows)


def _run_one_tick(default_area: str) -> dict[str, Any]:
    """Run a single tick. Returns a result summary."""
    spent = _spent_today()
    if spent >= settings.daily_budget_usd:
        log.warning("agent.budget_exhausted", spent=spent, cap=settings.daily_budget_usd)
        return {"ok": False, "error": "budget_exhausted", "spent": spent}

    try:
        client = get_client()
    except Exception as e:
        log.error("agent.no_client", error=str(e))
        return {"ok": False, "error": str(e)}
    started = datetime.utcnow()

    with session_scope() as s:
        run = models.AgentRun(started_at=started, tool_calls=[], decisions=[])
        s.add(run)
        s.flush()
        run_id = run.id

    from outreach_agent import config_file as cfg
    areas = cfg.areas()
    cats = cfg.osm_categories()

    user_msg = (
        f"Run one tick of Outreach Agent.\n"
        f"Areas in rotation: {areas}\n"
        f"Preferred OSM categories: {cats or '(default set)'}\n"
        f"Default area if you can't decide: '{default_area}'.\n"
        f"Current spend today: ${spent:.4f} of ${settings.daily_budget_usd:.2f}.\n"
        f"Be efficient — keep this tick under 60 seconds of tool work."
    )

    messages: list[dict[str, Any]] = [{"role": "user", "content": user_msg}]

    tool_calls_log: list[dict[str, Any]] = []
    input_tokens_total = 0
    output_tokens_total = 0
    produced_companies = 0
    produced_verified_contacts = 0

    MAX_ITERS = 20
    for iteration in range(MAX_ITERS):
        try:
            resp = client.create(
                system=SYSTEM_PROMPT, messages=messages,
                tools=TOOL_SCHEMAS, max_tokens=2048,
            )
        except Exception as e:
            log.error("agent.llm_error", error=str(e))
            break

        input_tokens_total += resp.input_tokens
        output_tokens_total += resp.output_tokens

        if not resp.tool_uses:
            log.info("agent.done", iters=iteration, final=resp.text[:200])
            break

        messages.append({"role": "assistant", "content": resp.assistant_content})
        tool_results: list[dict[str, Any]] = []
        for tu in resp.tool_uses:
            log.info("agent.tool_call", name=tu.name, args=tu.input)
            try:
                result = dispatch(tu.name, tu.input)
            except Exception as e:
                result = {"error": str(e)}
            tool_calls_log.append({"name": tu.name, "args": tu.input,
                                   "result_keys": list(result.keys())})

            if tu.name == "discover" and result.get("ok"):
                produced_companies += int(result.get("inserted") or 0)

            tool_results.append({
                "type": "tool_result",
                "tool_use_id": tu.id,
                "content": json.dumps(result, default=str),
            })

        messages.append({"role": "user", "content": tool_results})

        if resp.stop_reason != "tool_use":
            break
    else:
        log.warning("agent.max_iters", max=MAX_ITERS)

    # Cost — Anthropic pricing only; Hermes is self-hosted and effectively free.
    cost = (
        (input_tokens_total * _PRICING["input"]) + (output_tokens_total * _PRICING["output"])
        if getattr(client, "name", "") == "anthropic" else 0.0
    )

    # Read final verified count from DB
    with session_scope() as s:
        run = s.get(models.AgentRun, run_id)
        if run:
            run.ended_at = datetime.utcnow()
            run.tool_calls = tool_calls_log
            run.cost_usd_anthropic = cost
            run.produced_companies = produced_companies
            verified_now = s.query(models.Contact).filter_by(verified=True).count()
            run.produced_verified_contacts = verified_now  # snapshot

    log.info(
        "agent.tick_complete",
        input_tokens=input_tokens_total,
        output_tokens=output_tokens_total,
        cost_usd=round(cost, 4),
        tool_calls=len(tool_calls_log),
    )
    return {
        "ok": True,
        "run_id": run_id,
        "input_tokens": input_tokens_total,
        "output_tokens": output_tokens_total,
        "cost_usd": round(cost, 4),
        "tool_calls": len(tool_calls_log),
    }


def run_agent(once: bool = False, default_area: str = "Oakland County, MI") -> None:
    """Entrypoint for `outreach_agent run`.
    If once=True, run a single tick. Otherwise loop with sleep between ticks."""
    log.info("agent.start", once=once, area=default_area,
             tick_min=settings.tick_minutes, budget=settings.daily_budget_usd)

    if once:
        _run_one_tick(default_area)
        return

    while True:
        try:
            _run_one_tick(default_area)
        except KeyboardInterrupt:
            log.info("agent.stopped_by_user")
            return
        except Exception as e:
            log.error("agent.tick_crashed", error=str(e))
        sleep_seconds = max(60, settings.tick_minutes * 60)
        log.info("agent.sleeping", seconds=sleep_seconds)
        try:
            time.sleep(sleep_seconds)
        except KeyboardInterrupt:
            log.info("agent.stopped_by_user")
            return
