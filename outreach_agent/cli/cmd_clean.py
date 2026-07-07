"""`outreach_agent clean` — remove stale / bogus contacts and optionally
re-harvest with the current pipeline logic."""
from __future__ import annotations

import typer
from rich.console import Console
from rich.prompt import Confirm

console = Console()


def register(app: typer.Typer) -> None:
    clean_app = typer.Typer(help="Clean stale data from the database.")
    app.add_typer(clean_app, name="clean")

    @clean_app.command("contacts")
    def clean_contacts(
        unverified: bool = typer.Option(False, "--unverified",
            help="Delete contacts where verified=False."),
        catchall_generated: bool = typer.Option(False, "--catchall-generated",
            help="Delete contacts whose email was pattern-generated AND on a catch-all domain."),
        all_: bool = typer.Option(False, "--all",
            help="Delete ALL contacts (DANGEROUS — used before re-harvest)."),
        yes: bool = typer.Option(False, "--yes", "-y",
            help="Skip confirmation prompt."),
    ) -> None:
        """Remove contacts matching the given criteria."""
        from outreach_agent.db import models
        from outreach_agent.db.session import session_scope

        if not (unverified or catchall_generated or all_):
            console.print("[yellow]Pick a filter: --unverified | --catchall-generated | --all[/]")
            raise typer.Exit(1)

        with session_scope() as s:
            q = s.query(models.Contact)
            if all_:
                pass  # delete all
            elif unverified:
                q = q.filter(models.Contact.verified.is_(False))
            elif catchall_generated:
                q = q.filter(
                    models.Contact.email_is_catchall.is_(True),
                    models.Contact.email_pattern.isnot(None),
                )
            n = q.count()
            if n == 0:
                console.print("[green]Nothing matches.[/]")
                return
            if not yes:
                if not Confirm.ask(f"Delete {n} contact(s)?", default=False):
                    console.print("[yellow]Aborted.[/]")
                    return
            for ct in q.all():
                s.delete(ct)
            console.print(f"[green]Deleted {n} contact(s).[/]")

    @clean_app.command("rejected")
    def clean_rejected(
        yes: bool = typer.Option(False, "--yes", "-y"),
    ) -> None:
        """Delete all companies with status='rejected' and their attachments."""
        from outreach_agent.db import models
        from outreach_agent.db.session import session_scope

        with session_scope() as s:
            q = s.query(models.Company).filter_by(status="rejected")
            n = q.count()
            if n == 0:
                console.print("[green]No rejected companies.[/]")
                return
            if not yes and not Confirm.ask(f"Delete {n} rejected company(ies)?", default=False):
                return
            for c in q.all():
                s.delete(c)
            console.print(f"[green]Deleted {n} company(ies).[/]")

    @clean_app.command("reharvest")
    def reharvest(
        yes: bool = typer.Option(False, "--yes", "-y"),
    ) -> None:
        """Delete every existing contact and rewind 'harvested' companies back
        to 'verified' so the next `outreach_agent harvest --pending` re-runs the
        (now-fixed) harvest pipeline against them."""
        from outreach_agent.db import models
        from outreach_agent.db.session import session_scope

        with session_scope() as s:
            contact_n = s.query(models.Contact).count()
            harvested_n = s.query(models.Company).filter_by(status="harvested").count()

        console.print(
            f"This will:\n"
            f"  - delete [bold]{contact_n}[/] contact(s)\n"
            f"  - reset [bold]{harvested_n}[/] company(ies) from 'harvested' back to 'verified'\n"
            f"You can then run [cyan]outreach_agent harvest --pending[/] to re-harvest with the current code."
        )
        if not yes and not Confirm.ask("Continue?", default=False):
            return

        with session_scope() as s:
            for ct in s.query(models.Contact).all():
                s.delete(ct)
            for dk in s.query(models.DedupKey).filter(
                models.DedupKey.kind.in_(["email", "phone"])
            ).all():
                s.delete(dk)
            for c in s.query(models.Company).filter_by(status="harvested").all():
                c.status = "verified"

        console.print(f"[green]Done. Now run: [cyan]outreach_agent harvest --pending[/][/]")
