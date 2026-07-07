"""`outreach_agent inspect` — drill into a company or contact."""
from __future__ import annotations

import json

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

console = Console()


def register(app: typer.Typer) -> None:
    inspect_app = typer.Typer(help="Drill into a record")
    app.add_typer(inspect_app, name="inspect")

    @inspect_app.command("company")
    def inspect_company(company_id: int) -> None:
        from outreach_agent.db.session import session_scope
        from outreach_agent.db import models

        with session_scope() as s:
            c = s.get(models.Company, company_id)
            if not c:
                console.print(f"[red]No company {company_id}[/]")
                raise typer.Exit(1)

            console.print(Panel.fit(
                f"[bold]{c.name}[/]\ndomain: {c.domain}\nstatus: {c.status}\n"
                f"location: {c.city}, {c.state}\nphone: {c.phone_main}\n"
                f"NAICS: {c.naics} ({c.naics_text})",
                title=f"Company #{c.id}",
            ))

            t = Table(title="Verifications")
            t.add_column("Stage")
            t.add_column("Passed")
            t.add_column("Score", justify="right")
            t.add_column("When")
            for v in c.verifications:
                t.add_row(v.stage, str(v.passed), str(v.score or "-"), str(v.verified_at))
            console.print(t)

            ct = Table(title="Contacts")
            ct.add_column("ID", justify="right")
            ct.add_column("Name")
            ct.add_column("Title")
            ct.add_column("Email")
            ct.add_column("Phone")
            ct.add_column("Conf", justify="right")
            ct.add_column("Verified")
            for ct_row in c.contacts:
                ct.add_row(
                    str(ct_row.id),
                    ct_row.full_name or "",
                    ct_row.title or "",
                    ct_row.email or "",
                    ct_row.phone_e164 or "",
                    str(ct_row.confidence_score or 0),
                    str(ct_row.verified),
                )
            console.print(ct)

    @inspect_app.command("contact")
    def inspect_contact(contact_id: int) -> None:
        from outreach_agent.db.session import session_scope
        from outreach_agent.db import models

        with session_scope() as s:
            ct = s.get(models.Contact, contact_id)
            if not ct:
                console.print(f"[red]No contact {contact_id}[/]")
                raise typer.Exit(1)
            payload = {
                "id": ct.id,
                "company_id": ct.company_id,
                "name": ct.full_name,
                "title": ct.title,
                "email": ct.email,
                "email_status": ct.email_status,
                "email_is_catchall": ct.email_is_catchall,
                "email_is_role": ct.email_is_role,
                "phone_e164": ct.phone_e164,
                "phone_line_type": ct.phone_line_type,
                "linkedin_url": ct.linkedin_url,
                "confidence_score": ct.confidence_score,
                "verified": ct.verified,
                "source": ct.source,
            }
            console.print_json(json.dumps(payload, default=str))
