"""The daily study commands (`brief`, `today`, `dashboard`, `void`, `replay`) and `study`.

Levels are folded from events, so `replay` only restamps `keepfold_status` and `keepfold_next`
on the concept notes where they differ. Note text printed here is escaped.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, NamedTuple

import typer

from keepfold import i18n
from keepfold.cli.catalog import state_reason, sync_report_lines
from keepfold.cli.common import (
    JsonOpt,
    VaultOpt,
    cli_command,
    echo_json,
    open_vault,
    refuse_if_excluded,
)
from keepfold.cli.root import app, examples

if TYPE_CHECKING:
    from keepfold.vault import Vault

FIRST_STEPS = (
    "To start: 1. add a test date (tell any Claude chat, or add one in assessments/); "
    "2. run /keepfold in Claude; 3. import your notes or chats with "
    "`keepfold import <file>`."
)


def _today_line(it: dict) -> str:
    from keepfold import levels
    from keepfold.catalog import legacy_slug, page_slug

    state = it["state"]
    head = f"{levels.GLYPH[state]} {levels.LABEL[state]}" if state else "- Plan step"
    # the id only when it says something the title doesn't ("Sorting", not "Sorting (sorting)")
    name = (
        it["title"]
        if not it["id"] or it["id"] in (page_slug(it["title"]), legacy_slug(it["title"]))
        else f"{it['title']} ({it['id']})"
    )
    return f"{head}: {name} [{it['why']}]"


def _print_today(
    v: Vault, now: datetime, minutes: int | None = None, *, quiet: bool = False
) -> list[dict]:
    """Print Today (cut to `minutes` when given) and return the whole plan for Today.md.
    `quiet` prints nothing: the caller prints the JSON form instead."""
    from keepfold import planner, render
    from keepfold.catalog import Catalog
    from keepfold.events import EventLog, local_day

    catalog, day = Catalog.load(v), local_day(now)
    states, _ = planner.current_states(v, day, catalog)
    items = planner.today(v, catalog, states, now=now)
    if quiet:
        return items
    typer.echo("## Today")
    shown = planner.fit(items, minutes) if minutes else items
    for it in shown:
        typer.echo(render.term(_today_line(it)))
    if minutes and shown:
        typer.echo(f"Time: {planner.budget_note(shown, minutes)}")
    if not items:  # "done" only after work today; a vault never graded gets first steps
        events = list(EventLog(v).iter_events())
        typer.echo(i18n.t("Nothing planned yet."))
        if not any(e.get("kind") == "grade" for e in events):
            typer.echo(FIRST_STEPS)
        elif any(e.get("day") == day for e in events):
            typer.echo(i18n.t("Done for today ✓"))
    return items


def _today_json(items: list[dict], minutes: int | None) -> dict:
    """{items: [{id, title, state, why}], budget}: the rows `_today_line` prints (state null is
    a plan step), the same cut to `minutes`, and the "Time:" note (null when none is printed)."""
    from keepfold import planner, render

    shown = planner.fit(items, minutes) if minutes else items
    rows = [
        {
            "id": it["id"],
            "title": render.term(it["title"]),
            "state": it["state"],
            "why": render.term(it["why"]),
        }
        for it in shown
    ]
    budget = planner.budget_note(shown, minutes) if minutes and shown else None
    return {"items": rows, "budget": budget}


@app.command()
@cli_command
def brief(vault: VaultOpt = None) -> None:
    """Print BRIEF.md, the teaching contract verbatim, and Today."""
    refuse_if_excluded("print the brief")
    v = open_vault(vault)
    for rel in ("BRIEF.md", "me/teaching-contract.md"):
        p = v.path_for("me", "teaching-contract") if rel.startswith("me/") else v.root / rel
        if rel == "BRIEF.md" and not p.is_file():  # optional: only a vault you wrote one in
            continue
        text = p.read_bytes().decode("utf-8") if p.is_file() else f"({rel} is missing)\n"
        typer.echo(text.rstrip("\n") + "\n")
    _print_today(v, datetime.now(UTC))


@app.command(
    epilog=examples("keepfold today", "keepfold today --minutes 30", "keepfold today --json")
)
@cli_command
def today(
    minutes: Annotated[
        int | None,
        typer.Option(
            help="Print only what fits a session this long, from 1 to 240 minutes (estimates). "
            "Today.md keeps the whole plan."
        ),
    ] = None,
    vault: VaultOpt = None,
    json_out: JsonOpt = False,
) -> None:
    """Print Today and rewrite Today.md.

    --json prints the same items as one JSON object instead."""
    from keepfold import planner, render
    from keepfold.catalog import Catalog
    from keepfold.events import local_day

    v, now = open_vault(vault), datetime.now(UTC)
    minutes = planner.check_minutes(minutes)
    items = _print_today(v, now, minutes, quiet=json_out)
    if json_out:
        echo_json(_today_json(items, minutes))
    v.write_text(
        v.root / "Today.md",
        render.today_md(
            today=items,
            assessments=planner.assessments(v),
            as_of=local_day(now),
            cues=planner.last_questions(v),
            deadlines=planner.deadlines(v, local_day(now)),
            overdue=planner.overdue_plans(v, local_day(now)),
            applications=planner.applications(v, local_day(now)),
            next_q=planner.next_question(
                v, Catalog.load(v), planner.current_states(v, local_day(now))[0], local_day(now)
            ),
        ),
    )


@app.command()
@cli_command
def dashboard(
    no_open: Annotated[
        bool, typer.Option("--no-open", help="Rewrite index.md only; do not open the app.")
    ] = False,
    relayout: Annotated[
        bool, typer.Option("--relayout", help="Lay the brain out again from scratch.")
    ] = False,
    vault: VaultOpt = None,
) -> None:
    """Rewrite index.md and open the dashboard.

    The dashboard is the Keepfold app's live home; it starts the app as `keepfold app` does when it
    is not running. Export snapshot (the app's Vault page) saves an offline copy."""
    from keepfold import dashboard as dashboard_mod

    v, now = open_vault(vault), datetime.now(UTC)
    if (old := dashboard_mod.retire_old(v)) is not None:
        typer.echo(
            f"Keepfold no longer writes .keepfold/dashboard.html; moved it to {old}", err=True
        )
    if relayout:
        typer.echo(i18n.t("Laying the brain out again…"), err=True)  # a big vault takes a while
        dashboard_mod.build(v, now=now, relayout=True)
    typer.echo(str(dashboard_mod.write_index(v, now=now)))
    if no_open:
        return
    from keepfold.app import server

    if url := server.running_url():  # the open app, not a second one
        if not server.show_window(url):  # the browser app has no window
            server.open_browser(url)
        return
    server.run(v.root, echo=typer.echo)


@app.command()
@cli_command
def void(
    event_id: str,
    reason: Annotated[str, typer.Option(help="Why it is cancelled.")],
    vault: VaultOpt = None,
) -> None:
    """Cancel one earlier event so it stops counting toward levels."""
    from keepfold.events import EventLog, void_event

    v = open_vault(vault)
    void_event(EventLog(v), session="cli", event_id=event_id, reason=reason, source="external")
    typer.echo(f"voided {event_id}")


class _Restamp(NamedTuple):
    """What a replay found: concepts per state, how many changed, and (dry run) the changes
    grouped by kind."""

    counts: dict[str, int]
    changed: int
    groups: dict[str, list[str]]


def _restamp_concepts(v: Vault, states: dict, *, dry_run: bool) -> _Restamp:
    """Compare every concept's stamped status and next-due day with its folded state; write the
    differences, or with `dry_run` only describe them."""
    from keepfold import levels

    counts = dict.fromkeys(levels.STATES, 0)
    changed = 0
    groups: dict[str, list[str]] = {}
    for note in v.iter_notes("concept"):
        st = states.get(note.id)
        status, nxt = (st.state, st.next_due) if st else ("not_started", None)
        counts[status] += 1
        old_next = note.fields.get("keepfold_next")
        old_next = None if old_next is None else str(old_next)  # YAML may parse a bare date
        old = note.fields.get("keepfold_status")
        if (old, old_next) == (status, nxt):
            continue
        changed += 1
        if not dry_run:
            v.set_tool_props("concept", note.id, status, nxt)
            continue
        key = f"{old or 'unstamped'} → {status}" if old != status else "next due moved"
        groups.setdefault(key, []).append(
            f"{note.id}  {old or 'unstamped'} → {status}  (next {old_next} → {nxt})"
            f"  {state_reason(st)}"
        )
    return _Restamp(counts, changed, groups)


def _print_replay_diff(v: Vault, found: _Restamp, *, all_: bool) -> None:
    """A dry run's diff: the groups, each capped at 25 lines unless `all_`, then calibration."""
    from keepfold import levels
    from keepfold.events import EventLog

    for key, lines in sorted(found.groups.items(), key=lambda kv: -len(kv[1])):
        typer.echo(f"{key}: {len(lines)}")
    typer.echo(f"unchanged: {sum(found.counts.values()) - found.changed}")
    for key, lines in found.groups.items():
        typer.echo(f"\n{key}")
        shown = lines if all_ else lines[:25]
        for line in shown:
            typer.echo(line)
        if len(shown) < len(lines):
            typer.echo(f"+{len(lines) - len(shown)} more")
    typer.echo(
        "\ncalibration: state going into a graded day, and how often that day's first item passed"
    )
    for s, (n, ok) in levels.calibration(
        EventLog(v).iter_events(), levels.problem_concepts(v)
    ).items():
        typer.echo(
            f"{levels.LABEL[s]}: {n} concept-day{'s' * (n != 1)}"
            + (f", {ok / n:.0%} passed" if n else "")
        )
    typer.echo("")


@app.command()
@cli_command
def replay(
    dry_run: Annotated[
        bool, typer.Option(help="Print a diff of what would change; write nothing.")
    ] = False,
    all_: Annotated[
        bool, typer.Option("--all", help="Show every changed line, not 25 per group.")
    ] = False,
    vault: VaultOpt = None,
) -> None:
    """Recompute every state and rewrite keepfold_status and keepfold_next.

    Only where they changed. --dry-run prints a diff of what would change; --all lifts its 25-line
    cap per group."""
    from keepfold import levels, planner
    from keepfold.catalog import sync as catalog_sync
    from keepfold.events import local_day

    v = open_vault(vault)
    if not dry_run:  # a dry run changes nothing, so it skips the catalog sync too
        for line in sync_report_lines(catalog_sync(v, if_changed=True)):
            typer.echo(line)
    states, _ = planner.current_states(v, local_day(datetime.now(UTC)))
    found = _restamp_concepts(v, states, dry_run=dry_run)
    if dry_run:
        _print_replay_diff(v, found, all_=all_)
    for s in levels.STATES:
        typer.echo(f"{levels.GLYPH[s]} {levels.LABEL[s]}: {found.counts[s]}")
    typer.echo(f"{found.changed} note(s) {'would change' if dry_run else 'updated'}")


study_app = typer.Typer(
    no_args_is_help=True, help="Study extras: flashcards out, evidence for a role."
)


@study_app.command(
    "export-cards",
    epilog=examples(
        "keepfold study export-cards cards.csv",
        "keepfold study export-cards deck.txt --format anki",
    ),
)
@cli_command
def study_export_cards(
    out: Annotated[
        Path, typer.Argument(help="File to write (outside the vault and the Keepfold repo).")
    ],
    fmt: Annotated[
        str, typer.Option("--format", help="csv (front, back, tags) or anki (tab-separated).")
    ] = "csv",
    vault: VaultOpt = None,
) -> None:
    """Write your flashcards as CSV or an Anki import file.

    The inline cards on your concept pages (`Question :: Answer`), and the last question asked
    on a concept with none. Private concepts are left out; text is plain, one line a card."""
    from keepfold import export_context, study_cards

    refuse_if_excluded("export")
    v = open_vault(vault)
    target = export_context.check_target(out, v)
    cards = study_cards.rows(v)
    text = study_cards.render(cards, fmt)
    with open(target, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    typer.echo(f"wrote {len(cards)} cards to {target}")


@study_app.command(
    "evidence", epilog=examples("keepfold study evidence", "keepfold study evidence --json")
)
@cli_command
def study_evidence(as_json: JsonOpt = False, vault: VaultOpt = None) -> None:
    """Per role: what your projects and solved problems prove, and what is missing."""
    from keepfold import render
    from keepfold.catalog import Catalog
    from keepfold.planner import evidence

    refuse_if_excluded("print the evidence map")
    v = open_vault(vault)
    roles = evidence.fold(v, Catalog.load(v))
    if as_json:
        return echo_json(roles)
    if not roles:
        return typer.echo(i18n.t("No open role links concepts yet."))
    for r in roles:
        proved = len(r["concepts"]) - len(r["missing"])
        typer.echo(f"## {render.plain(r['title'])} ({proved} of {len(r['concepts'])} proved)")
        for c in r["concepts"]:
            proof = [*c["projects"], *c["problems"]]
            line = ", ".join(render.plain(p, 40) for p in proof) if proof else "missing"
            typer.echo(f"- {render.plain(c['title'])}: {line}")
    return None


@study_app.command(
    "deck-export",
    epilog=examples(
        "keepfold study deck-export dsa.deck.json --topic dsa",
        "keepfold study deck-export plan.deck.json --track placement-prep",
    ),
)
@cli_command
def study_deck_export(
    out: Annotated[
        Path, typer.Argument(help="File to write (outside the vault and the Keepfold repo).")
    ],
    track: Annotated[str | None, typer.Option("--track", help="Share a track's cards.")] = None,
    topic: Annotated[
        str | None, typer.Option("--topic", help="Share a concept, area or domain's cards.")
    ] = None,
    vault: VaultOpt = None,
) -> None:
    """Write a track's or topic's flashcards as one deck pack others can import.

    Plain text, one line a card; private concepts are left out; no answers or dates go with it."""
    from keepfold import deck_pack, export_context

    refuse_if_excluded("export")
    v = open_vault(vault)
    target = export_context.check_target(out, v)
    pack = deck_pack.export_pack(v, track=track, topic=topic)
    with open(target, "w", encoding="utf-8", newline="") as f:
        f.write(deck_pack.dump(pack))
    typer.echo(f"wrote {len(pack['cards'])} cards to {target}")


@study_app.command(
    "deck-import", epilog=examples("keepfold study deck-import dsa.deck.json", "... --apply")
)
@cli_command
def study_deck_import(
    file: Annotated[Path, typer.Argument(help="A deck pack written by deck-export.")],
    apply: Annotated[
        bool, typer.Option("--apply", help="Add the new cards; without it, preview only.")
    ] = False,
    # the old name of --apply, kept so scripts that pass --yes still work
    yes: Annotated[bool, typer.Option("--yes", "-y", hidden=True)] = False,
    vault: VaultOpt = None,
) -> None:
    """Preview a deck pack, then add its new cards to your vault.

    Cards you already have are skipped; a card with markup, a link or a script is refused. The
    new ones go on one concept page under Shared decks and start unpracticed."""
    from keepfold import deck_pack

    v = open_vault(vault)
    prev = deck_pack.preview(v, deck_pack.load(file))
    typer.echo(
        f"{prev.title}: {len(prev.new)} new, {prev.duplicates} already yours, "
        f"{len(prev.refused)} refused"
    )
    for i, reason in prev.refused[:10]:
        typer.echo(f"  card {i}: {reason}")
    if not (apply or yes):
        return typer.echo("(preview only: add --apply to import)")
    typer.echo(f"added {len(prev.new)} cards to [[{deck_pack.apply(v, prev)}]]")
    return None


@study_app.command("holdout", epilog=examples("keepfold study holdout"))
@cli_command
def study_holdout(vault: VaultOpt = None) -> None:
    """Memory holdout readout: recall of held-out concepts against scheduled ones.

    Needs `study: {holdout: true}` in config.yaml to hold concepts out; prints counts, and the
    two rates once each arm has enough concepts."""
    from keepfold import levels
    from keepfold.events import EventLog
    from keepfold.planner import holdout

    refuse_if_excluded("print the holdout readout")
    v = open_vault(vault)
    res = holdout.readout(EventLog(v).iter_events(), levels.problem_concepts(v))
    typer.echo(holdout.readout_line(res))
