"""`keepfold night schedule on|off|status`: the night pass run by the operating system's
scheduler (keepfold.night.schedule), so it runs with the app closed. Opt-in; `off` removes it."""

from __future__ import annotations

from typing import Annotated

import typer

from keepfold.cli.common import JsonOpt, VaultOpt, cli_command, echo_json, open_vault

schedule_app = typer.Typer(
    no_args_is_help=True,
    help="Run the night passes from the operating system's scheduler, with the app closed.\n\n"
    "Off until you turn it on; `off` removes everything it added.",
)


@schedule_app.command("on")
@cli_command
def schedule_on(
    at: Annotated[str, typer.Option("--at", help="Local time of day, 24-hour HH:MM.")] = "03:00",
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Show what would be written and run; change nothing.")
    ] = False,
    vault: VaultOpt = None,
) -> None:
    """Run every night pass once a day at --at, headless, as you (no admin rights).

    Task Scheduler on Windows, a LaunchAgent on macOS, a systemd user timer or cron on Linux."""
    from keepfold.night import schedule

    root = open_vault(vault).root
    try:
        if dry_run:
            typer.echo(schedule.shown(root, at))
            return
        schedule.enable(root, at)
    except (ValueError, OSError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1) from None
    typer.echo(f"The night passes are scheduled daily at {at}.")


@schedule_app.command("off")
@cli_command
def schedule_off() -> None:
    """Remove the scheduled run: the task, timer or cron line and every file it made."""
    from keepfold.night import schedule

    schedule.disable()
    typer.echo("The scheduled night run is off.")


@schedule_app.command("status")
@cli_command
def schedule_status(json_out: JsonOpt = False) -> None:
    """Say whether the operating system's scheduler runs the night passes."""
    from keepfold.night import schedule

    found = schedule.status()
    if json_out:
        echo_json(found)
        return
    typer.echo(f"Scheduled night run: {'on' if found['on'] else 'off'} ({found['kind']}).")
