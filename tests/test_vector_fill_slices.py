"""A full vector fill saves in slices of `vector_fill.SAVE_SLICE` pages, so the unsaved set, the
path map and each store write stay bounded at 1,000,000 pages (a single save of every row hit
MemoryError there)."""

import shutil
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest
from conftest import FakeEmbed, note

from keepfold import semantic, vecstore
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.semantic import vector_fill
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
PAGES = 11


@pytest.fixture
def idx(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    for k in range(PAGES):
        note(root, f"notes/slice-{k:02d}.md", f"title: Slice {k}\n", f"# Slice {k}\n\ncar {k}.")
    vault = Vault(root)
    return Index(vault, Catalog.load(vault))


def test_a_full_fill_saves_in_slices_and_every_row_lands(idx, monkeypatch):
    monkeypatch.setattr(vector_fill, "SAVE_SLICE", 4)
    puts = []
    real_put = vecstore.put
    monkeypatch.setattr(
        vecstore, "put", lambda conn, items: (puts.append(list(items)), real_put(conn, items))
    )
    ids = semantic.vectors(idx, FakeEmbed(), 4)[0]
    assert len(puts) > 1 and max(map(len, puts)) <= 4
    assert all(p == sorted(p) for p in puts)  # id order inside a slice
    assert {i for p in puts for i in p} == set(ids)  # a row is saved again when its tail lands
    semantic._MEM.clear()  # a new process reads every row back from the store
    root = idx.vault.root
    with closing(vecstore.connect(root / semantic.CACHE, create=False)) as conn:
        assert sorted(vecstore.manifests(conn)) == sorted(ids)


def test_saved_rows_are_held_as_float16_until_read_back(idx, monkeypatch):
    """A slice's rows are what the store keeps (float16), so the copy of a 1M-page first fill holds
    half the bytes; the values are the stored ones, so no score moves."""
    monkeypatch.setattr(vector_fill, "SAVE_SLICE", 4)
    held = {}  # id -> its rows in the copy just after the slice that saved it (the last wins)
    real = vector_fill._save_slice

    def spy(fill_pass, part, gone):
        real(fill_pass, part, gone)
        held.update({i: fill_pass.cache[i][3] for i in part})

    monkeypatch.setattr(vector_fill, "_save_slice", spy)
    semantic.vectors(idx, FakeEmbed(), 4)
    assert held and all(v.dtype == np.float16 for v in held.values())
    semantic._MEM.clear()
    with closing(vecstore.connect(idx.vault.root / semantic.CACHE, create=False)) as conn:
        stored = {i: v for i, _, _, _, v in vecstore.rows(conn, 4)}
    assert all(np.array_equal(v, stored[i]) for i, v in held.items())
