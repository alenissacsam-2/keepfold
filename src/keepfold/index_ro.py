"""The processes that only read pages (the prime hook, the delta, the dashboard, the
cold hidden walk) look at `.keepfold/index.db` through a read-only connection, never the old
JSON snapshot of the pages, which no code reads any more.

A read-only open never writes the file or its WAL, never creates the store and never builds it:
a vault with no store (a first run, `KEEPFOLD_INDEX=memory`, a vault on a network folder) simply
gives no rows, as a vault with no snapshot did, and the caller reads the pages itself. A store
of another format, or one that cannot be read, gives none too. Rows are as the store holds
them: the pages as of its last sync, so a caller still checks a page's stat before it trusts a
row (the hook reads the page it serves).

Note text leaves here only as rows to the caller; nothing is logged but exception types."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path
from typing import NamedTuple

from keepfold import cachedir, seams

log = logging.getLogger(__name__)
OPEN = 0  # index_store's page states: 1 is a private marker, 2 a hidden page (no rows here)
# index_store.DB_FILE and FORMAT, copied so the hook does not import the store (and the
# tokenizers behind it); a test holds them equal
DB_FILE, FORMAT = "index.db", 1


class Row(NamedTuple):
    rel: str  # the page's path under the vault root, with "/"
    mtime_ns: int
    size: int
    kind: str
    id: str
    fields: dict  # the page's plain front matter; {"private": True} for a marker
    body: str  # "" for a marker
    marker: bool = False  # a private page: its id and stat only


def _uri(path: Path) -> str:
    """SQLite's read-only URI of `path`. By hand: `Path.as_uri` costs 0.6 s to 1.8 s a call here
    (the hook pays it cold), and the three characters a URI reads specially are escaped."""
    s = str(path).replace("\\", "/").replace("%", "%25").replace("?", "%3f").replace("#", "%23")
    return ("file://" if s.startswith("/") else "file:///") + s + "?mode=ro"


def connect(root: Path) -> sqlite3.Connection | None:
    """A read-only connection to the store of the vault at `root`; None when there is no store
    file, the business gate denies reading, or the file is not a store of this format."""
    path = cachedir.at(root, ".keepfold/" + DB_FILE)
    if not path.is_file() or not seams.allowed(root, "read"):
        return None
    try:
        con = sqlite3.connect(_uri(path), uri=True, timeout=1.0)
    except sqlite3.Error as e:
        log.info("index store not read (%s)", type(e).__name__)
        return None
    try:
        got = con.execute("SELECT v FROM meta WHERE k = 'format'").fetchone()
        if got and got[0] == str(FORMAT):
            return con
    except sqlite3.Error as e:  # a damaged or half-made file: the owner's process repairs it
        log.info("index store not read (%s)", type(e).__name__)
    con.close()
    return None


def summary(root: Path) -> tuple[int, bool] | None:
    """(open pages the store holds, whether its first build finished), for `keepfold doctor`;
    None when the store cannot be read."""
    if (con := connect(root)) is None:
        return None
    try:
        with closing(con):
            n = con.execute("SELECT count(*) FROM pages WHERE state = 0").fetchone()[0]
            done = con.execute("SELECT v FROM meta WHERE k = 'complete'").fetchone()
        return n, bool(done and done[0] == "1")
    except sqlite3.Error:
        return None


def _query(root: Path, sql: str, args: tuple = ()) -> list[tuple]:
    """Every row of one read-only `sql`; [] when the store cannot be read."""
    if (con := connect(root)) is None:
        return []
    try:
        with closing(con):
            return con.execute(sql, args).fetchall()
    except sqlite3.Error as e:  # a store being rebuilt, a thread clash
        log.info("index store not read (%s)", type(e).__name__)
        return []


def counts(root: Path) -> dict[str, int]:
    """{kind: open pages}, private and hidden pages not counted (as `summary`); {} when the store
    cannot be read."""
    sql = "SELECT kind, count(*) FROM pages WHERE state = 0 GROUP BY kind"
    return dict(_query(root, sql))


def recent(root: Path, n: int = 4) -> list[tuple[str, str, str, int]]:
    """(id, kind, title, mtime_ns) of the `n` open pages changed last, newest first; no body
    read. [] when the store cannot be read."""
    sql = (
        "SELECT id, kind, title, mtime_ns FROM pages WHERE state = 0 ORDER BY mtime_ns DESC LIMIT ?"
    )
    return [(i, k, t or "", m) for i, k, t, m in _query(root, sql, (max(0, int(n)),))]


def changed_since(root: Path, since_ns: int) -> int:
    """How many open pages changed after `since_ns` (mtime: "changed", not "created")."""
    rows = _query(
        root, "SELECT count(*) FROM pages WHERE state = 0 AND mtime_ns > ?", (int(since_ns),)
    )
    return rows[0][0] if rows else 0


def page(root: Path, page_id: str) -> dict | None:
    """{title, body, kind, mtime_ns, links} of one open page (a private or hidden one never);
    None when it is not there or the store cannot be read. `links`: edges out of it."""
    sql = "SELECT title, body, kind, mtime_ns FROM pages WHERE id = ? AND state = 0"
    rows = _query(root, sql, (page_id,))
    if not rows:
        return None
    title, body, kind, mtime_ns = rows[0]
    links = _query(root, "SELECT count(*) FROM edges WHERE src = ?", (page_id,))
    return {
        "title": title or "",
        "body": body or "",
        "kind": kind,
        "mtime_ns": mtime_ns,
        "links": links[0][0] if links else 0,
    }


def stored(root: Path) -> int | None:
    """Every page the store holds, private and hidden ones too (counted, never read); None when
    the store cannot be read."""
    if (con := connect(root)) is None:
        return None
    try:
        with closing(con):
            return con.execute("SELECT count(*) FROM pages").fetchone()[0]
    except sqlite3.Error:
        return None


def space_marks(root: Path) -> dict[str, tuple[str, str | None]]:
    """id -> (path, own `space:` field) of every page the store holds, as
    IndexStore.space_marks reads it (None: no field, "": not a plain string); {} when the
    store cannot be read."""
    if (con := connect(root)) is None:
        return {}
    sql = "SELECT id, rel, json_type(fields, '$.space'), json_extract(fields, '$.space') FROM pages"
    try:
        with closing(con):
            return {
                i: (rel, None if kind in (None, "null") else v if kind == "text" else "")
                for i, rel, kind, v in con.execute(sql)
            }
    except sqlite3.Error as e:
        log.info("index store not read (%s)", type(e).__name__)
        return {}


def pages(
    root: Path, kinds: Iterable[str] | None = None, markers: bool = False, playbooks: bool = False
) -> list[Row]:
    """The open pages of `kinds` (None: all) the store holds, and with `markers` the private
    ones (state 1, no text) too; with `playbooks` only the notes tagged `playbook` (the store
    keeps their scope in `pscope`, indexed). [] when the store cannot be read."""
    con = connect(root)
    if con is None:
        return []
    kinds = None if kinds is None else tuple(kinds)
    where = "state IN (0, 1)" if markers else "state = 0"
    if kinds is not None:
        where += f" AND kind IN ({', '.join('?' * len(kinds))})"
    if playbooks:
        where += " AND pscope IS NOT NULL"
    out = []
    try:
        with closing(con):
            for rel, mt, sz, kind, id, state, fields, body in con.execute(
                "SELECT rel, mtime_ns, size, kind, id, state, fields, body FROM pages "
                f"WHERE {where}",
                kinds or (),
            ):
                if state == OPEN:
                    out.append(Row(rel, mt, sz, kind, id, json.loads(fields), body or ""))
                else:
                    out.append(Row(rel, mt, sz, kind, id, {"private": True}, "", True))
    except (sqlite3.Error, ValueError, TypeError) as e:  # a store being rebuilt: no rows now
        log.info("index store not read (%s)", type(e).__name__)
        return []
    return out


def page_rows(con: sqlite3.Connection, kind: str, skip: str | None = None) -> dict[str, tuple]:
    """rel -> (mtime_ns, size, id, fields JSON, body) of every open, settled (confirmed) page of
    `kind`, in one query: the bulk read of `vault.iter_notes(readonly=True)`, which checks each
    stat itself. `skip`: a folder (rel prefix, no `%` or `_`) whose pages are left out. A page
    that is private, unconfirmed or of another kind has no entry; neither does any page when the
    store cannot be read (the caller reads the files)."""
    sql = (
        "SELECT rel, mtime_ns, size, id, fields, body FROM pages "
        "WHERE kind = ? AND state = 0 AND confirmed = 1"
    )
    try:
        cur = (
            con.execute(sql + " AND rel NOT LIKE ?", (kind, skip + "%"))
            if skip
            else con.execute(sql, (kind,))
        )
        return {r[0]: r[1:] for r in cur}
    except sqlite3.Error:  # a store being rebuilt, a thread clash
        return {}
