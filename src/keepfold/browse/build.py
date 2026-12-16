"""`keepfold browse import` and `status`: the browsers' history into the store, then day pages.

Visits from the browsers (and the `.keepfold/browse/inbox-*.jsonl` files the capture extension
wrote before 0.3.2 removed it; no new ones arrive) pass the privacy filter first; only derived
pages are written, through `keepfold.vault`:
- `browse/browse-YYYY-MM-DD.md` (kind browse) per day, rebuilt whole from that day's visits:
  no third-party text at all, only the owner's topic hubs as links with time and counts, from
  items with no sensitive category that sit under a hub, and the number of other pages;
- `browse/private/browse-private-YYYY-MM-DD.md` (`private: true`) with every kept item of the
  day (titles by topic, searches, videos, sites); it sits in a subfolder, so the index,
  dashboard and chats never even list it; only the LOCAL LLM (localllm.enabled) hears its
  page titles, for its "What I was into" line and a line per browsing session;
- `browse/browse-index.md`: months and days, and the hubs by time; the sites returned to most
  go to `browse/private/browse-private-index.md`;
- per topic hub and week with >= 30 min or >= 3 days: a journal line and a `touch` event.
The public day pages, the public index, journal lines and touches are written only with
`browse.visible_to_claude: true`. By default (false) only the private pages are written (the
hub lines move to their top) and a rebuild removes the public pages of the days it rebuilds.
The extension's inbox files a run consumed are moved to the archive. Every run then rewrites the
site pages and the profile (`keepfold.browse.sites`); when the visibility settings changed since
the last run (`fingerprint`), every day still held is rebuilt and the public day pages that
cannot be are removed.
Ids carry a `browse-` prefix: a bare `YYYY-MM-DD` is the journal page's id, and ids are unique
across kinds. The state file `.keepfold/browse/state.json` holds timestamps, sizes and mtimes.

This module runs the import; its parts are `daypages` (the page text and writing), `placement`
(topic hubs), `vetting` (the local model's verdicts) and `inbox` (the extension's files). Their
names are importable from here too.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections import Counter
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any

from keepfold.browse import forget, privacy, sites, sources
from keepfold.browse.daypages import (  # noqa: F401  (names other modules import from here)
    _DAY_FILE,
    DAY_TITLES,
    DIR,
    PRIVATE_DIR,
    SUMMARY_HEAD,
    Item,
    _dur,
    _hub_lines,
    _hub_rows,
    _page_text,
    _secs,
    private_body,
    public_body,
    write_day,
    write_index,
)
from keepfold.browse.inbox import (  # noqa: F401
    ARCHIVE,
    ARCHIVE_DAYS,
    _archive_consumed,
    _prune_archive,
    inbox_stats,
    inbox_visits,
    read_inbox,
)
from keepfold.browse.legacy import migrate as migrate_legacy
from keepfold.browse.placement import (  # noqa: F401
    JOIN,
    PROGRESS_S,
    _clusters,
    hubs,
    place,
    public,
)
from keepfold.browse.privacy import Settings
from keepfold.browse.vetting import (  # noqa: F401
    VET_LABELS,
    _apply,
    _ask,
    _unvetted,
    local_only,
    vet,
)
from keepfold.events import EventLog, live, local_day, void_event
from keepfold.render import plain
from keepfold.vault import Vault, VaultError  # noqa: F401

log = logging.getLogger(__name__)

EXPIRING_DAYS = 85  # a browser's oldest day this old is being expired (Chromium keeps 90)
STATE = ".keepfold/browse/state.json"
INTEREST_SECS, INTEREST_DAYS = 30 * 60, 3  # a hub earns a journal line and a touch from these
PHASES = (
    "reading browsers",
    "saving new visits",
    "checking titles",
    "writing day pages",
    "updating search index",
)
RESUMMARISE = 7  # days made while the local model was away, redone per run once it is here
RENDER_VISITS = 20000  # visits whose days' pages are made together (bounds the memory)
# the background import rests this long after each chunk: it runs on a thread of the app's own
# process, so it yields rather than lowering a process priority
PAUSE_S = 0.05
# bump when the filter's rules change, so stored browsing is re-filtered and every day the
# browsers still hold is rebuilt once (3: per-browser counts and Don't-save by the site's
# category)
FILTER_VERSION = 3
# the journal line `signals` writes, so switching visibility off can take it out again
_JOURNAL_LINE = re.compile(
    r"^- \d{2}:\d{2} Browsing: spent .+ this week \(\d+ days?\)"
    r"(?:\r?\n|\Z)",
    re.MULTILINE,
)
_RAN_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def load_state(vault: Vault) -> dict:
    """The state file's content, or the empty state when it is missing or torn."""
    empty = {"sources": {}, "inbox": {}}
    try:
        state = json.loads((vault.root / STATE).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return empty
    return state if isinstance(state, dict) else empty


def fingerprint(settings: Settings) -> str:
    """A hash of the settings (and FILTER_VERSION) that decide what a public page may hold."""
    return hashlib.sha256(
        json.dumps(
            [
                FILTER_VERSION,
                settings.visible_to_claude,
                sorted(settings.hidden_from_claude),
                sorted(settings.skip_categories),
                settings.private,
                settings.deny,
                settings.allow,
            ]
        ).encode()
    ).hexdigest()[:16]


# ---- the run ------------------------------------------------------------------------------


@dataclass
class _Run:
    """What the phases of one `run` share: its arguments, the store connection, the state read
    at its start and the counts it reports."""

    vault: Vault
    con: Any
    settings: Settings
    srcs: list[sources.Source]
    tz: tzinfo | None
    now: datetime
    dry_run: bool
    pause: float
    embed: Any
    runner: Any
    budget: Any
    takeout: list[sources.Visit] | None
    summaries: bool
    ask: bool
    keep_local: bool
    say: Callable | None
    tell: Callable  # counts-only progress, so a long run is never silent
    phase: Callable
    progress: Callable | None
    state: dict
    fingerprint: str
    bad: str | None  # the name a torn site-days file was set aside as
    report: Counter = field(default_factory=Counter)

    @property
    def visible(self) -> bool:
        """Whether public pages, the public index, journal lines and touches are written."""
        return self.settings.visible_to_claude


def _torn_name(moved: dict) -> str | None:
    """The name a torn site-days file was set aside as, if the legacy move found one."""
    name = moved.get(sites.DAYS)
    return None if name in (None, "migrated", "failed") else name


def _local_set_up() -> bool:
    """A local model is set up (`localllm.enabled`), loaded or not: then a title with no
    verdict yet stays local, whether or not this run may ask the model."""
    from keepfold import localllm

    try:
        return localllm.enabled()
    except Exception:  # an unreadable config: the safe side
        return True


@sites.held
def run(
    vault: Vault,
    srcs: list[sources.Source],
    settings: Settings,
    *,
    embed=None,
    runner=None,
    budget=None,
    since: str | None = None,
    now: datetime | None = None,
    tz: tzinfo | None = None,
    dry_run: bool = False,
    progress=None,
    say=None,
    takeout: list[sources.Visit] | None = None,
    step=None,
    ask: bool | None = None,
    summaries: bool = True,
    keep_local: bool | None = None,
    pause: float = 0.0,
) -> dict:
    """One import into the store (`keepfold.browse.store`), then the pages of the days it
    changed. Counts only; the five phases are described at `_import`.
    `runner` (the local LLM, laptop only) writes the public pages' one-line summary from hub
    names and the private pages' day and session summaries from their kept titles; with
    `summaries` False (the app's import job: the model's time goes to the titles) or no
    runner, a day made with a local model set up goes on a list and is redone, RESUMMARISE
    days a run, newest first, by a later run that has the model. `keep_local`: a local model
    is set up (default: a local runner or `localllm.enabled`). Without
    settings.visible_to_claude only the private pages are written: no public page or index,
    journal line or touch.
    A source that fails is skipped and keeps its cursor. `dry_run` writes nothing (an
    in-memory copy of the store) and counts the day pages it would write. `pause`: seconds
    of rest after each chunk (the background import, so the owner's machine stays quick).
    `progress(key, visits, new, error)` per source; `step(phase, done, total)` (phase 1-5,
    PHASES) as each part goes. `srcs` are read as given: callers that did not pick browsers
    explicitly pass `sources.chosen(settings)`. Runs under the browse-wide lock
    (`sites.busy`), so a forget never lands in the middle of it."""
    from keepfold import taint
    from keepfold.browse import store

    taint.check_config("the browsing import")  # `settings` may be the defaults read in its place
    state = load_state(vault)
    # the files from before the store read in, once, first (the old cursors' days need the
    # counts): the name a torn site-days.json was set aside as
    moved = {} if dry_run else migrate_legacy(vault)
    if keep_local is None:
        keep_local = local_only(runner) is not None or _local_set_up()
    ask = settings.visible_to_claude and not dry_run if ask is None else ask and not dry_run
    fp = fingerprint(settings)
    con = store.connect(vault, memory=dry_run)
    run_state = _Run(
        vault=vault,
        con=con,
        settings=settings,
        srcs=srcs,
        tz=tz,
        now=now or datetime.now(UTC),
        dry_run=dry_run,
        pause=pause,
        embed=embed,
        runner=runner,
        budget=budget,
        takeout=takeout,
        summaries=summaries,
        ask=ask,
        keep_local=keep_local,
        say=say,
        tell=say or (lambda text: None),
        phase=step or (lambda n, done, total: None),
        progress=progress,
        state=state,
        fingerprint=fp,
        bad=_torn_name(moved),
    )
    try:
        return _import(run_state, since)
    finally:
        con.close()


def _import(r: _Run, since: str | None) -> dict:
    """The five phases of `run`, on an open store.
    1 reading browsers: each source from its cursor on (`sources.Since`); a History file
    unchanged since the last run is not even copied. 2 saving new visits: through the privacy
    filter into the store, store.CHUNK visits read and saved at a time, the source's cursor
    moved after its last; the extension's inbox files (and the archive of consumed ones) not
    read since they changed; `takeout` (Google activity, keepfold.browse.takeout) too, which
    counts only on days no browser or inbox visit holds. 3 checking titles: the local model's
    verdicts (`vet`) on the changed days' texts, in batches, when `ask` (default: visible
    to Claude and not a dry run). 4 writing day pages: every dirty day (new or changed rows, a
    forget, a verdict; all days on a settings change, from `since` on with it), newest first,
    RENDER_VISITS visits' days at a time; each batch's days are clean once their pages and site
    counts are saved, so a stop goes on there next time. Memory stays bounded by those
    chunks, however long the history. 5 updating search index: the browse index, the site
    pages (`keepfold.browse.sites`, only when the counts or settings changed), the state."""
    from keepfold.browse import store

    legacy = _legacy_cursors(r)
    reset = _settings_changed(r)
    if not r.dry_run:
        forget.sync_private(r.vault)
    cursors = _read_and_save(r, reset, legacy)
    part = store.partial(r.con)
    # the site counts or the model's site cache changed since the last run (a forget, a
    # deepen): every site page is made again, not only those of the days made now
    outside = r.state.get("sites_stamp") != _sites_stamp(r.vault)
    held = store.days(r.con) - part if reset or since else set()  # no scan on a live run
    _remove_hidden_signals(r, reset, held)
    _mark_days(r, reset, since, held)
    todo = store.dirty(r.con) - part
    purged = reset or bool(store.get_meta(r.con, "refilter"))
    touched = None
    if todo:
        got = _render(r, todo)
        if r.dry_run:
            return {
                **r.report,
                "days_from": _monday(min(todo)),
                "days": got,
                "visible_to_claude": r.visible,
                "dry_run": True,
            }
        touched, bad, skipped = got
        r.bad, purged = r.bad or bad, purged | skipped
    elif r.dry_run:
        return {**r.report, "visible_to_claude": r.visible, "dry_run": True}
    _write_outputs(r, cursors, todo=todo, purged=purged, outside=outside, touched=touched)
    return {**r.report, "visible_to_claude": r.visible}


def _legacy_cursors(r: _Run) -> dict:
    """The old import's cursors (the store's "legacy" meta). A vault imported before the store
    (its state has no sites_stamp yet, or the store holds no visit: the app makes the store
    before the first import) hands its cursors over once; they stay in the store, so a stop
    never loses them (`_read_and_save`)."""
    from keepfold.browse import store

    legacy = store.get_meta(r.con, "legacy")
    if legacy is None:
        legacy = _legacy_from_state(r)
        with r.con:
            store.set_meta(r.con, "legacy", legacy)
    return legacy


def _legacy_from_state(r: _Run) -> dict:
    """{"cursors": {source: cursor}, "archive": True} from the state of a vault imported before
    the store, else {}."""
    imported_before = bool(r.state.get("last_run")) and (
        "sites_stamp" not in r.state
        or r.con.execute("SELECT 1 FROM visits LIMIT 1").fetchone() is None
    )
    if not imported_before:
        return {}
    rows = r.state.get("sources") or {}
    cursors = {
        key: row["cursor"]
        for key, row in rows.items()
        if isinstance(row, dict) and isinstance(row.get("cursor"), int)
    }
    return {"cursors": cursors, "archive": True}


def _purge_counts(vault: Vault, rule: forget.Rule) -> dict[str, int]:
    """`forget.purge` of what the store holds against `rule`, as report keys."""
    return {f"refiltered_{k}": n for k, n in forget.purge(vault, rule, write=False).items()}


def _settings_changed(r: _Run) -> bool:
    """Whether who may see what changed (visibility, hidden or skipped categories, the domain
    lists, the filter's own rules) since the stored rows were filtered (the store's mark, else
    the state's: a vault imported before the store). Then everything stored is filtered again
    and every day redone. A first import has nothing to redo, so a stopped one goes on from its
    saved chunks."""
    from keepfold.browse import store

    was = store.get_meta(r.con, "settings") or r.state.get("settings")
    reset = was is not None and was != r.fingerprint
    if reset and not r.dry_run:
        r.tell("settings changed: filtering what is stored again")
        r.report.update(_purge_counts(r.vault, forget.Rule.of(r.settings)))
    elif was is None and not r.dry_run:
        with r.con:
            store.set_meta(r.con, "settings", r.fingerprint)
    return reset


def _remove_hidden_signals(r: _Run, reset: bool, held: set[str]) -> None:
    """After a settings change that hides browsing, void its touches and journal lines; drop
    the public day pages no source holds any more."""
    if reset and not r.visible and not r.dry_run and (n := _void_signals(r.vault)):
        r.report["browse_voided"] += n
    keep = None if not r.visible else held if reset else ""
    if not r.dry_run and (gone := _drop_public(r.vault, keep)):
        r.report["public_removed"] += gone


def _mark_days(r: _Run, reset: bool, since: str | None, held: set[str]) -> None:
    """Mark the days to redo in the store, so a stop goes on from them."""
    from keepfold.browse import store

    with r.con:
        if reset:
            store.mark(r.con, held)
            # "refilter" keeps the full site pages and vector prune owed
            store.set_meta(r.con, "settings", r.fingerprint)
            store.set_meta(r.con, "refilter", True)
        if since:
            store.mark(r.con, {d for d in held if d >= since})
        if r.summaries and local_only(r.runner) is not None and not r.dry_run:
            store.mark(r.con, store.unsummarised(r.con, RESUMMARISE))


def _write_outputs(
    r: _Run, cursors: dict, *, todo: set[str], purged: bool, outside: bool, touched
) -> None:
    """Phase 5: the visit items, the index, the archive, the site pages, the vector prune and
    the state."""
    from keepfold.browse import items as visit_items
    from keepfold.browse import store

    if not visit_items.current(r.con):  # a store made before visit items: every day once
        r.tell("visits: making the searchable items")
        r.report["visit_days"] = visit_items.rebuild(r.con, r.settings, RENDER_VISITS, r.pause)
    r.phase(5, 0, 1)
    if todo or r.report["public_removed"] or purged:
        r.report["index_changed"] = int(write_index(r.vault, visible=r.visible))
    stats = _tidy_archive(r)
    if todo or purged or outside:
        _write_sites(r, purged=purged, outside=outside, touched=touched)
    if purged:
        r.report["refiltered_vectors"] = forget.prune_vectors(r.vault)["vectors"]
    _write_state(r, cursors, stats)
    with r.con:
        store.set_meta(r.con, "settings", r.fingerprint)
        store.set_meta(r.con, "refilter", False)
    r.phase(5, 1, 1)


def _tidy_archive(r: _Run) -> dict[str, list[int]]:
    """Archive the inbox files this run read whole; unless a source failed (then the archive
    may still hold what the store lacks), prune the archive past its horizon. The stats of the
    inbox files that stay."""
    stats = _archive_consumed(r.vault, inbox_stats(r.vault), r.settings)
    if not r.report["sources_failed"]:  # the store holds what the archive held
        horizon = (r.now - timedelta(days=ARCHIVE_DAYS)).date().isoformat()
        r.report["archive_pruned"] = _prune_archive(r.vault, horizon)
    return stats


def _write_sites(r: _Run, *, purged: bool, outside: bool, touched) -> None:
    """The site pages, every time the counts change so that a settings change reaches them; a
    live read makes again only the sites of the days it made."""
    r.tell("sites: making the site pages")
    only = None if purged or outside else touched
    r.report.update(sites.write(r.vault, r.settings, r.tz, say=r.say, bad=r.bad, only=only))


def _write_state(r: _Run, cursors: dict, inbox: dict[str, list[int]]) -> None:
    """`.keepfold/browse/state.json`: when this run ended and how the next one starts."""
    state = {
        "pending": None,
        "last_run": r.now.strftime(_RAN_FORMAT),
        "llm": r.runner.describe() if r.runner is not None else None,
        "embedder": r.embed is not None,
        "sources": {**(r.state.get("sources") or {}), **cursors},
        "settings": r.fingerprint,
        "inbox": inbox,
        "sites_stamp": _sites_stamp(r.vault),
    }
    r.vault.write_text(r.vault.root / STATE, json.dumps(state, indent=1, sort_keys=True))


def _sites_stamp(vault: Vault) -> list:
    """The site counts' change count (`sites.days_gen`) and the local model's site cache
    (size, mtime): the site pages are made again only when one changed."""
    try:
        st = (vault.root / sites.CACHE).stat()
        return [sites.days_gen(vault), st.st_size, st.st_mtime_ns]
    except OSError:
        return [sites.days_gen(vault), 0, 0]


def _monday(day: str) -> str:
    """The Monday of `day`'s week, as an ISO day."""
    d = date.fromisoformat(day)
    return (d - timedelta(days=d.weekday())).isoformat()


# ---- phases 1 and 2: reading the sources into the store -----------------------------------


@dataclass
class _Opened:
    """A source opened for reading: its copy of the History file and that file's stat."""

    source: sources.Source
    reader: Any
    stat: str | None


@dataclass
class _Saving:
    """Progress of phase 2 over all the sources of a run."""

    total: int
    tomb: Any  # the hosts the owner forgot, never stored again
    done: int = 0
    seen: dict = field(default_factory=dict)  # what `store.ingest` has met, across sources


def _state_row(cursor: int | None, ran: str, stat: str | None) -> dict:
    """A source's row in the state (`status`, the app's auto import): its cursor, when it was
    read, its History file's size and mtime."""
    row: dict = {"cursor": cursor, "ran": ran}
    if stat:
        row["size"], row["mtime_ns"] = json.loads(stat)[:2]
    return row


def _failed(source: sources.Source, error: Exception, report: Counter, progress) -> None:
    """Count a source that could not be read; only the error's type is logged, never its text."""
    log.warning("browse: %s not read: %s", source.key, type(error).__name__)
    report["sources_failed"] += 1
    if progress:
        progress(source.key, 0, 0, error)


def _read_and_save(r: _Run, reset: bool, legacy: dict) -> dict:
    """Phases 1 and 2 of `run`: the new visits of every source, the inbox files and `takeout`
    into the store. A source is read and saved store.CHUNK visits at a time (memory stays
    bounded however long the history), its cursor moved with each chunk (a stop or crash
    loses at most one) and its History file's stat once the last is saved; a first import
    into an empty store makes the indexes after its rows (`store.bulk`). `pause` s between
    chunks (the background import leaves the machine to its owner). `legacy` (run's store
    meta of that name, a vault imported before the store): until a source's first read into
    the store is whole, its rows up to the old cursor mark no day (those days have pages),
    and the archive is read in once the same way; then its partly expired oldest days are
    kept as they are (`store.partial`) and its cursor leaves the meta. The state's cursor
    rows of the sources read (for `status`)."""
    from keepfold import tombstone
    from keepfold.browse import store

    cursors: dict = {}
    ran = r.now.strftime(_RAN_FORMAT)
    saving = _Saving(total=0, tomb=tombstone.load(r.vault))
    olds = legacy.get("cursors") or {}
    with ExitStack() as copies, store.bulk(r.con):
        opened = _open_sources(r, copies, reset, ran, cursors)
        r.phase(1, len(r.srcs), len(r.srcs))
        saving.total = sum(o.reader.total for o in opened)
        for o in opened:
            quiet = _quiet_until(o.source, olds.get(o.source.key))
            if (row := _save_source(r, saving, o, quiet, ran)) is not None:
                cursors[o.source.key] = row
    _ingest_inbox(r, legacy)
    _keep_expiring_days(r, legacy, olds)
    if r.takeout:
        _ingest_takeout(r, saving.tomb)
    r.phase(2, saving.total, saving.total)
    return cursors


def _open_sources(
    r: _Run, copies: ExitStack, reset: bool, ran: str, cursors: dict
) -> list[_Opened]:
    """Phase 1: open each source from its cursor on. A source whose History file is unchanged
    since the last run is not even copied (its state row goes into `cursors`); one that fails
    is counted and skipped, never stopping the others."""
    from keepfold.browse import store

    opened = []
    for n, source in enumerate(r.srcs):
        r.phase(1, n, len(r.srcs))
        id_cursor, time_cursor, stat_before = store.cursor(r.con, source.key)
        stat = store.file_stat(source.path)
        if not reset and id_cursor is not None and stat is not None and stat == stat_before:
            r.report["sources"] += 1  # the browser wrote nothing since: not even copied
            cursors[source.key] = _state_row(time_cursor, ran, stat)
            if r.progress:
                r.progress(source.key, 0, 0, None)
            continue
        r.tell(f"{source.key}: reading its history")
        try:
            # a settings change reads everything again: a visit dropped before may pass now
            since = sources.Since(
                source, None if reset else id_cursor, None if reset else time_cursor
            )
            opened.append(_Opened(source, copies.enter_context(since), stat))
        except Exception as e:  # one bad source never stops the others
            _failed(source, e, r.report, r.progress)
    return opened


def _quiet_until(source: sources.Source, old_cursor) -> float | None:
    """Until this time (the old import's cursor, as a timestamp) a source's rows mark no day:
    those days have pages already."""
    if not isinstance(old_cursor, int):
        return None
    return sources.to_time(source.browser, old_cursor).timestamp()


def _save_source(
    r: _Run, saving: _Saving, opened: _Opened, quiet: float | None, ran: str
) -> dict | None:
    """Phase 2 for one source: its visits into the store. The source's state row, or None when
    it failed (what was saved stays, and the cursor with it)."""
    from keepfold.browse import store

    source, reader = opened.source, opened.reader
    r.tell(f"{source.key}: saving {reader.total} visits")
    try:
        read, new = _ingest_chunks(r, saving, opened, quiet)
    except Exception as e:
        _failed(source, e, r.report, r.progress)
        return None
    finally:
        saving.done += reader.total
    r.report["sources"] += 1
    r.report["visits_new"] += new
    if r.progress:
        r.progress(source.key, read, new, None)
    return _state_row(store.cursor(r.con, source.key)[1], ran, opened.stat)


def _ingest_chunks(
    r: _Run, saving: _Saving, opened: _Opened, quiet: float | None
) -> tuple[int, int]:
    """A source's visits into the store, store.CHUNK at a time, its cursor moved after each
    chunk and its History file's stat after the last. (visits read, visits new)."""
    from keepfold.browse import store

    key, reader = opened.source.key, opened.reader
    read = new = 0
    for chunk in reader.chunks(store.CHUNK):
        counts = store.ingest(
            r.con, chunk, r.settings, r.tz, quiet_until=quiet, seen=saving.seen, tomb=saving.tomb
        )
        # the cursor follows each chunk (rows come oldest first, so every row before it is
        # saved), without the file's stat: a stop goes on from here
        with r.con:
            store.set_cursor(r.con, key, reader.top_id, reader.top_time, None, r.now)
        read += len(chunk)
        new += counts["new"]
        r.report["dropped"] += counts["dropped"] + counts["forgotten"]
        r.phase(2, min(saving.done + read, saving.total), saving.total)
        if r.pause:
            time.sleep(r.pause)
    with r.con:
        store.set_cursor(r.con, key, reader.top_id, reader.top_time, opened.stat, r.now)
    return read, new


def _ingest_inbox(r: _Run, legacy: dict) -> None:
    """The extension's inbox files into the store, and once the archive of a vault imported
    before the store."""
    from keepfold.browse import store

    if legacy.get("archive"):  # the archive's days were imported before
        store.ingest_files(r.con, r.vault, r.settings, r.tz, [ARCHIVE], quiet_until=float("inf"))
        legacy["archive"] = False
        with r.con:
            store.set_meta(r.con, "legacy", legacy)
    counts = store.ingest_files(r.con, r.vault, r.settings, r.tz, [".keepfold/browse", ARCHIVE])
    r.report["dropped"] += counts["dropped"]


def _keep_expiring_days(r: _Run, legacy: dict, olds: dict) -> None:
    """For the sources now read whole into the store (their stat saved), keep the oldest days,
    partly expired since the old import, as they are (`store.partial`), and take their cursors
    out of the legacy meta."""
    from keepfold.browse import store

    whole = [key for key in olds if store.cursor(r.con, key)[2] is not None]
    if not whole:
        return
    oldest = {
        key: [day]
        for key in whole
        if (
            day := r.con.execute("SELECT MIN(day) FROM visits WHERE source = ?", (key,)).fetchone()[
                0
            ]
        )
    }
    expiring = local_day(r.now - timedelta(days=EXPIRING_DAYS), r.tz)
    part = store.first_fill_partial(oldest, sites.stored_days(r.vault), expiring)
    legacy["cursors"] = {k: v for k, v in olds.items() if k not in whole}
    with r.con:
        store.set_meta(r.con, "partial", sorted(store.partial(r.con) | set(part)))
        store.set_meta(r.con, "legacy", legacy)


def _ingest_takeout(r: _Run, tomb) -> None:
    """Google activity into the store; `report["takeout"]` counts the visits on days no
    browser or inbox visit holds."""
    from keepfold.browse import store

    for visit in r.takeout:
        visit.native = store.native_of(
            visit.start.isoformat(), visit.url, visit.title, visit.source
        )
    counts = store.ingest(r.con, r.takeout, r.settings, r.tz, tomb=tomb)
    have = store.browsing_days(r.con)
    r.report["takeout"] = sum(1 for v in r.takeout if local_day(v.start, r.tz) not in have)
    r.report["dropped"] += counts["dropped"] + counts["forgotten"]


# ---- phases 3 and 4: titles checked, day pages written ------------------------------------


@dataclass
class _Pages:
    """What phase 4 carries from one run of days to the next."""

    verdicts: dict
    asks: Any  # the runner that writes summaries, if this run may
    hub_ids: list[str]
    unit: Any
    titles: dict[str, str]
    total: int  # days to make
    last: float = 0.0  # when progress was last told
    done: int = 0
    bad: str | None = None
    touched: set = field(default_factory=set)  # the sites whose pages are made again


def _batches(con, todo: set[str]) -> list[list[str]]:
    """`todo`, newest first, in runs of days holding about RENDER_VISITS visits."""
    from keepfold.browse import store

    size = store.by_day(con, todo)
    out: list[list[str]] = [[]]
    n = 0
    for d in sorted(todo, reverse=True):
        if out[-1] and n + size.get(d, 0) > RENDER_VISITS:
            out.append([])
            n = 0
        out[-1].append(d)
        n += size.get(d, 0)
    return out


def _render(r: _Run, todo: set[str]):
    """Phases 3 and 4 of `run` for the days `todo`, in runs of days of about RENDER_VISITS
    visits (`_batches`, newest first: memory stays bounded however long the history): 3 the
    texts of every run with no verdict yet, then the local model's verdicts on them; 4 each
    run's pages. Returns (site counts, the name a torn counts file went to, whether a new skip
    verdict purged anything); in a dry run, the number of days."""
    local = local_only(r.runner)
    batches = _batches(r.con, todo)
    r.tell(f"filtering: the visits of {len(todo)} days")
    r.phase(3, 0, 1)
    verdicts, skip = _check_titles(r, local, batches)
    r.phase(3, 1, 1)
    r.phase(4, 0, len(todo))
    if r.embed is not None:
        r.tell("topics: reading the topic hubs")
    hub_ids, unit, titles = (
        hubs(r.vault, r.embed, save=not r.dry_run) if r.embed is not None else ([], None, {})
    )
    r.report["days_from"] = _monday(min(todo))  # type: ignore[assignment]
    asks = r.runner if r.summaries else None
    pages = _Pages(verdicts, asks, hub_ids, unit, titles, total=len(todo))
    r.tell(f"topics: placing the visits of {len(todo)} days under {len(hub_ids)} topic hubs")
    if not r.dry_run:
        r.tell(f"sites: counting the visits of {len(todo)} days by site")
    for batch in batches:
        items, where, by_day = _place_batch(r, pages, batch)
        if r.dry_run:
            _count_would_write(r, by_day, where)
        else:
            _write_batch(r, pages, batch, items=items, where=where, by_day=by_day)
    if r.dry_run:
        return len(todo)
    r.report.setdefault("signals", 0)
    return pages.touched, pages.bad, bool(skip)


def _check_titles(r: _Run, local, batches: list[list[str]]) -> tuple[dict, frozenset]:
    """Phase 3: the local model's verdicts on the texts of every batch that has none yet, saved
    in the store as they come. A text it now files under a Don't-save category may sit on a day
    this run does not make (kept unvetted before): every store loses it now. (verdicts, the
    verdicts that file under a skipped category)."""
    from keepfold.browse import store

    had = sites.load_verdicts(r.vault)
    verdicts = dict(had)
    need: dict[str, str] = {}
    if local is not None and r.ask:
        for batch in batches:
            _unvetted(store.items(r.con, set(batch), r.settings)[0], verdicts, need)
        r.tell(f"local model: checking {len(need)} titles and searches")
    r.report.update(
        _ask(
            r.vault,
            need,
            local,
            r.budget,
            verdicts,
            save=not r.dry_run,
            con=r.con,
            step=lambda done, total: r.phase(3, done, total),
        )
    )
    skip = frozenset(
        v
        for h, v in verdicts.items()
        if had.get(h) != v and privacy.audience(v, r.settings) == "skip"
    )
    if skip and not r.dry_run:
        r.report.update(_purge_counts(r.vault, forget.Rule(cats=skip)))
        with r.con:  # the site pages and vectors it owes outlive a stop
            store.set_meta(r.con, "refilter", True)
    return verdicts, skip


def _place_batch(r: _Run, pages: _Pages, batch: list[str]):
    """One batch's items with the local verdicts applied, where each is placed, and the items
    by day."""
    from keepfold.browse import store

    items, counts = store.items(r.con, set(batch), r.settings)
    r.report.update(counts)
    items = _apply(items, pages.verdicts, r.settings, r.keep_local, r.report)
    # its progress lines at most every PROGRESS_S, however many runs
    say = r.tell if time.monotonic() - pages.last >= PROGRESS_S else None
    where = place(items, r.embed, pages.hub_ids, pages.unit, say)
    by_day: dict[str, list[Item]] = {day: [] for day in batch}
    for item in items:
        r.report["kept" if public(item, where) else "private"] += 1
        by_day.setdefault(item.day, []).append(item)
    return items, where, by_day


def _count_would_write(r: _Run, by_day: dict[str, list[Item]], where: dict) -> None:
    """A dry run: count the day pages this batch would write."""
    for items in by_day.values():
        r.report["private_would"] += bool(items)
        r.report["public_would"] += bool(r.visible and _hub_rows(items, where))
        r.report["empty_would"] += not items


def _sites_of(days: dict) -> set:
    """The sites the per-day site counts `days` hold."""
    return {sites._key_site(key) for keys in days.values() for key in keys}


def _write_batch(
    r: _Run,
    pages: _Pages,
    batch: list[str],
    *,
    items: list[Item],
    where: dict,
    by_day: dict[str, list[Item]],
) -> None:
    """Phase 4 for one batch: its sites' counts, its interest signals, its day pages. A day is
    clean once its pages, its site counts and its visit items are saved: a stop goes on there."""
    from keepfold.browse import items as visit_items
    from keepfold.browse import store

    # this run's days only: the sites they held or hold now are the ones made again
    days, was = sites.load_days(r.vault, only_days=set(batch))
    pages.bad = pages.bad or was
    pages.touched.update(_sites_of(days))
    days = sites.record(r.vault, items, where, r.settings, r.tz, "", set(by_day), days, save=False)
    pages.touched.update(_sites_of(days))
    if r.visible:
        r.report["signals"] += signals(
            r.vault, items, where, pages.titles, r.tz, con=r.con, days=set(by_day)
        )
    _write_days(r, pages, batch, by_day, where)
    sites.save_days(r.vault, days, r.settings)
    visit_items.put_days(r.con, batch, items)
    store.clean(r.con, batch)
    if r.pause:
        time.sleep(r.pause)


def _write_days(
    r: _Run, pages: _Pages, batch: list[str], by_day: dict[str, list[Item]], where: dict
) -> None:
    """The pages of each day of a batch, newest first, counting what happened to each."""
    from keepfold.browse import store

    for day in batch:
        written = write_day(
            r.vault,
            day,
            by_day[day],
            where,
            pages.titles,
            runner=pages.asks,
            budget=r.budget,
            tz=r.tz,
            visible=r.visible,
        )
        for side, what in written.items():
            r.report[f"{side}_{what}"] += 1
        if r.keep_local and by_day[day]:  # its local-model lines are made once it is here
            waiting = local_only(pages.asks) is None or (r.budget is not None and not r.budget.ok())
            store.mark_unsummarised(r.con, [day], waiting)
        pages.done += 1
        r.phase(4, pages.done, pages.total)
        if time.monotonic() - pages.last >= PROGRESS_S:
            r.tell(f"day pages: {pages.done} of {pages.total} days")
            pages.last = time.monotonic()


# ---- interest signals ---------------------------------------------------------------------


def signals(
    vault: Vault,
    items: list[Item],
    where: dict,
    titles: dict[str, str],
    tz: tzinfo | None = None,
    *,
    con=None,
    days: set[str] | None = None,
) -> int:
    """Interest: per topic hub and week, >= 30 min or >= 3 days of public browsing earns one
    journal line and one `touch` event (keyed, so once). With the store (`con`), `items` are
    those of `days` only: their time per hub and day is saved, and the weeks are summed from
    every day saved. Returns how many were new."""
    weeks = _week_totals(items, where)
    if con is None:
        weeks = {k: [secs, len(ds), (i.day, i.start)] for k, (secs, ds, i) in weeks.items()}
    else:
        weeks = _stored_weeks(con, items, where, weeks, days)
    return _write_interest(vault, weeks, titles, tz)


def _week_totals(items: list[Item], where: dict) -> dict[tuple[str, str], list]:
    """{(hub, week's Monday): [seconds, days, latest item]} over the public, non-search items."""
    weeks: dict[tuple[str, str], list] = {}
    for item in items:
        if item.k.search or not public(item, where):
            continue
        row = weeks.setdefault(
            (where[(item.k.url, False)][1], _monday(item.day)), [0.0, set(), item]
        )
        row[0] += item.secs
        row[1].add(item.day)
        if item.start > row[2].start:
            row[2] = item
    return weeks


def _stored_weeks(con, items: list[Item], where: dict, weeks: dict, days: set[str] | None) -> dict:
    """Save the time per hub and day of `items` in the store, then sum the weeks from every day
    saved: {(hub, week): [seconds, days, (day, latest time)]}."""
    from keepfold.browse import store

    per_day: dict[tuple[str, str], list] = {}
    for item in items:
        if not item.k.search and public(item, where):
            row = per_day.setdefault((item.day, where[(item.k.url, False)][1]), [0.0, 0.0])
            row[0] += item.secs
            row[1] = max(row[1], item.start.timestamp())
    store.put_hub_days(con, days if days is not None else {i.day for i in items}, per_day)
    stored = store.hub_weeks(con, {w for _, w in weeks} | {_monday(d) for d in days or ()})
    return {
        (hub, week): [secs, n, (day, datetime.fromtimestamp(t, UTC))]
        for (hub, week), (secs, n, day, t) in stored.items()
    }


def _write_interest(vault: Vault, weeks: dict, titles: dict[str, str], tz: tzinfo | None) -> int:
    """A journal line and a `touch` event for each hub-week that earned one and has none yet.
    How many were new."""
    evlog, new = EventLog(vault), 0
    for (hub, week), (secs, n, (day, at)) in sorted(weeks.items()):
        key = f"browse:touch:{hub}:{week}"
        if (secs < INTEREST_SECS and n < INTEREST_DAYS) or evlog.has_key(key):
            continue
        vault.append_journal(
            day,
            f"{at.astimezone(tz):%H:%M}",
            f"Browsing: spent {_dur(secs)} on {plain(titles.get(hub, hub), 80)}"
            f" this week ({n} day{'s' if n > 1 else ''})",
        )
        evlog.append(
            session="cli",
            kind="log",
            source="imported",
            key=key,
            fields={"payload": {"kind": "touch", "ids": [hub]}},
            now=at,
        )
        new += 1
    return new


# ---- visibility ---------------------------------------------------------------------------


def _void_signals(vault: Vault) -> int:
    """Browsing went hidden from Claude, so void every live browse touch and take the browse
    lines out of the journal pages. How many touches were voided."""
    evlog = EventLog(vault)
    ids = [
        e["id"]
        for e in live(evlog.iter_events())
        if str(e.get("key") or "").startswith("browse:touch:")
    ]
    for i in ids:
        void_event(
            evlog,
            session="cli",
            event_id=i,
            reason="browsing hidden from Claude",
            source="imported",
        )
    for p in vault.note_paths("journal"):
        if _JOURNAL_LINE.search(p.read_bytes().decode("utf-8", "replace")):
            vault._mutate(p, lambda text: _JOURNAL_LINE.sub("", text))
    return len(ids)


def _drop_public(vault: Vault, held: set[str] | str | None) -> int:
    """Remove the public day pages of the days no source holds (None: every one; "": none),
    the ones a run cannot rebuild after the visibility rules changed. How many went."""
    if held == "":
        return 0
    gone = 0
    for p in sorted((vault.root / DIR).glob("browse-*.md")):
        if (m := _DAY_FILE.match(p.name)) and (held is None or m.group(1) not in held):
            gone += vault.remove(p)
    return gone


# ---- status -------------------------------------------------------------------------------


def _source_line(key: str, row, tz: tzinfo | None) -> str:
    """One source's line of `status`: how far it was read and when."""
    row = row if isinstance(row, dict) else {}
    cursor = row.get("cursor")
    when = (
        sources.to_time(key.split("/", 1)[0], cursor).astimezone(tz).strftime("%Y-%m-%d %H:%M")
        if isinstance(cursor, int)
        else "none"
    )
    return f"{key}: up to {when}, last read {row.get('ran') or 'unknown'}"


def status(vault: Vault, tz: tzinfo | None = None, *, visible: bool = False) -> list[str]:
    """`keepfold browse status` lines: the mode, last run, last run and cursor per source, the
    local LLM used."""
    state = load_state(vault)
    mode = (
        "visible to Claude: yes (public day pages, index and interest lines)"
        if visible
        else "visible to Claude: no (private pages only; browse.visible_to_claude)"
    )
    if not state.get("last_run"):
        return [
            mode,
            "never imported; run `keepfold browse selftest`, `keepfold browse scan`, "
            "then `keepfold browse import`",
        ]
    out = [
        mode,
        f"last run: {state['last_run']}",
        f"local LLM: {state.get('llm') or 'none (rules and embeddings only)'}",
        f"embeddings: {'yes' if state.get('embedder') else 'no (sections by site)'}",
    ]
    if state.get("pending"):
        out.append(f"a source failed last time; the next import rebuilds from {state['pending']}")
    for key, row in sorted((state.get("sources") or {}).items()):
        out.append(_source_line(key, row, tz))
    out.append(f"extension inbox files: {len(state.get('inbox') or {})}")
    return out
