"""R71 B8: `semantic.older_versions` keeps its answer per page across store generations
(`IndexStore.folded`): a page added, replaced or forgotten costs one parse, not a walk over every
resource body, and the answer is the uncached walk's every time (resident and lazy stores)."""

import pytest
from conftest import note

from keepfold import index_store, semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def imported(root, id, day, origin="export.json", title=None, source="ChatGPT", **front):
    """A resource page of an import: the header line `sources.HEADER` reads."""
    fm = f'id: "{id}"\ntitle: "{title or "Same chat"}"\nkind: resource\n'
    fm += "".join(f"{k}: {v}\n" for k, v in front.items())
    head = f"Source: {source} · Date: {day} · From: {origin} · sha: 0123456789abcdef"
    body = f"# {id}\n\n{head}\n\nhi"
    return note(root, f"resources/{id}.md", fm, body)


@pytest.fixture(params=["resident", "lazy"])
def mode(request, monkeypatch):
    if request.param == "lazy":
        monkeypatch.setattr(index_store, "lazy_above", lambda: 1)
    return request.param


@pytest.fixture
def idx(tmp_path, mode):
    root = tmp_path / "vault"
    root.mkdir()
    for i in range(6):
        note(root, f"notes/n{i}.md", f'id: "n{i}"\ntitle: "N{i}"\n', f"# N{i}\n\nplain {i}")
    imported(root, "c-1", "2026-01-01")
    imported(root, "c-2", "2026-02-01")
    imported(root, "other", "2026-01-15", origin="other.json", title="Another")
    v = Vault(root)
    ix = Index(v, Catalog.load(v))
    assert ix.lazy_bodies == (mode == "lazy")
    yield ix
    ix._store.release()


def same(ix):
    """The cached answer, which must be the plain walk's."""
    got = semantic._older_versions(ix)
    assert got == semantic._older_versions_walk(ix)
    assert semantic.older_versions(ix) == got
    return got


def test_the_answer_follows_a_resource_added_replaced_and_forgotten(idx):
    root = idx.vault.root
    assert same(idx) == {"c-1"}
    imported(root, "c-3", "2026-03-01")  # added: a newer import
    idx.refresh()
    assert same(idx) == {"c-1", "c-2"}
    imported(root, "c-2", "2026-04-01")  # replaced: now the newest
    idx.refresh()
    assert same(idx) == {"c-1", "c-3"}
    imported(root, "c-2", "2026-04-01", origin="moved.json")  # replaced: another file's
    idx.refresh()
    assert same(idx) == {"c-1"}
    (root / "resources" / "c-3.md").unlink()  # forgotten: c-1 is the only one of its file
    idx.refresh()
    assert same(idx) == frozenset()
    imported(root, "c-3", "2026-03-01")  # made again under the same id
    idx.refresh()
    assert same(idx) == {"c-1"}


def test_a_page_made_private_or_a_note_leaves_and_comes_back(idx):
    root = idx.vault.root
    imported(root, "c-3", "2026-03-01")
    idx.refresh()
    assert same(idx) == {"c-1", "c-2"}
    imported(root, "c-3", "2026-03-01", private="true")  # no longer shown: no newer import
    idx.refresh()
    assert same(idx) == {"c-1"}
    imported(root, "c-3", "2026-03-01")
    idx.refresh()
    assert same(idx) == {"c-1", "c-2"}


def test_a_withheld_page_is_no_newer_version(idx):
    root = idx.vault.root
    imported(root, "c-3", "2026-03-01")
    idx.refresh()
    assert same(idx) == {"c-1", "c-2"}
    other = Index(idx.vault, Catalog.load(idx.vault), withhold=lambda ix: {"c-3"})
    assert "c-3" not in other._notes
    assert same(other) == {"c-1"}  # the shared fold, filtered by this view's own withheld set
    assert same(idx) == {"c-1", "c-2"}


def test_a_write_parses_that_page_only(idx, monkeypatch):
    root = idx.vault.root
    same(idx)  # the first call read every resource
    calls = []
    real = semantic._import_header
    monkeypatch.setattr(semantic, "_import_header", lambda t, b: calls.append(t) or real(t, b))
    imported(root, "c-3", "2026-03-01")
    idx.refresh()
    assert semantic._older_versions(idx) == {"c-1", "c-2"}
    assert len(calls) == 1  # the new page; not the other resources
    calls.clear()
    assert semantic.older_versions(idx) == {"c-1", "c-2"} and calls == []  # nothing changed
    note(root, "notes/n1.md", 'id: "n1"\ntitle: "N1"\n', "# N1\n\nedited, not a resource")
    idx.refresh()
    assert semantic._older_versions(idx) == {"c-1", "c-2"}
    assert calls == []  # a note's change is no resource's parse


def test_a_store_that_is_rebuilt_reads_everything_again(idx):
    root = idx.vault.root
    assert same(idx) == {"c-1"}
    st = idx._store
    imported(root, "c-3", "2026-03-01")
    with st.lock:  # the generation goes back, as in a file rebuilt elsewhere
        st._folds["older_versions"] = (
            st.gen + 50,
            "another-epoch",
            {"ghost": (("x", "y", "z"), "1")},
        )
    idx.refresh()
    assert same(idx) == {"c-1", "c-2"}


def test_a_copy_of_the_page_tables_walks_its_own_pages(idx):
    """`semantic.fill_later` gives its thread a copy with page tables of its own."""
    import copy

    snap = copy.copy(idx)
    snap._notes = {i: n for i, n in idx._notes.items() if i != "c-2"}
    snap._memo = {}
    assert semantic._older_versions(snap) == semantic._older_versions_walk(snap) == frozenset()
    assert semantic._older_versions(idx) == {"c-1"}


def test_the_store_folds_many_batches(tmp_path, monkeypatch):
    monkeypatch.setattr(index_store, "BATCH", 7)
    root = tmp_path / "v"
    root.mkdir()
    for i in range(40):
        imported(root, f"c-{i:02d}", f"2026-01-{1 + i % 28:02d}", origin=f"f{i % 3}.json")
    v = Vault(root)
    ix = Index(v, Catalog.load(v))
    try:
        assert same(ix)
        for i in range(40, 70):  # more new pages than a batch
            imported(root, f"c-{i:02d}", f"2026-02-{1 + i % 28:02d}", origin=f"f{i % 3}.json")
        ix.refresh()
        assert same(ix)
    finally:
        ix._store.release()
