"""Brief I: the parallel first build (`IndexStore._build_parallel`, `index_parse.parse_one`) gives
exactly the store the serial build gives, and falls back to serial when a worker dies."""

import shutil
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

import pytest
from _index_store_helpers import complete, match, mk, page  # noqa: F401  (mk is a fixture)

from keepfold import index_store
from keepfold.index_store import IndexStore


def _fill(root: Path) -> None:
    for i in range(30):
        page(
            root,
            f"notes/n{i:03d}.md",
            f"alpha {i} beta [[n{(i + 1) % 30:03d}]] café 中文",
            title=f"Note {i}",
            aliases=[f"al{i}"],
            when="2026-01-02",
            tags=["x", "y"],
        )
    page(root, "notes/secret.md", "hidden words", title="S", private=True)
    page(root, "notes/zzz.md", "x", title="Z", parent="[[n001]]")
    (root / "notes" / "badbad.md").write_bytes(b"---\nkey: [unclosed\n---\nsecretwords\n")


def _dump(st: IndexStore) -> dict:
    db = st.db
    out = {
        t: db.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall()
        for t in ("pages", "derived", "edges", "nodes")
    }
    out["ranks"] = [match(db, q) for q in ('"alpha"*', '"beta"*', '"note"*', '"caf"*', '"al3"*')]
    return out


def _build(st: IndexStore, cat) -> None:
    st.sync(cat)
    with st.lock:  # raises when the FTS index and its rows disagree
        st.db.execute("INSERT INTO fts(fts) VALUES('integrity-check')")
        st.db.execute("INSERT INTO phon(phon) VALUES('integrity-check')")


def test_parallel_build_identical_to_serial(tmp_path, mk, monkeypatch):  # noqa: F811
    v1, serial, c1 = mk()
    _fill(v1.root)
    shutil.copytree(v1.root, tmp_path / "par")
    monkeypatch.setattr(index_store.os, "cpu_count", lambda: 4)
    _build(serial, c1)  # PARALLEL_MIN is 500: the serial path
    made = []
    real = index_store._make_pool
    monkeypatch.setattr(index_store, "_make_pool", lambda n: made.append(n) or real(n))
    monkeypatch.setattr(index_store, "PARALLEL_MIN", 2)
    monkeypatch.setattr(index_store, "BATCH", 8)  # several batches, so the read-ahead runs
    _, par, c2 = mk(tmp_path / "par")
    _build(par, c2)
    assert made == [3]
    a, b = _dump(serial), _dump(par)
    for k in a:
        assert a[k] == b[k], k
    assert par.integrity() and complete(par) == 1


class _Dying:
    """A pool whose first `ok` batches run in this process and whose next one is a dead worker."""

    def __init__(self, ok: int):
        self.left = ok

    def map(self, fn, jobs, chunksize=1):
        if self.left <= 0:

            def boom():
                raise BrokenProcessPool("worker died")
                yield  # pragma: no cover

            return boom()
        self.left -= 1
        return map(fn, jobs)

    def shutdown(self, **kw):
        pass


def _no_pool(n):
    raise OSError("no pool")


@pytest.mark.parametrize("pool", [lambda n: _Dying(1), _no_pool], ids=["dies", "no-pool"])
def test_worker_crash_falls_back_serial(tmp_path, mk, monkeypatch, caplog, pool):  # noqa: F811
    v1, serial, c1 = mk()
    _fill(v1.root)
    shutil.copytree(v1.root, tmp_path / "par")
    _build(serial, c1)
    monkeypatch.setattr(index_store.os, "cpu_count", lambda: 4)
    monkeypatch.setattr(index_store, "PARALLEL_MIN", 2)
    monkeypatch.setattr(index_store, "BATCH", 8)
    monkeypatch.setattr(index_store, "_make_pool", pool)
    _, par, c2 = mk(tmp_path / "par")
    _build(par, c2)
    assert "serially" in caplog.text and "secretwords" not in caplog.text
    assert _dump(par) == _dump(serial)
