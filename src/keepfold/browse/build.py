"""`keepfold browse import` and `status` (docs/design/browse-brain.md §3, §4).

Visits from the browsers (and the `.keepfold/browse/inbox-*.jsonl` files the capture extension
wrote before 0.3.2 removed it; no new ones arrive) pass the §2 filter first; only derived pages
are written, through `keepfold.vault`:
- `browse/browse-YYYY-MM-DD.md` (kind browse) per day, rebuilt whole from that day's visits:
  no third-party text at all (second privacy review), only the owner's topic hubs as links
  with time and counts, from items with no sensitive category that sit under a hub, and the
  number of other pages;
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
The extension's inbox files a run consumed are deleted afterwards. Every run then rewrites the
site pages and the profile (`keepfold.browse.sites`); when the visibility settings changed since
the last run (`fingerprint`), every day still held is rebuilt and the public day pages that
cannot be are removed.
Ids carry a `browse-` prefix: a bare `YYYY-MM-DD` is the journal page's id, and ids are unique
across kinds. The state file `.keepfold/browse/state.json` holds timestamps, sizes and mtimes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections import Counter
from contextlib import ExitStack
from datetime import UTC, date, datetime, timedelta, tzinfo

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
INTEREST_SECS, INTEREST_DAYS = 30 * 60, 3
# the journal line `signals` writes, so Q12 can take it out again
_JOURNAL_LINE = re.compile(
    r"^- \d{2}:\d{2} Browsing: spent .+ this week \(\d+ days?\)"
    r"(?:\r?\n|\Z)",
    re.MULTILINE,
)


def _monday(day: str) -> str:
    d = date.fromisoformat(day)
    return (d - timedelta(days=d.weekday())).isoformat()


# ---- state --------------------------------------------------------------------------------


def load_state(vault: Vault) -> dict:
    try:
        s = json.loads((vault.root / STATE).read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {"sources": {}, "inbox": {}}
    return s if isinstance(s, dict) else {"sources": {}, "inbox": {}}


# ---- signals ------------------------------------------------------------------------------


def signals(
    vault: Vault,
    items: list[Item],
    where: dict,
    titles: dict[str, str],
    tz: tzinfo | None = None,
    con=None,
    days: set[str] | None = None,
) -> int:
    """§3 interest: per topic hub and week, >= 30 min or >= 3 days of public browsing earns one
    journal line and one `touch` event (keyed, so once). With the store (`con`), `items` are
    those of `days` only: their time per hub and day is saved, and the weeks are summed from
    every day saved. Returns how many were new."""
    weeks: dict[tuple[str, str], list] = {}
    for i in items:
        if i.k.search or not public(i, where):
            continue
        row = weeks.setdefault((where[(i.k.url, False)][1], _monday(i.day)), [0.0, set(), i])
        row[0] += i.secs
        row[1].add(i.day)
        if i.start > row[2].start:
            row[2] = i
    if con is not None:
        from keepfold.browse import store

        per: dict[tuple[str, str], list] = {}
        for i in items:
            if not i.k.search and public(i, where):
                r = per.setdefault((i.day, where[(i.k.url, False)][1]), [0.0, 0.0])
                r[0] += i.secs
                r[1] = max(r[1], i.start.timestamp())
        store.put_hub_days(con, days if days is not None else {i.day for i in items}, per)
        weeks = {
            (hub, week): [secs, n, (day, datetime.fromtimestamp(t, UTC))]
            for (hub, week), (secs, n, day, t) in store.hub_weeks(
                con, {w for _, w in weeks} | {_monday(d) for d in days or ()}
            ).items()
        }
    else:
        weeks = {k: [s, len(ds), (i.day, i.start)] for k, (s, ds, i) in weeks.items()}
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


# ---- the run ------------------------------------------------------------------------------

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


def _local_set_up() -> bool:
    """A local model is set up (`localllm.enabled`), loaded or not: then a title with no
    verdict yet stays local (C1), whether or not this run may ask the model."""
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
    changed. Counts only.
    1 reading browsers: each source from its cursor on (`sources.Since`); a History file
    unchanged since the last run is not even copied. 2 saving new visits: through the §2
    filter into the store, store.CHUNK visits read and saved at a time, the source's cursor
    moved after its last; the extension's inbox files (and the archive of consumed ones) not
    read since they changed; `takeout` (Google activity, keepfold.browse.takeout) too, which
    counts only on days no browser or inbox visit holds. 3 checking titles: the local model's
    verdicts (C1, `vet`) on the changed days' texts, in batches, when `ask` (default: visible
    to Claude and not a dry run). 4 writing day pages: every dirty day (new or changed rows, a
    forget, a verdict; all days on a settings change, from `since` on with it), newest first,
    RENDER_VISITS visits' days at a time; each batch's days are clean once their pages and site
    counts are saved, so a stop goes on there next time. Memory stays bounded by those
    chunks, however long the history. 5 updating search index: the browse index, the site
    pages (`keepfold.browse.sites`, only when the counts or settings changed), the state.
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
    explicitly pass `sources.chosen(settings)` (S2). Runs under the browse-wide lock
    (`sites.busy`), so a forget never lands in the middle of it."""
    from keepfold import taint
    from keepfold.browse import store

    taint.check_config("the browsing import")  # `settings` may be the defaults read in its place
    now = now or datetime.now(UTC)
    vis = settings.visible_to_claude
    tell = say or (lambda s: None)  # counts-only progress, so a long run is never silent
    phase = step or (lambda n, done, total: None)
    state = load_state(vault)
    # the files from before the store read in, once, first (the old cursors' days need the
    # counts): the name a torn site-days.json was set aside as
    moved = {} if dry_run else migrate_legacy(vault)
    bad = m if (m := moved.get(sites.DAYS)) not in (None, "migrated", "failed") else None
    report: Counter = Counter()
    fp = fingerprint(settings)
    keep_local = (
        local_only(runner) is not None or _local_set_up() if keep_local is None else keep_local
    )
    ask = vis and not dry_run if ask is None else ask and not dry_run
    con = store.connect(vault, memory=dry_run)
    try:
        # a vault imported before the store (its state has no sites_stamp yet, or the store no
        # visit: the app makes the store before the first import): the old cursors, taken
        # once and kept in the store, so a stop never loses them (`_read_and_save`)
        legacy = store.get_meta(con, "legacy")
        if legacy is None:
            before = bool(state.get("last_run")) and (
                "sites_stamp" not in state
                or con.execute("SELECT 1 FROM visits LIMIT 1").fetchone() is None
            )
            rows = (state.get("sources") or {}) if before else {}
            legacy = (
                {
                    "cursors": {
                        k: r["cursor"]
                        for k, r in rows.items()
                        if isinstance(r, dict) and isinstance(r.get("cursor"), int)
                    },
                    "archive": True,
                }
                if before
                else {}
            )
            with con:
                store.set_meta(con, "legacy", legacy)
        # who may see what changed (visibility, hidden or skipped categories, the domain
        # lists, the filter's own rules) since the stored rows were filtered (the store's
        # mark, else the state's: a vault imported before the store): everything stored is
        # filtered again (C2) and every day redone. A first import has nothing to redo, so a
        # stopped one goes on from its saved chunks.
        was = store.get_meta(con, "settings") or state.get("settings")
        reset = was is not None and was != fp
        if reset and not dry_run:
            tell("settings changed: filtering what is stored again")
            report.update(
                {
                    f"refiltered_{k}": n
                    for k, n in forget.purge(vault, forget.Rule.of(settings), write=False).items()
                }
            )
        elif was is None and not dry_run:
            with con:
                store.set_meta(con, "settings", fp)
        if not dry_run:
            forget.sync_private(vault)
        cursors = _read_and_save(
            vault,
            con,
            srcs,
            settings,
            tz,
            now,
            reset,
            legacy,
            takeout,
            report,
            tell,
            phase,
            progress,
            pause,
        )
        part = store.partial(con)
        # the site counts or the model's site cache changed since the last run (a forget, a
        # deepen): every site page is made again, not only those of the days made now
        outside = state.get("sites_stamp") != _sites_stamp(vault)
        held = store.days(con) - part if reset or since else set()  # no scan on a live run
        if reset and not vis and not dry_run and (n := _void_signals(vault)):
            report["browse_voided"] += n
        if not dry_run and (
            gone := _drop_public(vault, None if not vis else held if reset else "")
        ):
            report["public_removed"] += gone
        with con:
            if reset:
                store.mark(con, held)
                # the days to redo are saved: a stop goes on from them, not from a new
                # refilter; "refilter" keeps the full site pages and vector prune owed
                store.set_meta(con, "settings", fp)
                store.set_meta(con, "refilter", True)
            if since:
                store.mark(con, {d for d in held if d >= since})
            if summaries and local_only(runner) is not None and not dry_run:
                store.mark(con, store.unsummarised(con, RESUMMARISE))
        todo = store.dirty(con) - part
        purged = reset or bool(store.get_meta(con, "refilter"))
        touched = None
        if todo:
            got = _render(
                vault,
                con,
                todo,
                settings,
                embed=embed,
                runner=runner,
                budget=budget,
                tz=tz,
                dry_run=dry_run,
                ask=ask,
                keep_local=keep_local,
                summaries=summaries,
                report=report,
                tell=tell,
                phase=phase,
                pause=pause,
            )
            if dry_run:
                return {
                    **report,
                    "days_from": _monday(min(todo)),
                    "days": got,
                    "visible_to_claude": vis,
                    "dry_run": True,
                }
            touched, b, skipped = got
            bad, purged = bad or b, purged | skipped
        elif dry_run:
            return {**report, "visible_to_claude": vis, "dry_run": True}
        from keepfold.browse import items as visit_items

        if not visit_items.current(con):  # a store made before visit items: every day once
            tell("visits: making the searchable items")
            report["visit_days"] = visit_items.rebuild(con, settings, RENDER_VISITS, pause)
        phase(5, 0, 1)
        if todo or report["public_removed"] or purged:
            report["index_changed"] = int(write_index(vault, visible=vis))
        stats = _archive_consumed(vault, inbox_stats(vault), settings)
        if not report["sources_failed"]:  # the store holds what the archive held
            report["archive_pruned"] = _prune_archive(
                vault, (now - timedelta(days=ARCHIVE_DAYS)).date().isoformat()
            )
        if todo or purged or outside:
            tell("sites: making the site pages")
            # every time the counts change, so a settings change reaches the site pages; a
            # live read makes again only the sites of the days it made
            report.update(
                sites.write(
                    vault,
                    settings,
                    tz,
                    say=say,
                    bad=bad,
                    only=None if purged or outside else touched,
                )
            )
        if purged:
            report["refiltered_vectors"] = forget.prune_vectors(vault)["vectors"]
        vault.write_text(
            vault.root / STATE,
            json.dumps(
                {
                    "pending": None,
                    "last_run": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "llm": runner.describe() if runner is not None else None,
                    "embedder": embed is not None,
                    "sources": {**(state.get("sources") or {}), **cursors},
                    "settings": fp,
                    "inbox": stats,
                    "sites_stamp": _sites_stamp(vault),
                },
                indent=1,
                sort_keys=True,
            ),
        )
        with con:
            store.set_meta(con, "settings", fp)
            store.set_meta(con, "refilter", False)
        phase(5, 1, 1)
        return {**report, "visible_to_claude": vis}
    finally:
        con.close()


def _sites_stamp(vault: Vault) -> list:
    """The site counts' change count (`sites.days_gen`) and the local model's site cache
    (size, mtime): the site pages are made again only when one changed."""
    try:
        st = (vault.root / sites.CACHE).stat()
        return [sites.days_gen(vault), st.st_size, st.st_mtime_ns]
    except OSError:
        return [sites.days_gen(vault), 0, 0]


def _state_row(cursor: int | None, ran: str, stat: str | None) -> dict:
    """A source's row in the state (`status`, the app's auto import): its cursor, when it was
    read, its History file's size and mtime."""
    row: dict = {"cursor": cursor, "ran": ran}
    if stat:
        row["size"], row["mtime_ns"] = json.loads(stat)[:2]
    return row


def _read_and_save(
    vault: Vault,
    con,
    srcs,
    settings: Settings,
    tz,
    now: datetime,
    reset: bool,
    legacy: dict,
    takeout,
    report: Counter,
    tell,
    phase,
    progress,
    pause: float = 0.0,
) -> dict:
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
    tomb = tombstone.load(vault)  # R17: hosts the owner forgot are never stored again
    ran = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    with ExitStack() as copies, store.bulk(con):
        got = []
        for n, s in enumerate(srcs):
            phase(1, n, len(srcs))
            id_cur, t_cur, stat_old = store.cursor(con, s.key)
            stat = store.file_stat(s.path)
            if not reset and id_cur is not None and stat is not None and stat == stat_old:
                report["sources"] += 1  # the browser wrote nothing since: not even copied
                cursors[s.key] = _state_row(t_cur, ran, stat)
                if progress:
                    progress(s.key, 0, 0, None)
                continue
            tell(f"{s.key}: reading its history")
            try:
                # a settings change reads everything again: a visit dropped before may pass now
                got.append(
                    (
                        s,
                        copies.enter_context(
                            sources.Since(s, None if reset else id_cur, None if reset else t_cur)
                        ),
                        stat,
                    )
                )
            except Exception as e:  # one bad source never stops the others
                _failed(s, e, report, progress)
        phase(1, len(srcs), len(srcs))
        olds = legacy.get("cursors") or {}
        total, done, seen = sum(g[1].total for g in got), 0, {}
        for s, rd, stat in got:
            old = olds.get(s.key)
            quiet = sources.to_time(s.browser, old).timestamp() if isinstance(old, int) else None
            tell(f"{s.key}: saving {rd.total} visits")
            read = new = 0
            try:
                for chunk in rd.chunks(store.CHUNK):
                    c = store.ingest(
                        con, chunk, settings, tz, quiet_until=quiet, seen=seen, tomb=tomb
                    )
                    # the cursor follows each chunk (rows come oldest first, so every row
                    # before it is saved), without the file's stat: a stop goes on from here
                    with con:
                        store.set_cursor(con, s.key, rd.top_id, rd.top_time, None, now)
                    read += len(chunk)
                    new += c["new"]
                    report["dropped"] += c["dropped"] + c["forgotten"]
                    phase(2, min(done + read, total), total)
                    if pause:
                        time.sleep(pause)
                with con:
                    store.set_cursor(con, s.key, rd.top_id, rd.top_time, stat, now)
            except Exception as e:  # what was saved stays, and the cursor with it
                _failed(s, e, report, progress)
                continue
            finally:
                done += rd.total
            report["sources"] += 1
            report["visits_new"] += new
            if progress:
                progress(s.key, read, new, None)
            cursors[s.key] = _state_row(store.cursor(con, s.key)[1], ran, stat)
    if legacy.get("archive"):  # the archive's days were imported before
        store.ingest_files(con, vault, settings, tz, [ARCHIVE], quiet_until=float("inf"))
        legacy["archive"] = False
        with con:
            store.set_meta(con, "legacy", legacy)
    c = store.ingest_files(con, vault, settings, tz, [".keepfold/browse", ARCHIVE])
    report["dropped"] += c["dropped"]
    # read whole into the store (its stat saved): its oldest days, partly expired since the
    # old import, keep their pages
    whole = [k for k in olds if store.cursor(con, k)[2] is not None]
    if whole:
        oldest = {
            k: [d]
            for k in whole
            if (
                d := con.execute("SELECT MIN(day) FROM visits WHERE source = ?", (k,)).fetchone()[0]
            )
        }
        expiring = local_day(now - timedelta(days=EXPIRING_DAYS), tz)
        part = store.first_fill_partial(oldest, sites.stored_days(vault), expiring)
        legacy["cursors"] = {k: v for k, v in olds.items() if k not in whole}
        with con:
            store.set_meta(con, "partial", sorted(store.partial(con) | set(part)))
            store.set_meta(con, "legacy", legacy)
    if takeout:
        for v in takeout:
            v.native = store.native_of(v.start.isoformat(), v.url, v.title, v.source)
        c = store.ingest(con, takeout, settings, tz, tomb=tomb)
        have = store.browsing_days(con)
        report["takeout"] = sum(1 for v in takeout if local_day(v.start, tz) not in have)
        report["dropped"] += c["dropped"] + c["forgotten"]
    phase(2, total, total)
    return cursors


def _failed(s: sources.Source, e: Exception, report: Counter, progress) -> None:
    log.warning("browse: %s not read: %s", s.key, type(e).__name__)
    report["sources_failed"] += 1
    if progress:
        progress(s.key, 0, 0, e)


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


def _render(
    vault: Vault,
    con,
    todo: set[str],
    settings: Settings,
    *,
    embed,
    runner,
    budget,
    tz,
    dry_run: bool,
    ask: bool,
    keep_local: bool,
    summaries: bool,
    report: Counter,
    tell,
    phase,
    pause: float = 0.0,
):
    """Phases 3 and 4 of `run` for the days `todo`, in runs of days of about RENDER_VISITS
    visits (`_batches`, newest first: memory stays bounded however long the history): 3 the
    texts of every run with no verdict yet, then the local model's verdicts on them; 4 each
    run's pages. Returns (site counts, the name a torn counts file went to, whether a new skip
    verdict purged anything); in a dry run, the number of days."""
    from keepfold.browse import items as visit_items
    from keepfold.browse import store

    vis = settings.visible_to_claude
    local = local_only(runner)
    batches = _batches(con, todo)
    tell(f"filtering: the visits of {len(todo)} days")
    phase(3, 0, 1)
    had = sites.load_verdicts(vault)
    verdicts = dict(had)
    need: dict[str, str] = {}
    if local is not None and ask:
        for b in batches:
            _unvetted(store.items(con, set(b), settings)[0], verdicts, need)
        tell(f"local model: checking {len(need)} titles and searches")
    report.update(
        _ask(
            vault,
            need,
            local,
            budget,
            verdicts,
            save=not dry_run,
            con=con,
            step=lambda d, t: phase(3, d, t),
        )
    )
    # a text the model now files under a Don't-save category may sit on a day this run does
    # not make (kept unvetted before): every store loses it now
    skip = frozenset(
        v
        for h, v in verdicts.items()
        if had.get(h) != v and privacy.audience(v, settings) == "skip"
    )
    if skip and not dry_run:
        report.update(
            {
                f"refiltered_{k}": n
                for k, n in forget.purge(vault, forget.Rule(cats=skip), write=False).items()
            }
        )
        with con:  # the site pages and vectors it owes outlive a stop
            store.set_meta(con, "refilter", True)
    phase(3, 1, 1)
    phase(4, 0, len(todo))
    if embed is not None:
        tell("topics: reading the topic hubs")
    hub_ids, unit, titles = (
        hubs(vault, embed, save=not dry_run) if embed is not None else ([], None, {})
    )
    bad, touched = None, set()
    report["days_from"] = _monday(min(todo))  # type: ignore[assignment]
    asks = runner if summaries else None
    tell(f"topics: placing the visits of {len(todo)} days under {len(hub_ids)} topic hubs")
    if not dry_run:
        tell(f"sites: counting the visits of {len(todo)} days by site")
    last, done = 0.0, 0
    for b in batches:
        items, c = store.items(con, set(b), settings)
        report.update(c)
        items = _apply(
            items,
            verdicts,
            settings,
            local is not None if keep_local is None else keep_local,
            report,
        )
        # its progress lines at most every PROGRESS_S, however many runs
        where = place(
            items, embed, hub_ids, unit, tell if time.monotonic() - last >= PROGRESS_S else None
        )
        by_day: dict[str, list[Item]] = {d: [] for d in b}
        for i in items:
            report["kept" if public(i, where) else "private"] += 1
            by_day.setdefault(i.day, []).append(i)
        if dry_run:
            for its in by_day.values():
                report["private_would"] += bool(its)
                report["public_would"] += bool(vis and _hub_rows(its, where))
                report["empty_would"] += not its
            continue
        # this run's days only: the sites they held or hold now are the ones made again
        days, was = sites.load_days(vault, only_days=set(b))
        bad = bad or was
        touched.update(sites._key_site(k) for keys in days.values() for k in keys)
        days = sites.record(vault, items, where, settings, tz, "", set(by_day), days, save=False)
        touched.update(sites._key_site(k) for keys in days.values() for k in keys)
        if vis:
            report["signals"] += signals(vault, items, where, titles, tz, con, set(by_day))
        for day in b:  # the newest first
            for side, what in write_day(
                vault, day, by_day[day], where, titles, asks, budget, tz, visible=vis
            ).items():
                report[f"{side}_{what}"] += 1
            if keep_local and by_day[day]:  # its local-model lines are made once it is here
                store.mark_unsummarised(
                    con, [day], local_only(asks) is None or (budget is not None and not budget.ok())
                )
            done += 1
            phase(4, done, len(todo))
            if time.monotonic() - last >= PROGRESS_S:
                tell(f"day pages: {done} of {len(todo)} days")
                last = time.monotonic()
        # a day is clean once its pages, its site counts and its visit items are saved: a stop
        # goes on there
        sites.save_days(vault, days, settings)
        visit_items.put_days(con, b, items)
        store.clean(con, b)
        if pause:
            time.sleep(pause)
    if dry_run:
        return len(todo)
    report.setdefault("signals", 0)
    return touched, bad, bool(skip)


# bump when the filter's rules change, so stored browsing is re-filtered and every day the
# browsers still hold is rebuilt once (3: per-browser counts and Don't-save by the site's
# category, 0.2.3)
FILTER_VERSION = 3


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


def _void_signals(vault: Vault) -> int:
    """Q12: browsing went hidden from Claude, so void every live browse touch and take the
    browse lines out of the journal pages. How many touches were voided."""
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


def status(vault: Vault, tz: tzinfo | None = None, *, visible: bool = False) -> list[str]:
    """`keepfold browse status` lines: the mode, last run, last run and cursor per source, the
    local LLM used."""
    s = load_state(vault)
    mode = (
        "visible to Claude: yes (public day pages, index and interest lines)"
        if visible
        else "visible to Claude: no (private pages only; browse.visible_to_claude)"
    )
    if not s.get("last_run"):
        return [
            mode,
            "never imported; run `keepfold browse selftest`, `keepfold browse scan`, "
            "then `keepfold browse import`",
        ]
    out = [
        mode,
        f"last run: {s['last_run']}",
        f"local LLM: {s.get('llm') or 'none (rules and embeddings only)'}",
        f"embeddings: {'yes' if s.get('embedder') else 'no (sections by site)'}",
    ]
    if s.get("pending"):
        out.append(f"a source failed last time; the next import rebuilds from {s['pending']}")
    for key, row in sorted((s.get("sources") or {}).items()):
        row = row if isinstance(row, dict) else {}
        cur = row.get("cursor")
        when = (
            sources.to_time(key.split("/", 1)[0], cur).astimezone(tz).strftime("%Y-%m-%d %H:%M")
            if isinstance(cur, int)
            else "none"
        )
        out.append(f"{key}: up to {when}, last read {row.get('ran') or 'unknown'}")
    out.append(f"extension inbox files: {len(s.get('inbox') or {})}")
    return out
