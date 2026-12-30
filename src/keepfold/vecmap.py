"""The vector store's rows as one flat float32 file, memory-mapped.

`vecstore.stack` copied every row into a float32 matrix per process (154 MB at 100k chunks).
Here the rows live in `.keepfold/vectors/<store>-<mgen>.f32` (raw row-major float32, nothing
else) and each process maps it: the pages are shared through the OS cache and are not private
bytes. `vectors.db` keeps the rows as float16; the file holds those same values widened, so a
score is the one the float16 file gave (the float16 to float32 conversion was the whole
cost of a scan, 68 ms at 100k rows against 5 to 10 ms for the product on mapped float32). The
file is twice the size of the float16 one it replaced; an old `.f16` file is swept at the next
open or compact.

`vectors.db` stays the truth. Its `mat` table (one row: token, mgen, dim, rows, dead,
ver, and the `gen` and `dels` counters of the vecs table last copied) and its `matseg` table (a
segment per page version: first row, chunk count, gen, alive, chunk starts) say what the file
holds; the file is a cache that `Matrix.sync` brings up to the vecs table and can rebuild.

- An update appends the page's new chunks and marks its old segment dead; past DEAD_SHARE dead
  rows the live segments are copied to generation mgen + 1 (`compact`) and the old file is
  unlinked once nothing maps it (Windows cannot delete a mapped file: it is retried at the next
  sync and start, `leftovers` lists it for doctor). A file is never replaced in place.
- Writes (append, kill, compaction) run in one `BEGIN IMMEDIATE` of vectors.db, so another
  process sees the new `ver` only after the bytes are in the file. A reader maps the first
  `rows` rows it read from `mat`.
- `zero` (forget) overwrites a page's rows, dead versions too, through a separate write handle;
  every mapping of the file sees the zeros at once.
- Scoring is one BLAS call per block of the mapping (`_sims`), the BLAS threads capped at
  BLAS_THREADS for the call so a query does not take the whole CPU from the night pass and the
  UI. `Rows` is the float32 matrix `semantic` hands its callers.
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
import weakref
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from keepfold import vecstore
from keepfold._lazynp import lazy_np

np = lazy_np(globals())  # numpy loads on first use
log = logging.getLogger(__name__)

BLOCK = 65_536  # rows per scoring block (a view of the mapping, nothing is copied): 100k rows
# are two BLAS calls
BLAS_THREADS = 4  # most BLAS threads a scan uses (a bigger count is lowered for the call)
DEAD_SHARE = 0.25  # compact when more than this share of the rows is dead
TIE = 1e-6  # cosines this close are equal: float32 sums of one row differ by position
COMPACT_MIN = 1_024  # shortcut: no compaction under this many dead rows (a small vault copies
# little, but each page update would copy it all), upgrade if a small vault's file grows
DIRNAME = "vectors"  # under .keepfold, beside vectors.db
_DDL = """
CREATE TABLE IF NOT EXISTS mat(id INTEGER PRIMARY KEY CHECK (id = 1), token TEXT NOT NULL,
    mgen INTEGER NOT NULL, dim INTEGER NOT NULL, rows INTEGER NOT NULL, dead INTEGER NOT NULL,
    ver INTEGER NOT NULL, vgen INTEGER NOT NULL, vdels INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS matseg(row0 INTEGER PRIMARY KEY, id TEXT NOT NULL, n INTEGER NOT NULL,
    gen INTEGER NOT NULL, alive INTEGER NOT NULL, starts BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS matseg_id ON matseg(id);
"""
_OPEN: weakref.WeakValueDictionary = weakref.WeakValueDictionary()
_OPEN_LOCK = threading.Lock()
SUFFIX = ".f32"  # the mapped file's; a ".f16" one is the previous layout, swept
_BLAS: tuple | None | bool = False  # (get, set) thread count of numpy's OpenBLAS; False: unlooked
_CAP = threading.Lock()
_CAPPED = [0, 0]  # scans inside `_capped` now, the BLAS thread count to restore after them


def _unlink(p: Path) -> bool:
    """Delete `p`; False when it stays (a mapped file on Windows, an antivirus scan)."""
    for attempt in range(2):
        try:
            p.unlink(missing_ok=True)
            return True
        except OSError:
            if attempt == 0:
                time.sleep(0.05)
    return False


@dataclass
class _State:
    """What one read of `mat` and `matseg` says, with the file mapped."""

    token: str
    mgen: int
    dim: int
    rows: int
    dead: int
    ver: int
    vgen: int
    vdels: int
    arr: np.ndarray  # (rows, dim) float32 over the mapping; read-only
    row0: np.ndarray  # int64, one per segment, ascending
    n: np.ndarray  # int64
    alive: np.ndarray  # bool
    ids: list[str]
    start: np.ndarray  # int32 per row: the chunk's start offset in its page

    def stamp(self) -> tuple:
        return self.token, self.mgen, self.ver


class Matrix:
    """The mapped float32 matrix of one vector store (see the module text). One per store path
    per process (`open`); its state is read again whenever another process changed it."""

    def __init__(self, db: Path, dim: int):
        self.db, self.dim = Path(db), int(dim)
        self.dir = self.db.parent / DIRNAME
        self.key = self.db.stem
        self.lock = threading.RLock()
        self._st: _State | None = None

    @classmethod
    def open(cls, db: Path, dim: int) -> Matrix:
        """The process's Matrix of the vector store at `db` (made when none is alive: the
        registry is weak, a Matrix lives while a `Rows` or its caller holds it)."""
        k = os.path.normcase(os.path.abspath(db))
        with _OPEN_LOCK:
            m = _OPEN.get(k)
            if m is None:
                m = _OPEN[k] = cls(db, dim)
            m.dim = int(dim)
        with m.lock:
            if m._st is None:
                m._sweep()  # an old generation a mapped file kept last time
        return m

    # ---- reading ----------------------------------------------------------------------

    @property
    def rows(self) -> int:
        return self._st.rows if self._st else 0

    @property
    def dead(self) -> int:
        return self._st.dead if self._st else 0

    def ids_for(self, row: int) -> tuple[str, int]:
        """(page id, chunk number in that page) of file row `row`."""
        st = self._need()
        if not 0 <= row < st.rows:
            raise IndexError(row)
        k = int(np.searchsorted(st.row0, row, side="right")) - 1
        return st.ids[k], row - int(st.row0[k])

    def score(
        self, q: np.ndarray, top: int, alive: Callable[[str], bool] = lambda _: True
    ) -> list[tuple[str, int, float]]:
        """The `top` best live pages for the unit vector `q`: (page id, chunk number of its best
        chunk, cosine), best first, a tie by page id; `alive(id)` False leaves a page out."""
        with self.lock:
            st = self._need(fresh=True)
            if not st.rows or top < 1:
                return []
            sims = _sims(st.arr, q)
            best = np.maximum.reduceat(sims, st.row0)
            names = np.array(st.ids)
            # BLAS sums equal rows in a different order by position (OpenBLAS on Linux), so a
            # score within TIE of the one above it ties: best first, then page id
            o = np.argsort(-best, kind="stable")
            tie = np.concatenate(([0], np.cumsum(np.diff(best[o]) < -TIE)))
            order = o[np.lexsort((names[o], tie))]
            out = []
            for k in order[np.flatnonzero(st.alive[order])].tolist():
                if alive(st.ids[k]):
                    a = int(st.row0[k])
                    j = int(np.argmax(sims[a : a + int(st.n[k])]))
                    out.append((st.ids[k], j, float(best[k])))
                    if len(out) == top:
                        break
            return out

    def heads(self, vgen: int, vdels: int) -> tuple[list[str], np.ndarray] | None:
        """(ids, float32 (n, dim)) of each live page's first row, read from the mapping, when
        the file holds the vecs table as of `vgen` and `vdels` (its `gen` and `dels` counters);
        None when it is not built, stale or another `dim`. Reads only, never syncs."""
        with self.lock:
            try:
                st = self._need(fresh=True)
            except LookupError, sqlite3.Error, OSError:
                return None
            if st.dim != self.dim or (st.vgen, st.vdels) != (vgen, vdels):
                return None
            k = np.flatnonzero(st.alive)
            return [st.ids[i] for i in k.tolist()], np.array(st.arr[st.row0[k]], np.float32)

    def stack(self, cache: dict) -> tuple | None:
        """`vecstore.stack(cache, dim)`'s (ids, row -> page index, row chunk start, rows), but
        the rows are a `Rows` over the mapping, and each entry of `cache` ({id: (manifest,
        full, starts, vecs)}) is rebound to views of it. None when the file does not hold the
        cache's pages as they are (a page missing, or with another chunk count): the caller
        falls back to `vecstore.stack`."""
        with self.lock:
            st = self._st
            if st is None or st.dim != self.dim:
                return None
            live = np.flatnonzero(st.alive).tolist()
            pick = [k for k in live if st.ids[k] in cache]
            if len(pick) != len(cache) or any(
                int(st.n[k]) != len(cache[st.ids[k]][2]) for k in pick
            ):
                return None
            at, n = st.row0[pick], st.n[pick]
            total = int(n.sum())
            whole = len(pick) == len(st.ids) and total == st.rows  # no dead row, none left out
            if whole:
                sel, start = None, st.start
            else:
                sel = np.repeat(at - (np.cumsum(n) - n), n) + np.arange(total)
                start = st.start[sel]
            ids = [st.ids[k] for k in pick]
            cut = np.concatenate([[0], np.cumsum(n)]).tolist()
            for j, i in enumerate(ids):
                meta, full = cache[i][0], cache[i][1]
                a = int(at[j])
                cache[i] = (meta, full, start[cut[j] : cut[j + 1]], st.arr[a : a + int(n[j])])
            page = np.repeat(np.arange(len(ids), dtype=np.int32), n)
            return ids, page, start, Rows(self, st.arr, sel)

    def leftovers(self) -> list[Path]:
        """Generations of this store's file other than the current one, and any file of the
        previous float16 layout (for `keepfold doctor`)."""
        try:
            with closing(self._con()) as con:
                row = con.execute("SELECT mgen FROM mat").fetchone()
        except sqlite3.Error:
            row = None
        return sorted(
            [p for g, p in self._files() if row is None or g != row[0]] + self._old_files()
        )

    # ---- writing ----------------------------------------------------------------------

    def sync(self) -> bool:
        """Bring the file up to the vecs table: append the pages saved since (`gen`), mark the
        deleted ones dead; build it whole when there is none or it holds another `dim`.
        True when it changed. Compacts past DEAD_SHARE."""
        with self.lock, closing(self._con()) as con:
            st = self._read(con)
            want = (vecstore.get_meta(con, "gen", 0), vecstore.get_meta(con, "dels", 0))
            if st is not None and st.dim == self.dim and (st.vgen, st.vdels) == want:
                return False
            st = None  # a name for the old state would keep its file mapped
            self._tx(con, self._sync_in_tx)
            dead, rows = self.dead, self.rows
            if dead >= COMPACT_MIN and dead > DEAD_SHARE * rows:
                self._compact(con)
            else:
                self._sweep()  # a generation a changed dim replaced
        return True

    def append(
        self, page_id: str, vecs: np.ndarray, starts: np.ndarray | None = None, gen: int = 0
    ) -> None:
        """Put `vecs` ((k, dim), unit rows) in as the page's rows, its old rows dead. The vecs
        table stays the truth: a later `sync` undoes what it does not hold."""
        v = np.asarray(vecs, np.float16).reshape(-1, self.dim)  # rounded as the vecs table is
        s = np.arange(len(v), dtype=np.int32) if starts is None else np.asarray(starts, np.int32)
        if len(s) != len(v):
            raise ValueError("one start per vector")
        with self.lock, closing(self._con()) as con:
            self._tx(
                con,
                lambda c, m: self._put(
                    c, m, [(page_id, gen, len(v), s.tobytes(), np.ascontiguousarray(v).tobytes())]
                ),
            )

    def kill(self, page_id: str) -> int:
        """Mark the page's rows dead (still in the file until a compaction); how many."""
        with self.lock, closing(self._con()) as con:
            return self._tx(con, lambda c, m: self._kill(c, m, [page_id]))

    def zero(self, page_ids) -> int:
        """Overwrite every row of `page_ids`, the dead versions too, with zeros in the file, and
        mark them dead, their ids blanked in the row map; how many rows. Another process that
        maps the file sees it at once. A forget follows with `compact`."""
        want = set(page_ids)
        with self.lock, closing(self._con()) as con:
            n = self._tx(con, lambda c, m: self._zero(c, m, want))
            if n:
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # the ids leave the WAL too
            return n

    def compact(self) -> int:
        """Copy the live segments to generation mgen + 1, drop the dead ones, and unlink the old
        file if nothing maps it; how many dead rows went. Sweeps the old float16 files too."""
        with self.lock, closing(self._con()) as con:
            return self._compact(con)

    def close(self) -> None:
        """Let go of the mapping (views handed out keep theirs) and try the old generations."""
        with self.lock:
            self._st = None
            self._sweep()
        with _OPEN_LOCK:
            for k, m in list(_OPEN.items()):
                if m is self:
                    del _OPEN[k]

    # ---- internals --------------------------------------------------------------------

    def _con(self) -> sqlite3.Connection:
        con = vecstore.connect(self.db, create=False)
        try:
            con.executescript(_DDL)
        except BaseException:
            con.close()
            raise
        return con

    def _need(self, fresh: bool = False) -> _State:
        if self._st is None or fresh:
            with closing(self._con()) as con:
                self._read(con)
        if self._st is None:
            raise LookupError("the vector file is not built yet: sync first")
        return self._st

    def _path(self, mgen: int) -> Path:
        return self.dir / f"{self.key}-{mgen}{SUFFIX}"

    def _files(self, suffix: str = SUFFIX) -> list[tuple[int, Path]]:
        pat = re.compile(re.escape(self.key) + r"-(\d+)" + re.escape(suffix) + "$")
        return (
            [
                (int(m[1]), p)
                for p in self.dir.glob(f"{self.key}-*{suffix}")
                if (m := pat.match(p.name))
            ]
            if self.dir.is_dir()
            else []
        )

    def _old_files(self) -> list[Path]:
        """The previous layout's float16 files of this store: nothing reads them any more."""
        return [p for _, p in self._files(".f16")]

    def _sweep(self) -> None:
        """Unlink the generations the current one replaced, and every float16 file (the old
        layout, copied whole into a float32 file by the first sync); a mapped one stays for later.
        Only older generations: a newer file may be another process's compaction, not committed
        yet (shortcut: a crashed one stays, `leftovers` shows it; a later compaction goes past)."""
        try:
            with closing(self._con()) as con:
                row = con.execute("SELECT mgen FROM mat").fetchone()
        except sqlite3.Error:
            return
        if row is None:
            return
        for g, p in self._files():
            if g < row[0]:
                _unlink(p)
        for p in self._old_files():
            _unlink(p)

    def _tx(self, con: sqlite3.Connection, fn):
        con.execute("BEGIN IMMEDIATE")
        try:
            out = fn(con, self._row(con))
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
        self._read(con)
        return out

    @staticmethod
    def _row(con: sqlite3.Connection) -> dict | None:
        r = con.execute("SELECT token, mgen, dim, rows, dead, ver, vgen, vdels FROM mat").fetchone()
        return (
            None
            if r is None
            else dict(
                zip(
                    ("token", "mgen", "dim", "rows", "dead", "ver", "vgen", "vdels"), r, strict=True
                )
            )
        )

    def _read(self, con: sqlite3.Connection) -> _State | None:
        """The current state of `mat` (kept when its stamp is the one already read); None when
        there is no usable file."""
        for _ in range(3):  # a compaction can unlink the file between the read and the map
            m = self._row(con)
            if m is None:
                self._st = None
                return None
            st = self._st
            if (
                st is not None
                and st.stamp() == (m["token"], m["mgen"], m["ver"])
                and (st.vgen, st.vdels) == (m["vgen"], m["vdels"])
            ):
                return st
            try:
                self._st = self._load(con, m)
            except FileNotFoundError:
                continue
            return self._st
        self._st = None
        return None

    def _load(self, con: sqlite3.Connection, m: dict) -> _State | None:
        p = self._path(m["mgen"])
        rows, dim = m["rows"], m["dim"]
        if rows and p.stat().st_size < rows * dim * 4:
            return None  # cut short: the next sync builds it again
        arr = (
            np.memmap(p, np.float32, "r", shape=(rows, dim)).view(np.ndarray)
            if rows
            else np.empty((0, dim), np.float32)
        )
        row0, ids, count, alive = [], [], [], []  # read a segment at a time: no list of every row
        start, at = np.empty(rows, np.int32), 0
        for r, i, n, a, s in con.execute(
            "SELECT row0, id, n, alive, starts FROM matseg ORDER BY row0"
        ):
            k = len(s) // 4
            if at + k > rows:
                return None
            start[at : at + k] = np.frombuffer(s, np.int32)
            at += k
            row0.append(r)
            ids.append(i)
            count.append(n)
            alive.append(bool(a))
        if at != rows:
            return None
        start.flags.writeable = False  # as the views of stored bytes were
        return _State(
            m["token"],
            m["mgen"],
            dim,
            rows,
            m["dead"],
            m["ver"],
            m["vgen"],
            m["vdels"],
            arr,
            np.array(row0, np.int64),
            np.array(count, np.int64),
            np.array(alive, bool),
            ids,
            start,
        )

    def _ensure(self, con: sqlite3.Connection, m: dict | None) -> dict:
        """The `mat` row, made (an empty new generation) when there is none, it holds another
        `dim` or its file is missing or cut short."""
        if (
            m is not None
            and m["dim"] == self.dim
            and self._path(m["mgen"]).is_file()
            and self._path(m["mgen"]).stat().st_size >= m["rows"] * m["dim"] * 4
        ):
            return m
        self.dir.mkdir(parents=True, exist_ok=True)
        g = 1 + max([x for x, _ in self._files()] + [m["mgen"] if m else 0])
        self._path(g).write_bytes(b"")
        con.execute("DELETE FROM matseg")
        m = {
            "token": secrets.token_hex(8),
            "mgen": g,
            "dim": self.dim,
            "rows": 0,
            "dead": 0,
            "ver": 1,
            "vgen": 0,
            "vdels": 0,
        }
        con.execute(
            "INSERT OR REPLACE INTO mat VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)",
            (m["token"], g, self.dim, 0, 0, 1, 0, 0),
        )
        return m

    def _save_row(self, con: sqlite3.Connection, m: dict) -> None:
        m["ver"] += 1
        con.execute(
            "UPDATE mat SET token=?, mgen=?, dim=?, rows=?, dead=?, ver=?, vgen=?, "
            "vdels=? WHERE id = 1",
            (
                m["token"],
                m["mgen"],
                m["dim"],
                m["rows"],
                m["dead"],
                m["ver"],
                m["vgen"],
                m["vdels"],
            ),
        )

    def _kill(self, con: sqlite3.Connection, m: dict | None, ids: list[str]) -> int:
        if m is None:
            return 0
        n = 0
        for a in range(0, len(ids), 500):  # SQLite's variable limit is far above, a page is not
            part = ids[a : a + 500]
            hit = con.execute(
                "SELECT row0, n FROM matseg WHERE alive = 1 AND id IN "
                f"({','.join('?' * len(part))})",
                part,
            ).fetchall()
            con.executemany("UPDATE matseg SET alive = 0 WHERE row0 = ?", [(r,) for r, _ in hit])
            n += sum(k for _, k in hit)
        if n:
            m["dead"] += n
            self._save_row(con, m)
        return n

    def _put(self, con: sqlite3.Connection, m: dict | None, items: list) -> None:
        """Append (id, gen, chunk count, int32 starts bytes, float16 rows bytes) items, the ids'
        live segments dead. The rows go into the file widened to float32, value for value."""
        m = self._ensure(con, m)
        if m["rows"]:  # a new file has no segment to kill
            self._kill(con, m, [it[0] for it in items])
        items = [it for it in items if it[2]]
        with open(self._path(m["mgen"]), "r+b") as f:  # at the committed end: a torn tail is
            f.seek(m["rows"] * m["dim"] * 4)  # overwritten, never read
            f.truncate(m["rows"] * m["dim"] * 4)
            for it in items:
                f.write(np.frombuffer(it[4], np.float16).astype(np.float32).tobytes())
        segs, at = [], m["rows"]
        for i, g, n, s, _ in items:
            segs.append((at, i, n, g, s))
            at += n
        con.executemany("INSERT INTO matseg VALUES (?, ?, ?, ?, 1, ?)", segs)
        m["rows"] = at
        self._save_row(con, m)

    def _sync_in_tx(self, con: sqlite3.Connection, m: dict | None) -> None:
        gen, dels = vecstore.get_meta(con, "gen", 0), vecstore.get_meta(con, "dels", 0)
        m = self._ensure(con, m)
        if dels != m["vdels"]:  # a row went: the live ids must be rows of the vecs table
            have = {r[0] for r in con.execute("SELECT id FROM vecs")}
            self._kill(
                con,
                m,
                [
                    i
                    for (i,) in con.execute("SELECT DISTINCT id FROM matseg WHERE alive = 1")
                    if i not in have
                ],
            )
        items, bad = [], 0
        for i, n, s, v, g in con.execute(
            "SELECT id, n, starts, vecs, gen FROM vecs WHERE gen > ? ORDER BY rowid", (m["vgen"],)
        ):
            if len(v) != n * m["dim"] * 2 or len(s) != n * 4:
                bad += 1  # damaged row: its page is scored by nothing until it is saved again
                continue
            items.append((i, g, n, s, v))
            if len(items) >= 256:  # bounded memory on a first build
                self._put(con, m, items)
                items = []
        if items:
            self._put(con, m, items)
        if bad:
            log.warning("%d vector rows are damaged and not mapped", bad)
        m["vgen"], m["vdels"] = gen, dels
        self._save_row(con, m)

    def _zero(self, con: sqlite3.Connection, m: dict | None, want: set[str]) -> int:
        if m is None or not want or not self._path(m["mgen"]).is_file():
            return 0
        rows = [
            r
            for r in con.execute("SELECT row0, id, n, alive FROM matseg ORDER BY row0")
            if r[1] in want
        ]
        with open(self._path(m["mgen"]), "r+b") as f:
            for row0, _, n, _ in rows:
                f.seek(row0 * m["dim"] * 4)
                f.write(bytes(n * m["dim"] * 4))
            f.flush()
        for row0, _, n, alive in rows:  # dead and blank: not even the page's id stays
            con.execute("UPDATE matseg SET id = '', alive = 0 WHERE row0 = ?", (row0,))
            m["dead"] += n * alive
        if rows:
            self._save_row(con, m)
        return sum(r[2] for r in rows)

    def _compact(self, con: sqlite3.Connection) -> int:
        con.execute("BEGIN IMMEDIATE")
        new = None
        try:
            m = self._row(con)
            if m is None or not m["dead"]:
                con.execute("ROLLBACK")
                self._sweep()  # the old float16 files go at the next compact, dead rows or not
                return 0
            dead = m["dead"]
            g = 1 + max([x for x, _ in self._files()] + [m["mgen"]])
            new = self._path(g)
            segs = con.execute(
                "SELECT row0, id, n, gen, starts FROM matseg WHERE alive = 1 ORDER BY row0"
            ).fetchall()
            src = np.memmap(
                self._path(m["mgen"]), np.float32, "r", shape=(m["rows"], m["dim"])
            ).view(np.ndarray)
            with open(new, "wb") as f:
                run = None  # [first row, end row] of live segments side by side in the old file
                for row0, _, n, _, _ in segs:
                    if run is not None and run[1] == row0:
                        run[1] += n
                        continue
                    if run is not None:
                        f.write(src[run[0] : run[1]].tobytes())
                    run = [row0, row0 + n]
                if run is not None:
                    f.write(src[run[0] : run[1]].tobytes())
            del src
            con.execute("DELETE FROM matseg")
            at = 0
            for _, i, n, gen, s in segs:
                con.execute("INSERT INTO matseg VALUES (?, ?, ?, ?, 1, ?)", (at, i, n, gen, s))
                at += n
            m.update(mgen=g, rows=at, dead=0)
            self._save_row(con, m)
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            if new is not None:
                _unlink(new)
            raise
        self._read(con)
        self._sweep()
        return dead


def scrub(con: sqlite3.Connection, ids) -> int:
    """`Matrix.zero(ids)` for the store `con` is open on (`vecstore.delete`'s hook: a forgotten
    page's vectors must not outlive its row); rows zeroed. Nothing when no file was built."""
    path = next(r[2] for r in con.execute("PRAGMA database_list") if r[1] == "main")
    row = con.execute("SELECT dim FROM mat").fetchone()
    return Matrix.open(Path(path), row[0]).zero(ids) if row and path else 0


class Rows:
    """The float32 rows of a mapped matrix as the matrix `vecstore.stack` made: `rows @ q`
    scores blockwise, `rows[i]` (an int, a slice or an index array) is a float32 copy,
    `np.asarray` copies it whole. `sel` (row numbers, None: all) picks the file rows in view,
    dead and left-out ones skipped."""

    ndim = 2

    @property
    def dtype(self):  # a property: a class attribute would load numpy at import
        return np.dtype(np.float32)

    def __init__(self, owner: Matrix, arr: np.ndarray, sel: np.ndarray | None):
        self.owner, self.arr, self.sel = owner, arr, sel  # owner: keeps the Matrix alive

    @property
    def shape(self) -> tuple[int, int]:
        return (len(self.arr) if self.sel is None else len(self.sel)), self.arr.shape[1]

    def __len__(self) -> int:
        return self.shape[0]

    def __matmul__(self, q) -> np.ndarray:
        sims = _sims(self.arr, np.asarray(q, np.float32))
        return sims if self.sel is None else sims[self.sel]

    def __getitem__(self, k):
        rows = k if self.sel is None else self.sel[k]
        return np.array(self.arr[rows], np.float32)  # a copy: the mapping is read-only

    def __array__(self, dtype=None, copy=None):
        out = self[slice(None)]
        return out if dtype is None else out.astype(dtype, copy=False)


def _blas() -> tuple | None:
    """(get, set) of the thread count of the OpenBLAS numpy ships, or None (another BLAS, or the
    library is not where the wheels put it): the scan is then not capped."""
    global _BLAS
    if _BLAS is False:
        _BLAS = None
        root = Path(np.__file__).parent
        libs = [
            *(root.parent / "numpy.libs").glob("*openblas*"),
            *(root / ".dylibs").glob("*openblas*"),
        ]
        for lib in libs:
            try:
                h = ctypes.CDLL(str(lib))  # the module numpy loaded: the same handle
            except OSError:
                continue
            for pre in ("scipy_openblas", "openblas"):
                for suf in ("64_", "_", ""):
                    get = getattr(h, f"{pre}_get_num_threads{suf}", None)
                    put = getattr(h, f"{pre}_set_num_threads{suf}", None)
                    if get and put:
                        get.restype, put.argtypes, put.restype = ctypes.c_int, [ctypes.c_int], None
                        _BLAS = get, put
                        return _BLAS
    return _BLAS


@contextmanager
def _capped(n: int) -> Iterator[None]:
    """Run with at most `n` OpenBLAS threads. The count is the process's: the first scan in
    lowers it and the last one out puts it back, and another thread's BLAS call meanwhile is
    capped too (shortcut: no per-call cap exists in numpy's OpenBLAS, upgrade if a night pass
    slows)."""
    api = _blas()
    if api is None:
        yield
        return
    with _CAP:
        if not _CAPPED[0]:
            _CAPPED[1] = api[0]()
            if _CAPPED[1] > n:
                api[1](n)
        _CAPPED[0] += 1
    try:
        yield
    finally:
        with _CAP:
            _CAPPED[0] -= 1
            if not _CAPPED[0] and _CAPPED[1] > n:
                api[1](_CAPPED[1])


def _sims(arr: np.ndarray, q: np.ndarray) -> np.ndarray:
    """`arr @ q` in float32, one BLAS call per block of BLOCK rows with at most BLAS_THREADS
    threads (`q`: (dim,) or (dim, k)). `arr` is the mapped float32 matrix: a block is a view,
    nothing is converted or copied."""
    q = np.asarray(q, np.float32)
    out = np.empty((len(arr), *q.shape[1:]), np.float32)
    with _capped(BLAS_THREADS):
        for a in range(0, len(arr), BLOCK):
            np.matmul(arr[a : a + BLOCK], q, out=out[a : a + BLOCK])
    return out
