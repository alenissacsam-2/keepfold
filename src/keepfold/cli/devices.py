"""Your devices and the folder that connects them: `sync setup` and the `devices` group (`pair`,
`approve`, `join`, `list`, `revoke`).

The folder (the relay) holds public keys and encrypted files only; `keepfold.sync` has the rules and
the flow. Pairing needs a person on both computers: the code shown on the new one is typed on the
first one, only there, after the first one has answered the new one. No command prints a key.
"""

import time
from pathlib import Path
from typing import Annotated

import typer

from keepfold import i18n
from keepfold.cli.common import JsonOpt, VaultOpt, cli_command, echo_json, open_vault
from keepfold.cli.exchange import sync_app

devices_app = typer.Typer(no_args_is_help=True, help="Pair, list and revoke your devices.")

FolderOpt = Annotated[
    Path | None,
    typer.Option("--folder", help="The sync folder (a folder your sync tool carries)."),
]
NameOpt = Annotated[
    str | None, typer.Option("--name", help="This computer's name (default: its host name).")
]


POLL_SECONDS = 2  # how often `pair` and `approve` look in the folder while they wait
WaitOpt = Annotated[
    int,
    typer.Option(
        "--wait",
        min=0,
        help="Seconds to keep waiting for the other computer (0: look once). Run again to go on.",
    ),
]


def _name(name: str | None) -> str:
    from keepfold import devicekeys

    return name or devicekeys.host_name()


@sync_app.command("setup")
@cli_command
def sync_setup_cmd(
    folder: Annotated[
        Path,
        typer.Option(
            "--folder",
            help="A folder outside the vault that OneDrive, Dropbox, Syncthing or a stick carries.",
        ),
    ],
    name: NameOpt = None,
    vault: VaultOpt = None,
) -> None:
    """Choose the sync folder and make this computer the vault's first device.

    The folder holds public keys and encrypted files only. Then run `keepfold devices pair` on
    your other computer."""
    from keepfold import taint
    from keepfold.sync import engine, pairing, relay

    v = open_vault(vault)
    where = relay.check_folder(folder, v.root)
    pairing.setup(v, where, _name(name))
    taint.write_config(lambda cfg: {"sync": {**(cfg.get("sync") or {}), "folder": str(where)}})
    engine.schedule(v)
    typer.echo(
        f"sync folder: {where}\n"
        "The app syncs every 10 minutes; `keepfold sync now` runs it at once.\n"
        "Next: run `keepfold devices pair` on the new computer."
    )


@sync_app.command("now")
@cli_command
def sync_now_cmd(folder: FolderOpt = None, vault: VaultOpt = None) -> None:
    """Sync with your other devices now: apply what they wrote, send what changed here."""
    from keepfold.sync import engine

    _echo_report(engine.sync_now(open_vault(vault), folder))


def _echo_report(r) -> None:
    """What a round did; the problems go to stderr and make the exit code 1."""
    typer.echo(
        f"sent {r.sent} bundle(s); applied {r.applied} ({r.events} events, {r.pages} pages, "
        f"{r.conflicts} conflict copies, {r.refused} refused); pruned {r.pruned}"
    )
    if r.waiting:
        typer.echo(f"{r.waiting} bundle(s) wait for an earlier one to reach the folder")
    for problem in r.problems:
        typer.echo(f"problem: {problem}", err=True)
    if r.problems:
        raise typer.Exit(1)


@sync_app.command("accept-clock")
@cli_command
def sync_accept_clock_cmd(
    device: Annotated[str, typer.Argument(help="The device id from `keepfold devices list`.")],
    as_json: JsonOpt = False,
    folder: FolderOpt = None,
    vault: VaultOpt = None,
) -> None:
    """Apply the bundles of a device that wrote events dated far ahead, then sync.

    Sync holds a bundle with an event more than an hour ahead of this clock. Setting that device's
    clock right does not re-date events it already wrote, so they would wait for ever. This lets the
    bundles waiting now through, once; their events keep the dates they were written with. A
    later bundle that is far ahead again is held again."""
    from dataclasses import asdict

    from keepfold.sync import engine

    v = open_vault(vault)
    through = engine.accept_clock(v, device, folder)
    report = engine.sync_now(v, folder)
    if as_json:
        return echo_json({"device": device, "accepted_through": through, **asdict(report)})
    return _echo_report(report)


@sync_app.command("status")
@cli_command
def sync_status_cmd(
    as_json: JsonOpt = False, folder: FolderOpt = None, vault: VaultOpt = None
) -> None:
    """Show the sync folder, the devices, and how many bundles wait to be applied here."""
    from datetime import datetime

    from keepfold.sync import engine

    s = engine.status(open_vault(vault), folder)
    if as_json:
        return echo_json(s)
    when = (
        datetime.fromtimestamp(s["last_ok"]).isoformat(" ", "seconds") if s["last_ok"] else "never"
    )
    typer.echo(f"folder: {s['folder']}{'' if s['folder_exists'] else '  (missing)'}")
    typer.echo(f"last finished sync: {when}; bundles waiting here: {s['waiting']}")
    for d in s["devices"]:
        mark = "  (this computer)" if d["kid"] == s["this_device"] else ""
        state = f"revoked {d['revoked']}" if d["revoked"] else f"{d['waiting']} waiting"
        typer.echo(f"{d['kid']}  {d['name']}  {state}{mark}")
        if held := d["clock_ahead"]:
            typer.echo(
                f"  held: bundle {held['seq']} has an event {held['text']} ahead of this clock; "
                f"`keepfold sync accept-clock {d['kid']}` applies it"
            )
    return None


@devices_app.command("pair")
@cli_command
def devices_pair_cmd(
    folder: Annotated[
        Path, typer.Option("--folder", help="The same sync folder, on this computer.")
    ],
    name: NameOpt = None,
    approver: Annotated[
        str | None, typer.Option("--approver", help="The id of the device that approves this one.")
    ] = None,
    wait: WaitOpt = 1800,
) -> None:
    """On the NEW computer: ask to join, wait for the first computer, then show the 6-digit code.

    Nothing is written to any vault. On the first computer run `keepfold devices approve`; when
    the code appears here, type it there (only there), wait for the folder to sync, then run
    `keepfold devices join`. Run this again before the code shows to keep waiting; after it
    shows, running it again starts over."""
    from keepfold import devicekeys
    from keepfold.sync import pairing, relay

    where = relay.check_folder(folder, None)
    asked = pairing.request(where, _name(name), approver)
    who = asked["approver"]["name"]
    typer.echo(f"This computer's ID: {devicekeys.short_kid(asked['entry']['kid'])}")
    typer.echo(f"Waiting for {who}. On it, run `keepfold devices approve`.")
    deadline = time.monotonic() + wait
    while "code" not in (shown := pairing.code(where)):
        if time.monotonic() >= deadline:
            typer.echo(
                f"{who} has not answered yet. Run `keepfold devices approve` on it, then run this "
                "again. If it has not updated Keepfold, update it first."
            )
            return
        time.sleep(POLL_SECONDS)
    typer.echo(f"Code: {shown['code']}")
    typer.echo(f"Type this code only on {who}, in `keepfold devices approve`.")


@devices_app.command("approve")
@cli_command
def devices_approve_cmd(
    kid: Annotated[str | None, typer.Option("--kid", help="Which waiting device.")] = None,
    code: Annotated[
        str | None, typer.Option("--code", help="The 6 digits on the new computer; else asked.")
    ] = None,
    folder: FolderOpt = None,
    vault: VaultOpt = None,
    wait: WaitOpt = 1800,
) -> None:
    """On the FIRST computer: answer the waiting device, then approve it with the code it shows.

    The new computer shows its code once this computer has answered it. A match adds the device
    and puts a full encrypted copy of the vault in the folder for it. After a wrong code, start
    again on both computers."""
    from keepfold import devicekeys
    from keepfold.sync import pairing, relay

    v = open_vault(vault)
    where = relay.folder_for(v.root, folder)
    pairing.sync_list(v, where)
    mine = [w for w in pairing.waiting(where) if w["to"] == devicekeys.enrolled_kid(v)]
    if kid is None:
        if not mine:
            return typer.echo(i18n.t("No device is waiting for this computer."))
        if len(mine) > 1:
            names = ", ".join(f"{w['name']} ({w['kid']})" for w in mine)
            raise typer.BadParameter(
                f"{len(mine)} devices are waiting; pick one with --kid: {names}"
            )
        kid = mine[0]["kid"]
    label = next(
        (f"{w['name']} (ID {devicekeys.short_kid(kid)})" for w in mine if w["kid"] == kid), kid
    )
    pairing.challenge(v, where, kid)  # the same request keeps its challenge
    deadline = time.monotonic() + wait
    while not any(w["kid"] == kid and w["ready"] for w in pairing.waiting(where)):
        if time.monotonic() >= deadline:
            return typer.echo(
                f"Waiting for {label} to show its code. Run this again once it shows it."
            )
        time.sleep(POLL_SECONDS)
    record = pairing.approve(v, where, kid, code or typer.prompt(f"Code shown on {label}"))
    return typer.echo(
        f"added {record['name']} ({record['kid']}); its copy of the vault is in the folder"
    )


@devices_app.command("join")
@cli_command
def devices_join_cmd(
    folder: Annotated[
        Path, typer.Option("--folder", help="The same sync folder, on this computer.")
    ],
    into: Annotated[Path, typer.Option("--into", help="A new or empty folder for the vault.")],
) -> None:
    """On the NEW computer, once approved: restore the vault into an empty folder."""
    from keepfold import taint
    from keepfold.sync import pairing, relay

    where = relay.check_folder(folder, into)
    dest = pairing.join(where, into)
    taint.write_config(lambda cfg: {"sync": {**(cfg.get("sync") or {}), "folder": str(where)}})
    typer.echo(f"vault restored to {dest}\nNext: run `keepfold setup --vault {dest}`.")


@devices_app.command("list")
@cli_command
def devices_list_cmd(as_json: JsonOpt = False, vault: VaultOpt = None) -> None:
    """List the devices on this vault's list, and which are revoked."""
    from keepfold import devicekeys
    from keepfold.sync import pairing, relay
    from keepfold.vault import VaultError

    v = open_vault(vault)
    if (where := relay.configured()) is not None:
        try:  # the folder may hold a revocation made elsewhere; offline, show what we have
            pairing.sync_list(v, relay.check_folder(where, v.root))
        except VaultError as e:
            typer.echo(f"note: the sync folder was not read ({e.code})", err=True)
    devs = devicekeys.devices(v)
    me = devicekeys.my_kid() if devs else None
    rows = [{**d, "this_device": d["kid"] == me} for d in devs]
    if as_json:
        return echo_json(
            [
                {k: r[k] for k in ("kid", "name", "added_at", "revoked_at", "this_device")}
                for r in rows
            ]
        )
    for r in rows:
        state = f"revoked {r['revoked_at']}" if r["revoked_at"] else "active"
        typer.echo(
            f"{r['kid']}  {r['name']}  {state}{'  (this computer)' if r['this_device'] else ''}"
        )
    return typer.echo("no devices yet" if not rows else "")


@devices_app.command("revoke")
@cli_command
def devices_revoke_cmd(
    kid: Annotated[str, typer.Argument(help="The device id from `keepfold devices list`.")],
    yes: Annotated[bool, typer.Option("--yes", help="Do not ask first.")] = False,
    folder: FolderOpt = None,
    vault: VaultOpt = None,
) -> None:
    """Revoke a device: it gets no new bundles and its later ones are refused.

    What it already received stays with it."""
    from keepfold.sync import pairing, relay

    v = open_vault(vault)
    if not yes:
        typer.confirm(f"Revoke device {kid}? It cannot join again with the same keys.", abort=True)
    record = pairing.revoke(v, relay.folder_for(v.root, folder), kid)
    typer.echo(f"revoked {record['name']} ({record['kid']})")
