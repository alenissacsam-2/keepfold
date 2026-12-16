"""TODO docstring for session."""

from __future__ import annotations

import typer

from keepfold import session as session_mod
from keepfold.cli.common import VaultOpt, _errors, _vault

session_app = typer.Typer(no_args_is_help=True, help="Close orphan sessions.")


# ---- session, hook --------------------------------------------------------------


def _closed(ids: list[str]) -> None:
    for sid in ids:
        typer.echo(f"closed {sid}")
    if not ids:
        typer.echo("No orphan sessions to close.")


@session_app.command("sweep")
@_errors
def session_sweep(vault: VaultOpt = None) -> None:
    """Close sessions with no close event whose server has exited or that have idled 2 h."""
    _closed(session_mod.sweep(_vault(vault, upgrade=False)))


@session_app.command("close")
@_errors
def session_close(vault: VaultOpt = None) -> None:
    """Close every session with no close event now, whatever its age."""
    _closed(session_mod.sweep(_vault(vault), force=True))
