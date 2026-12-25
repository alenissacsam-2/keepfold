"""The `toolkit` group: the skills and MCP servers your AI apps hold, and your design taste.

`scan` reads the skill folders and MCP config names on this computer (never a skill's text beyond
its name and description, never a config value) into the vault, `list` shows what AI apps are
told, `tag` and `decline` are yours to set, `taste` lists or saves the questions to ask you.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from keepfold import i18n
from keepfold.cli.common import JsonOpt, VaultOpt, cli_command, echo_json, open_vault

toolkit_app = typer.Typer(
    no_args_is_help=True,
    help="The skills and tools your AI apps have, and the taste you told them.\n\n"
    "Scan this computer, see the list, or tell Keepfold which skill to use for what.",
)
_KINDS = typer.Argument(help="One or more kinds: design, motion, video, slides, security ...")


def _today() -> str:
    from keepfold.events import local_day

    return local_day(datetime.now(UTC))


@toolkit_app.command("scan")
@cli_command
def toolkit_scan(
    taste: Annotated[
        bool, typer.Option("--taste", help="Also add taste questions to Review.")
    ] = False,
    vault: VaultOpt = None,
    json_out: JsonOpt = False,
) -> None:
    """Read the skills and MCP server names of your AI apps into the vault.

    Reads each skill's name and description and each MCP config's server names only."""
    from keepfold import semantic
    from keepfold.toolkit import store

    v = open_vault(vault)
    out = store.maintain(v, Path.home(), dict(os.environ), _today(), semantic.embedder_at(v.root))
    if taste:
        out["taste"] = _seed(v)
    if json_out:
        echo_json(out)
        return
    typer.echo(
        f"{out['skills']} skills, {out['mcp']} MCP servers; "
        f"{len(out['added'])} added, {len(out['removed'])} removed"
        + (f", {out['embedded']} embedded" if out["embedded"] else "")
    )
    for n in out.get("taste", []):
        typer.echo(f"asked in Review: {n}")


def _seed(v) -> list[str]:
    from keepfold import claims
    from keepfold.events import EventLog
    from keepfold.toolkit import store, taste

    rows = claims.tiers(v, EventLog(v).iter_events())
    return taste.seed(v, store.load(v), rows, _today())


@toolkit_app.command("list")
@cli_command
def toolkit_list(
    kind: Annotated[str | None, typer.Option(help="Only skills of this kind.")] = None,
    vault: VaultOpt = None,
    json_out: JsonOpt = False,
) -> None:
    """List the skills Keepfold tells AI apps about, with each one's kinds and source."""
    from keepfold.toolkit import store

    v = open_vault(vault)
    snap = store.load(v)
    rows = [
        {"name": s["name"], "source": s["source"], "kinds": list(store.kinds_of(snap, s))}
        for s in snap["skills"]
    ]
    rows = [r for r in rows if kind is None or kind in r["kinds"]]
    if json_out:
        echo_json({"skills": rows, "mcp": [m["name"] for m in snap["mcp"]]})
        return
    for r in rows:
        typer.echo(f"{r['name']} | {', '.join(r['kinds']) or '-'} | {r['source']}")
    if not rows:
        typer.echo(i18n.t("No skills; run `keepfold toolkit scan`."))


@toolkit_app.command("tag")
@cli_command
def toolkit_tag(
    skill: str,
    kinds: Annotated[list[str] | None, _KINDS] = None,
    vault: VaultOpt = None,
) -> None:
    """Set the kinds of task a skill is for. With no kinds, give it back to the rules."""
    from keepfold.toolkit import store

    store.set_tags(open_vault(vault), skill, kinds or [])
    typer.echo(f"{skill}: {', '.join(kinds) if kinds else 'back to the rules'}")


@toolkit_app.command("decline")
@cli_command
def toolkit_decline(
    skill: str,
    kinds: Annotated[list[str] | None, _KINDS] = None,
    vault: VaultOpt = None,
) -> None:
    """Never serve a skill for these kinds of task. With no kinds, lift the decline."""
    from keepfold.toolkit import store

    store.decline(open_vault(vault), skill, kinds or [])
    typer.echo(f"{skill}: " + (f"never for {', '.join(kinds)}" if kinds else "decline lifted"))


@toolkit_app.command("taste")
@cli_command
def toolkit_taste(
    save: Annotated[bool, typer.Option("--save", help="Add the questions to Review.")] = False,
    vault: VaultOpt = None,
) -> None:
    """Show the taste questions Keepfold would ask you; --save puts them in Review."""
    from keepfold import claims
    from keepfold.events import EventLog
    from keepfold.toolkit import store, taste

    v = open_vault(vault)
    rows = claims.tiers(v, EventLog(v).iter_events())
    snap = store.load(v)
    lines = (
        taste.seed(v, snap, rows, _today())
        if save
        else taste.candidates(v, snap, rows, _today())[:5]
    )
    for line in lines:
        typer.echo(line)
    if not lines:
        typer.echo(i18n.t("No new taste questions."))


@toolkit_app.command("report")
@cli_command
def toolkit_report(vault: VaultOpt = None, json_out: JsonOpt = False) -> None:
    """Show how often each skill was served and how often it was used.

    A skill with no recorded use is unmeasured, not healthy."""
    from keepfold import procedures
    from keepfold.events import EventLog
    from keepfold.toolkit import report

    v = open_vault(vault)
    rows = report.served_vs_used(v, procedures.runs(EventLog(v).iter_events()), _today())
    if json_out:
        echo_json({"skills": rows})
        return
    for r in rows:
        also = f"; same kinds as {', '.join(r['overlap'])}" if r["overlap"] else ""
        typer.echo(f"{r['name']}: served {r['served']}, used {r['used']} ({r['status']}){also}")
    if not rows:
        typer.echo(i18n.t("Nothing served yet."))
