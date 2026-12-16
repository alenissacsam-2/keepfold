"""The root Typer app: its name, help text and the `--version` flag.

Every command module attaches its commands to `app`, directly or through a sub-app that
`keepfold.cli` adds in order. This module imports no command module.
"""

from __future__ import annotations

from importlib.metadata import version

import typer

from keepfold import (
    taint,
)

EPILOG = (
    "About you: claims [--unasked|--summary], voice, export context · "
    "Study: today, brief, reflect, recall, log, eval · "
    "Import: import [--dry-run|--private], import-chats, watch, digest · "
    "Chats: chats, harvest status, safety-net, fact-harvest · "
    "Vault: lint, relink, concept duplicates, topics, replay, undo, backup, restore · "
    "Setup: app, setup [--print-mcp-config], init, doctor, model download, exclude"
)


# typer 0.29 prints <bool> after every flag, --help too; a flag takes no value, so show none
_display_type = typer.core.TyperOption.display_type_rich


typer.core.TyperOption.display_type_rich = lambda self, ctx: (
    None if self.is_flag else _display_type(self, ctx)
)


app = typer.Typer(no_args_is_help=True, epilog=EPILOG)


def _version(value: bool) -> None:
    if value:
        typer.echo(f"keepfold {version('keepfold')}")
        raise typer.Exit()


@app.callback()
def main(
    _v: bool = typer.Option(False, "--version", callback=_version, is_eager=True),
) -> None:
    """Keepfold, your local second brain. New here? Run `keepfold app`."""
    taint.utf8_stdio()
