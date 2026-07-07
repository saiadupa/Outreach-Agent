"""Outreach Agent CLI entrypoint."""
from __future__ import annotations

import sys

import typer
from rich.console import Console

from outreach_agent.cli.banner import print_compact_banner, print_full_banner
from outreach_agent.util.logging import setup_logging

setup_logging()
console = Console()

app = typer.Typer(
    name="outreach_agent",
    help="Autonomous lead-generation agent — discovers, enriches, and verifies contacts.",
    no_args_is_help=False,  # we handle the no-args case ourselves
)


# Commands that get the FULL animated banner (interactive/long-running)
_FULL_BANNER_CMDS = {"init", "run", "chat", "status", "setup", "ask", "goal"}


@app.callback(invoke_without_command=True)
def _root(
    ctx: typer.Context,
    show_help: bool = typer.Option(False, "--help-list",
        help="Show the full command list instead of launching the shell."),
) -> None:
    """Show a banner before any command, then run the command."""
    sub = ctx.invoked_subcommand
    if sub is None:
        # No subcommand → launch the interactive Outreach Agent shell (the
        # primary way to use the tool). Pass --help-list to see commands.
        if show_help:
            print_full_banner()
            console.print(ctx.get_help())
            raise typer.Exit()
        from outreach_agent.agent.shell import run_shell
        run_shell()
        raise typer.Exit()
    if sub in _FULL_BANNER_CMDS:
        print_full_banner()
    else:
        print_compact_banner()


# Import subcommands — these register against `app`
from outreach_agent.cli import (  # noqa: E402
    cmd_ask,
    cmd_chat,
    cmd_clean,
    cmd_cost,
    cmd_discover,
    cmd_enrich,
    cmd_export,
    cmd_goal,
    cmd_harvest,
    cmd_init,
    cmd_inspect,
    cmd_run,
    cmd_schedule,
    cmd_setup,
    cmd_status,
    cmd_verify,
)

cmd_setup.register(app)
cmd_init.register(app)
cmd_status.register(app)
cmd_discover.register(app)
cmd_enrich.register(app)
cmd_verify.register(app)
cmd_harvest.register(app)
cmd_run.register(app)
cmd_chat.register(app)
cmd_ask.register(app)
cmd_goal.register(app)
cmd_inspect.register(app)
cmd_export.register(app)
cmd_cost.register(app)
cmd_clean.register(app)
cmd_schedule.register(app)


if __name__ == "__main__":
    app()
