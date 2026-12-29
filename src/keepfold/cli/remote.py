"""The `remote` group: this computer's AI apps use a Keepfold vault on a server reached over ssh.

`join` checks the server, shows what it will change and points the apps at `keepfold remote mcp`;
`leave` undoes exactly that. `status` and `test` are placeholders until their steps land.
Exit codes: 2 bad usage, 3 not set up, 1 everything else that went wrong.
"""

import json
import secrets
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from keepfold import clients
from keepfold.cli import common
from keepfold.cli.root import examples

remote_app = typer.Typer(
    no_args_is_help=True,
    help="Use a Keepfold vault on a server over ssh, from this computer's AI apps.",
)

Target = Annotated[str, typer.Argument(metavar="[USER@]HOST", help="The server, as for ssh.")]
Yes = Annotated[bool, typer.Option("--yes", "-y", help="Answer yes; ask nothing.")]


def _fail(message: str, code: int = 1) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code)


def _bad(param: str, problem: str | None) -> None:
    if problem:
        raise typer.BadParameter(problem, param_hint=param)


def _draft(target: str, *, port, vault, keepfold_path, label_mode, ssh):
    """The Remote the options describe, checked by remote.json's own rules (BadParameter says
    which option broke which rule), with a fresh label salt. Not saved."""
    from keepfold.remote import config, transport

    user, _, host = target.rpartition("@")
    fields = {"host": host, "user": user or None, "port": port, "vault": vault}
    fields |= {"keepfold_path": keepfold_path, "label_mode": label_mode}
    for key, value in fields.items():
        _bad(f"--{key.replace('_', '-')}" if key != "host" else "HOST", config.RULES[key](value))
    path = transport.find_ssh(ssh)
    if path is None:
        raise _fail(
            "ssh was not found. On Windows: Settings > System > Optional features > OpenSSH "
            "Client. On Linux: install openssh-client."
        )
    return config.Remote(
        **fields,
        label_salt=secrets.token_hex(32),
        ssh_path=path,
        multiplex=not config.is_windows(),
        joined_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        server_version="unknown",
    )


def _probe(cfg):
    """Check the server over ssh: its version and protocol fit this computer's, its vault exists
    and its disk is encrypted (or the owner allowed otherwise). (cfg with the server's version,
    its status); raises JoinError."""
    from keepfold import update
    from keepfold.remote import join

    info = join.probe_version(cfg)
    if problem := join.compatible(update.current(), info):
        raise join.JoinError(problem)
    cfg = replace(cfg, server_version=str(info["version"])[:64])
    status = join.probe_status(cfg)
    guard = status.get("ssh_guard") or {}
    if guard.get("would_refuse"):
        raise join.JoinError(
            "the server's disk is not known to be encrypted, so its Keepfold would refuse to "
            "start over ssh. Encrypt the disk, or on the server set `remote: "
            "allow_unencrypted_disk: true` in ~/.keepfold/config.yaml."
        )
    return cfg, status


def _summary(cfg, status: dict) -> None:
    from keepfold import taint
    from keepfold.remote import label

    disk = (status.get("disk_encryption") or {}).get("state", "unknown")
    typer.echo(f"server:  {cfg.host}, Keepfold {cfg.server_version}")
    typer.echo(f"vault:   {(status.get('vault') or {}).get('path', '?')} (on the server)")
    typer.echo(f"disk:    encryption {disk}" + ("" if disk == "on" else " (allowed by its config)"))
    typer.echo(f"folder:  this folder would send {label.preview(cfg, taint.session_dirs())}")
    typer.echo(
        "         names mode shows the project's name to the server; "
        "`--label-mode hash` sends only a key, `none` nothing."
    )


def _chosen(apps: str | None) -> dict:
    """{app id: True} for --apps, else every app found on this computer."""
    from keepfold import ai_apps

    known = ai_apps.by_id()
    ids = [a.strip() for a in apps.split(",") if a.strip()] if apps else None
    for a in ids or []:
        if a not in known:
            raise typer.BadParameter(f"unknown app {a!r}", param_hint="--apps")
    return {t.id: True for t in ai_apps.targets() if (t.id in ids if ids else t.detect())}


def _show(rows: list[dict]) -> None:
    for r in rows:
        where = f"{r.get('file') or ''} {r.get('detail') or ''}"
        typer.echo(f"  {r['change']:<8} {r['label']}: {where}".rstrip())


def _refuse_if_blocked() -> None:
    from keepfold import taint
    from keepfold.remote import config, remote_json_path

    if taint.joined_team():
        raise _fail("This computer joined a Keepfold team; run `keepfold business leave` first.")
    if remote_json_path().exists():
        try:
            host = config.load().host
        except config.RemoteConfigError:
            host = "a server"
        raise _fail(
            f"This computer already uses {host}; run `keepfold remote leave` first.", code=1
        )


@remote_app.command(
    epilog=examples("keepfold remote join me@vps.example.com", "keepfold remote join vps --dry-run")
)
def join(
    target: Annotated[
        str | None, typer.Argument(metavar="[USER@]HOST", help="The server, as for ssh.")
    ] = None,
    *,
    print_authorized_key: Annotated[
        Path | None,
        typer.Option(
            "--print-authorized-key",
            metavar="PUBKEYFILE",
            help="On the server: print the authorized_keys line that locks this public key to "
            "Keepfold. Nothing else runs.",
        ),
    ] = None,
    port: Annotated[int | None, typer.Option(help="The ssh port.")] = None,
    vault: Annotated[str | None, typer.Option(help="The vault folder on the server.")] = None,
    keepfold_path: Annotated[
        str, typer.Option(help="Where keepfold is on the server.")
    ] = clients.REMOTE_KEEPFOLD,
    label_mode: Annotated[
        str, typer.Option(help="What the folder label tells the server: names, hash or none.")
    ] = "names",
    ssh: Annotated[str | None, typer.Option(help="The ssh program to use.")] = None,
    apps: Annotated[str | None, typer.Option(help="AI app ids, comma separated.")] = None,
    yes: Yes = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Show the plan; write nothing.")
    ] = False,
) -> None:
    """Point this computer's AI apps at a Keepfold vault on a server.

    Checks the server over ssh first, shows every file it will change and asks; each changed
    file gets a backup. `keepfold remote leave` puts everything back."""
    if print_authorized_key is not None:
        _print_authorized_key(print_authorized_key)
        return
    if target is None:
        raise _fail("missing the server: keepfold remote join [USER@]HOST", 2)
    if not (yes or dry_run or common.is_terminal()):
        raise _fail("this needs an answer; pass --yes", 2)
    _refuse_if_blocked()
    cfg = _draft(
        target, port=port, vault=vault, keepfold_path=keepfold_path, label_mode=label_mode, ssh=ssh
    )
    from keepfold import ai_apps
    from keepfold.remote import join as joiner

    try:
        cfg, status = _probe(cfg)
    except joiner.JoinError as e:
        raise _fail(str(e)) from None
    _summary(cfg, status)
    want = _chosen(apps)
    override = ai_apps.Override(clients.mcp_command(), ["remote", "mcp"], "prime-hook")
    typer.echo("\nPlan:")
    _show(ai_apps.plan_all(want, override))
    if dry_run:
        typer.echo("dry run: nothing written")
        return
    if not (yes or common.ask(f"Point these apps at {cfg.host}?", default=False)):
        typer.echo("Nothing changed.")
        raise typer.Exit(1)
    _commit(cfg, want, override, target)


def _print_authorized_key(pubkey: Path) -> None:
    """Print the authorized_keys line for a public key file (RM-10), or why it cannot be one."""
    from keepfold.remote import gate

    try:
        with pubkey.open("rb") as f:
            text = f.read(gate.PUBKEY_MAX + 1).decode("utf-8")
        if len(text) > gate.PUBKEY_MAX:
            raise ValueError("that file is too large to be a public key")
        typer.echo(gate.authorized_key_line(text))
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise _fail(
            str(e) if isinstance(e, ValueError) else "that file cannot be read", 2
        ) from None


def _commit(cfg, want: dict, override, target: str) -> None:
    """Write remote.json, point the apps, record what changed, say what is next."""
    from keepfold import doctor
    from keepfold.remote import config, remote_json_path
    from keepfold.remote import join as joiner

    if not config.write(cfg):
        typer.echo(
            "warning: could not make remote.json owner-only; it holds the label key, which "
            "lets someone confirm a guessed folder name"
        )
    try:
        rows, files = joiner.point_apps(want, override)
        joiner.record(cfg.host, files)
    except Exception:
        remote_json_path().unlink(missing_ok=True)  # joined to nothing: never half joined
        raise
    typer.echo("\nDone:")
    _show(rows)
    if doctor.plugin_enabled():
        typer.echo("Claude Code's plugin is on: it hands over to the server by itself.")
    typer.echo("Restart those apps. `keepfold remote test` checks the whole path.")
    if any(r["change"] == "error" for r in rows):
        raise typer.Exit(1)


@remote_app.command(epilog=examples("keepfold remote leave", "keepfold remote leave --yes"))
def leave(yes: Yes = False) -> None:
    """Take this computer's AI apps off the server and delete remote.json.

    Restores each app file from the backup join made; a file changed since keeps its changes and
    only loses Keepfold's entries."""
    from keepfold import remote
    from keepfold.remote import join as joiner

    if not remote.joined():
        typer.echo("This computer is not joined to a server.")
        return
    if not (yes or common.ask("Take the AI apps off the server?", default=False)):
        typer.echo("Nothing changed.")
        raise typer.Exit(1)
    notes, ok = joiner.leave()
    for line in notes:
        typer.echo(line)
    typer.echo("Left the server. Restart the AI apps.")
    if not ok:
        raise typer.Exit(1)


def _later(name: str) -> None:
    typer.echo(f"keepfold remote {name} is not built yet.", err=True)
    raise typer.Exit(1)


AsJson = Annotated[bool, typer.Option("--json", help="Print one JSON object and nothing else.")]


def _finish(out: dict, lines: list[str], code: int, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(out, indent=2))
    else:
        for line in lines:
            typer.echo(line)
    if code:
        raise typer.Exit(code)


@remote_app.command(
    "status", epilog=examples("keepfold remote status", "keepfold remote status --json")
)
def status_cmd(*, as_json: AsJson = False) -> None:
    """Show the joined server and whether it answers.

    Exit 0 all good, 3 not joined, 75 the server could not be reached in time, 1 anything else."""
    from keepfold.remote import status

    data = status.collect()
    _finish(data, status.render(data), status.exit_code(data), as_json)


@remote_app.command("test", epilog=examples("keepfold remote test", "keepfold remote test --json"))
def test_cmd(*, as_json: AsJson = False) -> None:
    """Check the whole path to the server: an MCP round trip and a hook round trip.

    Calls no tool and writes nothing. Exit codes as for `status`."""
    from keepfold.remote import status

    out, code = status.run_test()
    lines = status.render(out["status"])
    for name in ("mcp", "hook"):
        if out[name]:
            lines.append(status.render_trip(name, out[name]))
    _finish(out, lines, code, as_json)


@remote_app.command("app", epilog=examples("keepfold remote app", "keepfold remote app --no-open"))
def app_cmd(
    port: Annotated[
        int | None, typer.Option(help="The port, here and on the server (1024-65535).")
    ] = None,
    no_open: Annotated[bool, typer.Option("--no-open", help="Print the link only.")] = False,
) -> None:
    """Open the server's Keepfold app on this computer, through an ssh tunnel.

    Starts the app on the server, forwards a port on 127.0.0.1 only and opens the page here.
    Stays until Ctrl+C; the server's app then stops by itself after 30 minutes idle."""
    from keepfold.remote import app_link, config, transport

    if port is not None and port not in transport.TUNNEL_PORTS:
        raise typer.BadParameter("use a port from 1024 to 65535", param_hint="--port")
    try:
        cfg = config.load()
    except config.RemoteConfigError as e:
        raise _fail(str(e)) from None
    if cfg is None:
        raise _fail("This computer is not joined to a server; run `keepfold remote join`.", 3)
    try:
        app_link.run(cfg, port, no_open=no_open, echo=typer.echo)
    except app_link.AppError as e:
        raise _fail(str(e)) from None
