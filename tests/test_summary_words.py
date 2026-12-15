"""A page's frontmatter `summary` is searched in words-only mode (Index.find), in every script."""

import shutil
from pathlib import Path

import pytest
from conftest import note

from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    return r


def find(root, q):
    v = Vault(root)
    return Index(v, Catalog.load(v)).find(q)


@pytest.mark.parametrize(
    "summary, query",
    [
        ("Zanzibar clove harvest notes", "zanzibar"),
        ("गुलाबजामुन बनाने की विधि", "गुलाबजामुन"),
        ("തേങ്ങാച്ചോറ് ഉണ്ടാക്കുന്ന വിധം", "തേങ്ങാച്ചോറ്"),
        ("量子纠缠实验记录", "纠缠"),
    ],
)
def test_summary_only_word_is_found_with_summary_snippet(root, summary, query):
    note(
        root,
        "notes/s.md",
        f"title: Plain page\nsummary: {summary}\n",
        "# Plain page\n\nNothing relevant here at all.",
    )
    hits = find(root, query)
    assert [h["id"] for h in hits] == ["s"]
    assert query in hits[0]["snippet"].casefold()


def test_title_outranks_summary_only(root):
    note(root, "notes/a.md", "title: Plain\nsummary: Zanzibar spice trade\n", "# Plain\n\nx")
    note(root, "notes/b.md", "title: Zanzibar\n", "# Zanzibar\n\nx")
    assert [h["id"] for h in find(root, "zanzibar")][:2] == ["b", "a"]


def test_the_store_keeps_the_summary_folds_so_nothing_folds_again(root, monkeypatch):
    from keepfold import semantic, translit

    note(root, "notes/s.md", "title: Plain page\nsummary: रसोई की किताब\n", "# Plain page\n\nx")
    v = Vault(root)
    Index(v, Catalog.load(v))._store.release()  # a new process: the file is opened again
    calls = []
    real = translit.columns
    monkeypatch.setattr(translit, "columns", lambda *a: calls.append(a) or real(*a))
    idx = Index(v, Catalog.load(v))
    assert calls == []  # every fold reused
    assert semantic._phonetic(idx, "rasoi") == {"s": 1.0}  # the summary's phonetic shadow
