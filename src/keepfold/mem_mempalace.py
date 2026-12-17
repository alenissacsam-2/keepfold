"""The MemPalace import adapter: a palace folder, or one of its SQLite files, to
interchange `Record`s.

A palace holds `chroma.sqlite3` (or `sqlite_exact.sqlite3`), `knowledge_graph.sqlite3` and
`drawer_revisions.jsonl`. Drawers are verbatim text with a wing and a room; the knowledge graph
holds (subject, predicate, object) triples. Everything is untrusted: MemPalace stores text
unwrapped, so any drawer, name or predicate may hold an injection. Text goes into the record as is.

Logged deviation from "never writes a file": a SQLite file is copied (with its `-wal` and `-shm`)
into a private temp folder and read there, so a hostile file never touches the source and a WAL
replay never writes to it. The folder is deleted before the first record is yielded. The copy is
opened with the stdlib `sqlite3` only (never Chroma or MemPalace), with defensive mode, no
triggers, no views and a step budget.

Roles are never parsed from drawer text (the `> ` marker is not reliable): a conversation is one
held `page`, never a chat. `source_file` is an untrusted path: it is only a label, never opened.
Project-file drawers never land. A triple about the user is an `ai` claim, any other subject folds
into one summary page per entity. Revisions are never read into a record.

Unverified: the user rule (entity type "user" or "self", or the name "user", "me", "i",
"myself") was written from the brief, not from a real palace, and has not been checked against one.

Shortcut: all rows are read and held before the first record (a contradiction needs every
triple, a group needs every chunk). The size is bounded by `memrec.MAX_TOTAL` and 1,000,000 rows.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
from collections import Counter
from collections.abc import Iterable, Iterator
from itertools import groupby
from pathlib import Path
from typing import Any

from keepfold import memrec

TOOL = "mempalace"
CHROMA, EXACT, KG, REVISIONS = (
    "chroma.sqlite3",
    "sqlite_exact.sqlite3",
    "knowledge_graph.sqlite3",
    "drawer_revisions.jsonl",
)
# a damaged schema can also fail to decode (UnicodeDecodeError is a ValueError)
_ERRORS = (sqlite3.Error, ValueError, OverflowError)
MAX_TEXT = 200_000  # one page; the writer's PAGE_CHARS is the same
MAX_ROWS = 1_000_000
MAX_CELL = 4 * 1024 * 1024
STEPS = 100_000  # progress-handler calls (each one is 1000 VM steps) before a query is aborted
NOTE_EXT = (".md", ".markdown", ".txt", ".org", ".rst", ".adoc")
USER_TYPES = frozenset({"user", "self"})
USER_NAMES = frozenset({"user", "me", "i", "myself"})
_SPLIT = re.compile(r"[\\/]")

Items = memrec.Items
Drawer = tuple[str, str, dict[str, Any]]  # (drawer id, text, metadata)

_NEED = {
    "chroma": {
        "collections": {"id", "name"},
        "segments": {"id", "type", "scope", "collection"},
        "embeddings": {"id", "segment_id", "embedding_id"},
        "embedding_metadata": {
            "id",
            "key",
            "string_value",
            "int_value",
            "float_value",
            "bool_value",
        },
    },
    "sqlite_exact": {
        "documents": {"collection_id", "id", "document", "metadata_json"},
        "collections": {"id", "name"},
    },
    "kg": {
        "entities": {"id", "name", "type"},
        "triples": {
            "id",
            "subject",
            "predicate",
            "object",
            "valid_from",
            "valid_to",
            "source_drawer_id",
            "extracted_at",
        },
    },
}


# ---- small readers: each takes anything and never raises ----


def _raw(x: Any) -> str:
    """A string cell as is (an int as its digits); anything else is empty."""
    if isinstance(x, int) and not isinstance(x, bool):
        return str(x)
    return x if isinstance(x, str) else ""


def _cell(x: Any) -> str | int | float | None:
    """A SQLite cell that is text or a number; bytes and the rest count as missing."""
    return x if isinstance(x, str | int | float) else None


def _num(x: Any) -> float:
    """A chunk or line number; anything else sorts last."""
    if isinstance(x, bool):
        return float("inf")
    try:  # 10**400 overflows; "²" passes isdigit but not float
        if isinstance(x, int | float):
            return float(x)
        if isinstance(x, str) and x.strip().isdigit():
            return float(x.strip())
    except ValueError, OverflowError:
        pass
    return float("inf")


def _num_str(x: Any) -> Any:
    """A float cell (a file time) as its text; everything else as it is."""
    return repr(x) if isinstance(x, float) else x


def _tail(path: str, fallback: str) -> str:
    return next((p for p in reversed(_SPLIT.split(path)) if p.strip()), "").strip() or fallback


def _hash(wing: str, source_file: str) -> str:
    return hashlib.sha256((wing + "\0" + source_file).encode("utf-8", "replace")).hexdigest()[:24]


def _tags(*parts: Any) -> list[str]:
    seen = dict.fromkeys(t for x in parts if (t := memrec.short(x, 128).lower()))
    return list(seen)[: memrec.MAX_TAGS]


# ---- copying and querying one SQLite file, safely ----


def _open_regular(src: Path) -> int | None:
    """A read-only descriptor of a regular file (never through a symlink), else None."""
    try:
        seen = src.lstat()
        if not stat.S_ISREG(seen.st_mode):  # a symlink, FIFO or device
            return None
    except OSError:
        return None
    flags = (
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(src, flags)
    except OSError:
        return None
    try:
        got = os.fstat(fd)  # the file the lstat saw: Windows has no O_NOFOLLOW, and a swap to
        if stat.S_ISREG(got.st_mode) and (got.st_dev, got.st_ino) == (seen.st_dev, seen.st_ino):
            return fd  # another regular file passes O_NOFOLLOW anywhere
    except OSError:
        pass
    os.close(fd)
    return None


def _copy(src: Path, dst: Path, budget: list[int]) -> str:
    """ "" when copied, "not a regular file", or "truncated" when the shared budget ran out."""
    fd = _open_regular(src)
    if fd is None:
        return "not a regular file"
    try:
        with open(dst, "wb") as out:
            while chunk := os.read(fd, 1 << 20):
                budget[0] -= len(chunk)
                if budget[0] < 0:
                    return "truncated"
                out.write(chunk)
    except OSError:
        return "not a regular file"
    finally:
        os.close(fd)
    return ""


def _harden(con: sqlite3.Connection) -> None:
    con.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
    con.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False)
    con.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_VIEW, False)
    con.setconfig(sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA, False)
    con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_CELL)
    con.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 100_000)
    for pragma in (
        "query_only = ON",
        "cell_size_check = ON",
        "mmap_size = 0",
        "trusted_schema = OFF",
    ):
        con.execute("PRAGMA " + pragma)
    con.text_factory = lambda b: b.decode("utf-8", "replace")
    _steps(con)


def _steps(con: sqlite3.Connection) -> None:
    """A fresh STEPS budget for the next query."""
    left = [STEPS]

    def tick() -> int:
        left[0] -= 1
        return int(left[0] < 0)  # a counter, not a clock: the result stays deterministic

    con.set_progress_handler(tick, 1000)


def _fetch(con: sqlite3.Connection, sql: str, args: tuple = ()) -> tuple[list[tuple], bool]:
    """Plain rows, one at a time, capped at MAX_ROWS rows and MAX_TOTAL characters of text
    (True when it was cut): a join over keyless tables can repeat one big cell far more times
    than the file holds it."""
    _steps(con)
    rows: list[tuple] = []
    left = memrec.MAX_TOTAL  # read at call time: the props suite patches it
    for row in con.execute(sql, args):
        left -= sum(len(c) for c in row if isinstance(c, str | bytes))
        if len(rows) == MAX_ROWS or left < 0:
            return rows, True
        rows.append(row)
    return rows, False


def _kind(con: sqlite3.Connection) -> str | None:
    tables = {
        r[0]
        for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        if isinstance(r[0], str)
    }
    for kind, need in _NEED.items():
        if all(
            t in tables
            and need[t]
            <= {r[1] for r in con.execute('PRAGMA table_info("' + t.replace('"', '""') + '")')}
            for t in need
        ):
            return kind
    return None


def _chroma_drawer(eid: Any, group: Iterable[tuple]) -> Drawer:
    """One drawer from its metadata rows: `chroma:document` is the text, any other key metadata."""
    text, meta = "", {}
    for _, _, key, *vals in group:
        value = next((v for v in map(_cell, vals) if v is not None), None)
        if not isinstance(key, str) or value is None:
            continue
        if key == "chroma:document":
            text = value if isinstance(value, str) else ""
        else:
            meta[key] = value
    return _raw(eid), text, meta


def _chroma(con: sqlite3.Connection) -> tuple[list[Drawer], bool]:
    seg, _ = _fetch(
        con,
        "SELECT s.id FROM segments s JOIN collections c ON c.id = s.collection "
        "WHERE c.name = 'mempalace_drawers' AND s.scope = 'METADATA' "
        "ORDER BY s.id LIMIT 1",
    )
    if not seg:
        return [], False
    rows, cut = _fetch(
        con,
        "SELECT e.id, e.embedding_id, m.key, m.string_value, m.int_value, m.float_value, "
        "m.bool_value FROM embeddings e JOIN embedding_metadata m ON m.id = e.id "
        "WHERE e.segment_id = ? ORDER BY e.embedding_id, e.id, m.key",
        (seg[0][0],),
    )
    # the rows of one embedding are neighbours: the query orders by embedding id, id and key
    return [
        _chroma_drawer(eid, g) for (_, eid), g in groupby(rows, key=lambda r: (r[0], r[1]))
    ], cut


def _exact(con: sqlite3.Connection) -> tuple[list[Drawer], bool]:
    rows, cut = _fetch(
        con,
        "SELECT d.id, d.document, d.metadata_json FROM documents d "
        "JOIN collections c ON c.id = d.collection_id "
        "WHERE c.name = 'mempalace_drawers' ORDER BY d.id",
    )
    out: list[Drawer] = []
    for did, doc, mj in rows:
        try:
            meta = json.loads(mj, parse_constant=memrec.no_constant) if isinstance(mj, str) else {}
        except ValueError, RecursionError:
            meta = {}
        out.append((_raw(did), doc if isinstance(doc, str) else "", memrec.as_dict(meta)))
    return out, cut


def _graph(con: sqlite3.Connection) -> tuple[Any, bool]:
    ents, cut1 = _fetch(con, "SELECT id, name, type FROM entities ORDER BY id")
    trips, cut2 = _fetch(
        con,
        "SELECT id, subject, predicate, object, valid_from, valid_to, "
        "source_drawer_id, extracted_at FROM triples ORDER BY id",
    )
    return ({_raw(i): (_raw(n), _raw(t)) for i, n, t in ents}, trips), cut1 or cut2


_READERS = {"chroma": _chroma, "sqlite_exact": _exact, "kg": _graph}


class Scan:
    """What one SQLite file held: its kind, its rows, and why it failed ("" if it did not)."""

    def __init__(self) -> None:
        self.kind, self.data, self.reason, self.cut = "", None, "", False


def _copy_files(src: Path, d: Path, budget: list[int]) -> str:
    """Copy `src` and its `-wal` and `-shm` (when regular files) into `d`; "" or why it failed."""
    for suffix in ("", "-wal", "-shm"):
        sib = src.with_name(src.name + suffix)
        if suffix:
            try:
                if not stat.S_ISREG(sib.lstat().st_mode):
                    continue
            except OSError:
                continue
        if reason := _copy(sib, d / ("main.db" + suffix), budget):
            return reason
    return ""


def _open_palace(db: Path) -> tuple[sqlite3.Connection | None, str | None]:
    """The hardened connection (None if it never opened) and the kind of palace file it holds."""
    con = None
    try:
        con = sqlite3.connect(str(db))
        _harden(con)
        return con, _kind(con)
    except _ERRORS:
        return con, None


def _scan(src: Path, budget: list[int]) -> Scan:
    """Copy `src` (with its -wal and -shm) into a private folder, read it, delete the folder.
    Reasons: "not a regular file", "not a palace", "bad database", "truncated"."""
    out = Scan()
    d = Path(tempfile.mkdtemp(prefix="kf-mempalace-"))
    con = None
    try:
        out.reason = _copy_files(src, d, budget)
        if out.reason:
            return out
        con, kind = _open_palace(d / "main.db")
        if kind is None:
            out.reason = "not a palace"
            return out
        out.kind = kind
        try:
            out.data, out.cut = _READERS[kind](con)
        except _ERRORS:
            out.reason = "bad database"
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass
        shutil.rmtree(d, ignore_errors=True)
    return out


def _finish_line(items: Items, n: int, line_blank: bool) -> int:
    """A finished line: 1 when it was blank, else it is noted as one skipped "revision"."""
    if line_blank:
        return 1
    items.append((n, "revision"))
    return 0


def _revisions(path: Path, budget: list[int]) -> tuple[Items, int, str]:
    """(one "revision" skip per non-blank line, the blank line count, a reason or ""). A line is
    read in pieces, never held whole."""
    fd = _open_regular(path)
    if fd is None:
        return [], 0, "not a regular file"
    items: Items = []
    n = blank = 0
    line_blank, open_line = True, False
    with os.fdopen(fd, "rb") as fh:
        while chunk := fh.readline(65536):
            budget[0] -= len(chunk)
            if budget[0] < 0 or n >= MAX_ROWS:
                return [], 0, "truncated"
            line_blank, open_line = line_blank and not chunk.strip(), True
            if chunk.endswith(b"\n"):
                n, open_line = n + 1, False
                blank += _finish_line(items, n, line_blank)
                line_blank = True
        if open_line:  # the last line has no newline
            n += 1
            blank += _finish_line(items, n, line_blank)
    return items, blank, ""


# ---- drawers to pages ----


def _extra(meta: dict[str, Any], chunks: int = 0) -> dict[str, str]:
    out = {
        k: s
        for k in ("source_file", "source_mtime", "added_by", "filed_at")
        if (s := memrec.short(_num_str(meta.get(k)), memrec.MAX_EXTRA_VALUE))
    }
    if chunks:
        out["chunks"] = str(chunks)
    return out


def _page(
    sid: str,
    title: str,
    text: str,
    members: list[dict[str, Any]],
    *,
    held: bool,
    hint: str,
    origin: str,
    when: dict[str, Any],
    chunks: int = 0,
) -> dict[str, Any]:
    first = members[0]
    hall = memrec.short(first.get("hall"))
    d: dict[str, Any] = {
        "kind": "page",
        "source_tool": TOOL,
        "source_id": sid,
        "title": title,
        "text": text,
        "kind_hint": hint,
        "origin": origin,
        "extra": _extra(first, chunks),
        **when,
        "tags": _tags(
            first.get("room"),
            "" if hall.lower() == "general" else hall,
            *(e for m in members for e in _raw(m.get("entities")).split(";")),
        ),
    }
    if held:
        d["status"], d["inference"] = "held", True
    if wing := memrec.short(first.get("wing")):
        d["scope"] = {"namespace": wing}
    return d


def _drawer_kind(meta: dict[str, Any], source_file: str) -> str:
    """convo, diary, note, project or other: how a drawer is filed."""
    if _raw(meta.get("ingest_mode")).strip().lower() == "convos":
        return "convo"
    if memrec.short(meta.get("room")) == "diary":
        return "diary"
    if meta.get("line_start") is not None:
        return "note" if source_file.strip().lower().endswith(NOTE_EXT) else "project"
    return "other"


def _single_page(sid: str, kind: str, text: str, meta: dict[str, Any]) -> dict[str, Any]:
    """A drawer that stands alone: a diary entry, or any other drawer, as a held page."""
    if kind == "diary":
        filed = meta.get("filed_at")
        when = (
            {"valid_from": filed, "time_source": "filed"} if memrec._time(filed) is not None else {}
        )
        return _page(
            sid, "MemPalace diary", text, [meta], held=True, hint="episode", origin="ai", when=when
        )
    room = memrec.short(meta.get("room"))
    title = "MemPalace " + room if room else "MemPalace drawer"
    return _page(sid, title, text, [meta], held=True, hint="other", origin="ai", when={})


class _Drawers:
    """The drawers as items: a convo or note file's chunks fold into one page, placed at the slot
    of its first chunk."""

    def __init__(self) -> None:
        self.out: Items = []
        self.sid_of: dict[str, str] = {}  # drawer id to its page's source id
        self.wing_of: dict[str, str] = {}  # drawer id to its wing
        self.seen: set[str] = set()
        self.groups: dict[tuple[str, str, str], list[Any]] = {}  # (sort key, order, text, meta)
        self.slot: dict[tuple[str, str, str], tuple[int, int]] = {}  # (index in out, position)

    def add(self, n: int, did: str, text: str, meta: dict[str, Any]) -> None:
        reason = "no id" if not did else "internal" if did.startswith("_") else None
        if reason is None and did in self.seen:
            reason = "duplicate"
        if reason is None:
            self.seen.add(did)
            reason = None if text.strip() else "empty"
        if reason:
            self.out.append((n, reason))
        else:
            self._store(n, did, text, meta)

    def _store(self, n: int, did: str, text: str, meta: dict[str, Any]) -> None:
        self.wing_of[did] = memrec.short(meta.get("wing"))
        wing, sf = _raw(meta.get("wing")), _raw(meta.get("source_file"))
        kind = _drawer_kind(meta, sf)
        if kind == "project":
            self.out.append((n, "project"))
        elif kind in ("convo", "note"):
            self._chunk(n, did, (kind, wing, sf), text, meta)
        else:
            sid = self.sid_of[did] = "mempalace-" + did
            self.out.append((n, _single_page(sid, kind, text, meta)))

    def _chunk(
        self, n: int, did: str, g: tuple[str, str, str], text: str, meta: dict[str, Any]
    ) -> None:
        kind, wing, sf = g
        self.sid_of[did] = f"mempalace-{kind}-{_hash(wing, sf)}"
        if g in self.groups:
            self.out.append((n, "grouped"))
        else:
            self.slot[g] = (len(self.out), n)
            self.out.append((n, ""))  # the group's page goes here
        key = (
            _num(meta.get("line_start")) if kind == "note" else 0.0,
            _num(meta.get("chunk_index")),
        )
        self.groups.setdefault(g, []).append((key, len(self.groups.get(g, [])), text, meta))

    def fill(self, stats: Counter[str]) -> None:
        for g, members in self.groups.items():
            i, n = self.slot[g]
            self.out[i] = (n, _group(g, sorted(members, key=lambda m: (m[0], m[1])), stats))


def _drawers(
    rows: list[Drawer], stats: Counter[str]
) -> tuple[Items, dict[str, str], dict[str, str]]:
    """The drawers as items, plus {drawer id: page source_id} and {drawer id: wing}."""
    drawers = _Drawers()
    for n, (did, text, meta) in enumerate(rows, 1):
        drawers.add(n, did, text, meta)
    drawers.fill(stats)
    return drawers.out, drawers.sid_of, drawers.wing_of


def _convo_when(metas: list[dict[str, Any]]) -> dict[str, Any]:
    """The earliest real `authored_at`; it is real only when it differs from filed_at (Claude
    Code JSONL)."""
    real = [
        a
        for m in metas
        if (a := m.get("authored_at")) is not None
        and _raw(a) != _raw(m.get("filed_at"))
        and memrec.time_key(a) is not None
    ]
    if not real:
        return {}
    return {"valid_from": min(real, key=lambda a: memrec.time_key(a) or ""), "time_source": "world"}


def _note_when(metas: list[dict[str, Any]]) -> dict[str, Any]:
    """The first chunk with a content date: a body date is a world time, a file time is created."""
    dated = next((m for m in metas if memrec._time(m.get("content_date")) is not None), None)
    src = _raw(dated.get("content_date_source")).strip().lower() if dated else ""
    if dated is None or src not in ("body", "mtime"):
        return {}
    return {
        "valid_from": dated["content_date"],
        "time_source": "world" if src == "body" else "created",
    }


def _group(g: tuple[str, str, str], members: list[Any], stats: Counter[str]) -> dict[str, Any]:
    """One page from the chunks of one source file, in chunk (or line) order."""
    kind, _, sf = g
    metas = [m[3] for m in members]
    text = "\n\n".join(m[2] for m in members)
    if len(text) > MAX_TEXT:
        stats["cut"] += 1
        text = text[:MAX_TEXT]
    sid = f"mempalace-{kind}-{_hash(_raw(metas[0].get('wing')), sf)}"
    if kind == "convo":
        name = _tail(sf, "")
        return _page(
            sid,
            "MemPalace chat: " + name if name else "MemPalace chat",
            text,
            metas,
            held=True,
            hint="episode",
            origin="ai",
            when=_convo_when(metas),
            chunks=len(metas),
        )
    return _page(
        sid,
        _tail(sf, "MemPalace note"),
        text,
        metas,
        held=False,
        hint="other",
        origin="unknown",
        when=_note_when(metas),
        chunks=len(metas),
    )


# ---- the knowledge graph ----


def _fact_line(pred: str, obj: str, t: tuple) -> str:
    line = f"- {pred} {obj}"
    if memrec.time_field(t[5]) is not None:
        return line + (f" (until {day})" if (day := memrec.day_of(t[5])) else "")
    since = memrec.time_field(t[4]) is not None and (day := memrec.day_of(t[4]))
    return line + (f" (since {day})" if since else "")


def _user_claim(
    t: tuple, pred: str, oname: str, sid_of: dict[str, str], wing_of: dict[str, str]
) -> dict[str, Any]:
    """A triple about the user: an `ai` claim, linked to the drawer it came from."""
    drawer = _raw(t[6])
    d: dict[str, Any] = {
        "kind": "claim",
        "source_tool": TOOL,
        "source_id": f"mempalace-triple-{_raw(t[0])}",
        "text": f"{pred.replace('_', ' ')} {oname}",
        "origin": "ai",
    }
    if memrec._time(t[4]) is not None:
        d["valid_from"], d["time_source"] = t[4], "world"
    elif s := memrec.short(t[7], memrec.MAX_EXTRA_VALUE):
        d["extra"] = {"extracted_at": s}
    if memrec.time_field(t[5]) is not None:
        d["status"], d["valid_to"] = "past", t[5]
    if drawer in sid_of:
        d["links"] = [{"id": sid_of[drawer], "rel": "from"}]
    if wing_of.get(drawer):
        d["scope"] = {"namespace": wing_of[drawer]}
    return d


def _entity_page(
    subj: str, name: str, typ: str, lines: list[str], stats: Counter[str]
) -> dict[str, Any]:
    text = "\n".join(lines)
    if len(text) > MAX_TEXT:
        stats["cut"] += 1
    return {
        "kind": "page",
        "source_tool": TOOL,
        "source_id": f"mempalace-entity-{subj}",
        "title": f"MemPalace facts: {name.strip()}".strip(),
        "kind_hint": "summary",
        "origin": "ai",
        "text": text[:MAX_TEXT],
        "tags": _tags("" if typ.strip().lower() == "unknown" else typ),
    }


class _Triples:
    """The triples as items: user claims stay claims, any other entity's facts fold into one
    page of fact lines, placed at the slot of its first fact."""

    def __init__(
        self, ents: dict[str, tuple[str, str]], sid_of: dict[str, str], wing_of: dict[str, str]
    ):
        self.ents, self.sid_of, self.wing_of = ents, sid_of, wing_of
        self.users = {
            i
            for i, (name, typ) in ents.items()
            if typ.strip().lower() in USER_TYPES or name.strip().lower() in USER_NAMES
        }
        self.out: Items = []
        self.by_pred: dict[str, list[int]] = {}
        self.folded: dict[str, list[str]] = {}
        self.slot: dict[str, tuple[int, int]] = {}
        self.size: Counter[str] = Counter()

    def add(self, n: int, t: tuple) -> None:
        subj, obj = _raw(t[1]), _raw(t[3])
        pred = " ".join(_raw(t[2]).split())
        oname = " ".join(self.ents[obj][0].split()) if obj in self.ents else ""
        if subj not in self.ents or obj not in self.ents:
            self.out.append((n, "dangling triple"))
        elif not pred or not oname:
            self.out.append((n, "empty triple"))
        elif subj in self.users:
            self.by_pred.setdefault(pred, []).append(len(self.out))
            self.out.append((n, _user_claim(t, pred, oname, self.sid_of, self.wing_of)))
        else:
            self._fold(n, subj, _fact_line(pred, oname, t))

    def _fold(self, n: int, subj: str, line: str) -> None:
        if subj in self.slot:
            self.out.append((n, "folded"))
            if self.size[subj] < MAX_TEXT:
                self.folded[subj].append(line)
                self.size[subj] += len(line) + 1
        else:
            self.slot[subj] = (len(self.out), n)
            self.out.append((n, ""))  # the entity's page goes here
            self.folded[subj] = [line]
            self.size[subj] = len(line) + 1

    def finish(self, stats: Counter[str]) -> Items:
        memrec.supersede_by_time(self.by_pred.values(), self.out)
        for subj, (i, n) in self.slot.items():
            name, typ = self.ents[subj]
            self.out[i] = (n, _entity_page(subj, name, typ, self.folded[subj], stats))
        return self.out


def _triples(
    data: Any, sid_of: dict[str, str], wing_of: dict[str, str], stats: Counter[str]
) -> Items:
    ents, trips = data
    triples = _Triples(ents, sid_of, wing_of)
    for n, t in enumerate(trips, 1):
        triples.add(n, t)
    return triples.finish(stats)


# ---- reading the input ----


class _Found:
    """What a path held, before any drawer is read: scanned files, skips, the blank line count."""

    def __init__(self) -> None:
        self.scans: list[Scan] = []  # the drawers file
        self.graph: Scan | None = None
        self.revs: Items = []
        self.drawers: Items = []  # skips that stand in for a missing drawers file
        self.blank = 0
        self.skipped_backend = False


def _locate_folder(p: Path, budget: list[int]) -> _Found:
    found = _Found()
    names = {
        n: (p / n).lstat().st_mode if os.path.lexists(p / n) else None
        for n in (CHROMA, EXACT, KG, REVISIONS)
    }
    main = CHROMA if names[CHROMA] is not None else EXACT
    found.skipped_backend = names[CHROMA] is not None and names[EXACT] is not None
    if names[main] is not None:
        found.scans.append(_scan(p / main, budget))
    if names[KG] is not None:
        found.graph = _scan(p / KG, budget)
    if names[REVISIONS] is not None:
        found.revs, found.blank, why = _revisions(p / REVISIONS, budget)
        found.revs = found.revs or ([(1, why)] if why and why != "truncated" else [])
        if why == "truncated":
            budget[0] = -1
    if not any(names.values()):
        found.drawers = [(1, "not a palace")]
    return found


def _locate(p: Path, mode: int, budget: list[int]) -> _Found:
    """Scan a palace folder, or the one SQLite file given; a graph file is the graph."""
    if stat.S_ISDIR(mode):
        return _locate_folder(p, budget)
    found = _Found()
    if not stat.S_ISREG(mode):
        found.drawers = [(1, "not a regular file")]
    elif (scan := _scan(p, budget)).kind == "kg":
        found.graph = scan
    else:
        found.scans.append(scan)
    return found


class Loaded:
    """What one palace gave: its items, version, blank line count and counters."""

    def __init__(self) -> None:
        self.version, self.items, self.blank = "", [], 0
        self.stats: Counter[str] = Counter()


def _fail(scan: Scan) -> Items:
    return [(1, scan.reason)] if scan.reason and scan.reason != "truncated" else []


def _drawer_items(found: _Found, out: Loaded) -> tuple[Items, dict[str, str], dict[str, str]]:
    """The drawers of the scanned files; the last file's page ids and wings serve the graph."""
    drawers = found.drawers
    sid_of: dict[str, str] = {}
    wing_of: dict[str, str] = {}
    for s in found.scans:  # the drawers file of a folder holds drawers, never a graph
        if s.kind == "kg" or (not s.reason and s.kind not in ("chroma", "sqlite_exact")):
            s.kind, s.reason, s.data = "", "not a palace", None
        drawers += _fail(s)
        if s.data is not None:
            rows, sid_of, wing_of = _drawers(s.data, out.stats)
            drawers += rows
        out.stats["truncated"] |= s.cut
        out.version = out.version or s.kind
    return drawers, sid_of, wing_of


def _graph_items(
    graph: Scan, sid_of: dict[str, str], wing_of: dict[str, str], out: Loaded
) -> Items:
    if graph.kind != "kg" and not graph.reason:
        graph.reason = "not a palace"
    triples = _fail(graph) + (
        _triples(graph.data, sid_of, wing_of, out.stats) if graph.data is not None else []
    )
    out.stats["truncated"] |= graph.cut
    out.version = out.version or graph.kind
    return triples


def _load(path: str | Path) -> Loaded:
    p = Path(path)
    st = p.lstat()  # a missing path raises OSError, as any open does
    out = Loaded()
    budget = [memrec.MAX_TOTAL]  # read at call time: the props suite patches it
    found = _locate(p, st.st_mode, budget)
    out.blank = found.blank
    if found.skipped_backend:
        out.stats["skipped_backend"] = 1
    scans = [*found.scans, *([found.graph] if found.graph else [])]
    if budget[0] < 0 or any(s.reason == "truncated" for s in scans):
        out.stats["truncated"] = 1
        return out
    drawers, sid_of, wing_of = _drawer_items(found, out)
    triples = _graph_items(found.graph, sid_of, wing_of, out) if found.graph is not None else []
    if out.stats["truncated"]:
        out.stats["truncated"] = 1
        out.items, out.blank = [], 0
        return out
    out.items = drawers + triples + found.revs
    return out


def read(path: str | Path, report: memrec.Report | None = None) -> Iterator[memrec.Record]:
    """Records from a palace folder or one SQLite file of it. Never raises on content; a missing
    path raises OSError. Nothing stays open across a yield."""
    rep = report if report is not None else memrec.Report()
    loaded = _load(path)
    rep.truncated = rep.truncated or bool(loaded.stats["truncated"])
    yield from memrec.from_items(loaded.items, rep)
    rep.lines += loaded.blank
    rep.blank += loaded.blank


def manifest(path: str | Path) -> dict[str, Any]:
    """Counts per kind, plus `past`, `grouped` (chunks folded into a page), `project` (skipped),
    `revision` (skipped), `cut` (pages cut at 200,000 characters) and `skipped_backend`."""
    rep = memrec.Report()
    loaded = _load(path)
    recs = list(memrec.from_items(loaded.items, rep))
    counts = dict(Counter(r.kind for r in recs))
    counts["past"] = sum(r.status == "past" for r in recs)
    for name in ("grouped", "project", "revision"):
        counts[name] = rep.reasons[name]
    counts["cut"], counts["skipped_backend"] = loaded.stats["cut"], loaded.stats["skipped_backend"]
    return memrec.Manifest(
        source_tool=TOOL,
        tool_version=loaded.version,
        exported_at=None,
        adapter_version="1",
        counts=counts,
    ).to_dict()
