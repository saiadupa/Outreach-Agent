"""`outreach_agent schedule` — generate a Windows Task Scheduler entry that
runs `outreach_agent run` at user login.

We deliberately do NOT touch system schtasks for you — instead we generate
a `.bat` launcher + a `task.xml` you can import in Task Scheduler.
You stay in control."""
from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel

console = Console()


_BAT_TEMPLATE = r"""@echo off
REM Outreach Agent launcher — runs the autonomous agent loop
cd /d "{project_root}"
call ".venv\Scripts\activate.bat"
outreach_agent run
"""

_TASK_XML = r"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Outreach Agent — autonomous B2B lead-generation agent</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{user}</UserId>
    </LogonTrigger>
  </Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <RestartOnFailure>
      <Interval>PT5M</Interval>
      <Count>3</Count>
    </RestartOnFailure>
  </Settings>
  <Actions>
    <Exec>
      <Command>{bat_path}</Command>
      <WorkingDirectory>{project_root}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def register(app: typer.Typer) -> None:
    @app.command("schedule")
    def schedule_cmd(
        write: bool = typer.Option(
            False, "--write/--print",
            help="Write the .bat + task.xml files to disk (default: print to screen).",
        ),
    ) -> None:
        """Generate a Task Scheduler entry to run Outreach Agent at logon."""
        from outreach_agent.config import settings
        import getpass
        import os

        project_root = str(settings.project_root.resolve())
        bat_path = settings.project_root / "scripts" / "outreach_agent-run.bat"
        xml_path = settings.project_root / "scripts" / "outreach_agent-task.xml"
        user = f"{os.environ.get('USERDOMAIN') or os.environ.get('COMPUTERNAME')}\\{getpass.getuser()}"

        bat_text = _BAT_TEMPLATE.format(project_root=project_root)
        xml_text = _TASK_XML.format(
            project_root=project_root,
            bat_path=str(bat_path),
            user=user,
        )

        if write:
            bat_path.parent.mkdir(parents=True, exist_ok=True)
            bat_path.write_text(bat_text, encoding="utf-8")
            xml_path.write_text(xml_text, encoding="utf-16")
            console.print(f"[green]Wrote[/] {bat_path}")
            console.print(f"[green]Wrote[/] {xml_path}")
            console.print()
            console.print(Markdown(
                f"## Install in Task Scheduler\n"
                f"1. Press **Win+R**, run `taskschd.msc`\n"
                f"2. Right-click *Task Scheduler Library* → **Import Task…**\n"
                f"3. Select `{xml_path}`\n"
                f"4. Click OK. It will run on every login.\n\n"
                f"To run it right now without rebooting: `{bat_path}`"
            ))
        else:
            console.print(Panel(bat_text, title=f"[cyan]{bat_path.name}[/]",
                                border_style="cyan"))
            console.print(Panel(xml_text, title=f"[cyan]{xml_path.name}[/]",
                                border_style="cyan"))
            console.print("[dim]Re-run with --write to save these files.[/]")
