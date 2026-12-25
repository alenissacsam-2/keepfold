"""The `night` group: the night passes (reading chats, filing them into topics).

`on` and `off` set whether the app runs them with its chat import (`app.night` in the config),
`status` shows each pass, and `run` does one pass (or every pass, `--all`) now in the foreground.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import TYPE_CHECKING, Annotated

import typer

from keepfold import i18n, taint
from keepfold.cli.common import JsonOpt, VaultOpt, cli_command, echo_json, open_vault
from keepfold.cli.night_schedule import schedule_app

if TYPE_CHECKING:
    from keepfold.vault import Vault

night_app = typer.Typer(
    no_args_is_help=True,
    help="The night passes: read chats and file them into topics.\n\n"
    "Turn them on or off, see their status, or run one now.",
)


night_app.add_typer(schedule_app, name="schedule")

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
    "checkpoints": "checkpoints written",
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


def _night_pass_facts(name: str, p: dict) -> dict:
    """One pass of `night status`, as the facts its text lines (and `--json`) are made from."""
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


def _print_night_pass(f: dict, on: bool) -> None:
    typer.echo(f"{f['label']} ({f['name']}): {'on' if on else 'off'}")
    typer.echo("  last run: " + (f["last_run"] or "never"))
    if f["counts"]:
        typer.echo(f"  last result: {_night_counts(f['counts'])}")
    if f["waiting"]:
        typer.echo(f"  waiting for {NIGHT_WAIT.get(f['waiting'], f['waiting'])}")
    if f["fails"]:
        typer.echo(f"  failing: {f['fails']} in a row ({f['last_error']})")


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
    facts = [_night_pass_facts(name, rows.get(name) or {}) for name in passes._passes]
    if json_out:
        found = health.gap(v.root)
        echo_json({"on": on, "passes": facts, "gap": health.gap_text(found) if found else None})
        return
    for f in facts:
        _print_night_pass(f, on)
    if found := health.gap(v.root):
        typer.echo(health.gap_text(found))
    if not on:
        typer.echo(
            i18n.t(
                "The night passes are off; `keepfold night on` turns them on (they run "
                "while the Keepfold app is open)."
            )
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
    typer.echo(i18n.t("Night passes: on."))


@night_app.command("off")
@cli_command
def night_off() -> None:
    """Turn the night passes off (`app.night: false`)."""
    _set_night(False)
    typer.echo(i18n.t("Night passes: off."))


def _run_pass(a, name: str, *, cap: bool) -> dict:
    """One pass in the foreground through health.step. The file pass skips its idle gate (the owner
    asked); it has no deadline for a single `--pass` and CAP_S under `--all`, like every pass."""
    import math

    from keepfold.night import file as night_file
    from keepfold.night import health, passes

    until, fn = time.monotonic() + passes.CAP_S, passes._passes[name]
    if name == night_file.PASS:
        out = health.step(name, lambda: night_file.run(a, until if cap else math.inf, now=True), a)
    else:
        out = health.step(name, lambda: fn(a, until), a)
    return out if isinstance(out, dict) else {}


def _say_result(out: dict, filed: list, *, prefix: str = "") -> None:
    """What one pass did: its counts, or what it waits for, then the filings (file pass)."""
    if out.get("waiting"):
        wait = next((k for k in out if k.startswith("wait_")), "waiting")
        typer.echo(f"{prefix}Waiting for {NIGHT_WAIT.get(wait, wait)}.")
        return
    typer.echo(f"{prefix}{_night_counts(out)}")
    for it in filed:
        typer.echo(f"  {it.get('page')} -> {', '.join(it.get('hubs') or [])}")


@night_app.command("run")
@cli_command
def night_run(
    pass_: Annotated[
        str,
        typer.Option("--pass", help="The pass to run: file (into topics) or extract (read chats)."),
    ] = "file",
    all_: Annotated[
        bool, typer.Option("--all", help="Run every pass once, 30 seconds each, not one.")
    ] = False,
    vault: VaultOpt = None,
) -> None:
    """Run one night pass now, in the foreground, or every pass with --all.

    Works whether the night passes are on or off; the file pass loads the search model if it is not
    in memory. Prints what it did."""
    from keepfold.events import EventLog
    from keepfold.night import passes
    from keepfold.vault import VaultError

    if not all_ and pass_ not in passes._passes:
        raise VaultError(
            "invalid_argument",
            f"No night pass {pass_!r}; the passes are {', '.join(passes._passes)}.",
        )
    v = open_vault(vault)
    a = _night_app(v)
    for name in list(passes._passes) if all_ else [pass_]:
        n0 = len(list(EventLog(v).iter_events()))
        try:
            out = _run_pass(a, name, cap=all_)
        except Exception as e:  # noqa: BLE001  (--all goes on; health.step recorded it)
            if not all_:
                raise
            typer.echo(f"{name}: failed ({type(e).__name__})")
            continue
        filed = [
            it
            for e in list(EventLog(v).iter_events())[n0:]
            if (e.get("payload") or {}).get("kind") == "filed"
            for it in e["payload"].get("items") or ()
        ]
        _say_result(out, filed, prefix=f"{name}: " if all_ else "")
