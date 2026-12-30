"""`keepfold app`: open the Keepfold app in the browser, or in its window when it has one.

The server listens on 127.0.0.1 only and stops after 30 minutes idle.
"""

import sys
from typing import Annotated

import typer

from keepfold import (
    taint,
)
from keepfold.cli.common import JsonOpt, VaultOpt, _needs_terminal, echo_json


def app_cmd(
    vault: VaultOpt = None,
    no_open: Annotated[bool, typer.Option("--no-open", help="Print the link only.")] = False,
    port: Annotated[
        int, typer.Option(help="Port on 127.0.0.1 (0: 47615 if free, else any free one).")
    ] = 0,
    window: Annotated[
        bool,
        typer.Option(
            "--window",
            help="Its own window and a tray icon (Windows), as the Start menu's "
            "Keepfold opens it; runs until Quit in the tray."
            if sys.platform == "win32"
            else "Its own window and a tray icon, as the Keepfold app opens it; runs until Quit "
            "in the tray.",
        ),
    ] = False,
    safe: Annotated[
        bool,
        typer.Option(
            "--safe",
            help="Read-only: no background work, no brain, no changes to your "
            "notes. Backup and export still work.",
        ),
    ] = False,
    *,
    read: Annotated[
        str, typer.Option("--read", hidden=True, help="Open this page id (the shell's search).")
    ] = "",
    exit_with_stdin: Annotated[
        bool, typer.Option("--exit-with-stdin", hidden=True, help="Stop when stdin closes.")
    ] = False,
) -> None:
    """Open the Keepfold app in your browser.

    Set up Keepfold, connect AI apps and the local model, and manage browsing and your vault from
    it. Runs on 127.0.0.1 only and stops after 30 minutes idle."""
    from keepfold import remote_guard
    from keepfold.app import server

    remote_guard.enforce(vault or taint._vault_root())  # over SSH (a tunnel): encrypted disk only
    if window and not safe:
        from keepfold.app import desktop

        desktop.run(vault or taint._vault_root(), hidden=no_open, port=port, echo=typer.echo)
        return
    server.run(
        vault or taint._vault_root(),
        open_browser=not no_open,
        port=port,
        echo=typer.echo,
        safe=safe,
        exit_with_stdin=exit_with_stdin,
        page=read,
    )


def tui_data_cmd(vault: VaultOpt = None, as_json: JsonOpt = False) -> None:
    """Print the facts of the shell's Home page as one JSON document (hidden).

    What a joined computer's shell asks the hub for, in one ssh call. Read-only. Exit 3 when no
    vault is set up, as `keepfold status`."""
    del as_json  # the output is always JSON; the flag keeps the call shaped like `status --json`
    from datetime import UTC, datetime

    from keepfold.tui import data
    from keepfold.vault import VaultError, vault_dir

    try:
        root = vault_dir(vault)
    except VaultError as e:
        typer.echo(f"{e} Run `keepfold app` or `keepfold setup` first.", err=True)
        raise typer.Exit(3) from None
    echo_json(data.home(root, datetime.now(UTC)))


def shell_cmd(
    no_motion: Annotated[
        bool, typer.Option("--no-motion", help="Static logo and boot log: no animation.")
    ] = False,
) -> None:
    """Open the Keepfold shell: search, study and settings in the terminal.

    It needs a real terminal. Bare `keepfold` opens it too, unless `shell.open: help` is set in
    the config or `KEEPFOLD_NO_SHELL=1` is in the environment."""
    from keepfold.tui import app as tui_app

    _needs_terminal(None, soft=False)  # exit 2 with the ssh -t hint when there is no terminal
    raise SystemExit(tui_app.main(force=True, no_motion=no_motion))
