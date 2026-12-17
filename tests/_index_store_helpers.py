"""Shared helpers for the test_index_store_* parts: the store fixture `mk`, page writers and row
counters."""

import json
import os
import time
from pathlib import Path

import pytest

from keepfold.catalog import Catalog
from keepfold.index import BM25, SNIP
from keepfold.index_store import IndexStore
from keepfold.vault import Vault

ROOT = Path(__file__).resolve().parent.parent


# ---- helpers ---------------------------------------------------------------------------


@pytest.fixture
def mk(tmp_path):
    """make(root=None) -> (vault, store, catalog): a store of its own (not the registry's)."""
    made: list[IndexStore] = []

    def make(root: Path | None = None):
        root = root or tmp_path / f"v{len(made)}"
        root.mkdir(parents=True, exist_ok=True)
        v = Vault(root)
        st = IndexStore(v)
        made.append(st)
        return v, st, Catalog.load(v)

    yield make
    for st in made:
        st.release()


def page(root: Path, rel: str, body: str = "", old: bool = True, **fm) -> Path:
    """A page file (LF, UTF-8); `old`: its mtime far in the past, so it is not racy."""
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    head = "".join(f"{k}: {json.dumps(v, ensure_ascii=False)}\n" for k, v in fm.items())
    p.write_bytes(f"---\n{head}---\n{body}\n".encode())
    if old:
        t = time.time_ns() - 3600 * 10**9
        os.utime(p, ns=(t, t))
    return p


def rowcount(st: IndexStore, sql: str, *a) -> int:
    return st.db.execute(sql, a).fetchone()[0]


def complete(st: IndexStore) -> int:
    return rowcount(st, "SELECT CAST(v AS INTEGER) FROM meta WHERE k = 'complete'")


def match(db, q: str, kind: str | None = None, limit: int = 50):
    return db.execute(
        f"SELECT id, kind, title, {SNIP}, {BM25} FROM fts WHERE fts MATCH ?"
        + (" AND kind = ?" if kind else "")
        + f" ORDER BY {BM25}, id LIMIT ?",
        (q, *([kind] if kind else []), limit),
    ).fetchall()


# ---- integrity under random operations ----------------------------------------------------

VOCAB = [
    "alpha",
    "bravo",
    "charlie",
    "delta",
    "echo",
    "fox",
    "golf",
    "hotel",
    "café",
    "naïve",
    "भारत",
    "नमस्ते",
    "മലയാളം",
    "தமிழ்",
    "数据库",
    "關係型",
    "كتاب",
    "résumé",
    "kernel",
    "index",
    "page",
    "graph",
    "ledger",
    "orchid",
]
