"""`outreach_agent setup` — interactive first-time setup wizard.

Writes config to ~/.outreach_agent/ so Outreach Agent works from any directory once
installed."""
from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt

console = Console()


# Example content embedded so it works after a pip/pipx install, where the
# repo's .example files may not be on disk.
ENV_TEMPLATE = """# Outreach Agent — config (managed by `outreach_agent setup`)
ANTHROPIC_API_KEY={api_key}
OUTREACH_AGENT_MODEL=claude-sonnet-4-5-20250929
OUTREACH_AGENT_DAILY_BUDGET_USD={budget}
OUTREACH_AGENT_TICK_MINUTES={tick}
OUTREACH_AGENT_BATCH_SIZE=20

# Storage (leave blank to use the default: ~/.outreach_agent/outreach_agent.db)
# OUTREACH_AGENT_DB_URL=sqlite:///./outreach_agent.db

OUTREACH_AGENT_VERIFIED_THRESHOLD=70
OUTREACH_AGENT_HIGH_CONF_THRESHOLD=85

# Optional API keys
GOOGLE_PLACES_KEY={gp_key}
GOOGLE_SAFE_BROWSING_KEY=
HIBP_KEY=

# Behavior
OUTREACH_AGENT_SMTP_PROBE_ENABLED=true
OUTREACH_AGENT_SMTP_PROBE_FROM=noreply@example.com
OUTREACH_AGENT_USER_AGENT=OutreachAgentBot/0.1
OUTREACH_AGENT_DEFAULT_REGION=US
OUTREACH_AGENT_LOG_LEVEL=INFO
"""


YAML_TEMPLATE = """# Outreach Agent defaults. Optional — CLI flags override these.

default_source: osm
default_area: "Oakland County, MI"

# Replace these with the counties / metros you actually care about.
# Built-in OSM bounding boxes: see outreach_agent/sources/osm.py (MI_COUNTIES).
# For any other area, the agent uses web_search / find_company_homepages.
areas:
  - "Oakland County, MI"

osm_categories:
  - office
  - shop
  - healthcare
  - amenity=clinic
  - amenity=dentist
  - amenity=veterinary
  - craft
  - industrial

# Examples — pick codes that match your ICP.
naics:
  - "541512"
  - "541110"
  - "541211"
  - "621210"

discover_limit: 50
enrich_batch: 20
verify_batch: 20
harvest_batch: 10
"""


def register(app: typer.Typer) -> None:
    @app.command("setup")
    def setup_cmd() -> None:
        """Interactive first-time setup: API key, area, budget, config file.

        Writes to ~/.outreach_agent/ so Outreach Agent works from any directory."""
        from outreach_agent.paths import outreach_agent_home

        home = outreach_agent_home()
        env_path = home / ".env"
        yaml_path = home / "outreach_agent.yaml"

        console.print(Panel.fit(
            f"[bold cyan]Outreach Agent setup[/]\n"
            f"Writing config to [bold]{home}[/]\n"
            "After this, `outreach_agent` works from any directory.",
            border_style="cyan",
        ))

        # Read existing values (if any) to use as defaults
        existing: dict[str, str] = {}
        if env_path.exists():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                if "=" in line and not line.strip().startswith("#"):
                    k, _, v = line.partition("=")
                    existing[k.strip()] = v.strip()

        key = Prompt.ask(
            "[bold]ANTHROPIC_API_KEY[/]",
            default=existing.get("ANTHROPIC_API_KEY", ""),
            show_default=False,
        ).strip()
        budget = Prompt.ask(
            "[bold]Daily Anthropic budget (USD)[/]",
            default=existing.get("OUTREACH_AGENT_DAILY_BUDGET_USD", "3.0"),
        ).strip()
        tick = Prompt.ask(
            "[bold]Tick interval (minutes)[/]",
            default=existing.get("OUTREACH_AGENT_TICK_MINUTES", "15"),
        ).strip()
        gp_key = Prompt.ask(
            "[dim](optional) GOOGLE_PLACES_KEY[/]",
            default=existing.get("GOOGLE_PLACES_KEY", ""),
        ).strip()

        env_path.write_text(
            ENV_TEMPLATE.format(api_key=key, budget=budget, tick=tick, gp_key=gp_key),
            encoding="utf-8",
        )
        console.print(f"[green]Saved[/] {env_path}")

        if not yaml_path.exists():
            if Confirm.ask("\nCreate outreach_agent.yaml with sample defaults?", default=True):
                yaml_path.write_text(YAML_TEMPLATE, encoding="utf-8")
                console.print(f"[green]Created[/] {yaml_path}")
                console.print(
                    f"[dim]Edit {yaml_path} to set your default area list, NAICS, etc.[/]"
                )

        # Migrate an existing local DB if found
        cwd_db = Path.cwd() / "outreach_agent.db"
        home_db = home / "outreach_agent.db"
        if cwd_db.exists() and not home_db.exists():
            if Confirm.ask(
                f"\nFound existing database at [bold]{cwd_db}[/].\n"
                f"Move it to [bold]{home_db}[/] so it's available from any directory?",
                default=True,
            ):
                cwd_db.rename(home_db)
                console.print(f"[green]Moved[/] {cwd_db} -> {home_db}")
        elif not home_db.exists():
            if Confirm.ask("\nInitialize the SQLite database now?", default=True):
                # Re-import settings/session so the new env file is picked up
                import importlib
                from outreach_agent import config as cfg_mod
                importlib.reload(cfg_mod)
                from outreach_agent.db import session as sess_mod
                importlib.reload(sess_mod)
                sess_mod.init_db()
                console.print("[green]Database initialized.[/]")

        console.print()
        console.print(Panel(
            "[bold green]Setup complete![/]\n\n"
            "From any directory, try:\n"
            "  [cyan]outreach_agent[/]                              launch the agent shell\n"
            "  [cyan]outreach_agent status[/]                       pipeline counts\n"
            "  [cyan]outreach_agent goal \"find 30 contacts in MI\"[/]\n"
            "  [cyan]outreach_agent ask \"how many contacts do I have?\"[/]\n\n"
            f"Config + data live in: [bold]{home}[/]",
            border_style="green",
        ))
