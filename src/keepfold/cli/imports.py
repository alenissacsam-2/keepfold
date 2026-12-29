"""Bringing data in: `import`, `import-clients`, `clip`, `digest`, `syllabus` and the `watch`
group.

`import` detects the kind of file. Imports that take a tier ask once per source in a real
terminal and remember the answer. Before a command that imports, a forget another device
synced in is applied to this vault. Web pages are fetched only through `keepfold.webfetch`.
"""

from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from keepfold import i18n
from keepfold.cli import common
from keepfold.cli.browse import browse_import
from keepfold.cli.common import (
    JsonOpt,
    VaultOpt,
    apply_synced_forgets,
    cli_command,
    echo_json,
    is_terminal,
    open_vault,
    open_vault_if_set,
)
from keepfold.cli.root import app, examples

if TYPE_CHECKING:
    from keepfold.sources import Caps


def _check_since(since: str | None) -> None:
    from datetime import date

    from keepfold.vault import VaultError

    if since is None:
        return
    try:
        date.fromisoformat(since)
    except ValueError:
        raise VaultError("invalid_argument", "--since must be a date like 2026-11-13.") from None


def _confirm_topic(topic: dict, *, yes: bool, dry_run: bool) -> bool:
    """Show one matching topic of a chat; True when the person confirms it."""
    from keepfold import render

    line = render.term(f"  {topic['title']} ({topic['id']})")
    if dry_run:
        typer.echo(line)
        return False
    if not (yes or common.ask(f"{line}: right?", default=False)):
        return False
    if yes:
        typer.echo(line)
    return True


def _review_chats(rows: list[dict], idx, embed, quiet, *, yes: bool, dry_run: bool):
    """Walk the new chats and collect the (chat id, topic id) pairs the person confirms."""
    from keepfold import digest, render

    confirmed: list[tuple[str, str]] = []
    done: set[str] = set()  # a topic is asked about once per digest
    for r in rows:
        found = [
            c for c in digest.concepts_for(idx, r["query"], embed, quiet) if c["id"] not in done
        ]
        typer.echo(render.term(f"\n{r['updated'][:10]}  {r['source']}  {r['title']}"))
        if not found:
            typer.echo("  (no matching topic)")
        for c in found:
            if _confirm_topic(c, yes=yes, dry_run=dry_run):
                confirmed.append((r["id"], c["id"]))
                done.add(c["id"])
    return confirmed


@app.command("digest")
@cli_command
def digest_cmd(
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Confirm every topic shown without asking.")
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run", help="List only; write nothing and keep the chats for next time."
        ),
    ] = False,
    since: Annotated[
        str | None, typer.Option(help="Only chats updated on or after this date (YYYY-MM-DD).")
    ] = None,
    limit: Annotated[int, typer.Option(min=1, max=50, help="Chats per digest.")] = 10,
    vault: VaultOpt = None,
) -> None:
    """Review chats imported since your last digest, topic by topic.

    Shows the topics each chat seems to be about. Each topic you confirm records a topic touch
    (context, never a grade); the chats listed are not shown again. Runs only when you ask; local
    search only, no model."""
    from keepfold import digest, harvest, semantic, tombstone
    from keepfold.catalog import Catalog
    from keepfold.events import EventLog
    from keepfold.index import Index

    _check_since(since)
    v = open_vault(vault)
    apply_synced_forgets(v)
    events = list(EventLog(v).iter_events())
    rows = digest.new_chats(digest.reviewed(events), limit, since, tombstone.read(v))
    if not rows:
        typer.echo(i18n.t("No new imported chats since your last digest."))
        return
    idx, embed = Index(v, Catalog.load(v)), semantic.embedder_at(v.root)
    if embed is None:
        typer.echo(semantic.NOT_SET_UP, err=True)
    typer.echo(
        f"Since your last digest you discussed (from {len(rows)} chat{'s' * (len(rows) != 1)}):"
    )
    confirmed = _review_chats(rows, idx, embed, harvest.quiet(events), yes=yes, dry_run=dry_run)
    if dry_run:
        typer.echo("\n(dry run: nothing written)")
        return
    digest.record(v, confirmed, [r["id"] for r in rows])
    typer.echo(
        f"\nRecorded {len(confirmed)} topic touch{'es' * (len(confirmed) != 1)} "
        "(context only; a graded check is what moves a topic's level)."
    )


@app.command("syllabus")
@cli_command
def syllabus_cmd(
    path: Annotated[
        Path, typer.Argument(help="A syllabus or timetable: .pdf, .docx, .ics, .md or .txt.")
    ],
    vault: VaultOpt = None,
) -> None:
    """Propose topics and dated exams, quizzes and deadlines from a syllabus.

    Nothing is saved as a topic or assessment until you click Create on it in the app's Review."""
    from keepfold import render, syllabus

    got = syllabus.propose(open_vault(vault), path)
    new_t = [(t, e) for t, e in got["topics"] if e]
    new_i = [(i, e) for i, e in got["items"] if e]
    if got["source"] is None:
        typer.echo(i18n.t("Found no topics or dated assessments in that file."))
        return
    typer.echo(
        f"Read the syllabus for {render.term(got['course'])}: {len(new_t)} topic"
        f"{'s' * (len(new_t) != 1)} and {len(new_i)} dated item{'s' * (len(new_i) != 1)} "
        "proposed (nothing is saved as a topic or assessment yet)."
    )
    for t, _ in new_t:
        typer.echo(f"  topic: {render.term(t.title)}")
    for i, _ in new_i:
        when = (
            f"{i.date} (the file says {i.raw!r}{', year assumed' if i.assumed else ''})"
            if i.date
            else f"date unclear (the file says {i.raw!r}); you add it"
        )
        typer.echo(f"  {i.akind}: {render.term(i.title)} - {when}")
    seen = len(got["topics"]) + len(got["items"]) - len(new_t) - len(new_i)
    if seen:
        typer.echo(f"{seen} more were proposed before (or refused as unsafe) and are not repeated.")
    if new_t or new_i:
        typer.echo(
            i18n.t(
                "To answer: open Keepfold's Review, find them under From your chats, and "
                "press Create on each you want (Not now drops it)."
            )
        )


def _check_tier(tier: str | None) -> None:
    from keepfold import sources
    from keepfold.vault import VaultError

    if tier is not None and tier not in sources.WORDS:
        raise VaultError("invalid_argument", f"--tier must be one of {', '.join(sources.WORDS)}.")


def _check_import_options(source: str | None, tier: str | None, private: bool) -> str | None:
    """Raise on a bad --source, --tier or --private; the tier the person gave, else None."""
    from keepfold import importers
    from keepfold.vault import VaultError

    if source is not None and source not in importers.SOURCES:
        raise VaultError(
            "invalid_argument", f"--source must be one of {', '.join(importers.SOURCES)}."
        )
    _check_tier(tier)
    if private and tier not in (None, "private"):
        raise VaultError("invalid_argument", "--private is --tier private; give only one.")
    return tier or ("private" if private else None)


def _undo_import_batch(batch: str | None, vault: Path | None) -> None:
    """`keepfold import undo <batch>`: take back a memory-tool import run."""
    from keepfold import memwrite
    from keepfold.vault import VaultError

    if not batch:
        raise VaultError("invalid_argument", "Give the batch id: keepfold import undo <batch>.")
    got = memwrite.undo_batch(open_vault(vault), batch)
    typer.echo(
        f"Undid import batch {batch}: {got['items']} item"
        f"{'s' * (got['items'] != 1)}, {got.get('undone', 0)} event"
        f"{'s' * (got.get('undone', 0) != 1)} undone, {got.get('kept', 0)} kept "
        "(changed since)."
    )


def _import_memory_export(
    source: str, path: Path | None, *, given: str | None, yes: bool, dry_run: bool, vault
) -> None:
    """Another memory tool's export: its lines wait in Review as guesses. Without --yes it
    is a dry run; exit 1 when nothing could be imported."""
    from keepfold import memwrite
    from keepfold.vault import VaultError

    if given:
        raise VaultError(
            "invalid_argument",
            "--tier and --private do not apply to another "
            "memory tool's export: its lines wait in Review as guesses.",
        )
    if path is None:
        raise VaultError("invalid_argument", "Give the export file or folder to import.")
    v = open_vault(vault)
    yes = yes and not dry_run
    if yes:
        apply_synced_forgets(v)
    res = memwrite.run(v, source, path, yes=yes)
    for line in memwrite.report_lines(res):
        typer.echo(line)
    if res.exit_code:
        typer.echo(i18n.t("Nothing was imported; the reasons are above."), err=True)
        raise typer.Exit(1)


def _import_hermes(home: Path | None, *, given: str | None, dry_run: bool, vault) -> None:
    from keepfold.vault import VaultError

    if given:
        raise VaultError(
            "invalid_argument",
            "--tier and --private do not apply to Hermes: "
            "its chats are readable by /keepfold like any other chat.",
        )
    from keepfold import hermes_import

    r = hermes_import.run(open_vault(vault), home, dry_run)
    for line in hermes_import.report(r, dry_run):
        typer.echo(line)


def _import_submissions(file: str | Path | None, *, dry_run: bool, vault) -> None:
    """`keepfold import submissions <file>`: LeetCode, HackerRank or generic practice records."""
    from keepfold.importers import submissions
    from keepfold.vault import VaultError

    if file is None:
        raise VaultError(
            "invalid_argument", "Give the export file: keepfold import submissions FILE."
        )
    r = submissions.run(open_vault(vault), Path(file), dry_run)
    typer.echo(
        f"{r['platform']}: {r['rows']} submissions, {r['new']} new evidence, {r['same']} "
        f"already imported, {r['unlinked']} with no concept (page only), "
        f"{r['skipped']} rows skipped{_dry_note(dry_run)}"
    )


def _detect_kinds(path: Path | None, source: str | None) -> list[str]:
    """The kinds of import in `path` (or the one --source names); raise when none."""
    from keepfold import importers
    from keepfold.vault import VaultError

    if path is None and source != "zotero":
        raise VaultError(
            "invalid_argument",
            "Give the file or folder to import (only --source zotero finds its library by itself).",
        )
    kinds = [importers.SOURCES[source]] if source else importers.detect(path)
    if not kinds:
        raise VaultError(
            "invalid_argument",
            f"Cannot tell what {path.name} is; add --source {'|'.join(importers.SOURCES)}.",
        )
    return kinds


def _refuse_tier_for_untiered(kinds: list[str], given: str | None, private: bool) -> None:
    """Chats and Google activity have no private mode: --tier and --private are refused."""
    from keepfold.vault import VaultError

    if not (given and {"chats", "takeout"} & set(kinds)):
        return
    from keepfold.app.actions import TIERED  # the imports that take a tier

    flag = "--private" if private else "--tier"
    *some, last = ["calendars" if k == "calendar" else k for k in TIERED]
    raise VaultError(
        "invalid_argument",
        f"{flag} applies to {', '.join(some)} and {last} "
        "only. "
        "Chats are always readable by /keepfold; Google activity follows your "
        f"Browsing settings. Run again without {flag}.",
    )


def _import_chat_export(path: Path, source: str | None, *, dry_run: bool, tomb_vault) -> None:
    from keepfold import chats, importers

    got = chats.import_export(
        path, source if source in chats.EXPORT_DIRS else None, dry_run, tomb_vault
    )
    name = chats.GUIDES[got[0]]["name"]
    typer.echo(
        f"{name}: {got[1]} new conversations, {got[2]} already imported{_dry_note(dry_run)}"
        if dry_run
        else f"{name}: {got[1]} conversations imported into "
        f"{chats.export_root()}. Run /keepfold to learn from them."
    )
    typer.echo(importers.report_line(name, got.report()))
    if tomb_vault is not None and not dry_run:
        _say_chat_caps(tomb_vault)


def _say_chat_caps(vault) -> None:
    """Before the chat pages are written: how many there will be, and what the caps leave out."""
    from keepfold import chat_import

    hint = chat_import.estimate(vault)
    typer.echo(
        f"{hint['waiting']} chats will become pages; chats with a single question"
        + (f" and {hint['older']} older than 12 months" if hint["older"] else "")
        + " are left out (keepfold import-chats --auto --all keeps them)."
    )


def _run_estimated(do_import, dry_run: bool, capped: bool = True) -> dict:
    """`do_import(dry)`, preceded by a dry pass that prints the estimate when this is a real run."""
    if capped and not dry_run:
        _say_estimate(do_import(True))
    return do_import(dry_run)


def _say_estimate(r: dict) -> None:
    """Before a big import writes anything: what the dry pass found and what the caps leave out."""
    from keepfold import sources

    old, thin = r["capped"]["old"], r["capped"]["thin"]
    read = r["read"]
    if read < sources.BIG_IMPORT:
        return
    typer.echo(
        f"About to import {read:,} items: {old:,} skipped as older than "
        f"{sources.CAP_DAYS // 30} months, {thin:,} skipped as too short. "
        "(--all, --since DATE and --keep-thin keep them.)"
    )


def _dry_note(dry_run: bool) -> str:
    return " (dry run: nothing written)" if dry_run else ""


def _pick_source_and_tier(
    kind: str, path: Path | None, source: str | None, *, given, v, dry_run, me: str | None = None
):
    """The source reader for `kind`, the tier it is imported at, and the flavor of a notes
    folder. A terminal is asked once per source, then the answer is remembered."""
    from keepfold import importers, more_sources, sources

    flavor = source if source in importers.LABELS else None
    src = (
        importers.notes_source(path, flavor)
        if kind == "notes"
        else importers.calendar_source(path)
        if kind == "calendar"
        else importers.whatsapp_source(path, me)
        if kind == "whatsapp"
        else more_sources.SOURCE_OF[kind](path)
    )
    ask = _ask_tier if given is None and is_terminal() else None
    told: list[str] = []  # what a stricter tier did to the pages already in
    t, how = sources.pick_tier(v, src, given, ask, save=not dry_run, said=told.append)
    how_given = (
        "--tier" if given else "your answer" if how == "chosen" else f"{how}; change it with --tier"
    )
    typer.echo(f"{src.label}: tier {sources.word(t)} ({how_given})")
    for line in told:
        typer.echo(line)
    return src, t, flavor


def _stage_whatsapp(src, v, dry_run: bool) -> None:
    """The owner's first-person sentences wait in Review (never saved as facts)."""
    from keepfold.importers import whatsapp

    if src.staged and not dry_run:
        n = whatsapp.stage(v, src.staged)
        typer.echo(f"{n} sentence{'s' * (n != 1)} about you wait in Review for your click.")


def _link_citations(v) -> None:
    """Papers that cite the same arXiv id or DOI become related."""
    from keepfold.importers import citations

    if n := citations.link_citations(v):
        typer.echo(f"{n} page{'s' * (n != 1)} linked to papers that cite the same source.")


def _import_tiered(
    kind: str,
    path: Path | None,
    source: str | None,
    *,
    given,
    dry_run: bool,
    vault,
    me: str | None = None,
    caps: Caps | None = None,
) -> None:
    """One kind of import that takes a tier: notes, a calendar, or a source of more_sources.
    `caps`: the time and thin limits of notes, documents and mail (sources.caps)."""
    from keepfold import importers, more_sources, sources

    v = open_vault(vault)
    src, t, flavor = _pick_source_and_tier(
        kind, path, source, given=given, v=v, dry_run=dry_run, me=me
    )
    dry = _dry_note(dry_run)
    if t is sources.Audience.SKIP:
        typer.echo(f"{src.label}: skip, so nothing was imported.")
    elif kind == "notes":
        r = _run_estimated(
            lambda dry: importers.import_notes(v, path, flavor, dry, tier=t, caps=caps), dry_run
        )
        typer.echo(
            f"{importers.LABELS[r['source']]}: {r['new']} new notes, {r['same']} "
            f"already imported, {r['skipped']} skipped (hidden, not text or over "
            f"5 MB){dry}"
        )
        typer.echo(importers.report_line(importers.LABELS[r["source"]], r))
    elif kind in more_sources.SOURCE_OF:
        r = _run_estimated(lambda d: sources.run(v, src, t, d, caps), dry_run, src.capped)
        typer.echo(importers.report_line(src.label, r) + dry)
        if kind == "whatsapp":
            _stage_whatsapp(src, v, dry_run)
        if kind in ("docs", "zotero") and not dry_run:
            _link_citations(v)
        if kind == "anki" and not dry_run:  # parent decks and concepts, once pages exist
            from keepfold import anki

            anki.link(v)
    else:
        r = importers.import_calendar(v, path, dry_run, tier=t)
        typer.echo(
            f"calendar: {r['events']} events in {r['months']} months, {r['new']} new events{dry}"
        )
        typer.echo(importers.report_line("calendar", r))


ImportPath = Annotated[
    Path | None,
    typer.Argument(
        help="A chat export (claude.ai, ChatGPT, Gemini Takeout, Perplexity .md), a Google "
        "Takeout of My Activity, a notes folder or .zip (Obsidian, Notion, .md/.txt), "
        "a calendar .ics (or Google's .zip of them), a folder of documents (.pdf, "
        ".docx), a folder of your git projects, reading highlights (Kindle "
        "My Clippings.txt, a Readwise or Pocket .csv), sent mail (.mbox), a Google "
        "Timeline (location history), a photo folder, a Spotify data export, a "
        "folder of voice memos (transcribed locally), Zotero's data folder or Anki "
        "(an .apkg/.colpkg export or your Anki profile folder). With "
        "--source zotero it may be left out: Keepfold finds your Zotero library. "
        "`keepfold import hermes` reads your Hermes Agent memory, skills and chats. "
        "`keepfold import --source supermemory <file>` (or mem0, paste, zep, "
        "mempalace, basicmem, cogx, letta, langmem, memobase, memos, redis) reads "
        "another memory tool's export; "
        "`keepfold import submissions <file>` reads a LeetCode, HackerRank or generic "
        "CSV/JSON export of your practice; "
        "`keepfold import undo <batch>` takes a run back."
    ),
]

ImportBatch = Annotated[
    str | None,
    typer.Argument(
        help="For `keepfold import undo`: the batch id an import run printed. For "
        "`keepfold import submissions`: the export file."
    ),
]

ImportSource = Annotated[
    str | None,
    typer.Option(
        help="Force the kind: claude, chatgpt, gemini, perplexity, google-activity, "
        "obsidian, notion, notes, calendar, docs, repos, highlights, mail, "
        "selfchat (a WhatsApp chat with yourself, Telegram Saved Messages), "
        "whatsapp (a chat with others: add --me), sheets (.csv, .xlsx), "
        "location (Google Timeline), photos (a photo folder), spotify, "
        "voice-memos (a folder of recordings), zotero (a Zotero library) or anki "
        "(Anki decks), hermes (Hermes Agent), or another memory tool: "
        "supermemory, mem0, zep, mempalace or paste (lines copied from an "
        "AI app)."
    ),
]

ImportDryRun = Annotated[bool, typer.Option("--dry-run", help="Print counts only; write nothing.")]

ImportMe = Annotated[
    str | None,
    typer.Option(
        help="For a WhatsApp chat with other people: your own name as the chat shows it. Only "
        "your messages are imported."
    ),
]

ImportAll = Annotated[
    bool,
    typer.Option(
        "--all",
        help="Keep everything: notes, documents and sent mail older than 12 months, Google "
        "activity older than 12 months, and (with import-chats --auto) old and one-question "
        "chats. The default leaves them out.",
    ),
]

ImportSince = Annotated[
    str | None,
    typer.Option(
        help="Notes, documents and sent mail: only items dated on or after this day "
        "(YYYY-MM-DD), instead of the last 12 months."
    ),
]

ImportKeepThin = Annotated[
    bool,
    typer.Option(
        "--keep-thin",
        help="Notes, documents and sent mail: also import the very short ones (under "
        "40 characters), which the default leaves out.",
    ),
]

ImportYes = Annotated[
    bool,
    typer.Option(
        "--yes",
        "-y",
        help="For a memory tool's export: really import. Without it the run is a dry run.",
    ),
]

ImportHome = Annotated[
    Path | None,
    typer.Option(help="For hermes: the Hermes folder (default: where Hermes keeps it)."),
]

ImportTier = Annotated[
    str | None,
    typer.Option(
        help="Who may read the imported pages (every import but chats and Google "
        "activity): private (local models "
        "only), normal (the AI apps you connect too) or skip (import nothing). "
        "Without it a terminal asks once per source; the choice is remembered. "
        "Refused for chats and Google activity."
    ),
]


@app.command(
    "import",
    epilog=examples(
        "keepfold import ~/Downloads/chatgpt-export.zip",
        "keepfold import ~/notes --dry-run",
        "keepfold import undo BATCH_ID",
        "keepfold import submissions leetcode.json --dry-run",
    ),
)
@cli_command
def import_cmd(
    path: ImportPath = None,
    batch: ImportBatch = None,
    *,
    source: ImportSource = None,
    dry_run: ImportDryRun = False,
    yes: ImportYes = False,
    home: ImportHome = None,
    private: Annotated[bool, typer.Option("--private", help="The same as --tier private.")] = False,
    tier: ImportTier = None,
    me: ImportMe = None,
    everything: ImportAll = False,
    since: ImportSince = None,
    keep_thin: ImportKeepThin = False,
    vault: VaultOpt = None,
) -> None:
    """Import anything about you; the kind is detected from the file.

    Re-importing skips notes and events already in and updates chats. `import-chats` still imports
    chat exports only."""
    from keepfold import memrec, sources

    given = _check_import_options(source, tier, private)
    # `import undo <batch>` and `import --source <memory tool> <file>`
    if source is None and path == Path("undo") and not path.exists():
        _undo_import_batch(batch, vault)
        return
    if source in memrec.ADAPTERS:
        _import_memory_export(source, path, given=given, yes=yes, dry_run=dry_run, vault=vault)
        return
    # `keepfold import hermes`: the word is the source unless a folder or file has that name
    if source == "hermes" or (source is None and path == Path("hermes") and not path.exists()):
        _import_hermes(home, given=given, dry_run=dry_run, vault=vault)
        return
    # `keepfold import submissions FILE`: the word is the kind unless a file has that name
    if source is None and path == Path("submissions") and not path.exists():
        _import_submissions(batch, dry_run=dry_run, vault=vault)
        return
    caps = sources.caps(since, everything, keep_thin)
    kinds = _detect_kinds(path, source)
    _refuse_tier_for_untiered(kinds, given, private)
    tomb_vault = open_vault_if_set(vault)
    if not dry_run:
        apply_synced_forgets(tomb_vault)
    for kind in kinds:
        if kind == "chats":
            _import_chat_export(path, source, dry_run=dry_run, tomb_vault=tomb_vault)
        elif kind == "takeout":  # also reads the browsers, as `browse import --takeout` does
            browse_import(
                since=None,
                browser=None,
                profile=None,
                dry_run=dry_run,
                takeout=path,
                everything=everything,
                vault=vault,
            )
        else:
            _import_tiered(
                kind, path, source, given=given, dry_run=dry_run, vault=vault, me=me, caps=caps
            )


CLIP_FILE_MAX = 1 << 20


def _clip_urls(path: Path) -> list[str]:
    """The addresses in a `clip --file`: one per line (blank lines and `#` lines skipped), or
    the Url or Link column of a CSV with a header (a Zotero or Pocket export)."""
    import csv
    import io

    from keepfold.vault import VaultError

    try:
        with path.open("rb") as f:
            raw = f.read(CLIP_FILE_MAX + 1)
    except OSError:
        raise VaultError("invalid_argument", f"Cannot read {path.name}.") from None
    if len(raw) > CLIP_FILE_MAX:
        raise VaultError("invalid_argument", f"{path.name} is over 1 MB; split the list.")
    lines = [
        s
        for s in (x.strip() for x in raw.decode("utf-8-sig", "replace").splitlines())
        if s and not s.startswith("#")
    ]
    head = next(csv.reader(lines[:1]), [])
    col = next((i for i, h in enumerate(head) if h.strip().lower() in ("url", "link")), None)
    if col is None:
        return lines
    rows = csv.reader(io.StringIO("\n".join(lines)))
    next(rows, None)
    return [r[col].strip() for r in rows if len(r) > col and r[col].strip()]


@app.command("import-clients")
@cli_command
def import_clients_cmd(
    path: Annotated[
        Path,
        typer.Argument(help="A Tally XML export, GST return JSON, a folder of them or a .zip."),
    ],
    *,
    source: Annotated[str, typer.Option(help="tally or gst.")],
    client: Annotated[
        str | None,
        typer.Option(help="Name the client (default: Tally's company, a return's GSTIN)."),
    ] = None,
    tier: Annotated[
        str, typer.Option(help="private (default: owner only, never an AI app), normal or skip.")
    ] = "private",
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Count; write nothing.")] = False,
    vault: VaultOpt = None,
) -> None:
    """Import Tally exports or GST returns, one folder per client.

    Each client gets a folder under clients/ in your vault (point --vault at
    <vault>/clients/<client> to read one client). Re-importing skips what is already there and
    updates changed pages."""
    from keepfold import importers
    from keepfold.vault import VaultError

    if source not in ("tally", "gst"):
        raise VaultError("invalid_argument", "--source must be tally or gst.")
    v = open_vault(vault)
    srcs = (importers.tally_sources if source == "tally" else importers.gst_sources)(path, client)
    for slug, r in importers.import_clients(v, srcs, dry_run, tier).items():
        typer.echo(
            importers.report_line(f"clients/{slug}", r)
            + (" (dry run: nothing written)" if dry_run else "")
        )


@app.command(
    "clip",
    epilog=examples(
        "keepfold clip https://example.com/article",
        "keepfold clip --file reading-list.txt --dry-run",
    ),
)
@cli_command
def clip_cmd(
    urls: Annotated[
        list[str] | None,
        typer.Argument(help="Web addresses (http or https) to save, one page each."),
    ] = None,
    *,
    file: Annotated[
        Path | None,
        typer.Option(
            "--file",
            help="A text file of addresses, one per line (# lines are skipped), or "
            "a Zotero or Pocket CSV export with a Url column.",
        ),
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Fetch and count; write nothing.")
    ] = False,
    tier: Annotated[
        str | None,
        typer.Option(
            help="private (local models only), normal or skip. Counts only when it is "
            "stricter than the web source's default; a page from a sign-in, payment or "
            "sensitive site is private anyway."
        ),
    ] = None,
    vault: VaultOpt = None,
) -> None:
    """Save web pages as pages in your vault.

    Keepfold fetches only public sites, honours robots.txt, and keeps the clean text (no images,
    scripts or links). Each site's own terms of use still apply to what you save. Needs no
    web.agent_fetch setting: you typed it."""
    from keepfold import webclip
    from keepfold.vault import VaultError

    _check_tier(tier)
    todo = [*(urls or ()), *(_clip_urls(file) if file else ())]
    if not todo:
        raise VaultError("invalid_argument", "Give at least one web address, or --file.")
    v = open_vault(vault)
    if not dry_run:
        apply_synced_forgets(v)
    r = webclip.clip(v, todo, tier=tier, dry_run=dry_run)
    typer.echo(webclip.report_line(r) + (" (dry run: nothing written)" if dry_run else ""))


watch_app = typer.Typer(
    no_args_is_help=True,
    help="Folders that import by themselves while the app runs.\n\n"
    "The app reads their new and changed files (and Zotero's) every 10 minutes while it runs.",
)


@watch_app.command("add")
@cli_command
def watch_add_cmd(
    path: Annotated[
        Path | None,
        typer.Argument(
            help="The folder to watch (its full path); for --source zotero, Zotero's data folder, "
            "or leave it out to find your library."
        ),
    ] = None,
    source: Annotated[
        str,
        typer.Option(
            help="What it holds: docs (PDFs, Word, text), notes (.md/.txt), repos (your git "
            "projects), calendar (.ics files; or give one .ics file) or zotero."
        ),
    ] = "docs",
    tier: Annotated[
        str | None,
        typer.Option(
            help="Who may read its pages: private, normal or skip. Without it, the source's "
            "last choice (or normal)."
        ),
    ] = None,
    images: Annotated[
        bool,
        typer.Option(
            "--images",
            help="Also read text in the folder's images (.png .jpg .jpeg .webp) on this "
            "computer (docs only).",
        ),
    ] = False,
    vault: VaultOpt = None,
) -> None:
    """Watch a folder: the Keepfold app imports its new and changed files by itself."""
    from keepfold import render, sources, watch

    _check_tier(tier)
    told: list[str] = []
    w = watch.add(open_vault(vault), path, source, tier, said=told.append, images=images)
    typer.echo(
        render.term(
            f"Watching {w['path']} as {w['source']}, tier "
            f"{sources.word(sources.Audience(w['tier']))}. The Keepfold app reads "
            "its new and changed files every 10 minutes while it runs."
        )
    )
    for line in told:
        typer.echo(line)


@watch_app.command("list")
@cli_command
def watch_list_cmd(json_out: JsonOpt = False, vault: VaultOpt = None) -> None:
    """The watched folders, their source and tier, and what their last pass did."""
    from keepfold import render, sources, watch

    rows = watch.listing(open_vault(vault))["rows"]
    if json_out:
        echo_json(
            [
                {
                    "path": str(w["path"]),
                    "source": w["source"],
                    "tier": sources.word(sources.Audience(w["tier"])),
                    "missing": bool(w["missing"]),
                    "last": w.get("last") or None,
                }
                for w in rows
            ]
        )
        return
    if not rows:
        typer.echo(i18n.t("No folder is watched; add one with `keepfold watch add <folder>`."))
    for w in rows:
        last = w.get("last") or {}
        typer.echo(
            render.term(
                f"{w['path']}  {w['source']}  "
                f"{sources.word(sources.Audience(w['tier']))}"
                + ("  (not found)" if w["missing"] else "")
            )
        )
        typer.echo(
            render.term(
                f"  last {last['at']}: {last['line']}" if last.get("line") else "  not read yet"
            )
        )


@watch_app.command("remove")
@cli_command
def watch_remove_cmd(
    path: Annotated[Path, typer.Argument(help="A watched folder.")], vault: VaultOpt = None
) -> None:
    """Stop watching a folder; the pages it brought stay."""
    from keepfold import render, watch
    from keepfold.vault import VaultError

    if not watch.remove(open_vault(vault), path):
        raise VaultError("invalid_argument", f"{path} is not watched; see `keepfold watch list`.")
    typer.echo(render.term(f"Stopped watching {path}; its pages stay."))


def _ask_tier(src) -> str:
    """`keepfold import`'s tier question, with the source's default; asked again until the
    answer is one of the three words."""
    from keepfold import sources

    while (
        a := common.prompt(
            f"{src.label}: who may read these pages? private (local models "
            "only), normal (the AI apps you connect too) or skip (import "
            "nothing)",
            flag="--tier",
            default=sources.word(src.default_tier),
        )
        .strip()
        .lower()
    ) not in sources.WORDS:
        typer.echo(i18n.t("Type private, normal or skip."))
    return a
