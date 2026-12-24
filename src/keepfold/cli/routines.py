"""The `routines` group: the timed rules the Keepfold app runs (keepfold.routines).

`list` shows them, `on` and `off` switch one, `set` adds or changes one, `test` is a dry run that
writes nothing, and `run` does one rule's action now. Only the owner sets a rule: no AI app can.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

import typer

from keepfold.cli.common import JsonOpt, VaultOpt, cli_command, echo_json, open_vault

routines_app = typer.Typer(
    no_args_is_help=True,
    help="Timed rules the Keepfold app runs: a weekly review, the night passes, a backup.\n\n"
    "Triggers: daily HH:MM, weekly <mon..sun> HH:MM, every <N>h or <N>m, quiet <N>m, "
    "before <assessment> <N>d.",
)


def _rules(v) -> list[dict]:
    from keepfold import routines

    return routines.load(v)


def _find(rules: list[dict], rid: str) -> dict:
    from keepfold.vault import VaultError

    for r in rules:
        if r["id"] == rid:
            return r
    raise VaultError(
        "invalid_argument", f"No routine {rid!r}; they are {', '.join(r['id'] for r in rules)}."
    )


@routines_app.command("list")
@cli_command
def routines_list(json_out: JsonOpt = False, vault: VaultOpt = None) -> None:
    """Show each routine: on or off, its trigger and action, its last run."""
    from keepfold import routines

    v = open_vault(vault)
    rules, st = _rules(v), routines.state(v)
    rows = [{**r, "last": st.get(r["id"], {})} for r in rules]
    if json_out:
        echo_json({"routines": rows})
        return
    for r in rows:
        last = r["last"]
        ran = f"last run {last.get('ran', '')[:16]}{'' if last.get('ok', True) else ' (failed)'}"
        typer.echo(
            f"{r['id']}: {'on' if r['on'] else 'off'}, {r['trigger']} -> {r['action']}"
            + (f" (after {r['quiet']} quiet minutes)" if r.get("quiet") else "")
            + (f"; {ran}" if last.get("ran") else "")
            + (f"; ignored: {r['error']}" if r.get("error") else "")
        )


def _switch(rid: str, on: bool, vault) -> None:
    from keepfold import routines

    v = open_vault(vault)
    rules = _rules(v)
    _find(rules, rid)["on"] = on
    routines.save(v, rules)
    typer.echo(f"Routine {rid}: {'on' if on else 'off'}.")


@routines_app.command("on")
@cli_command
def routines_on(rid: Annotated[str, typer.Argument(metavar="ID")], vault: VaultOpt = None) -> None:
    """Turn a routine on."""
    _switch(rid, True, vault)


@routines_app.command("off")
@cli_command
def routines_off(rid: Annotated[str, typer.Argument(metavar="ID")], vault: VaultOpt = None) -> None:
    """Turn a routine off."""
    _switch(rid, False, vault)


@routines_app.command("set")
@cli_command
def routines_set(
    rid: Annotated[str, typer.Argument(metavar="ID")],
    *,
    trigger: Annotated[str, typer.Option("--trigger", help="For example 'daily 18:00'.")],
    action: Annotated[str, typer.Option("--action", help="notify, week, night, import, ...")],
    quiet: Annotated[int | None, typer.Option("--quiet", help="Wait for N quiet minutes.")] = None,
    template: Annotated[
        str | None, typer.Option("--template", help="notify: review, deadline.")
    ] = None,
    vault: VaultOpt = None,
) -> None:
    """Add a routine, or change the one with this ID (it keeps its on or off)."""
    from keepfold import routines
    from keepfold.vault import VaultError

    v = open_vault(vault)
    rules = _rules(v)
    old = next((r for r in rules if r["id"] == rid), None)
    new = routines._norm(
        {
            "id": rid,
            "trigger": trigger,
            "action": action,
            "on": old["on"] if old else True,
            **({"quiet": quiet} if quiet is not None else {}),
            **({"template": template} if template else {}),
        }
    )
    if new.get("error"):
        raise VaultError("invalid_argument", new["error"])
    routines.save(v, [new if r is old else r for r in rules] + ([] if old else [new]))
    typer.echo(f"Routine {rid}: {trigger} -> {action}.")


@routines_app.command("test")
@cli_command
def routines_test(vault: VaultOpt = None) -> None:
    """Dry run: show which routines would fire now. Runs nothing and writes nothing."""
    from keepfold import routines

    for r in routines.dry_run(open_vault(vault), datetime.now()):
        why = r.get("error") or ("off" if not r["on"] else None)
        typer.echo(f"{r['id']}: {'would fire now' if r['fires'] else why or 'waits for its slot'}")


@routines_app.command("run")
@cli_command
def routines_run(rid: Annotated[str, typer.Argument(metavar="ID")], vault: VaultOpt = None) -> None:
    """Run a routine's action now, in the foreground, whatever its trigger says.

    The actions that need the running app (watched folders) skip."""
    from keepfold import routines

    v = open_vault(vault)
    rule = _find(_rules(v), rid)
    if rule.get("error"):
        typer.echo(f"error: {rule['error']}", err=True)
        raise typer.Exit(2)
    out = routines.run_action(routines.headless_app(v.root), rule)
    typer.echo(f"{rid}: {', '.join(f'{k} {n}' for k, n in (out or {}).items()) or 'done'}")
