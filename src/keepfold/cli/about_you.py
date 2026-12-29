"""The commands about what Keepfold knows of you: `claims` (and the hidden `saved` and `know`
that it replaced) and the `voice` group for your own sent messages.

They print claim text from your pages, so each one refuses inside an excluded folder
(`refuse_if_excluded`): an AI agent there could read the lines through the terminal.
"""

from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from keepfold import i18n
from keepfold.cli import common
from keepfold.cli.common import (
    JsonOpt,
    VaultOpt,
    cli_command,
    echo_json,
    open_vault,
    refuse_if_excluded,
)
from keepfold.cli.root import app


@app.command("claims")
@cli_command
def claims_cmd(
    tier: Annotated[
        str | None, typer.Option(help="Only this tier: confirmed, agent, exposed, typed or legacy.")
    ] = None,
    unasked: Annotated[
        bool,
        typer.Option(
            "--unasked", help="What was saved about you without your say, with undo steps."
        ),
    ] = False,
    summary: Annotated[
        bool, typer.Option("--summary", help="How well Keepfold knows you, per me/ page.")
    ] = False,
    *,
    days: Annotated[int, typer.Option(help="With --unasked: days of me/ changes.")] = 14,
    json_out: JsonOpt = False,
    vault: VaultOpt = None,
) -> None:
    """List the live claims on your me/ pages, with each one's id and tier.

    --unasked and --summary print the other two views instead. The tier says who wrote the line.
    --json prints the list as one JSON array."""
    from keepfold import claims, render
    from keepfold.events import EventLog
    from keepfold.vault import VaultError

    if sum((tier is not None, unasked, summary)) > 1:
        raise VaultError("invalid_argument", "Use one of --tier, --unasked and --summary.")
    if json_out and (unasked or summary):
        raise VaultError(
            "invalid_argument", "--json lists claims; use it without --unasked or --summary."
        )
    if unasked:
        return saved_cmd(days, vault)
    if summary:
        return know_cmd(vault)
    if tier is not None and tier not in claims.TIERS:
        raise VaultError("invalid_argument", f"--tier must be one of {', '.join(claims.TIERS)}.")
    refuse_if_excluded("list claims")
    v = open_vault(vault)
    log = EventLog(v)
    events = list(log.iter_events())
    sample = {n.id for n in v.iter_notes("me") if n.fields.get("sample") is True}
    rows = [r for r in claims.tiers(v, events, log) if tier in (None, r["tier"])]
    if json_out:
        keys = ("id", "tier", "page", "section", "text")
        echo_json([{**{k: r[k] for k in keys}, "sample": r["page"] in sample} for r in rows])
        return None
    for r in rows:
        typer.echo(
            f"^{r['id']}  {r['tier']:<9}  me/{r['page']} § "
            f"{render.esc(r['section'], 40)}  {render.esc(r['text'], 80)}"
            + ("  (sample)" if r["page"] in sample else "")
        )
    return None


@app.command("saved", hidden=True)  # now `claims --unasked`
@cli_command
def saved_cmd(days: int = 14, vault: VaultOpt = None) -> None:
    """What was saved about you without your say: claim lines an assistant wrote unasked or
    from outside text, then recent me/ changes, each with its undo. Read-only."""
    from keepfold import claims, render
    from keepfold.events import EventLog, local_day

    refuse_if_excluded("list saved lines")
    v = open_vault(vault)
    out = claims.saved(v, EventLog(v).iter_events(), local_day(datetime.now(UTC)), days)
    typer.echo(f"Claim lines saved unasked: {len(out['claims'])}")
    for r in out["claims"]:
        label = {"exposed": "from outside text", "confirmed": "relayed yes"}.get(
            r["tier"], "unasked"
        )
        typer.echo(
            f"  ^{r['id']}  {r['day'] or '-'}  {label}  me/{r['page']} § "
            f"{render.esc(r['section'], 40)}  {render.esc(r['text'], 100)}"
        )
        typer.echo(f"      undo: {r['undo']}")
    typer.echo(
        f"me/ changes in the last {days} days: {len(out['changes'])}"
        + (
            f" (latest {claims.SAVED_CHANGES})"
            if len(out["changes"]) == claims.SAVED_CHANGES
            else ""
        )
    )
    for c in out["changes"]:
        typer.echo(
            f"  {c['day']}  me/{render.esc(c['page'], 40)}  {c['op']} "
            f"{render.esc(c['target'], 60)}" + ("  (from outside text)" if c["exposed"] else "")
        )
        typer.echo(f"      undo: {c['undo']}")
    if out["claims"]:
        typer.echo(
            i18n.t("To keep an unasked line, say yes in a /keepfold reflect with no outside reads.")
        )


@app.command("know", hidden=True)  # now `claims --summary`
@cli_command
def know_cmd(vault: VaultOpt = None) -> None:
    """How well Keepfold knows you: per me/ page, live claims by tier. Read-only."""
    from keepfold import know
    from keepfold.events import EventLog, local_day

    def counts(d: dict) -> str:
        return ", ".join(f"{k} {n}" for k, n in d.items())

    refuse_if_excluded("report")

    def split(p: dict) -> str:  # idea 11: who gave the confirmed lines their yes
        n = p["tiers"]["confirmed"]
        return (
            (
                f" (confirmed: {p['clicked']} clicked, {p['reflected']} reflected, "
                f"{n - p['clicked'] - p['reflected']} relayed)"
            )
            if n
            else ""
        )

    v = open_vault(vault)
    out = know.report(v, EventLog(v).iter_events(), local_day(datetime.now(UTC)))
    for p in out["pages"]:
        if p["private"]:
            typer.echo(f"me/{p['page']}: private")
            continue
        typer.echo(f"me/{p['page']}: {p['live']} live claims")
        typer.echo(f"  tiers: {counts(p['tiers'])}{split(p)}")
    t = out["total"]
    typer.echo(f"All claim pages: {t['live']} live claims")
    typer.echo(f"  tiers: {counts(t['tiers'])}{split(t)}")


voice_app = typer.Typer(help="Your own sent messages (voice samples).")


@voice_app.callback(invoke_without_command=True)
@cli_command
def voice_cmd(ctx: typer.Context, vault: VaultOpt = None) -> None:
    """Count voice samples per audience and channel."""
    from keepfold import render, voice

    if ctx.invoked_subcommand is not None:
        return
    v = open_vault(vault)
    counts = Counter(
        (str(s.get("audience")), str(s.get("channel"))) for s in voice.rows(v, voice.SAMPLES)
    )
    for (a, c), n in sorted(counts.items()):
        typer.echo(f"{render.esc(a, 60):<30} {render.esc(c, 10):<7} {n:>4}")
    if not counts:
        typer.echo(
            i18n.t("No voice samples yet; add your sent messages with `keepfold voice import`.")
        )


@voice_app.command("import")
@cli_command
def voice_import(
    file: Path,
    audience: Annotated[str, typer.Option(help="A tag (professor) or people/<slug>.")],
    act: Annotated[
        str, typer.Option(help="request|reply|thanks|apology|update|decline|intro|other")
    ],
    channel: Annotated[str, typer.Option(help="email|chat|sms|social|ai|other")],
    vault: VaultOpt = None,
) -> None:
    """Add your own sent messages, separated by lines of `---`, as voice samples."""
    from keepfold import voice
    from keepfold.vault import VaultError

    v = open_vault(vault)
    try:
        text = file.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise VaultError("invalid_argument", f"Cannot read {file}: {e}") from None
    n = voice.import_text(v, text, audience, act, channel, datetime.now(UTC))
    typer.echo(f"Imported {n} voice samples for {audience}.")


@voice_app.command("measure")
@cli_command
def voice_measure(
    propose: Annotated[
        bool,
        typer.Option("--propose", help="Save the lines to me/voice; each waits for your Approve."),
    ] = False,
    vault: VaultOpt = None,
) -> None:
    """Count how you write (sentence length, questions, greetings...).

    Counts them from your voice samples."""
    from keepfold import render, voice

    v = open_vault(vault)
    m = voice.measure(v)
    if not m:
        typer.echo(
            f"Not enough voice samples yet (at least {voice.MIN_GROUP} per audience, "
            "not counting ones typed to an AI)."
        )
        return
    for g, nums in m.items():
        typer.echo(
            f"{render.esc(g, 60)}: "
            + ", ".join(f"{k} {render.esc(str(x), 40)}" for k, x in nums.items())
        )
        for line in voice.style_lines(m, g):
            typer.echo(f"  - {render.esc(line, 200)}")
    if propose:
        n = voice.propose(v, m)
        typer.echo(
            f"me/voice: {n.get('proposed', 0)} proposed, {n.get('kept', 0)} kept, "
            f"{n.get('withdrawn', 0)} withdrawn; they wait for your Approve in the Keepfold "
            "app (Needs you)."
        )


@app.command("interview")
@cli_command
def interview_cmd(vault: VaultOpt = None) -> None:
    """Six short questions about you; each answer becomes a line you confirmed.

    One question at a time. Type `skip` to pass a question, `stop` (or Ctrl+C) to quit
    and pick up here next time."""
    from keepfold import interview
    from keepfold.events import local_day

    v = open_vault(vault)
    while nxt := interview.status(v)["next"]:
        typer.echo(f"\n{nxt['n']} of {len(interview.QUESTIONS)}: {nxt['text']}")
        try:
            said = common.prompt(
                "  answer, skip or stop", flag=None, soft=True, default="", show_default=False
            ).strip()
        except typer.Abort:
            said = "stop"
        if said.lower() == "stop":
            typer.echo(i18n.t("Stopped. `keepfold interview` picks up here."))
            return
        try:
            interview.record(
                v, nxt["id"], None if said.lower() == "skip" else said, local_day(datetime.now(UTC))
            )
        except ValueError as e:
            typer.echo(f"  {e}")  # the same question is asked again
    typer.echo("\nThat is all six. Thank you.")


def _then_lines(r: dict) -> list[str]:
    """The text of a `then` answer: a heading and an indented line per entry, one section each."""
    from keepfold import levels, render

    def state(key: str) -> str:
        return levels.LABEL.get(key, key.replace("_", " ").capitalize())

    def one(text: str) -> str:
        return render.plain(text, 140)

    lines = [f"You on {r['day']}, and now ({r['today']})"]
    sections = [
        (
            "Lines that held then and are gone now",
            "gone",
            lambda g: (
                f"me/{g['page']}: {one(g['text'])} (until {g['until']})"
                + (f"  ->  now: {one(g['now'])}" if g.get("now") else "")
            ),
        ),
        (
            "Lines added since",
            "added",
            lambda a: f"me/{a['page']}: {one(a['text'])} (since {a['since']})",
        ),
        (
            "Concepts that moved",
            "moved",
            lambda m: f"{one(m['title'])}: {state(m['then'])} -> {state(m['now'])}",
        ),
        ("Started since", "started", lambda s: f"{s['kind']} {one(s['title'])} ({s['day']})"),
    ]
    for head, key, line in sections:
        if r[key]:
            more = r.get("more", {}).get(key)
            lines += [f"{head}:", *(f"  {line(x)}" for x in r[key])]
            lines += [f"  ... and {more} more"] if more else []
    if r["journal"]:
        lines += [f"Journal on {r['day']}:", *(f"  {one(j)}" for j in r["journal"])]
    if r["first"] is None or r["first"] > r["day"]:
        lines.append("Keepfold did not know you yet on that day.")
    elif len(lines) == 1:
        lines.append("Nothing changed since then.")
    return lines


@app.command("then")
@cli_command
def then_cmd(
    when: Annotated[
        str,
        typer.Argument(
            help='A day: 2026-09-01, "1 September", "last month" (a range means its last day).'
        ),
    ],
    json_out: JsonOpt = False,
    vault: VaultOpt = None,
) -> None:
    """Then and now: the you of a past day against the you of today.

    Lists the about-you lines that held then and are gone, the lines added since, the concepts
    whose level moved, the projects and tracks begun since, and that day's journal lines. Read-only:
    nothing is stored, and private pages are never listed."""
    from keepfold import then
    from keepfold.events import local_day

    refuse_if_excluded("show then and now")
    v = open_vault(vault)
    today = local_day(datetime.now(UTC))
    out = then.then(v, then.parse_day(when, today), today)
    if json_out:
        return echo_json(out)
    for line in _then_lines(out):
        typer.echo(line)
    return None
