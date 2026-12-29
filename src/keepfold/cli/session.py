"""The `session` group: close the sessions that have no close event. `sweep` closes those whose
server has exited or that idled 2 hours (the AI apps' hooks call it); `close` closes every one.
"""

import typer

from keepfold import i18n
from keepfold.cli.common import VaultOpt, cli_command, open_vault

session_app = typer.Typer(no_args_is_help=True, help="Close orphan sessions.")


def _closed(ids: list[str]) -> None:
    for sid in ids:
        typer.echo(f"closed {sid}")
    if not ids:
        typer.echo(i18n.t("No orphan sessions to close."))


@session_app.command("sweep")
@cli_command
def session_sweep(vault: VaultOpt = None) -> None:
    """Close sessions whose server has exited or that have idled 2 hours.

    Only sessions with no close event."""
    from keepfold import remote
    from keepfold import session as session_mod

    if vault is None and remote.joined():
        return  # the server closes its own sessions (its brain, and its own sweep)
    _closed(session_mod.sweep(open_vault(vault, upgrade=False)))


@session_app.command("close")
@cli_command
def session_close(vault: VaultOpt = None) -> None:
    """Close every session with no close event now, whatever its age."""
    from keepfold import session as session_mod

    _closed(session_mod.sweep(open_vault(vault), force=True))
