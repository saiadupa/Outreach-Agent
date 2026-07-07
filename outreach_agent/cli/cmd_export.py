"""`outreach_agent export` — export verified contacts to CSV/JSONL."""
from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path

import typer
from rich.console import Console

from outreach_agent.paths import out_dir

console = Console()


def register(app: typer.Typer) -> None:
    @app.command("export")
    def export_cmd(
        fmt: str = typer.Option("csv", "--format", "-f", help="csv | jsonl"),
        min_confidence: int = typer.Option(70, "--min-confidence"),
        only_verified: bool = typer.Option(True, "--only-verified/--all"),
        out: Path = typer.Option(None, "--out", help="Output path; defaults to ~/.outreach_agent/out/"),
    ) -> None:
        """Export contacts to a file."""
        from outreach_agent.db.session import session_scope
        from outreach_agent.db import models

        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        if out is None:
            out = out_dir() / f"outreach_agent-{timestamp}.{fmt}"

        with session_scope() as s:
            q = s.query(models.Contact).filter(
                models.Contact.confidence_score >= min_confidence
            )
            if only_verified:
                q = q.filter(models.Contact.verified.is_(True))
            rows = q.all()

            if fmt == "csv":
                with out.open("w", newline="", encoding="utf-8") as f:
                    w = csv.writer(f)
                    w.writerow([
                        "id", "company_id", "company_name", "company_domain",
                        "full_name", "title", "email", "email_status",
                        "phone_e164", "linkedin_url", "confidence", "verified",
                        "source",
                    ])
                    for r in rows:
                        comp = r.company
                        w.writerow([
                            r.id, r.company_id,
                            comp.name if comp else "", comp.domain if comp else "",
                            r.full_name, r.title, r.email, r.email_status,
                            r.phone_e164, r.linkedin_url,
                            r.confidence_score, r.verified, r.source,
                        ])
            elif fmt == "jsonl":
                with out.open("w", encoding="utf-8") as f:
                    for r in rows:
                        comp = r.company
                        f.write(json.dumps({
                            "id": r.id,
                            "company": {
                                "id": r.company_id,
                                "name": comp.name if comp else None,
                                "domain": comp.domain if comp else None,
                            },
                            "full_name": r.full_name,
                            "title": r.title,
                            "email": r.email,
                            "email_status": r.email_status,
                            "phone_e164": r.phone_e164,
                            "linkedin_url": r.linkedin_url,
                            "confidence_score": r.confidence_score,
                            "verified": r.verified,
                            "source": r.source,
                        }, default=str) + "\n")
            else:
                console.print(f"[red]Unknown format: {fmt}[/]")
                raise typer.Exit(1)

        console.print(f"[green]✓ exported {len(rows)} contact(s) -> {out}[/]")
