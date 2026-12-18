"""A full index build writes the same search tables whatever order the OS lists a folder's pages in
(rowids are FTS5's tie order, so they must not depend on the file system)."""

import hashlib
import json
import os
import sqlite3
from pathlib import Path

import pytest

from keepfold.catalog import Catalog
from keepfold.index_store import IndexStore
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

WORDS = ["alpha", "beta", "gamma", "café", "naïve", "മലയാളം", "हिंदी", "Straße", "omega", "delta"]
# sha256 of `dump` over `make_vault(60)`, taken on the base commit (5ba87201), then moved once:
# a Devanagari word adds its consonant key to the phw row, so phw_docsize grew
BASE_DIGEST = "a7d3f90231e2d52d88d161f028f67896d89c66cef509f44d90c32927eed2acfc"


def make_vault(root: Path, n: int) -> None:
    old = 1_700_000_000 * 10**9  # fixed: the dump is compared to a digest
    (root / "notes").mkdir(parents=True)
    for i in range(n):
        body = " ".join(WORDS[(i + k) % len(WORDS)] for k in range(1 + i % 7))
        link = f"[[n{(i * 7 + 1) % n}]] " if i % 3 == 0 else ""
        p = root / "notes" / f"n{i}.md"
        title = json.dumps(f"Note {i} {WORDS[i % 10]}", ensure_ascii=False)
        p.write_bytes(
            (
                f"---\ntitle: {title}\n---\n{link}{body}\n\n## H{i % 5}\nmore {WORDS[i % 3]}\n"
            ).encode()
        )
        os.utime(p, ns=(old, old))


def build(root: Path, hot: bool = False) -> IndexStore:
    v = Vault(root)
    st = IndexStore(v)
    if hot:
        with st._tx():
            st._set_meta("hot_on", "1")
    st.sync(Catalog.load(v))
    return st


def dump(st: IndexStore) -> list:
    db, out = st.db, []
    for sql in (
        "SELECT * FROM fts_v ORDER BY rowid",
        "SELECT * FROM derived ORDER BY rowid",
        "SELECT * FROM pages ORDER BY rowid",
        "SELECT * FROM nodes ORDER BY id",
        "SELECT * FROM edges ORDER BY src, 2, 3",
        "SELECT * FROM ment ORDER BY 1, 2",
        "SELECT * FROM hot_chg ORDER BY pid, gen",
        "SELECT rowid, * FROM phon_docsize ORDER BY id",
        "SELECT * FROM phw_docsize ORDER BY id",
        "SELECT * FROM fts_docsize ORDER BY id",
        "SELECT * FROM recent_docsize ORDER BY id",
    ):
        try:
            out.append(db.execute(sql).fetchall())
        except sqlite3.OperationalError:
            out.append(sql)
    return out


def digest(st: IndexStore) -> str:
    return hashlib.sha256(repr(dump(st)).encode()).hexdigest()


def test_build_tables_equal_the_base_build(tmp_path):
    make_vault(tmp_path / "v", 60)
    st = build(tmp_path / "v", hot=True)
    try:
        assert digest(st) == BASE_DIGEST
    finally:
        st.release()


def test_the_build_does_not_follow_the_folder_listing_order(tmp_path, monkeypatch):
    """NTFS lists names sorted, ext4 does not: a listing in reverse builds the same tables
    (rowids are FTS5's tie order; CI 49591393457 ubuntu)."""
    listed = Vault.note_entries
    monkeypatch.setattr(
        Vault,
        "note_entries",
        lambda self, kind: iter(sorted(listed(self, kind), key=lambda e: e.name, reverse=True)),
    )
    make_vault(tmp_path / "v", 60)
    st = build(tmp_path / "v", hot=True)
    try:
        assert digest(st) == BASE_DIGEST
    finally:
        st.release()
