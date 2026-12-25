"""Maintenance commands on the vault's pages: `lint`, `agent-text`, `relink`, `rollups`,
`reflect` and `pack`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

import typer

from keepfold import i18n
from keepfold.cli.common import VaultOpt, cli_command, open_vault
from keepfold.cli.root import app


@app.command("lint")
@cli_command
def lint_cmd(
    findability: Annotated[
        bool,
        typer.Option(
            "--findability",
            help="Also check that each long page's own deep text finds it "
            "(top 3; keyword only without the model). Report only.",
        ),
    ] = False,
    vault: VaultOpt = None,
) -> None:
    """List vault problems to fix and add a line to log.md.

    Exits 1 when it lists any problem, 0 when the vault is clean."""
    from keepfold import lint as lint_mod
    from keepfold import render
    from keepfold.events import local_day

    v = open_vault(vault)
    findings, totals = lint_mod.lint_report(v)
    lost: list = []
    for f in findings:
        typer.echo(render.term(f"{f['kind']}: {f['id']} - {f['detail']}"))
    more = lint_mod.not_shown(findings, totals)
    typer.echo(f"{len(findings)} findings" + (f" (not shown: {more})" if more else ""))
    if findability:
        from keepfold import semantic

        embed = semantic.embedder_at(v.root)  # never downloads; None: keyword only
        lost = lint_mod.findability(v, embed)
        for f in lost:
            typer.echo(render.term(f"{f['kind']}: {f['id']} - {f['detail']}"))
        typer.echo(
            f"{len(lost)} pages not findable by their own text"
            + ("" if embed else " (keyword only: no model)")
        )
    v.append_log(local_day(datetime.now(UTC)), "lint", f"{len(findings)} findings")
    if findings or lost:  # like grep: 1 = it found something to fix
        raise typer.Exit(1)


@app.command("agent-text")
@cli_command
def agent_text_cmd(vault: VaultOpt = None) -> None:
    """Print every fixed string an AI app can see.

    Server instructions, tool descriptions, next hints, SKILL.md, hook templates and the rule-file
    block, then their size per app profile."""
    from keepfold import agent_text, profiles
    from keepfold.vault import VaultError

    srcs = agent_text.sources()
    for label, channel, text in srcs:
        typer.echo(f"== {label} [{channel}] ({len(text)} chars) ==\n{text}\n")
    try:  # the owner's profiles when a vault is set; DEFAULT otherwise (no vault text is read)
        data = profiles.load(open_vault(vault))
    except VaultError:
        data = profiles.DEFAULT
    typer.echo("== chars per app profile ==")
    for name, n in agent_text.sizes(data, srcs):
        typer.echo(f"{name}: {n} ({', '.join(sorted(agent_text.channels(name)))})")


@app.command("relink")
@cli_command
def relink_cmd(
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Report what would change; write nothing.")
    ] = False,
    vault: VaultOpt = None,
) -> None:
    r"""Add the links Obsidian's graph needs and fix broken ones.

    Adds the [\[links]] Obsidian's graph needs (session -> day -> month -> topic map, the people
    hub, frontmatter edges as "[\[id]]"), fixes near-miss links, escapes junk ones, and reports
    unresolved links."""
    from keepfold import relink

    out = relink.run(open_vault(vault), dry_run=dry_run)
    for line in relink.report_lines(out):
        typer.echo(line)
    typer.echo("dry run: nothing written" if dry_run else "written")


@app.command("rollups")
@cli_command
def rollups_cmd(
    since: Annotated[
        str | None, typer.Option(help="Only periods ending in or after this month (YYYY-MM).")
    ] = None,
    vault: VaultOpt = None,
) -> None:
    """Write the week, month and year rollup pages in rollups/.

    Counts and top items per source, built by code, no model. Only pages whose text changed are
    written."""
    from keepfold import rollups

    out = rollups.run(open_vault(vault), since)
    typer.echo(
        "rollups: nothing changed"
        if out is None
        else f"rollups: {out['written']} written, {out['kept']} unchanged, {out['removed']} removed"
    )


@app.command("reflect")
@cli_command
def reflect_cmd(vault: VaultOpt = None) -> None:
    """Show the reflect pack.

    Unconfirmed lines, emerging clusters, old fleeting lines and the week."""
    from keepfold import reflect as reflect_mod
    from keepfold import render
    from keepfold.catalog import Catalog

    v = open_vault(vault)
    out = reflect_mod.reflect(v, Catalog.load(v), datetime.now(UTC))
    typer.echo(
        f"Unconfirmed about-me lines: {len(out['unconfirmed'])}"
        + (
            f" ({out['unconfirmed_dropped']} older than 60 days not shown)"
            if out["unconfirmed_dropped"]
            else ""
        )
    )
    for u in out["unconfirmed"]:
        typer.echo(
            render.term(f"  - {u['text']}" + (f" (since {u['since']})" if u["since"] else ""))
        )
    typer.echo(f"Emerging clusters: {len(out['emerging'])}")
    for c in out["emerging"]:
        typer.echo(
            render.term(
                f"  - {c['suggested_title']}: {', '.join(c['members'])} "
                f"(shared: {', '.join(c['shared'])})"
            )
        )
    typer.echo(f"Old fleeting lines: {len(out['old_fleeting'])}")
    for f in out["old_fleeting"]:
        typer.echo(render.term(f"  - {f['text']} (since {f['since']})"))
    w = out["week"]
    typer.echo(
        f"Week {w['from']} to {w['to']}: {w['sessions']} sessions, "
        f"{w['correct']}/{w['grades']} correct, {len(w['changed'])} concepts changed"
    )


@app.command("pack")
@cli_command
def pack_cmd(
    name: Annotated[
        str, typer.Argument(help="general, coding, writing, interview, research or review")
    ],
    chars: Annotated[int, typer.Option("--chars", help="the most characters: 1500 or 5000")] = 1500,
    vault: VaultOpt = None,
) -> None:
    """Print a context pack to paste into a web chat (ChatGPT, Gemini).

    Your pinned core, then the pack's preference lines, at most 1,500 (or 5,000) characters, never a
    private page."""
    from keepfold import packs, render

    if name not in packs.PACKS:
        typer.echo(f"error: the pack is one of {', '.join(packs.PACKS)}.", err=True)
        raise typer.Exit(2)
    if chars not in packs.SIZES:
        typer.echo(i18n.t("error: --chars is 1500 or 5000."), err=True)
        raise typer.Exit(2)
    text = packs.pack(open_vault(vault), name, chars)
    if not text:
        typer.echo(
            i18n.t("Nothing to pack yet: add lines to me/core.md or me/preferences.md."), err=True
        )
        raise typer.Exit(1)
    typer.echo(render.term(text))
