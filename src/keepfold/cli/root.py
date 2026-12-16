"""The root Typer app: its name, help text and the `--version` flag.

Every command module attaches its commands to `app`, directly or through a sub-app that
`keepfold.cli` adds in order. This module imports no command module.
"""

from __future__ import annotations

import typer
import typer.core
import typer.main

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


def mount_plugins(target: typer.Typer) -> None:
    """Each installed `keepfold.cli` entry point that is a Typer becomes a sub-app (the business
    package's `keepfold business ...`); with none installed nothing changes."""
    from keepfold import seams

    for name, sub in seams.plugins("keepfold.cli"):
        if isinstance(sub, typer.Typer):
            target.add_typer(sub, name=name)


class RootGroup(typer.core.TyperGroup):
    """The `keepfold` command group. Plugin sub-apps join it on the first help, completion or
    lookup of a name it lacks: finding them reads every installed package's metadata (0.1 s),
    which `keepfold today` and the like never need."""

    _plugins_loaded = False

    def _load_plugins(self) -> None:
        if self._plugins_loaded:
            return
        self._plugins_loaded = True
        found = typer.Typer()
        mount_plugins(found)
        for info in found.registered_groups:
            command = typer.main.get_command(info.typer_instance)
            command.name = info.name
            self.add_command(command)

    def list_commands(self, ctx):
        self._load_plugins()
        return super().list_commands(ctx)

    def get_command(self, ctx, cmd_name):
        if (command := super().get_command(ctx, cmd_name)) is None:
            self._load_plugins()
            command = super().get_command(ctx, cmd_name)
        return command


app = typer.Typer(cls=RootGroup, no_args_is_help=True, epilog=EPILOG)


def _version(value: bool) -> None:
    if value:
        from importlib.metadata import version

        typer.echo(f"keepfold {version('keepfold')}")
        raise typer.Exit()


@app.callback()
def main(
    _v: bool = typer.Option(False, "--version", callback=_version, is_eager=True),
) -> None:
    """Keepfold, your local second brain. New here? Run `keepfold app`."""
    taint.utf8_stdio()
