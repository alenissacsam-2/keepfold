"""Your devices and the folder that connects them: `sync setup` and the `devices` group (`pair`,
`approve`, `join`, `list`, `revoke`).

The folder (the relay) holds public keys and encrypted files only; `keepfold.sync` has the rules and
the flow. Pairing needs a person on both computers: the code shown on the new one is typed on the
first one, only there, after the first one has answered the new one. No command prints a key.
"""

import hmac
import re
import time
from pathlib import Path
from typing import Annotated

import typer

from keepfold import i18n
from keepfold.cli.common import JsonOpt, VaultOpt, cli_command, echo_json, open_vault
from keepfold.cli.exchange import sync_app

devices_app = typer.Typer(no_args_is_help=True, help="Pair, list and revoke your devices.")
usb_app = typer.Typer(no_args_is_help=True, help="Carry sync on a USB drive.")
git_app = typer.Typer(no_args_is_help=True, help="Carry sync through a git repository.")
lan_app = typer.Typer(no_args_is_help=True, help="Sync with your computers on the same network.")
sync_app.add_typer(usb_app, name="usb")
sync_app.add_typer(git_app, name="git")
sync_app.add_typer(lan_app, name="lan")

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
    """Sync with your other devices now: apply what they wrote, send what changed here.

    Also carries to and from a USB drive that is plugged in and a git repository you set up.
    With --folder only that folder is used."""
    from keepfold.sync import engine, transports

    v = open_vault(vault)
    if folder is not None:
        return _echo_report(engine.sync_now(v, folder))
    done = transports.sync_all(v)
    prefix = {"info": "", "warn": "warning: ", "error": "problem: "}
    for ln in done.lines:  # a way that is only unavailable warns and exits 0
        typer.echo(f"{prefix[ln.level]}{ln.way}: {ln.text}", err=ln.level != "info")
    return _echo_report(done.round, any(not ln.ok for ln in done.lines))


def _echo_report(r, failed: bool = False) -> None:
    """What a round did; the problems go to stderr and make the exit code 1 (`failed`: a way
    that was already reported failed)."""
    typer.echo(
        f"sent {r.sent} bundle(s); applied {r.applied} ({r.events} events, {r.pages} pages, "
        f"{r.conflicts} conflict copies, {r.refused} refused); pruned {r.pruned}"
    )
    if r.waiting:
        typer.echo(f"{r.waiting} bundle(s) wait for an earlier one to reach the folder")
    for problem in r.problems:
        typer.echo(f"problem: {problem}", err=True)
    if r.problems or failed:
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
    """Show the sync folder, devices, waiting bundles, ways and the last result."""
    from datetime import datetime

    from keepfold.sync import engine, transports

    v = open_vault(vault)
    s = engine.status(v, folder)
    last = transports.last_result()
    ways = transports.ways_status(v)
    if as_json:
        return echo_json({**s, "ways": ways, "last": last and {**last, "lines": [*last["lines"]]}})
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
    _echo_ways(ways, last)
    return None


def _echo_ways(ways: list[dict], last: dict | None) -> None:
    for w in ways:
        typer.echo(f"{w['way']}: {w['state']}")
    if last:
        typer.echo(f"last sync with the ways above: {last['at']}")
        for ln in last["lines"]:
            typer.echo(f"  {ln.way}: {ln.level.value}  {ln.text}")


@usb_app.command("setup")
@cli_command
def sync_usb_setup_cmd(
    drive: Annotated[Path, typer.Argument(help="The drive (for example E:\\) or a folder on it.")],
    name: NameOpt = None,
    vault: VaultOpt = None,
) -> None:
    """Make a Keepfold Sync folder on a USB drive and turn sync on for this computer.

    `keepfold sync now` then carries to and from the drive whenever it is plugged in. The drive
    holds the same encrypted files a sync folder holds, nothing readable."""
    from keepfold.sync import transports

    v = open_vault(vault)
    folder = transports.set_up_usb(v, drive, _name(name))
    typer.echo(
        f"drive folder: {folder}\n"
        "`keepfold sync now` carries to and from it when it is plugged in. "
        "Unplug it only after that command finishes."
    )


@git_app.command("setup")
@cli_command
def sync_git_setup_cmd(
    remote: Annotated[
        str, typer.Argument(help="An https://, ssh:// or file:// address, or user@host:path.")
    ],
    branch: Annotated[str, typer.Option("--branch", help="The branch to use.")] = "main",
    name: NameOpt = None,
    vault: VaultOpt = None,
) -> None:
    """Use a private git repository to carry the encrypted sync files.

    Git uses your own sign-in (Git Credential Manager, an SSH key or a deploy key). Keepfold never
    asks for, stores or prints a password or token, so an address with one in it is refused."""
    from keepfold import taint
    from keepfold.sync import gitrelay, transports
    from keepfold.vault import invalid

    gitrelay.check_remote(remote)
    if re.search(r"://[^/@\s]*:[^/@\s]*@", remote):
        raise invalid("Leave the password or token out of the address; git uses your own sign-in.")
    branch = branch.strip()
    gitrelay.GitRelay(remote, Path("unused.git"), branch=branch)  # checks the branch and git
    v = open_vault(vault)
    transports.ensure_local_relay(v, _name(name))
    taint.write_config(
        lambda cfg: {
            "sync": {
                **(cfg.get("sync") or {}),
                "git": {
                    **((cfg.get("sync") or {}).get("git") or {}),
                    "remote": remote,
                    "branch": branch,
                },
            }
        }
    )
    typer.echo(
        f"git remote: {transports.remote_host(remote)} (branch {branch})\n"
        "Make the repository private. The app syncs every 10 minutes; `keepfold sync now` runs "
        "it at once."
    )


def _set_lan(**values: bool) -> None:
    from keepfold import taint

    taint.write_config(
        lambda cfg: {
            "sync": {
                **(cfg.get("sync") or {}),
                "lan": {**((cfg.get("sync") or {}).get("lan") or {}), **values},
            }
        }
    )


@lan_app.command("on")
@cli_command
def sync_lan_on_cmd() -> None:
    """Let your other computers sync with this one on your network (sync.lan.listen)."""
    _set_lan(listen=True)
    typer.echo("This computer answers your paired computers on this network while the app runs.")


@lan_app.command("off")
@cli_command
def sync_lan_off_cmd() -> None:
    """Stop answering other computers over the network."""
    _set_lan(listen=False)
    typer.echo("Same-network sync listening is off.")


@lan_app.command("peer")
@cli_command
def sync_lan_peer_cmd(
    device: Annotated[str, typer.Argument(help="The other computer's device id (16 characters).")],
    address: Annotated[str, typer.Argument(help="Its host name or address, as host or host:port.")],
) -> None:
    """Remember another computer's address and turn on looking for your computers.

    `keepfold sync now` then visits it too; one that is switched off is a warning line."""
    from keepfold.sync.lan import client

    client.remember_peer(device.strip().lower(), address.strip())
    _set_lan(discover=True)
    typer.echo(f"remembered {address.strip()}; `keepfold sync now` visits it.")


@sync_app.command("serve")
@cli_command
def sync_serve_cmd(
    port: Annotated[int | None, typer.Option("--port", help="The port (default: 47616).")] = None,
    vault: VaultOpt = None,
) -> None:
    """Answer your paired computers on this network until Ctrl-C."""
    from keepfold.sync.lan import server

    v = open_vault(vault)
    typer.echo("Answering your paired computers on this network. Ctrl-C stops.")
    server.serve_forever(v, port)


LAN_POLL = 15  # seconds between a new computer's looks for its approval ...
LAN_LOOKS = 17  # ... and how many it makes: a window lets a guest in 20 times, one went to the ask


@devices_app.command("pair-window")
@cli_command
def devices_pair_window_cmd(
    minutes: Annotated[
        int, typer.Option("--minutes", min=1, max=60, help="How long the window stays open.")
    ] = 10,
    port: Annotated[int | None, typer.Option("--port", help="The port (default: 47616).")] = None,
    vault: VaultOpt = None,
) -> None:
    """On the FIRST computer: let a new computer on this network ask to join.

    Listens for the length of the window. The app's own listener, when it
    runs, has the same window on its Devices page. Same-network sync stays
    as `keepfold sync lan` set it. Keep this running until the new computer
    has joined."""
    from keepfold import devicekeys, taint
    from keepfold.sync.lan import server
    from keepfold.vault import invalid

    v = open_vault(vault)
    # only Local model only (or an unreadable config) forbids it: with `sync.lan.listen` off the
    # listener lives for the window alone, then stops
    if taint.config_error() or taint.local_model_only():
        raise invalid("Network features are off (Local model only), so this cannot listen.")
    try:
        live = server.Server(v, port=port, pair_discovery=True).start()
    except OSError:
        raise invalid(
            "This computer already listens on that port (the app, or `keepfold sync serve`). Open "
            "the window from the app's Devices page, or stop that listener first."
        ) from None
    live.open_pair_window(minutes * 60)
    typer.echo(f"This computer's ID: {devicekeys.label(live.me)}  (port {live.port})")
    typer.echo(
        f"Open for {minutes} minutes. On the new computer run `keepfold devices pair --lan "
        "--into <empty folder>`, and pick this ID. Ctrl-C closes it."
    )
    if not server.settings().listen:
        typer.echo(
            "Same-network sync is off here (`keepfold sync lan on` turns it on), so this computer "
            "listens only while the window is open."
        )
    seen: set[str] = set()
    end = time.monotonic() + minutes * 60
    try:
        while time.monotonic() < end:
            for kid in set(live.guest_codes) - seen:
                seen.add(kid)
                typer.echo(
                    f"A computer (ID {devicekeys.short_kid(kid)}) asked to join. Run `keepfold "
                    "devices approve` here and type the code the new computer shows."
                )
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        pass
    finally:
        live.stop()


def _lan_target(host: str | None) -> tuple[str, int]:
    """The (address, port) of the computer to pair with: the typed one, or the one found by
    discovery (the person picks by the ID the first computer shows)."""
    from keepfold.sync.lan import client, discover
    from keepfold.sync.lan import server as srv
    from keepfold.vault import invalid

    if host:
        return client.parse_hostport(host)
    found = discover.find_pair_windows(srv.settings().port)
    if not found:
        raise invalid(
            "No computer with an open pairing window answered. On the first computer run "
            "`keepfold devices pair-window` (or open it in the app), then try again; or give its "
            "address with --host."
        )
    for i, (addr, port, label) in enumerate(found, 1):
        typer.echo(f"{i}. ID {label}  {client.format_hostport(addr, port)}")
    if len(found) == 1:
        pick = 1
    else:
        pick = typer.prompt("Which one shows its ID on its screen? Number", type=int)
    if not 1 <= pick <= len(found):
        raise invalid("That is not one of the computers listed.")
    addr, port, _ = found[pick - 1]
    return addr, port


def _joined_ok(expected: str, typed: str | None) -> bool:
    """Is `typed` the code the first computer shows after it approved? Compared in constant time."""
    return hmac.compare_digest((typed or "").strip().encode(), expected.encode())


def _pair_lan(host: str | None, into: Path | None, name: str | None, wait: int) -> None:
    """`devices pair --lan`: ask, show the session code, wait for the approval over the same
    window, then ask for the code the first computer shows once it approved (only that computer
    can show it) and join into `into` (what `devices join` does for a folder)."""
    import shutil

    from keepfold import devicekeys, taint
    from keepfold.sync import pairing, transports
    from keepfold.sync.lan import client
    from keepfold.sync.lan import server as srv
    from keepfold.sync.lan.channel import ChannelError
    from keepfold.vault import Vault, invalid

    if into is None:
        raise invalid("Give --into, a new or empty folder for the vault.")
    if taint.config_error() or taint.local_model_only():  # the switch `sync_peers` also honours
        raise invalid("Network features are off (Local model only), so this cannot pair.")
    # no --host means a broadcast probe, which `sync.lan.discover` gates: turn it on, and say so
    if host is None and not srv.settings().discover:
        _set_lan(discover=True)
        typer.echo(
            "Looking for computers on this network was off. Pairing turned it on, so this computer "
            "now sends a probe on your network. To turn it off, set `discover: false` under "
            "`sync: lan:` in ~/.keepfold/config.yaml."
        )
    address, port = _lan_target(host)
    key = devicekeys.own_sign_key()
    stage = Path.home() / ".keepfold" / "sync" / "lan-join"
    shutil.rmtree(stage, ignore_errors=True)
    try:
        asked = client.guest_pair(address, port, key, _name(name), stage)
    except ChannelError as e:
        raise invalid(
            f"The other computer closed the connection ({e.code}). Its pairing window may be "
            "shut, or someone else is pairing; wait a few seconds and try again."
        ) from None
    who, kid = asked["approver"], asked["entry"]["kid"]
    typer.echo(f"This computer's ID: {devicekeys.short_kid(kid)}")
    typer.echo(f"Connected to {who['name']}, ID {devicekeys.label(who['kid'])}. Check that ID.")
    typer.echo(f"Code: {asked['code']}")
    typer.echo(f"Type this code only on {who['name']}, in `keepfold devices approve`.")
    deadline, looks = time.monotonic() + wait, 1
    while f"{kid}/snapshot.sig" not in _lan_fetch(address, port, key, stage):
        looks += 1
        if time.monotonic() >= deadline or looks > LAN_LOOKS:
            raise invalid(
                f"{who['name']} has not approved this computer yet. Start again when it is "
                "ready: `keepfold devices pair --lan`."
            )
        time.sleep(LAN_POLL)
    typer.echo(f"{who['name']} has approved. It now shows a second code; type it here.")
    for _ in range(pairing.MAX_TRIES):  # never a join on a timeout or on a wrong code
        ask = f"Joined code shown on {who['name']}"
        typed = typer.prompt(ask, default="", show_default=False)  # no terminal: aborts, no join
        if _joined_ok(asked["joined"], typed):
            break
        typer.echo("That is not the code on the first computer.", err=True)
    else:
        shutil.rmtree(stage, ignore_errors=True)
        raise invalid(
            "The joined code did not match, so this computer did not join. If the first computer "
            "shows no code, something other than your computer answered: do not join."
        )
    dest = pairing.join(stage, into)
    shutil.rmtree(stage, ignore_errors=True)
    where = transports.default_relay(devicekeys.devices(Vault(dest))[0]["kid"])
    where.mkdir(parents=True, exist_ok=True)
    taint.write_config(lambda cfg: {"sync": {**(cfg.get("sync") or {}), "folder": str(where)}})
    client.remember_peer(who["kid"], client.format_hostport(address, port))
    _set_lan(discover=True)
    typer.echo(f"vault restored to {dest}\nNext: run `keepfold setup --vault {dest}`.")


def _lan_fetch(address: str, port: int, key, stage: Path) -> list[str]:
    """One look at the first computer: what arrived for this computer, or nothing when it was not
    reachable this time (a gap of 3 s between looks, a window that shut)."""
    from keepfold.sync.lan import client
    from keepfold.sync.lan.channel import ChannelError

    try:
        return client.guest_fetch(address, port, key, stage)
    except ChannelError, OSError:
        return []


@devices_app.command("pair")
@cli_command
def devices_pair_cmd(
    folder: Annotated[
        Path | None, typer.Option("--folder", help="The same sync folder, on this computer.")
    ] = None,
    name: NameOpt = None,
    approver: Annotated[
        str | None, typer.Option("--approver", help="The id of the device that approves this one.")
    ] = None,
    wait: WaitOpt = 1800,
    *,
    lan: Annotated[
        bool, typer.Option("--lan", help="Pair over this network with a computer's open window.")
    ] = False,
    host: Annotated[
        str | None, typer.Option("--host", help="With --lan: its address, as host or host:port.")
    ] = None,
    into: Annotated[
        Path | None, typer.Option("--into", help="With --lan: a new or empty folder for the vault.")
    ] = None,
) -> None:
    """On the NEW computer: ask to join, wait for an answer, then show the code.

    Nothing is written to any vault. On the first computer run `keepfold
    devices approve`. When the code appears here, type it there (only
    there), wait for the folder to sync, then run `keepfold devices join`.
    Run this again before the code shows to keep waiting. After it shows,
    running it again starts over.

    With --lan there is no folder. The first computer runs `keepfold
    devices pair-window`. This one lists it and shows the code. Once the
    first computer has approved, it asks for the joined code that computer
    then shows, and joins into --into. Without --host it looks for the
    window by broadcast, and turns on `sync.lan.discover` first if that
    was off."""
    from keepfold import devicekeys
    from keepfold.sync import pairing, relay

    if lan:
        _pair_lan(host, into, name, wait)
        return
    if folder is None:
        raise typer.BadParameter("give --folder (the sync folder), or --lan for this network")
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
    """On the FIRST computer: answer the waiting device, then type its code.

    The new computer shows its code once this computer has answered it. A match adds the device
    and puts a full encrypted copy of the vault in the folder for it. After a wrong code, start
    again on both computers. A computer that came over the network then also gets a joined code
    here, which you type on that computer."""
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
    done = f"added {record['name']} ({record['kid']}); its copy of the vault is in the folder"
    if "joined_code" in record:  # a LAN guest: its person types this on the new computer
        done += f"\nJoined code: {record['joined_code']}  Type it on {label}; it asks for it now."
    return typer.echo(done)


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
