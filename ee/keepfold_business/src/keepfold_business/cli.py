"""`keepfold business ...`: mounted into the core's CLI through the `keepfold.cli` entry point.
Each command delegates lazily to the module of the task that owns it (design §8, §9), so importing
this file loads nothing heavy and a command whose task has not landed says so and exits 2.

A later task's module exposes `cli_<command>(args: list[str]) -> int | None` for a pass-through
command (it parses its own arguments), or the named functions below for `license`, `bridge`,
`join` and `hook`."""

from __future__ import annotations

import importlib
from collections.abc import Callable
from pathlib import Path

import typer

app = typer.Typer(name="business", no_args_is_help=True,
                  help="The Keepfold Business edition: a team server for your firm's AI apps.")
PASS = {"allow_extra_args": True, "ignore_unknown_options": True, "help_option_names": []}


def _later(module: str, func: str) -> Callable | None:
    """`keepfold_business.<module>.<func>`, or None while the task that owns it has not landed."""
    try:
        return getattr(importlib.import_module(f"keepfold_business.{module}"), func, None)
    except ImportError as e:
        if e.name != f"keepfold_business.{module}":  # a real missing dependency inside it
            raise
        return None


def _not_built(what: str) -> typer.Exit:
    typer.echo(f"keepfold business {what}: not built yet in this version.", err=True)
    return typer.Exit(2)


def _delegate(command: str, module: str, args: list[str]) -> None:
    fn = _later(module, f"cli_{command.replace('-', '_')}")
    if fn is None:
        raise _not_built(command)
    raise typer.Exit(fn(list(args)) or 0)


def _passthrough(command: str, module: str, help_: str) -> None:
    @app.command(command, help=help_, context_settings=PASS)
    def run(ctx: typer.Context) -> None:
        _delegate(command, module, ctx.args)


@app.command("init")
def init(root: Path = typer.Argument(..., help="The team root folder (made if missing)."),
         host: list[str] = typer.Option([], "--host", help="A name or address the server answers "
                                        "to (repeatable); the first is used in links."),
         port: int = typer.Option(8443, "--port",
                                  help="The HTTPS port the team server listens on.")) -> None:
    """Make a team root: folders, a team id, the evaluation start and a bootstrap link."""
    fn = _later("root", "init_root")
    if fn is None:
        raise _not_built("init")
    raise typer.Exit(fn(root, hosts=host, port=port) or 0)


@app.command("serve")
def serve(root: Path = typer.Argument(..., help="The team root folder."),
          accept_unencrypted_disk: bool = typer.Option(
              False, "--accept-unencrypted-disk",
              help="Start although the disk is not encrypted (audited, shown as a banner)."),
          ) -> None:
    """Run the team server (HTTPS, TLS 1.3 only) until stopped."""
    fn = _later("server", "serve")
    if fn is None:
        raise _not_built("serve")
    raise typer.Exit(fn(root, accept_unencrypted_disk=accept_unencrypted_disk) or 0)


@app.command("service")
def service(root: Path = typer.Argument(..., help="The team root folder."),
            print_: bool = typer.Option(False, "--print", help="Print the service unit.")) -> None:
    """Print the unit that runs `serve` at boot (systemd, launchd or a Windows task)."""
    if not print_:
        typer.echo("keepfold business service: only --print is built; it never installs anything.",
                   err=True)
        raise typer.Exit(2)
    fn = _later("root", "service_unit")
    if fn is None:
        raise _not_built("service")
    typer.echo(fn(root))


@app.command("doctor")
def doctor(root: Path = typer.Argument(..., help="The team root folder.")) -> None:
    """Check the team root: disk encryption, TLS, config, zero egress."""
    fn = _later("root", "doctor")
    if fn is None:
        raise _not_built("doctor")
    raise typer.Exit(fn(root) or 0)


license_app = typer.Typer(no_args_is_help=True, help="The offline license key (task B3).")
app.add_typer(license_app, name="license")


ROOT_OPT = typer.Option(None, "--root", envvar="KEEPFOLD_TEAM_ROOT",
                        help="The team root folder (default: this folder).")


def _license(fn: str, root: Path | None, *args: str) -> None:
    f = _later("license", fn)
    if f is None:
        raise _not_built("license")
    raise typer.Exit(f(*args, root=Path(root) if root else Path.cwd()) or 0)


@license_app.command("install")
def license_install(key: str = typer.Argument(..., help="The key text, or a file holding it."),
                    root: Path = ROOT_OPT):
    """Install the firm's signed license key."""
    _license("cli_install", root, key)


@license_app.command("status")
def license_status(root: Path = ROOT_OPT):
    """Show the license state, firm, seats and days left."""
    _license("cli_status", root)


@license_app.command("remove")
def license_remove(root: Path = ROOT_OPT):
    """Remove the installed key (back to the evaluation, if it has days left)."""
    _license("cli_remove", root)


@app.command("bridge")
def bridge(url: str = typer.Argument(None, help="The server's URL (default: the joined team).")):
    """Connect an AI app (stdio) to the team server (task B7)."""
    fn = _later("bridge", "run")
    if fn is None:
        raise _not_built("bridge")
    raise typer.Exit(fn(url) or 0)


@app.command("join")
def join(url: str = typer.Argument(..., help="The team server's URL."),
         fingerprint: str = typer.Option(None, "--fingerprint", help="The server's SHA-256 "
                                         "fingerprint from the team admin's Settings page; without "
                                         "it, you are shown the server's and asked y/N.")):
    """Join a team (the join code comes from stdin, never an argument); point your AI apps at it."""
    fn = _later("join", "cli_join")
    if fn is None:
        raise _not_built("join")
    raise typer.Exit(fn(url, fingerprint) or 0)


@app.command("leave")
def leave():
    """Leave the team: put your AI apps back from their backups and delete team.json (task C3)."""
    fn = _later("join", "cli_leave")
    if fn is None:
        raise _not_built("leave")
    raise typer.Exit(fn() or 0)


@app.command("hook")
def hook(client: str = typer.Option("claude-code", "--client",
                                    help="The app: claude-code, codex or gemini.")):
    """The prime hook for a joined team: ask the server, fall back to the nudge (task C3)."""
    fn = _later("hook", "run")
    if fn is None:
        raise _not_built("hook")
    raise typer.Exit(fn(client) or 0)


_passthrough("users", "users", "Add, list, disable and delete users and set roles (task B2/B9).")
_passthrough("groups", "groups", "Make groups, set their members, map them to sign-in provider "
             "groups (task R73).")
_passthrough("connector", "conn", "Add, list, enable, disable and remove connectors, and set "
             "their credentials (task R45).")
_passthrough("scim", "scim", "SCIM provisioning: issue, list and revoke SCIM tokens (task R22).")
_passthrough("token", "tokens", "Issue, list and revoke member tokens (task B2).")
_passthrough("kill", "tokens", "The kill switch: refuse every token at once (task B2).")
_passthrough("audit", "audit", "Verify, export and list the audit chain (task B5).")
_passthrough("forget", "cascade", "Forget a page in every space and personal vault (task B8).")
_passthrough("hold", "cascade", "Put a shared space on legal hold, or lift it (task R24).")
_passthrough("import", "teamimport", "Import another memory tool's export: a scope map, then "
             "people, spaces or the unclaimed area (task R81).")
_passthrough("export", "exports", "Export a space or a user's personal space (task B8).")
_passthrough("backup", "rootbackup", "Back up the team root to a folder (task B8).")
_passthrough("backup-setup", "rootbackup", "Make the team's backup recovery key, so backups and "
             "exports are sealed (R37 T6).")
_passthrough("backup-shred", "cascade", "Shred the backup keys of backups older than a date, after "
             "the legal-hold check (R37 T7).")
_passthrough("restore", "rootbackup", "Restore a backup into a new or empty team root (task R32).")
