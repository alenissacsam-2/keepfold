"""R71 B5 (F7): a full build raises `cache_size` and writes its search rows in batches of
FLUSH pages; the tables come out exactly as the page-by-page build made them."""

import hashlib
import json
import os
import sqlite3
from pathlib import Path

import pytest

from keepfold import index_store
from keepfold.catalog import Catalog
from keepfold.index_store import IndexStore
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

WORDS = ["alpha", "beta", "gamma", "café", "naïve", "മലയാളം", "हिंदी", "Straße", "omega", "delta"]
# sha256 of `dump()` over `make_vault(60)`, taken on the base commit (5ba87201) before B5
BASE_DIGEST = "7c67974154719376abccd3775004dd51890c83d93adeb18566ffdca752d6275c"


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


def test_batched_build_equals_page_by_page(tmp_path, monkeypatch):
    make_vault(tmp_path / "a", 2500)
    make_vault(tmp_path / "b", 2500)
    monkeypatch.setattr(index_store, "FLUSH", 1)
    one = build(tmp_path / "a", hot=True)
    monkeypatch.setattr(index_store, "FLUSH", 1000)  # 2 full batches and a partial one
    many = build(tmp_path / "b", hot=True)
    try:
        assert dump(one) == dump(many)
    finally:
        one.release()
        many.release()


def _size(st: IndexStore) -> int:
    return st.db.execute("PRAGMA cache_size").fetchone()[0]


def test_cache_size_is_raised_in_the_build_and_restored(tmp_path, monkeypatch):
    make_vault(tmp_path / "v", 60)
    v = Vault(tmp_path / "v")
    st = IndexStore(v)
    seen, real = [], IndexStore._put_page

    def spy(self, *a, **k):
        seen.append(_size(self))
        return real(self, *a, **k)

    monkeypatch.setattr(IndexStore, "_put_page", spy)
    try:
        before = _size(st)
        st.sync(Catalog.load(v))
        assert seen and set(seen) == {-262144}
        assert _size(st) == before
    finally:
        st.release()


def test_cache_size_is_restored_when_the_build_raises(tmp_path, monkeypatch):
    make_vault(tmp_path / "v", 60)
    v = Vault(tmp_path / "v")
    st = IndexStore(v)

    def boom(self, *a, **k):
        raise sqlite3.DatabaseError("injected")

    monkeypatch.setattr(IndexStore, "_put_page", boom)
    try:
        before = _size(st)
        with pytest.raises(sqlite3.DatabaseError):
            st.sync(Catalog.load(v))
        assert _size(st) == before
    finally:
        st.release()


def test_a_refresh_keeps_cache_size(tmp_path, monkeypatch):
    make_vault(tmp_path / "v", 60)
    v = Vault(tmp_path / "v")
    st = IndexStore(v)
    st.sync(Catalog.load(v))
    p = tmp_path / "v" / "notes" / "n1.md"
    p.write_bytes(p.read_bytes() + b"more\n")
    seen, real = [], IndexStore._put_page

    def spy(self, *a, **k):
        seen.append(_size(self))
        return real(self, *a, **k)

    monkeypatch.setattr(IndexStore, "_put_page", spy)
    try:
        before = _size(st)
        st.sync(Catalog.load(v))
        assert seen == [before]
    finally:
        st.release()
