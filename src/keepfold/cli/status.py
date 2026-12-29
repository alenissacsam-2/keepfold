"""`keepfold status`: one read-only screen of how this computer's Keepfold stands.

It opens nothing for writing and downloads nothing: each fact comes from the probe `doctor` or
the app's Status page already uses. Exit 3 when no vault is set up (2 is bad usage, 75 a
temporary failure).
"""

import json
import sys
from pathlib import Path

import typer

from keepfold.cli.common import JsonOpt, VaultOpt, echo_json
from keepfold.cli.root import app, examples

NOT_SET_UP = 3  # the exit code for "no vault yet"


def _brain(root: Path) -> dict:
    from keepfold import brain_proto, pids

    try:
        found = json.loads(
            brain_proto.paths(brain_proto.vault_key(root)).json.read_text(encoding="utf-8")
        )
        pid = int(found["pid"])
    except OSError, ValueError, KeyError, TypeError:
        return {"running": False, "pid": None}
    live = pids.alive(pid)
    return {"running": live, "pid": pid if live else None}


def _index(root: Path) -> dict:
    from keepfold import index_ro

    got = index_ro.summary(root)
    if got is None:
        return {"state": "absent", "pages": None}
    return {"state": "ready" if got[1] else "building", "pages": got[0]}


def _local_llm() -> dict:
    from keepfold import localllm
    from keepfold.taint import config

    conf = config()
    if not localllm.enabled(conf):
        return {"enabled": False, "reachable": False}
    got = localllm.status(conf)
    return {"enabled": True, "reachable": got["runner"] is not None and not got["error"]}


def _last_sync(root: Path) -> str | None:
    """ISO time of the last finished sync round, None when sync is not set up or never ran."""
    from datetime import datetime

    from keepfold.sync import engine, relay
    from keepfold.vault import Vault, VaultError

    if relay.configured() is None:
        return None
    try:
        last = engine.status(Vault(root))["last_ok"]
    except VaultError:
        return None
    return datetime.fromtimestamp(last).isoformat(timespec="minutes") if last else None


def _linger() -> bool | None:
    """Linux user-systemd linger: True on, False off, None when it does not apply."""
    if not sys.platform.startswith("linux") or not Path("/run/systemd/system").is_dir():
        return None
    from keepfold.doctor import server

    rows = server.check_linger()
    return rows[0][0] == "PASS" if rows else None


def _ssh_guard(root: Path) -> dict:
    from keepfold import fde, remote_guard, taint

    ok, _ = remote_guard.allowed(root, probe=fde.cached)
    remote = taint.config().get("remote")
    return {
        "over_ssh": remote_guard.over_ssh(),
        "would_refuse": not ok,
        "override": isinstance(remote, dict) and remote.get(remote_guard.OVERRIDE) is True,
    }


def snapshot(root: Path) -> dict:
    """Every fact `keepfold status` prints, as the one dict `--json` prints."""
    from keepfold import app_running, fde, semantic, update, vault_format
    from keepfold.gpu import detect
    from keepfold.night import schedule
    from keepfold.remote import REMOTE_PROTOCOL

    fmt = vault_format.state(root)
    gpu = detect.state()
    disk = fde.cached(root)
    preset = semantic.active(root)
    return {
        "version": update.current(),
        "remote_protocol": REMOTE_PROTOCOL,
        "vault": {"path": str(root), "exists": root.is_dir()},
        "format": {"state": fmt.status, "version": fmt.vault_format},
        "brain": _brain(root),
        "index": _index(root),
        "model": {"preset": preset, "downloaded": semantic.downloaded(preset)},
        "gpu": {
            "name": gpu["name"],
            "usable": bool(gpu["usable"]),
            "pack": gpu["pack"] is not None,
        },
        "local_llm": _local_llm(),
        "last_sync": _last_sync(root),
        "app_running": app_running.running_url() is not None,
        "night_schedule": schedule.status(),
        "linger": _linger(),
        "disk_encryption": {"state": disk.state, "method": disk.method},
        "ssh_guard": _ssh_guard(root),
    }


def _lines(s: dict) -> list[str]:
    yes = {True: "yes", False: "no", None: "n/a"}
    brain, llm, night, ssh = s["brain"], s["local_llm"], s["night_schedule"], s["ssh_guard"]
    disk = f"{s['disk_encryption']['state']} {s['disk_encryption']['method']}".rstrip()
    return [
        f"version: {s['version']} (remote protocol {s['remote_protocol']})",
        f"vault: {s['vault']['path']} ({s['format']['state']})",
        f"brain: {'running, pid ' + str(brain['pid']) if brain['running'] else 'off'}",
        f"index: {s['index']['state']}, {s['index']['pages']} pages",
        f"search model: {s['model']['preset']}, downloaded {yes[s['model']['downloaded']]}",
        f"gpu: {s['gpu']['name'] or 'none'}",
        "local model: "
        + (("reachable" if llm["reachable"] else "not running") if llm["enabled"] else "off"),
        f"last sync: {s['last_sync'] or 'never'}",
        f"app running: {yes[s['app_running']]}",
        f"night schedule: {'on' if night['on'] else 'off'} ({night['kind']}); "
        f"linger: {yes[s['linger']]}",
        f"disk encryption: {disk}",
        f"ssh: over ssh {yes[ssh['over_ssh']]}, would refuse {yes[ssh['would_refuse']]}, "
        f"override {yes[ssh['override']]}",
    ]


@app.command("status", epilog=examples("keepfold status", "keepfold status --json"))
def status_cmd(vault: VaultOpt = None, as_json: JsonOpt = False) -> None:
    """Show how Keepfold stands here: vault, brain, index, model, sync, app.

    Read-only; changes and downloads nothing. Exit 3 when no vault is set up."""
    from keepfold.vault import VaultError, vault_dir

    try:
        root = vault_dir(vault)
    except VaultError as e:
        typer.echo(f"{e} Run `keepfold app` or `keepfold setup` first.", err=True)
        raise typer.Exit(NOT_SET_UP) from None
    snap = snapshot(root)
    if as_json:
        echo_json(snap)
    else:
        typer.echo("\n".join(_lines(snap)))
