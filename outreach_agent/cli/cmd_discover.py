"""`outreach_agent discover` — pull companies from a source."""
from __future__ import annotations

import typer
from rich.console import Console

console = Console()


def register(app: typer.Typer) -> None:
    @app.command("discover")
    def discover_cmd(
        source: str = typer.Option(
            "auto", "--source",
            help="auto (default — tries all sources) | osm | google_places | mi_lara | duckduckgo",
        ),
        area: str = typer.Option(..., "--area", help="Area name, e.g. 'Oakland County, MI'"),
        naics: str = typer.Option("", "--naics", help="Comma-separated NAICS codes (best-effort)"),
        categories: str = typer.Option("", "--categories", help="Comma-separated OSM categories"),
        limit: int = typer.Option(100, "--limit", help="Max companies to pull"),
    ) -> None:
        """Discover companies. With --source=auto (default), tries OSM →
        Google Places → DuckDuckGo until one returns real results, so
        Overpass timeouts and search throttles don't break the run."""
        from outreach_agent.sources.dispatch import run_source

        naics_list = [n.strip() for n in naics.split(",") if n.strip()]
        cat_list = [c.strip() for c in categories.split(",") if c.strip()]

        console.print(f"[cyan]Discovering via [bold]{source}[/]: {area!r} (limit={limit})")
        result = run_source(
            source, area=area, naics=naics_list, categories=cat_list, limit=limit
        )
        console.print(
            f"[green]✓ inserted={result.inserted}  updated={result.updated}  "
            f"skipped={result.skipped}  errors={result.errors}[/]"
        )
