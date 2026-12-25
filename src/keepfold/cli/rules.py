"""The `rules` group: what Keepfold adds to AI apps' rules files beyond Connect's global block.

`scoped` writes the block into one project's path-scoped rule files (Cursor, VS Code Copilot,
Claude Code), a dry run until `--apply`; `lessons` puts the lessons you confirmed into every
connected app's block (`rules.lessons` in the config)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from keepfold import taint
from keepfold.cli.common import VaultOpt, cli_command, open_vault

rules_app = typer.Typer(
    no_args_is_help=True,
    help="Rules files in AI apps: per-project scoped files and your confirmed lessons.",
)
scoped_app = typer.Typer(
    no_args_is_help=True,
    help="Path-scoped rule files for one project (Cursor, VS Code Copilot, Claude Code).\n\n"
    "Shows what would change; nothing is written without --apply. Only Keepfold's marked "
    "block is touched, never a line you wrote.",
)
lessons_app = typer.Typer(
    no_args_is_help=True, help="Put the lessons you confirmed into the apps' rules block."
)
rules_app.add_typer(scoped_app, name="scoped")
rules_app.add_typer(lessons_app, name="lessons")

ProjectOpt = Annotated[Path, typer.Option("--project", help="The project folder.")]
ClientOpt = Annotated[
    list[str] | None,
    typer.Option("--client", help="cursor, vscode or claude-code; repeat. Default: all three."),
]
ApplyOpt = Annotated[bool, typer.Option("--apply", help="Write it; without this, only show.")]


def _show(rows: list[dict], applied: bool) -> None:
    if not rows:
        typer.echo("Nothing to change.")
    for r in rows:
        typer.echo(f"{r['change']}: {r['file']}")
    if rows and not applied:
        typer.echo("Dry run: nothing written. Add --apply to do it.")


def _change(project, glob, clients, add, *, apply, vault) -> None:
    from keepfold import clients as keepfold_clients
    from keepfold.ai_apps import scoped

    base = (
        keepfold_clients.server_entry(keepfold_clients.mcp_command(), open_vault(vault).root)
        if add
        else None
    )
    try:
        rows = scoped.change(
            project, clients or list(scoped.CLIENTS), glob, add, base, dry_run=not apply
        )
    except (ValueError, OSError) as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(1) from None
    _show(rows, apply)


@scoped_app.command("on")
@cli_command
def scoped_on(
    project: ProjectOpt,
    glob: Annotated[str, typer.Option("--glob", help='Files it applies to, e.g. "src/**/*.py".')],
    client: ClientOpt = None,
    apply: ApplyOpt = False,
    vault: VaultOpt = None,
) -> None:
    """Add the Keepfold block to a project's scoped rule files (--glob: which)."""
    _change(project, glob, client, True, apply=apply, vault=vault)


@scoped_app.command("off")
@cli_command
def scoped_off(project: ProjectOpt, client: ClientOpt = None, apply: ApplyOpt = False) -> None:
    """Take the Keepfold block out of the project's scoped rule files (undo of `on`)."""
    _change(project, "", client, False, apply=apply, vault=None)


def _set_lessons(on: bool) -> None:
    taint.write_config(
        lambda cfg: {
            "rules": {**(cfg["rules"] if isinstance(cfg.get("rules"), dict) else {}), "lessons": on}
        }
    )


def _refresh(vault) -> int:
    """Rewrite the block in the rules files that hold one; how many files changed."""
    from keepfold import ai_apps, clients

    base = clients.server_entry(clients.mcp_command(), open_vault(vault).root)
    return len(ai_apps.refresh_rules(base))


@lessons_app.command("on")
@cli_command
def lessons_on(vault: VaultOpt = None) -> None:
    """Add up to five lessons you confirmed to every connected app's rules block."""
    _set_lessons(True)
    typer.echo(f"Lessons in rules blocks: on ({_refresh(vault)} files updated).")


@lessons_app.command("off")
@cli_command
def lessons_off(vault: VaultOpt = None) -> None:
    """Take the lessons out of the rules blocks again."""
    _set_lessons(False)
    typer.echo(f"Lessons in rules blocks: off ({_refresh(vault)} files updated).")


@lessons_app.command("status")
@cli_command
def lessons_status() -> None:
    """Say whether the lessons go into the rules blocks."""
    from keepfold import flags

    typer.echo(f"Lessons in rules blocks: {'on' if flags.rules_lessons() else 'off'}.")
