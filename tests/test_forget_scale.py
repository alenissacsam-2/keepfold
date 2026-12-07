"""R71 F2 follow-up: a forget at scale. Another process's open after a forget (or any move of the
redaction ledger) derives no page again; a mention in any front-matter field is swept at any vault
size; `forget.batch` forgets many pages with one scrub and leaves no byte."""

from __future__ import annotations

import pytest
from conftest import note

from keepfold import forget, index_store, tombstone
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def _pages(root, n: int, **extra) -> None:
    for i in range(n):
        note(root, f"notes/n{i}.md", f"id: n{i}\ntitle: Note {i}\n",
             f"# Note {i}\n\nordinary words about gadgets number {i}\n")


def _cold(root) -> None:
    """A process that never opened the store: the folder's store closed and forgotten, the
    ledger cache empty."""
    index_store.release_root(root)
    tombstone._LEDGER.clear()


def _derived(store) -> tuple:
    """Every derived row of the store, to compare two builds of it."""
    q = store.db.execute
    return (q("SELECT * FROM derived ORDER BY rowid").fetchall(),
            q("SELECT * FROM nodes ORDER BY id").fetchall(),
            q("SELECT * FROM edges ORDER BY src, dst, type").fetchall(),
            q("SELECT rowid, id, title, body FROM fts_v ORDER BY rowid").fetchall(),
            [q("SELECT rowid FROM fts WHERE fts MATCH ? ORDER BY rowid", (w,)).fetchall()
             for w in ('"gadgets"', '"note"', '"ordinary"')],
            [q("SELECT rowid FROM phon WHERE phon MATCH ? ORDER BY rowid", (w,)).fetchall()
             for w in ('"gadgets"', '"ordinary"')])


@pytest.fixture
def folds(monkeypatch):
    """The levels `IndexStore.rebuild` was asked for."""
    asked, real = [], index_store.IndexStore.rebuild

    def spy(self, level):
        asked.append(level)
        return real(self, level)
    monkeypatch.setattr(index_store.IndexStore, "rebuild", spy)
    return asked


def test_another_process_opens_after_a_forget_without_a_folds_rebuild(root, folds):
    _pages(root, 30)
    v = Vault(root)
    Index(v, Catalog.load(v))  # process A: the store is built
    forget.forget(v, "n3")
    _cold(root)  # process B: a fresh open
    v2 = Vault(root)
    idx = Index(v2, Catalog.load(v2))
    assert "folds" not in folds
    assert "n3" not in {h["id"] for h in idx.find("gadgets")}
    store = idx._store
    after = _derived(store)
    store.rebuild("folds")  # a cold derivation of every stored page
    assert _derived(store) == after


def test_a_ledger_move_without_a_forget_rebuilds_no_fold(root, folds):
    """retire-key, a re-import, another device's sync: the ledger moves, no page changes, and
    derivation reads neither the ledger nor events, so no row is derived again."""
    _pages(root, 12)
    v = Vault(root)
    Index(v, Catalog.load(v))
    tombstone.add(v, tombstone.phrases(["Some Forgotten Phrase"], []))
    _cold(root)
    Index(Vault(root), Catalog.load(Vault(root)))
    assert "folds" not in folds
    # a long-lived process whose ledger cache is stale (it trusts it for RESTAT_S) as well
    tombstone.add(v, tombstone.phrases(["Another Phrase Entirely"], []))
    Index(Vault(root), Catalog.load(Vault(root)))
    assert "folds" not in folds


def test_a_store_stamped_by_an_older_keepfold_is_not_rebuilt(root, folds):
    """Older files carry `<fold hash>:<ledger generation>`; the hash alone decides now."""
    _pages(root, 6)
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    st = idx._store
    st.db.execute("UPDATE meta SET v = ? WHERE k = 'folds'", (f"{st._folds_key()}:3.abc",))
    _cold(root)
    Index(Vault(root), Catalog.load(Vault(root)))
    assert "folds" not in folds
    st = index_store.IndexStore.open(Vault(root))
    assert st._meta("folds") == st._folds_key()  # stamped in the new form


def test_a_changed_derivation_still_rebuilds(root, folds, monkeypatch):
    from keepfold import index_cols

    _pages(root, 6)
    v = Vault(root)
    Index(v, Catalog.load(v))
    _cold(root)
    monkeypatch.setattr(index_cols, "FOLDS", "a-new-fold")
    Index(Vault(root), Catalog.load(Vault(root)))
    assert folds == ["folds"]


def _big(root, extra: int = index_store.IndexStore.EXACT_MAX + 100) -> Vault:
    _pages(root, extra)
    note(root, "notes/holder.md", 'id: holder\ntitle: Holder\nowner: "Zorblax Quimby"\n'
         "nested:\n  who: Zorblax Quimby jr\n", "# Holder\n\nnothing here names anyone\n")
    note(root, "notes/target.md", "id: target\ntitle: Zorblax Quimby\n", "# Zorblax Quimby\n\nx\n")
    v = Vault(root)
    Index(v, Catalog.load(v))
    return v


def test_a_mention_in_a_custom_front_matter_field_is_found_above_the_exact_limit(root):
    v = _big(root)
    store = index_store.IndexStore.open(v)
    assert store.count() > index_store.IndexStore.EXACT_MAX
    got = {r[0] for r in store.mentioning(["Zorblax Quimby"], [])}
    assert "notes/holder.md" in got and len(got) < 50  # found, and not every page
    assert store.mentioning(["Neverwritten Anywhere"], []) == []
    # a phrase with no word JSON writes as it is: every page is a candidate, the caller decides
    assert len(store.mentioning(['"'], [])) == store.count()


def test_a_forget_names_the_page_that_holds_the_text_in_a_custom_field(root):
    v = _big(root)
    out = forget.forget(v, "target")
    held = [x for x in out["left"] if x.startswith("Your own pages that still mention it")]
    assert held and "notes/holder.md" in held[0], out["left"]
