"""Unbudgeted tails share embed calls across pages; the stored vectors are today's."""

import shutil
from pathlib import Path

import numpy as np
import pytest
from conftest import FakeEmbed, note

from keepfold import semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
WORDS = ["car", "motor", "pasta", "kitchen", "engine", "vehicle"]


def _body(n_chars: int, seed: int) -> str:
    out, k = [], seed
    while sum(map(len, out)) < n_chars:
        out.append(WORDS[k % len(WORDS)] + (" gear" if k % 5 == 0 else ""))
        k += 1 + seed % 3
    return "# T\n\n" + ". ".join(out) + "."


def _vault(tmp_path, name):
    r = tmp_path / name
    shutil.copytree(FIXTURE, r)
    # 0 tail chunks, 1, and many
    for k, size in enumerate([200, 1700, 2400, 9000, 3000, 15000, 100]):
        note(r, f"notes/p{k}.md", f"title: P{k}\n", _body(size, k))
    v = Vault(r)
    return Index(v, Catalog.load(v))


class Counting(FakeEmbed):
    def __init__(self, fail_on=None):
        super().__init__()
        self.calls, self.fail_on = 0, fail_on

    def __call__(self, texts):
        self.calls += 1
        if self.fail_on == self.calls:
            raise RuntimeError("boom")
        return super().__call__(texts)


def _same(a, b):
    assert list(a[0]) == list(b[0])
    for x, y in zip(a[1:], b[1:], strict=True):
        assert np.array_equal(x, y)


def test_packed_tails_equal_the_per_page_path(tmp_path):
    packed, paged = Counting(), Counting()
    a = semantic.vectors(_vault(tmp_path, "a"), packed, 4, budget=None)
    b = semantic.vectors(_vault(tmp_path, "b"), paged, 4, budget=1e9)  # the budgeted path
    _same(a, b)
    assert len(a[2]) > len(a[0]) + 5  # pages with several tail chunks
    assert packed.calls < paged.calls


def test_crash_mid_build_marks_nothing_done_and_a_rerun_equals_a_clean_build(tmp_path):
    n = Counting()
    clean = semantic.vectors(_vault(tmp_path, "c"), n, 4, budget=None)
    assert n.calls >= 2  # chunk 0 of every page, then the packed tails
    idx = _vault(tmp_path, "d")
    with pytest.raises(RuntimeError):
        semantic.vectors(idx, Counting(fail_on=2), 4, budget=None)
    semantic._MEM.clear()
    again = semantic.vectors(idx, Counting(), 4, budget=None)
    _same(clean, again)
