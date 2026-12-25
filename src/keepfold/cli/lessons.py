"""The `lessons` group: list the playbooks, log how one worked (outcome) and retire one."""

from __future__ import annotations

import json
from typing import Annotated

import typer

from keepfold import i18n
from keepfold.cli.common import VaultOpt, cli_command, open_vault

lessons_app = typer.Typer(no_args_is_help=True, help="Lessons (playbooks) and how they worked.")


@lessons_app.command("outcome")
@cli_command
def lessons_outcome(
    playbook: str,
    verdict: Annotated[str, typer.Argument(help="helped|hurt|no_effect|confounded")],
    evidence: Annotated[
        str | None, typer.Option(help="One line on why, up to 300 characters.")
    ] = None,
    vault: VaultOpt = None,
) -> None:
    """Record your own verdict on a playbook (it counts the same as an app's report)."""
    from keepfold.events import EventLog, lesson_outcome_payload

    v = open_vault(vault)
    pl = lesson_outcome_payload(
        v,
        {
            "playbook": playbook,
            "verdict": verdict,
            **({"evidence": evidence} if evidence is not None else {}),
        },
    )
    EventLog(v).append(session="cli", kind="log", source="external", fields={"payload": pl})
    typer.echo(f"logged {pl['verdict']} on playbook {pl['playbook']}")


@lessons_app.command("list")
@cli_command
def lessons_list(
    private: Annotated[bool, typer.Option("--private", help="Also list private pages.")] = False,
    json_out: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    vault: VaultOpt = None,
) -> None:
    """List every playbook: served or not, verdict counts, last use and apps.

    Shows why a playbook is not served, and its four verdict counts."""
    from keepfold import lesson_health
    from keepfold.events import EventLog

    v = open_vault(vault)
    rows = lesson_health.listing(v, EventLog(v).iter_events(), private=private)
    if json_out:
        typer.echo(json.dumps(rows, indent=1))
        return
    for r in rows:
        c = r["counts"]
        typer.echo(
            f"{r['id']}: {r['title']} | "
            + (f"not served: {r['reason']}" if r["reason"] else "served")
            + " | "
            + " ".join(f"{k} {n}" for k, n in c.items())
            + f" | last {r['last'] or 'never'}"
            + (f" | {', '.join(r['clients'])}" if r["clients"] else "")
        )
    if not rows:
        typer.echo(i18n.t("No playbooks."))


@lessons_app.command("retire")
@cli_command
def lessons_retire(
    playbook: str,
    why: Annotated[
        str | None,
        typer.Option(help="Why, in a line; else the reason Keepfold stopped serving it."),
    ] = None,
    vault: VaultOpt = None,
) -> None:
    """Retire a playbook.

    Its tag becomes playbook-past and a line joins its Past section. The page stays; tag it playbook
    again to revive it. `keepfold undo <session>` takes it back."""
    from keepfold import lesson_health
    from keepfold.tools.keepfold import Keepfold

    core = Keepfold(open_vault(vault), build=False)  # a page edit: no index
    core._ready.set()
    core.app_clicks = True  # you typed it: the write is the owner's own, as a click in the app
    try:
        lesson_health.retire(core, playbook, why or "")
    finally:
        if core.sessions.current is not None:
            core.sessions.close(summary=f"Retired playbook {playbook}")
    typer.echo(f"retired playbook {playbook}")
