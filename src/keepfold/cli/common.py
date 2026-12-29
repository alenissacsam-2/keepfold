"""What every command group shares: the `--vault` option and other option types, the vault a
command opens, and the wrapper every command carries.

`cli_command` prints a VaultError as one line on stderr and exits 1, and after a successful
command commits the vault files it wrote. `open_vault` is the one way a command gets its vault;
it runs the vault format upgrade first. Command modules import from here; this module imports
no command module.
"""

import functools
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from keepfold import i18n, taint

if TYPE_CHECKING:
    from keepfold.vault import Vault

VaultOpt = Annotated[
    Path | None,
    typer.Option(
        "--vault",
        envvar="KEEPFOLD_VAULT",
        help="Vault path; else KEEPFOLD_VAULT, else ~/.keepfold/config.yaml.",
    ),
]


def config_path() -> Path:
    return Path.home() / ".keepfold" / "config.yaml"


def write_config(**keys) -> Path:
    """Set `keys` in ~/.keepfold/config.yaml, keeping its other keys (exclude)."""
    return taint.write_config(keys)


def upgrade_vault_format(v: Vault) -> None:
    """A CLI command runs the vault format migrations in the foreground, progress on
    stderr. Not in a source checkout (a dev run never upgrades a real vault; `keepfold migrate`
    does it there) and not while stamps are off (tests)."""
    from keepfold import migrate as migrate_mod
    from keepfold import migrations, vault_format

    if vault_format.AUTO_STAMP and not migrate_mod.source_checkout():
        migrations.ensure(v, say=lambda line: typer.echo(line, err=True))


def open_vault(path: Path | Vault | None, upgrade: bool = True) -> Vault:
    """The command's vault; `upgrade` False for the commands that never migrate (the hooks'
    `session sweep` and `doctor`; `mcp`'s server does it in a thread)."""
    from keepfold.vault import Vault, vault_dir

    if isinstance(path, Vault):  # undo reruns commands on its locked Vault (the lock is per Vault)
        return path
    _opened.append(Vault(vault_dir(path)))
    if upgrade:
        upgrade_vault_format(_opened[-1])
    return _opened[-1]


def open_vault_if_set(path: Path | None) -> Vault | None:
    """The vault whose tombstone a chat-export import checks; none when no vault is set
    (the export folder does not need one)."""
    from keepfold.vault import VaultError

    try:
        return open_vault(path, upgrade=False)
    except VaultError:
        return None


def apply_synced_forgets(v: Vault | None) -> None:
    """Before a command that imports or digests, a forget another device synced in is
    applied to this vault's files, as the app's periodic pass would (never raises)."""
    if v is not None:
        from keepfold import forget

        forget.sweep_synced(v)


def refuse_if_excluded(action: str) -> None:
    """Commands that print me/ text refuse inside an `exclude:` folder, as the server does:
    an agent there could otherwise read the user's lines through Bash."""
    from keepfold.vault import VaultError

    if folder := taint.excluded(*taint.session_dirs()):
        raise VaultError("invalid_argument", f"{folder} is excluded; refusing to {action}.")


_opened: list[Vault] = []  # the vaults this command opened; cli_command commits what it wrote


_depth = 0  # undo reruns replay and today; only the outermost command commits


def _commit_cli(name: str) -> None:
    """`keepfold: cli <name>` commit of the files this command wrote (none: no commit). Other
    uncommitted changes stay for the next session close's `other changes` commit."""
    from keepfold import session as session_mod

    for v in dict.fromkeys(_opened):
        if v.writes:
            session_mod._commit(v, f"keepfold: cli {name}", v.wrote_since(0))


# The exit code of each VaultError code (documented in docs/GUIDE.md); any other code exits 1.
# 2 is click's usage code, 3 is "not set up", 75 is EX_TEMPFAIL: a script may retry.
# (`mcp` is left at 1: it is a server an AI app starts, and entry.py's own path exits 1.)
EXIT_CODES = {
    "invalid_argument": 2,
    "not_set_up": 3,
    "vault_locked": 75,
    "busy": 75,
    "vault_upgrading": 75,
}


def cli_command(fn):
    """Print a VaultError as one line on stderr and exit with its code (EXIT_CODES, else 1),
    instead of a traceback. On success, commit the vault files the command wrote (not for `mcp`:
    its sessions commit)."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        global _depth
        if _depth == 0:
            _opened.clear()
        _depth += 1
        try:
            out = fn(*args, **kwargs)
        except Exception as e:
            # a VaultError needs keepfold.vault, which a command that raised one has loaded
            vault = sys.modules.get("keepfold.vault")
            if vault is None or not isinstance(e, vault.VaultError):
                raise
            line = i18n.t("error ({code}): {message}", code=e.code, message=i18n.same(str(e)))
            typer.echo(line, err=True)
            # `mcp` keeps 1: entry.py's console path (no CLI import) exits 1, and the two agree
            raise typer.Exit(1 if fn.__name__ == "mcp" else EXIT_CODES.get(e.code, 1)) from None
        finally:
            _depth -= 1
        if _depth == 0 and fn.__name__ not in ("mcp", "brain"):
            _commit_cli(fn.__name__.removesuffix("_cmd").replace("_", " "))  # "log taught"
        return out

    return wrapper


JsonOpt = Annotated[bool, typer.Option("--json", help="Print one JSON document instead of text.")]


def echo_json(data) -> None:
    """The one JSON document a `--json` command prints on stdout; its warnings go to stderr."""
    typer.echo(json.dumps(data, indent=1))


# Annotated with real defaults: the app calls `backup(vault=...)` in-process, where an old-style
# `= typer.Option(False)` default is an OptionInfo object, which is truthy: the app's Backup
# button once wrote --no-private zips.
NoPrivate = Annotated[
    bool,
    typer.Option(
        "--no-private",
        help=(
            "Leave out private pages, pages under a private subject, their raw sources, "
            "browse/private, the browse store and .git (its history holds private pages)."
        ),
    ),
]


WithChats = Annotated[
    bool,
    typer.Option(
        "--with-chats",
        help=(
            "Also zip your local Chat history (.keepfold/browse/chat). Off by default; "
            "refused with --no-private. Restore puts it back only if you say yes."
        ),
    ),
]


PassStdin = Annotated[
    bool,
    typer.Option(
        "--passphrase-stdin",
        help=(
            "Read the passphrase from one line of standard input (for scripts); never from an "
            "argument or an environment variable."
        ),
    ),
]


def is_terminal() -> bool:
    """stdin and stdout are both a real terminal (E3: a pipe or an AI app's runner is not; nor
    is NUL, which Windows calls a tty, so stdin must also be a console)."""
    try:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            return False
        if os.name != "nt":
            return True
        import ctypes
        import msvcrt

        return bool(
            ctypes.windll.kernel32.GetConsoleMode(
                msvcrt.get_osfhandle(sys.stdin.fileno()), ctypes.byref(ctypes.c_ulong())
            )
        )
    except AttributeError, ValueError, OSError:  # no stream, or a closed one
        return False


def _needs_terminal(flag: str | None, soft: bool) -> None:
    """A prompt with nobody to answer (a pipe, `ssh host keepfold ...` with no -t): say what to
    pass and exit 2, instead of hanging or click's bare "Aborted!". `soft` raises typer.Abort
    instead, for a caller that already handles a closed stdin itself."""
    if is_terminal():
        return
    if soft:
        raise typer.Abort
    how = f"pass {flag}" if flag else "run it in a terminal (over ssh: ssh -t)"
    typer.echo(f"error: this needs an answer; {how}", err=True)
    raise typer.Exit(2)


def ask(text: str, *, flag: str | None = "--yes", soft: bool = False, **kw) -> bool:
    """`typer.confirm` that exits 2 with a hint when stdin is not a terminal. `flag` names what
    answers it ahead of time; the other options are typer.confirm's (default, abort)."""
    _needs_terminal(flag, soft)
    return typer.confirm(text, **kw)


def prompt(text: str, *, flag: str | None = "--yes", soft: bool = False, **kw):
    """`typer.prompt` that exits 2 with a hint when stdin is not a terminal (see `ask`)."""
    _needs_terminal(flag, soft)
    return typer.prompt(text, **kw)
