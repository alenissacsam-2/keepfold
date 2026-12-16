"""Saving visits into the store and reading them back as the build's items. `ingest` runs
the privacy filter over what a source read and keeps each visit once, keyed by its source and that
source's own key; `ingest_files` reads the extension's inbox files; `items` gives the visits of
some days as the settings of now keep them. Rows go in under SQLite's transactions."""

from __future__ import annotations

import functools
import hashlib
import json
import sqlite3
from collections import Counter
from dataclasses import asdict, replace
from datetime import UTC, datetime
from urllib.parse import urlsplit

from keepfold import tombstone
from keepfold.browse import privacy, sites
from keepfold.browse.privacy import Kept, Settings
from keepfold.events import local_day
from keepfold.vault import Vault

from .database import get_meta, rows_in, set_meta
from .marks import mark

__all__ = [
    "CHUNK",
    "EXT",
    "SEEN_CAP",
    "_COLS",
    "_NEUTRAL",
    "_UPSERT",
    "_host",
    "_kept",
    "_lists_hash",
    "_memo",
    "_memo_key",
    "_settle",
    "cursor",
    "file_stat",
    "ingest",
    "ingest_files",
    "items",
    "memo_version",
    "native_of",
    "set_cursor",
    "text_of",
]


EXT = "extension"


CHUNK = 1000  # rows read and saved per transaction: a stop keeps every chunk before it


SEEN_CAP = 50_000  # filter verdicts kept across chunks (`ingest`)


_COLS = (
    "source",
    "native",
    "ts",
    "day",
    "url",
    "title",
    "host",
    "site",
    "category",
    "maybe",
    "search",
    "engine",
    "video",
    "channel",
    "excerpt",
    "secs",
    "tkey",
)


# a row saved again counts as new only when its time on the page or its title changed (the
# last visit of a read is measured again on the next one)
_UPSERT = (
    f"INSERT INTO visits({', '.join(_COLS)}) VALUES ({', '.join('?' * len(_COLS))}) "
    "ON CONFLICT(source, native) DO UPDATE SET secs = excluded.secs, "
    "title = excluded.title, excerpt = excluded.excerpt, channel = excluded.channel "
    "WHERE visits.secs != excluded.secs OR visits.title != excluded.title "
    "RETURNING day, ts"
)


def cursor(con: sqlite3.Connection, key: str) -> tuple[int | None, int | None, str | None]:
    """(newest visit id, newest raw time, History file stat) read from source `key` before."""
    row = con.execute(
        "SELECT id_cursor, time_cursor, stat FROM sources WHERE key = ?", (key,)
    ).fetchone()
    return (row[0], row[1], row[2]) if row else (None, None, None)


def set_cursor(
    con: sqlite3.Connection,
    key: str,
    id_: int | None,
    raw: int | None,
    stat: str | None,
    now: datetime,
) -> None:
    """Move source `key`'s cursor to the newest visit id and raw time seen (never back), with the
    History file's `stat` and when it was read."""
    old_id, old_raw, _ = cursor(con, key)
    con.execute(
        "INSERT OR REPLACE INTO sources VALUES (?, ?, ?, ?, ?)",
        (
            key,
            max(x for x in (old_id, id_, -1) if x is not None)
            if (old_id, id_) != (None, None)
            else None,
            max(x for x in (old_raw, raw, -1) if x is not None)
            if (old_raw, raw) != (None, None)
            else None,
            stat,
            now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        ),
    )


def file_stat(path) -> str | None:
    """A History file's size and mtime, with its -wal's: when they are the same as last time,
    the browser wrote nothing and the file is not even copied."""
    out = []
    for p in (path, path.with_name(path.name + "-wal")):
        try:
            st = p.stat()
            out += [st.st_size, st.st_mtime_ns]
        except OSError:
            out += [None, None]
    return None if out[0] is None else json.dumps(out)


def text_of(k: Kept) -> str:
    """The text the local model is asked about: a search term, or a title that is not
    just the host."""
    return k.search or (k.title if k.title != k.host else "")


_NEUTRAL = Settings()  # no deny, allow or private domains: `judge` before the user's lists


@functools.cache
def _lists_hash() -> str:
    """A hash of the word and domain lists: the privacy memo is emptied when they change."""
    from keepfold.browse import lists

    blob = json.dumps(
        {k: v for k, v in vars(lists).items() if k.isupper()},
        sort_keys=True,
        default=lambda x: sorted(x) if isinstance(x, set | frozenset) else repr(x),
    )
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def memo_version() -> str:
    """What the privacy memo's verdicts depend on: the filter's version and its word lists."""
    from keepfold.browse import build

    return f"{build.FILTER_VERSION}-{_lists_hash()}"


def _memo_key(rec: tuple) -> str:
    """The memo key of a record (URL, title, channel): a hash of its text."""
    return hashlib.sha256("\0".join(x or "" for x in rec).encode("utf-8", "replace")).hexdigest()[
        :32
    ]


def _settle(k: Kept | None, settings: Settings) -> Kept | None:
    """`judge` under `settings` from `judge` under _NEUTRAL: the deny and allow lists drop by
    host, the private list makes it private."""
    if (
        k is None
        or privacy.in_domains(k.host, settings.deny)
        or (settings.allow and not privacy.in_domains(k.host, settings.allow))
    ):
        return None
    return replace(k, private=True) if privacy.in_domains(k.host, settings.private) else k


def _memo(con: sqlite3.Connection, keys: list[str]) -> dict[str, Kept]:
    """The memoized neutral verdicts of `keys` (a record not memoized is absent). A memo made
    under another `memo_version` is emptied first."""
    v = memo_version()
    if get_meta(con, "judged_version") != v:
        with con:
            con.execute("DELETE FROM judged")
            set_meta(con, "judged_version", v)
    out = {}
    for h, kept in rows_in(con, "SELECT h, kept FROM judged WHERE h IN ({})", keys):
        try:
            d = json.loads(kept)
            d.pop("channel", None)
            out[h] = Kept(**d)
        except ValueError, TypeError:  # judged again
            pass
    return out


def _host(url: str) -> str:
    """The host of `url`; '' when it cannot be read."""
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def _judge_record(
    v, h: str, memo: dict[str, Kept], settings: Settings, memo_changes: tuple[list, list]
) -> tuple[Kept | None, Kept | None]:
    """The filter's verdict on one record: (as the neutral `judge` made it and `_settle` set it
    under the settings, then as the settings' actions leave it; None for a record that is
    dropped). A kept record the memo lacks goes into `add`, a memo row for a record now dropped
    into `stale`."""
    add, stale = memo_changes
    k = memo.get(h) or privacy.judge(v.url, v.title, settings=_NEUTRAL, channel=v.channel)
    ks = _settle(k, settings)
    a = privacy.apply(ks, settings=settings)
    if a is None and h in memo:
        stale.append((h,))
    elif a is not None and h not in memo:
        add.append((h, json.dumps({**asdict(k), "channel": v.channel or ""}, ensure_ascii=False)))
    return ks, a


def _visit_row(v, k: Kept, a: Kept, tz) -> tuple:
    """The `visits` row of a kept visit `v`: `k` is its record as the settings settle it, `a`
    the same after the settings' actions (a private visit keeps no excerpt)."""
    text = text_of(k)
    return (
        v.source,
        v.native,
        v.start.timestamp(),
        local_day(v.start, tz),
        k.url,
        k.title,
        k.host,
        sites.site_of(k.host, urlsplit(k.url).path),
        k.category,
        int(k.maybe),
        k.search,
        k.engine,
        k.video,
        v.channel or "",
        "" if a.private else v.excerpt or "",
        float(v.secs),
        privacy.text_key(text) if text else None,
    )


def _upsert_chunk(
    con: sqlite3.Connection, chunk: list, quiet_until: float | None, c: Counter
) -> set[str]:
    """Upsert the rows of `chunk`, one by one (executemany returns no RETURNING rows); the days
    of the rows that are new or changed and newer than `quiet_until`."""
    days = set()
    for row in chunk:
        for day, ts in con.execute(_UPSERT, row).fetchall():
            c["new"] += 1
            if quiet_until is None or ts > quiet_until:
                days.add(day)
    return days


def _without_forgotten(visits: list, tomb, c: Counter) -> list:
    """`visits` without those to a host the owner forgot (`tomb`); counted as "forgotten"."""
    if not tomb:
        return visits
    kept = [v for v in visits if not tomb.host(_host(v.url))]
    c["forgotten"] = len(visits) - len(kept)
    return kept


def _save_rows(con: sqlite3.Connection, rows: list, quiet_until: float | None, c: Counter) -> None:
    """Upsert `rows`, CHUNK per transaction; a new or changed row marks its day dirty, except one
    no newer than `quiet_until`."""
    for i in range(0, len(rows), CHUNK):
        with con:
            mark(con, _upsert_chunk(con, rows[i : i + CHUNK], quiet_until, c))


def ingest(
    con: sqlite3.Connection,
    visits: list,
    settings: Settings,
    tz,
    *,
    quiet_until: float | None = None,
    seen: dict | None = None,
    tomb: tombstone.Tombstone | None = None,
) -> Counter:
    """Filter `visits` (sources.Visit with `.source` and `.native`) and save the ones kept,
    CHUNK per transaction. A new or changed row marks its day dirty, except a row no newer
    than `quiet_until` (epoch seconds: a vault imported before the store existed already has
    those days' pages). `seen`: the filter's verdicts by record, kept across calls (the filter
    is pure, so a record is judged once). The store's memo (table judged) keeps `judge`'s
    verdict before the user's domain lists by a hash of the record, for kept records only (a
    record that is not stored leaves no trace), so a record read again in a later run is not
    judged again. `tomb` (keepfold.tombstone): a visit to a host the owner forgot is
    dropped first of all. Counts: "dropped" (never stored), "forgotten" (dropped by `tomb`),
    "new" (rows new or changed)."""
    c: Counter = Counter()
    visits = _without_forgotten(visits, tomb, c)
    seen = {} if seen is None else seen
    if len(seen) > SEEN_CAP:  # bounded however long the history: judged again after
        seen.clear()
    keys = {
        rec: _memo_key(rec)
        for rec in {(v.url, v.title, v.channel) for v in visits}
        if rec not in seen
    }
    memo = _memo(con, list(keys.values()))
    memo_changes: tuple[list, list] = ([], [])
    rows = []
    for v in visits:
        rec = (v.url, v.title, v.channel)
        if rec not in seen:
            seen[rec] = _judge_record(v, keys[rec], memo, settings, memo_changes)
        k, a = seen[rec]
        if a is None:
            c["dropped"] += 1
            continue
        rows.append(_visit_row(v, k, a, tz))
    _save_rows(con, rows, quiet_until, c)
    add, stale = memo_changes
    if add or stale:  # after the rows: a memo row's record is stored
        with con:
            con.executemany("INSERT OR REPLACE INTO judged VALUES (?, ?)", add)
            con.executemany("DELETE FROM judged WHERE h = ?", stale)
    return c


def native_of(*parts) -> str:
    """The key of a record that has none of its own: a hash of `parts`."""
    return hashlib.sha1("|".join(map(str, parts)).encode("utf-8", "replace")).hexdigest()[:20]


def _inbox_visits(path) -> list:
    """The visits of one inbox file, each keyed by a hash of its record's start, URL and
    title; a line that is not a record with a URL is skipped."""
    from keepfold.browse import build

    visits: list = []
    for line in path.read_bytes().decode("utf-8", "replace").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict) or not isinstance(record.get("url"), str):
            continue
        found = build.inbox_visits([record])
        for v in found:
            v.native = native_of(record.get("start"), record["url"], record.get("title") or "")
        visits += found
    return visits


def _unread_inbox_file(con: sqlite3.Connection, path, name: str) -> str | None:
    """The size and mtime stamp of inbox file `path` when it changed since it was last read
    (recorded under `name`), else None."""
    try:
        st = path.stat()
    except OSError:
        return None
    stat = json.dumps([st.st_size, st.st_mtime_ns])
    row = con.execute("SELECT stat FROM files WHERE name = ?", (name,)).fetchone()
    return None if row and row[0] == stat else stat


def ingest_files(
    con: sqlite3.Connection,
    vault: Vault,
    settings: Settings,
    tz,
    folders,
    *,
    quiet_until: float | None = None,
) -> Counter:
    """The extension's inbox files (and the archive of consumed ones) not read since they last
    changed. A record's key is a hash of its start, URL and title, so the same record in the
    inbox and later in the archive is one row. The extension is gone (0.3.2) and no new files
    arrive; the ones it left still import."""
    c: Counter = Counter()
    for folder in folders:
        for path in sorted((vault.root / folder).glob("inbox-*.jsonl")):
            name = f"{folder}/{path.name}"
            stat = _unread_inbox_file(con, path, name)
            if stat is None:
                continue
            c.update(
                ingest(
                    con,
                    _inbox_visits(path),
                    settings,
                    tz,
                    quiet_until=quiet_until,
                    tomb=tombstone.load(vault),
                )
            )
            with con:
                con.execute("INSERT OR REPLACE INTO files VALUES (?, ?)", (name, stat))
    return c


def _kept(row, settings: Settings) -> Kept | None:
    """A stored row as the settings of now keep it: None when they drop it."""
    _, ts, day, url, title, host, cat, maybe, search, engine, video, *_ = row
    if privacy.in_domains(host, settings.deny) or (
        settings.allow and not privacy.in_domains(host, settings.allow)
    ):
        return None
    k = Kept(
        url,
        title,
        host,
        cat,
        privacy.in_domains(host, settings.private),
        search,
        engine,
        video,
        bool(maybe),
    )
    return privacy.apply(k, settings=settings)


def _rows_of_days(con: sqlite3.Connection, days_: set[str]) -> list:
    """The stored visits of `days_` (source, ts, day, url, title, host, category, maybe, search,
    engine, video, channel, excerpt, secs)."""
    return list(
        rows_in(
            con,
            "SELECT source, ts, day, url, title, host, category, maybe, search, engine, video, "
            "channel, excerpt, secs FROM visits WHERE day IN ({})",
            sorted(days_),
        )
    )


def _drop_takeout_overlap(rows: list) -> list:
    """The rows without Google activity (`takeout/...`) on a day a browser or the extension
    holds a visit of."""
    browsing = {row[2] for row in rows if not row[0].startswith("takeout")}
    return [r for r in rows if not r[0].startswith("takeout") or r[2] not in browsing]


def _source_name(source: str) -> str:
    """Which browser ("comet/Default" counts as "comet"), "extension" or "takeout/..."."""
    if source == EXT or source.startswith("takeout"):
        return source
    return source.split("/")[0]


def items(con: sqlite3.Connection, days_: set[str], settings: Settings) -> tuple[list, Counter]:
    """The build's items of `days_` (build.Item), as the settings of now keep them: an
    extension record merges into the History visit of the same scrubbed URL, minute and private
    verdict (its active time and excerpt win); a Google activity row counts only on a day no
    browser or extension visit holds."""
    from keepfold.browse.build import Item

    c: Counter = Counter()
    rows = _drop_takeout_overlap(_rows_of_days(con, days_))
    rows.sort(
        key=lambda r: (r[0] == EXT, r[1])
    )  # History visits first, the extension's records after
    out, at = [], {}
    for row in rows:
        source, ts, day, *_, channel, excerpt, secs = row
        k = _kept(row, settings)
        if k is None:
            c["dropped"] += 1
            continue
        start = datetime.fromtimestamp(ts, UTC)
        key = (k.url, k.private, start.strftime("%Y%m%d%H%M"))
        if source == EXT and key in at:
            hit = at[key]
            hit.secs = secs or hit.secs
            hit.excerpt = excerpt or hit.excerpt
            hit.channel = channel or hit.channel
            continue
        item = Item(
            day, start, secs, k, excerpt if not k.private else "", channel, _source_name(source)
        )
        out.append(item)
        at.setdefault(key, item)
    out.sort(key=lambda i: (i.start, i.k.url))
    return out, c
