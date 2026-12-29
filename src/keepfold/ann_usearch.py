"""The USearch tier behind the `ann` seam. Above `ann.EXACT_LIMIT_ROWS` chunk rows it picks
the candidate pages of a query from an HNSW index; the caller rescores them with exact cosines
(`ann.top_rows`), so this tier never decides a score.

USearch is optional (the `ann` extra): `keepfold model download --ann` installs it (pinned, `PIN`),
and is the only place it is fetched. Without it `ann` runs exact, and `keepfold doctor` says so.

The index is `.keepfold/vectors/<store>-usearch.ann`, int8 inside, one entry per live chunk row of
the mapped float32 matrix (the key is the row number). Beside it, `<store>-usearch.stamp.ann`
holds the matrix's change stamp the index was built from. Both are disposable: `build` writes them
from vectors.db (through the matrix), `ann.drop` deletes them on a forget, and any change to the
matrix (a page added, killed or compacted) makes the stamp stale, so the next query runs exact
until the next `build`. A stale index is never read, and an id that is not a live page is dropped
by the seam, so a forgotten page cannot come back.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

import numpy as np

from keepfold import ann, vecmap, vecstore
from keepfold._proc import NO_WINDOW

PIN = "usearch==2.26.6"  # the `ann` extra in pyproject.toml
BLOCK = 65_536  # rows added per call: bounds the float32 copy of an int8 index build
CONNECTIVITY, EXPANSION_ADD, EXPANSION_SEARCH = 16, 128, 96
CHUNKS_PER_PAGE = 4  # chunk rows asked per wanted page (a page has several near rows)
NEEDS = (
    "The fast search index needs the usearch package. Install it with "
    "`keepfold model download --ann`."
)

_LOCK = threading.Lock()
_OPEN: dict[str, tuple] = {}  # index path -> (sidecar mtime_ns, Index)
_HERE = threading.local()  # (index, db, dim) of this thread's last `ready`


def available() -> bool:
    importlib.invalidate_caches()  # `model download --ann` may have run since start
    return importlib.util.find_spec("usearch") is not None


def _db(path: Path) -> Path:
    """The vector store .db an index file `path` belongs to."""
    return path.parent.parent / (path.name[: -len(f"-{ann.APPROX}{ann.SUFFIX}")] + ".db")


def _stamp_file(path: Path) -> Path:
    return path.with_name(path.name[: -len(ann.SUFFIX)] + ".stamp" + ann.SUFFIX)


def _replace(src: Path, dst: Path) -> None:
    for attempt in range(5):
        try:
            os.replace(src, dst)
            return
        except PermissionError:  # an antivirus scan, or a view another process holds
            if attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))


class Tier:
    """What `ann.choose` asks (the `ann.Tier` protocol)."""

    def ready(self, path: Path, stamp: tuple | None) -> bool:
        try:
            side = json.loads(_stamp_file(path).read_text(encoding="utf-8"))
            if stamp is not None and tuple(side["stamp"]) != tuple(stamp):
                return False  # stale: the matrix changed since the build
            mtime = _stamp_file(path).stat().st_mtime_ns
            with _LOCK:
                held = _OPEN.get(str(path))
                if held is None or held[0] != mtime:
                    from usearch.index import Index

                    # read in, not mapped: a mapped file would block a forget's delete on Windows
                    held = _OPEN[str(path)] = (mtime, Index.restore(str(path), view=False))
            if len(held[1]) != side["live"]:
                return False  # a torn pair of files
            _HERE.cur = (held[1], _db(path), side["dim"])
            return True
        except OSError, ValueError, KeyError, TypeError, ImportError:
            return False

    def candidates(self, q: np.ndarray, k: int) -> Iterable[str]:
        cur = getattr(_HERE, "cur", None)
        if cur is None:
            raise RuntimeError("no index was chosen for this query")
        index, db, dim = cur
        mx = vecmap.Matrix.open(db, dim)
        want = min(len(index), max(CHUNKS_PER_PAGE * k, 64))
        q = np.ascontiguousarray(q, np.float32)
        while True:
            # HNSW misses nodes even at want == len(index) (~10% of multithreaded builds of 60 rows)
            found = index.search(q, want, exact=want >= len(index)).keys
            try:
                ids = list(dict.fromkeys(mx.ids_for(int(r))[0] for r in found))
            except LookupError as e:  # the matrix changed under the index: exact instead
                raise RuntimeError(str(e)) from e
            if len(ids) >= k or want >= len(index):
                return ids
            want = min(len(index), want * 4)

    def drop(self, root: Path) -> None:
        """Let go of the loaded indexes under `root` (a forget or a rebuild replaces the files)."""
        top = str(Path(root))
        with _LOCK:
            for p in [p for p in _OPEN if p.startswith(top)]:
                del _OPEN[p]
        _HERE.cur = None


TIER = Tier()


def build(db: Path, dim: int) -> Path | None:
    """(Re)build the index of the vector store `db` from its mapped matrix; the index path, or
    None when the matrix changed while it was built (a forget ran: the files are deleted again,
    so no index holds a forgotten vector). Syncs the matrix with vectors.db first. Live chunk
    rows only, so dead ones never enter."""
    from usearch.index import Index

    mx = vecmap.Matrix.open(db, dim)
    mx.sync()
    st = mx._need(fresh=True)  # shortcut: reads `_state`; upgrade when Matrix has a public view
    out = ann._file(ann.base(db))
    live = np.flatnonzero(np.repeat(st.alive, st.n))
    TIER.drop(out.parent)  # this process drops its copy of the old index first
    index = Index(
        ndim=dim,
        metric="cos",
        dtype="i8",
        connectivity=CONNECTIVITY,
        expansion_add=EXPANSION_ADD,
        expansion_search=EXPANSION_SEARCH,
    )
    for a in range(0, len(live), BLOCK):
        rows = live[a : a + BLOCK]
        index.add(rows.astype(np.uint64), np.asarray(st.arr[rows], np.float32))
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + ".tmp" + ann.SUFFIX)  # a name `ann.drop` also deletes
    index.save(str(tmp))
    del index
    side = _stamp_file(out)
    side.unlink(missing_ok=True)  # no stamp for a moment: a reader sees "not ready", not a mismatch
    stamp_tmp = side.with_name(side.stem + ".tmp" + ann.SUFFIX)
    try:
        _replace(tmp, out)
        stamp_tmp.write_text(
            json.dumps({"stamp": list(st.stamp()), "live": len(live), "dim": dim}), encoding="utf-8"
        )
        _replace(stamp_tmp, side)
        # a forget that ran since the rows were read changed the stamp before its own `ann.drop`,
        # which may have run before these files landed: whichever came last, no forgotten vector
        # stays
        done = mx._need(fresh=True).stamp() == st.stamp()
    except FileNotFoundError:  # `ann.drop` deleted a temp file under us: a forget is running
        done = False
    if not done:
        for f in (out, side, tmp, stamp_tmp):
            f.unlink(missing_ok=True)
        return None
    return out


def build_all(root: Path, say=print) -> int:
    """`build` for every vector store under `root` that is above the exact limit; how many."""
    from keepfold import semantic

    n = 0
    for p in semantic.stores(Path(root)):
        with closing(vecstore.connect(p, create=False)) as con:
            has = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'mat'").fetchone()
            row = con.execute("SELECT dim FROM mat").fetchone() if has else None
        if row is None or ann._live_rows(p) <= ann.EXACT_LIMIT_ROWS:
            continue
        say(f"building the fast index for {p.name} ...")
        build(p, row[0])
        n += 1
    return n


def install(say=print) -> None:
    """`keepfold model download --ann`: usearch into this Python (uv pip, `PIN`, held to the
    installer's constraints when there are some)."""
    from keepfold import update

    if available():
        return
    d = update.install_dir()
    uv = str(d / "uv.exe") if d and (d / "uv.exe").is_file() else shutil.which("uv")
    if not uv:
        raise RuntimeError(
            f"uv is not on PATH, so usearch cannot be installed. "
            f"Install uv, or run: uv pip install {PIN}"
        )
    cmd = [uv, "pip", "install", "--python", sys.executable, PIN]
    env = dict(os.environ)
    cwd = None
    if d:  # the installer's pins and cache folder (installer/setup_install.py)
        if (d / "constraints.txt").is_file():
            cmd += ["-c", "constraints.txt"]  # relative, run in `d`: uv splits a -c path on spaces
            cwd = str(d)
        env.update(UV_CACHE_DIR=str(d / "cache"), UV_NATIVE_TLS="1")
    say(f"installing {PIN} ...")
    subprocess.run(
        cmd, check=True, env=env, cwd=cwd, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL
    )
    importlib.invalidate_caches()


def stale_stores(root: Path) -> list[tuple[Path, int]]:
    """(store .db, dim) of each vector store under `root` above the exact limit whose index is
    missing or out of date: what `build` would redo."""
    from keepfold import semantic

    out = []
    for p in semantic.stores(Path(root)):
        if ann._live_rows(p) <= ann.EXACT_LIMIT_ROWS:
            continue
        with closing(vecstore.connect(p, create=False)) as con:
            has = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'mat'").fetchone()
            row = con.execute("SELECT dim FROM mat").fetchone() if has else None
        if row is None:
            continue
        mx = vecmap.Matrix.open(p, row[0])
        mx.sync()
        if not TIER.ready(ann._file(ann.base(p)), mx._need(fresh=True).stamp()):
            out.append((p, row[0]))
    return out


def night(app, until: float) -> dict:
    """The night pass `ann`: rebuild the index of each big store whose index is stale or missing
    (every edit makes it stale). Off, and free, when usearch is not installed. One build may run
    past `until`; none starts after it. Counts: `built`, `left`."""
    if not available():
        return {}
    todo = stale_stores(app.root)
    built = 0
    for p, dim in todo:
        if time.monotonic() >= until:
            break
        build(p, dim)
        built += 1
    return {"built": built, "left": len(todo) - built}
