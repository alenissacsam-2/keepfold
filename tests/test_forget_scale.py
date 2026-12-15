"""R71 F2 follow-up: a forget at scale. Another process's open after a forget (or any move of the
redaction ledger) derives no page again; a mention in any front-matter field is swept at any vault
size; `forget.batch` forgets many pages with one scrub and leaves no byte."""

from __future__ import annotations

import pytest
from conftest import note

from keepfold import forget, index_store, tombstone
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")


def _pages(root, n: int, **extra) -> None:
    for i in range(n):
        note(
            root,
            f"notes/n{i}.md",
            f"id: n{i}\ntitle: Note {i}\n",
            f"# Note {i}\n\nordinary words about gadgets number {i}\n",
        )


def _cold(root) -> None:
    """A process that never opened the store: the folder's store closed and forgotten, the
    ledger cache empty."""
    index_store.release_root(root)
    tombstone._LEDGER.clear()


def _derived(store) -> tuple:
    """Every derived row of the store, to compare two builds of it."""
    q = store.db.execute
    return (
        q("SELECT * FROM derived ORDER BY rowid").fetchall(),
        q("SELECT * FROM nodes ORDER BY id").fetchall(),
        q("SELECT * FROM edges ORDER BY src, dst, type").fetchall(),
        q("SELECT rowid, id, title, body FROM fts_v ORDER BY rowid").fetchall(),
        [
            q("SELECT rowid FROM fts WHERE fts MATCH ? ORDER BY rowid", (w,)).fetchall()
            for w in ('"gadgets"', '"note"', '"ordinary"')
        ],
        [
            q("SELECT rowid FROM phon WHERE phon MATCH ? ORDER BY rowid", (w,)).fetchall()
            for w in ('"gadgets"', '"ordinary"')
        ],
    )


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
    note(
        root,
        "notes/holder.md",
        'id: holder\ntitle: Holder\nowner: "Zorblax Quimby"\nnested:\n  who: Zorblax Quimby jr\n',
        "# Holder\n\nnothing here names anyone\n",
    )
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


MARK = "zqxbatchmarker"


def _marked(root, n: int = 6) -> Vault:
    """n pages that carry MARK in their body, a page that does not, and a built store."""
    for i in range(n):
        note(
            root,
            f"notes/m{i}.md",
            f"id: m{i}\ntitle: Marked page {i}\n",
            f"# Marked page {i}\n\nthe {MARK} sits in the cupboard number {i}\n",
        )
    note(root, "notes/keep.md", "id: keep\ntitle: Weather\n", "# Weather\n\nit rains\n")
    v = Vault(root)
    Index(v, Catalog.load(v))
    return v


def _marker_bytes(root) -> int:
    return sum(p.read_bytes().lower().count(MARK.encode()) for p in forget.cache_files(root))


def test_a_batch_forgets_many_pages_with_one_scrub_and_leaves_no_byte(root, monkeypatch):
    v = _marked(root)
    assert _marker_bytes(root) > 0
    scrubs, finishes = [], []
    real_scrub, real_finish = index_store.IndexStore.scrub, forget._finish
    monkeypatch.setattr(
        index_store.IndexStore, "scrub", lambda self: scrubs.append(1) or real_scrub(self)
    )
    monkeypatch.setattr(
        forget, "_finish", lambda *a, **k: finishes.append(1) or real_finish(*a, **k)
    )
    out = forget.batch(v, [f"m{i}" for i in range(6)])
    assert scrubs == [1] and finishes == [1]
    assert out["what"] == "6 pages" and out["removed"]["page"] == 6
    assert not list((root / "notes").glob("m*.md")) and (root / "notes" / "keep.md").is_file()
    assert _marker_bytes(root) == 0
    _cold(root)
    v2 = Vault(root)
    idx = Index(v2, Catalog.load(v2))
    assert [h["id"] for h in idx.find("cupboard")] == []
    assert "keep" in [h["id"] for h in idx.find("rains")]
    # every page's title is in the ledger once: a restored copy goes again
    page = note(root, "notes/m2.md", "id: m2\ntitle: Marked page 2\n", "# Marked page 2\n\nx\n")
    assert forget.reapply(Vault(root)).get("page") == 1 and not page.exists()


def test_a_batch_stops_on_an_unknown_id_before_it_removes_anything(root):
    v = _marked(root, 2)
    with pytest.raises(VaultError) as e:
        forget.batch(v, ["m0", "no-such-page", "m1"])
    assert e.value.code == "unknown_id"
    assert (root / "notes" / "m0.md").is_file() and (root / "notes" / "m1.md").is_file()
    with pytest.raises(VaultError):
        forget.batch(v, [])
    with pytest.raises(VaultError):  # a claim line is not a page
        forget.batch(v, ["me/core^c-abcde"])


def test_a_batch_of_one_and_a_repeated_id_are_one_page(root):
    v = _marked(root, 3)
    out = forget.batch(v, ["m0", "notes/m0", "m0.md"])
    assert out["what"].startswith("note page notes/m0.md") and out["removed"]["page"] == 1
    assert (root / "notes" / "m1.md").is_file()


def test_a_batch_names_pages_that_still_mention_a_forgotten_title(root):
    v = _marked(root, 2)
    note(
        root,
        "notes/mentions.md",
        "id: mentions\ntitle: Mentions\n",
        "# Mentions\n\nsee Marked page 1 and Marked page 0 for the cupboard\n",
    )
    v = Vault(root)
    Index(v, Catalog.load(v))
    out = forget.batch(v, ["m0", "m1"])
    held = [x for x in out["left"] if x.startswith("Your own pages that still mention it")]
    assert held and "notes/mentions.md" in held[0]


def test_a_forget_names_the_page_that_holds_the_text_in_a_custom_field(root):
    v = _big(root)
    out = forget.forget(v, "target")
    held = [x for x in out["left"] if x.startswith("Your own pages that still mention it")]
    assert held and "notes/holder.md" in held[0], out["left"]


def test_the_mention_check_matches_case_whitespace_and_links_but_not_a_longer_word(root):
    """Each candidate is matched by a pattern of only the phrases it holds, not the whole one."""
    v = _marked(root, 2)
    for pid, body in (
        ("shout", "SEE  MARKED\nPAGE 1 now"),
        ("link", "go to [[m0|the zero]]"),
        ("near", "Marked page 10 is another page, and so is m01"),
        ("unrelated", "nothing here"),
    ):
        note(root, f"notes/{pid}.md", f"id: {pid}\ntitle: T {pid}\n", f"# T\n\n{body}\n")
    v = Vault(root)
    Index(v, Catalog.load(v))
    out = forget.batch(v, ["m0", "m1"])
    held = next(x for x in out["left"] if x.startswith("Your own pages that still mention it"))
    assert "notes/shout.md" in held and "notes/link.md" in held
    assert "notes/near.md" not in held and "notes/unrelated.md" not in held


def test_field_needles_match_whole_phrases_across_json_whitespace():
    needles, text = index_store.IndexStore._field_needles, index_store.IndexStore._field_text
    rx = needles(["Zorblax  Quimby", "page 5", "page-1", 'say "hi" loudly'])
    for held in (
        '{"a": "ZORBLAX\\nQuimby"}',
        '{"t": "Page 5"}',
        '{"l": ["[[page-1|x]]"]}',
        '{"t": "he said loudly"}',
    ):  # a phrase with a quote: its longest plain word
        assert rx.search(text(held)), held
    for missed in ('{"t": "Page 50"}', '{"t": "page-12"}', '{"t": "zorblax"}'):
        assert not rx.search(text(missed)), missed
    assert needles(["a b"]).search(text('{"t": "a bc"}')) is None  # a longer last word
    assert needles(['"']).search("anything") and needles([]).search("anything") is None
