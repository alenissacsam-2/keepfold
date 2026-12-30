"""The root Typer app: its name, help text and the `--version` flag.

Every command module attaches its commands to `app`, directly or through a sub-app that
`keepfold.cli` adds in order. This module imports no command module.
"""

import typer
import typer.core
import typer.main

from keepfold import taint

EPILOG = (
    "Run `keepfold COMMAND --help` for one command's options and examples.\n\n"
    "Environment: KEEPFOLD_VAULT is the notes folder to use; KEEPFOLD_HOME is the folder "
    "Keepfold keeps its own files in instead of ~/.keepfold (a sandbox: settings, backups, "
    "logs, models)."
)

# The panels of `keepfold --help`, in order, with each panel's commands in order. A command or
# group of the root that is not here (a plugin's, a hidden one) is left out of every panel.
PANELS = {
    "Start here": (
        "app",
        "shell",
        "setup",
        "remote",
        "init",
        "demo",
        "doctor",
        "status",
        "migrate",
        "uninstall",
    ),
    "Every day": ("today", "brief", "ask", "recall", "reflect", "cram", "pack", "dashboard"),
    "Bring things in": (
        "import",
        "import-chats",
        "import-clients",
        "clip",
        "syllabus",
        "digest",
        "fact-harvest",
        "safety-net",
        "watch",
        "voice",
        "browse",
        "pocket",
    ),
    "About you and privacy": (
        "claims",
        "then",
        "interview",
        "correct",
        "forget",
        "verify-forgotten",
        "verify-proof",
        "retire-key",
        "access",
        "kill",
        "exclude",
        "guard",
        "trust",
        "export",
    ),
    "History and backups": (
        "history",
        "undo",
        "void",
        "replay",
        "restore",
        "backup",
        "sync",
        "devices",
        "bot",
    ),
    "Learning": (
        "log",
        "lessons",
        "concept",
        "catalog",
        "topics",
        "paths",
        "sheet",
        "study",
        "session",
    ),
    "Search and models": (
        "model",
        "index",
        "llm",
        "chats",
        "night",
        "routines",
        "harvest",
        "sample",
    ),
    "For AI apps": (
        "mcp",
        "brain",
        "agent-text",
        "business",
        "vault",
        "toolkit",
        "statusline",
        "rules",
    ),
    "Checks": ("lint", "relink", "rollups", "eval", "chat", "verify", "version"),
}
_ORDER = {
    name: (rank, i) for rank, names in enumerate(PANELS.values()) for i, name in enumerate(names)
}


def examples(*commands: str) -> str:
    """A command's epilog: each example on its own line (typer joins single line breaks)."""
    return "Examples:\n\n" + "\n\n".join(f"  {command}" for command in commands)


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
    """The `keepfold` command group: its commands list under the PANELS, in their order.

    Plugin sub-apps join it on the first help, completion or lookup of a name it lacks: finding
    them reads every installed package's metadata (0.1 s), which `keepfold today` and the like
    never need."""

    _plugins_loaded = False

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        for name, command in self.commands.items():
            self._place(name, command)

    @staticmethod
    def _place(name: str, command) -> None:
        if name in _ORDER:
            command.rich_help_panel = tuple(PANELS)[_ORDER[name][0]]

    def _load_plugins(self) -> None:
        if self._plugins_loaded:
            return
        self._plugins_loaded = True
        found = typer.Typer(add_completion=False)  # the root's completion options are enough
        mount_plugins(found)
        if not found.registered_groups:  # typer refuses to build an empty group
            return
        for name, command in typer.main.get_command(found).commands.items():
            self._place(name, command)
            self.add_command(command)

    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except KeyboardInterrupt:  # typer would end it silently; the entry's one message instead
            from keepfold.entry import stopped

            stopped()

    def list_commands(self, ctx):
        self._load_plugins()
        return sorted(super().list_commands(ctx), key=lambda name: _ORDER.get(name, (-1, 0)))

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
    _v: bool = typer.Option(
        False, "--version", callback=_version, is_eager=True, help="Print the version and exit."
    ),
) -> None:
    """Keepfold, your local second brain. New here? Run `keepfold app`."""
    taint.utf8_stdio()
