"""The `night` group: the night passes (reading chats, filing them into topics).

`on` and `off` set whether the app runs them with its chat import (`app.night` in the config),
`status` shows each pass, and `run` does one pass now in the foreground.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import TYPE_CHECKING, Annotated

import typer

from keepfold import taint
from keepfold.cli.common import JsonOpt, VaultOpt, cli_command, echo_json, open_vault

if TYPE_CHECKING:
    from keepfold.vault import Vault

night_app = typer.Typer(
    no_args_is_help=True,
    help="The night passes: read chats and file them into topics.\n\n"
    "Turn them on or off, see their status, or run one now.",
)


NIGHT_WAIT = {
    "wait_idle": "the PC to be idle and plugged in (or the search model in memory)",
    "wait_model": "the search model (keepfold model download)",
    "waiting": "its turn",
}


NIGHT_COUNTS = {
    "done": "filed",
    "changed": "changed by you meanwhile",
    "failed": "failed",
    "unsure": "unsure",
    "below": "below the floor",
    "unread": "no vector yet",
    "coding": "coding sessions (no Projects topic)",
    "left": "left",
}


def _night_app(v: Vault):
    """What a night pass reads of the app (night.passes' `fn(app, until)`), for the CLI."""
    import threading
    import types

    return types.SimpleNamespace(root=v.root, read_only=lambda: "", reviewing=threading.Lock())


def _night_counts(c: dict) -> str:
    keys = [*(k for k in NIGHT_COUNTS if k in c), *(k for k in c if k not in NIGHT_COUNTS)]
    return (
        ", ".join(f"{NIGHT_COUNTS.get(k, k)} {c[k]}" for k in keys if not k.startswith("wait"))
        or "nothing to do"
    )


def _night_pass_json(name: str, p: dict) -> dict:
    """One pass of `night status --json`: the facts its text lines are made from."""
    from keepfold.night import health

    last = p.get("last_run") or p.get("last_ok")
    return {
        "name": name,
        "label": health.PASSES.get(name, name),
        "last_run": f"{datetime.fromtimestamp(last):%Y-%m-%d %H:%M}" if last else None,
        "counts": p.get("counts") or None,
        "waiting": p.get("waiting") or None,
        "fails": p.get("fails") or 0,
        "last_error": p.get("last_error"),
    }


@night_app.command("status")
@cli_command
def night_status(json_out: JsonOpt = False, vault: VaultOpt = None) -> None:
    """Show each night pass: on or off, its last run and result, what it waits for.

    On or off is the `app.night` setting."""
    from keepfold import flags
    from keepfold.night import health, passes

    v = open_vault(vault)
    on = flags.night()
    rows = {p["name"]: p for p in health.view(v.root)["passes"]}
    if json_out:
        echo_json(
            {"on": on, "passes": [_night_pass_json(n, rows.get(n) or {}) for n in passes._passes]}
        )
        return
    for name in passes._passes:
        p = rows.get(name) or {}
        typer.echo(f"{health.PASSES.get(name, name)} ({name}): {'on' if on else 'off'}")
        last = p.get("last_run") or p.get("last_ok")
        typer.echo(
            "  last run: " + (f"{datetime.fromtimestamp(last):%Y-%m-%d %H:%M}" if last else "never")
        )
        if p.get("counts"):
            typer.echo(f"  last result: {_night_counts(p['counts'])}")
        if p.get("waiting"):
            typer.echo(f"  waiting for {NIGHT_WAIT.get(p['waiting'], p['waiting'])}")
        if p.get("fails"):
            typer.echo(f"  failing: {p['fails']} in a row ({p.get('last_error')})")
    if not on:
        typer.echo(
            "The night passes are off; `keepfold night on` turns them on (they run "
            "while the Keepfold app is open)."
        )


def _set_night(on: bool) -> None:
    taint.write_config(
        lambda cfg: {
            "app": {**(cfg["app"] if isinstance(cfg.get("app"), dict) else {}), "night": on}
        }
    )


@night_app.command("on")
@cli_command
def night_on() -> None:
    """Turn the night passes on: the app runs them with its chat import.

    Sets `app.night: true`."""
    _set_night(True)
    typer.echo("Night passes: on.")


@night_app.command("off")
@cli_command
def night_off() -> None:
    """Turn the night passes off (`app.night: false`)."""
    _set_night(False)
    typer.echo("Night passes: off.")


@night_app.command("run")
@cli_command
def night_run(
    pass_: Annotated[
        str,
        typer.Option("--pass", help="The pass to run: file (into topics) or extract (read chats)."),
    ] = "file",
    vault: VaultOpt = None,
) -> None:
    """Run one night pass now, in the foreground.

    Works whether the night passes are on or off; the file pass loads the search model if it is not
    in memory. Prints what it did."""
    import math

    from keepfold.events import EventLog
    from keepfold.night import file as night_file
    from keepfold.night import health, passes
    from keepfold.vault import VaultError

    if pass_ not in passes._passes:
        raise VaultError(
            "invalid_argument",
            f"No night pass {pass_!r}; the passes are {', '.join(passes._passes)}.",
        )
    v = open_vault(vault)
    a, n0 = _night_app(v), len(list(EventLog(v).iter_events()))
    if pass_ == night_file.PASS:
        out = health.step(pass_, lambda: night_file.run(a, math.inf, now=True), a)
    else:
        out = health.step(
            pass_, lambda: passes._passes[pass_](a, time.monotonic() + passes.CAP_S), a
        )
    out = out if isinstance(out, dict) else {}
    if out.get("waiting"):
        wait = next((k for k in out if k.startswith("wait_")), "waiting")
        typer.echo(f"Waiting for {NIGHT_WAIT.get(wait, wait)}.")
        return
    typer.echo(_night_counts(out))
    filed = [
        it
        for e in list(EventLog(v).iter_events())[n0:]
        if (e.get("payload") or {}).get("kind") == "filed"
        for it in e["payload"].get("items") or ()
    ]
    for it in filed:
        typer.echo(f"  {it.get('page')} -> {', '.join(it.get('hubs') or [])}")
