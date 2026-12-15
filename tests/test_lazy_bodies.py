"""R71 J: above `index.lazy_bodies_above` pages the store's rows hold no body and read it on
demand; below it nothing changes. Every tool answers the same either way, and the passes over
many pages (night jobs, harvest, coverage) stream bodies from `IndexStore.iter_bodies`."""

import shutil
import threading

import pytest
from conftest import FakeEmbed
from test_harvest import build as build_chats
from test_harvest import prep

from keepfold import harvest, index_store, semantic, taint
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.index_store import IndexStore, LazyRow
from keepfold.mcp_server import Keepfold
from keepfold.mcp_tools.prime import _coverage
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

PAGES = 2000
WORDS = "car motor recipe kitchen engine gear brake pasta oven wheel road tyre fuel".split()


def _gen(root, n: int = PAGES) -> None:
    """n pages: notes, resources, a few saved chats (a `Source:` line) and journal days."""
    for i in range(n):
        text = " ".join(WORDS[(i * 7 + k * 3) % len(WORDS)] for k in range(8)) + f" unique{i}"
        if i % 50 == 0:
            rel, kind = f"resources/chat-{i}.md", "resource"
            body = (
                f"# Chat {i}\n\nTimeline: 2026-11-{1 + i % 28:02d} · Source: ChatGPT\n\n"
                f"User: {text}\n\nAssistant: ok\n"
            )
        elif i % 97 == 0:
            rel, kind = f"journal/2026-10-{1 + i % 28:02d}-{i}.md", "journal"
            body = f"# Day {i}\n\n{text}\n"
        elif i % 2:
            rel, kind = f"notes/page-{i}.md", "note"
            body = f"# Page {i}\n\n## Part one\n{text}\n\n## Part two\n{text[::-1]} {text}\n"
        else:
            rel, kind = f"resources/page-{i}.md", "resource"
            body = f"# Page {i}\n\n{text}\n"
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f'---\ntitle: "Page {i}"\nkind: {kind}\n---\n{body}', encoding="utf-8")


def _lazy(monkeypatch, above: int = 1):
    monkeypatch.setattr(index_store, "lazy_above", lambda: above)


@pytest.fixture
def twins(root, tmp_path, monkeypatch):
    """(resident server, lazy server) over two copies of one generated vault."""
    _gen(root)
    other = tmp_path / "lazy"
    shutil.copytree(root, other)
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    resident = Keepfold(Vault(root))
    resident.index._store.rows()  # the rows load now, under the default threshold
    _lazy(monkeypatch)
    lazy = Keepfold(Vault(other))
    lazy.index._store.rows()  # and these under a threshold of 1
    monkeypatch.setattr(index_store, "lazy_above", lambda: index_store.LAZY_ABOVE)
    yield resident, lazy
    for k in (resident, lazy):
        k.index._store.release()


def test_lazy_body_equivalence(twins):
    resident, lazy = twins
    assert not resident.index.lazy_bodies and lazy.index.lazy_bodies
    sample = next(iter(lazy.index._store.rows().values()))
    assert isinstance(sample, LazyRow) and "body" not in dict.keys(sample)
    assert sample["body"] and sample.get("body") == sample["body"] and "body" in sample
    for q in ("car motor", "recipe kitchen", "unique1234", "wheel -brake", "pasta"):
        for kind in (None, "note", "resource"):
            assert resident.keepfold_find(q, kind) == lazy.keepfold_find(q, kind), (q, kind)
    assert resident.keepfold_find(query="Source: ChatGPT") == lazy.keepfold_find(
        query="Source: ChatGPT"
    )
    for id in ("page-101", "page-102", "chat-50", "page-1999"):
        assert resident.keepfold_read(id) == lazy.keepfold_read(id), id
    for kw in ({"sections": ["Part two"]}, {"window": 200}):
        assert resident.keepfold_read("page-101", **kw) == lazy.keepfold_read("page-101", **kw)
    for q in ("car motor", "recipe kitchen", "unique777"):
        assert resident.keepfold_recall(q) == lazy.keepfold_recall(q), q
    prompt = "How does a car motor work? Explain it."
    assert resident.keepfold_prime(prompt) == lazy.keepfold_prime(prompt)


def test_iter_notes_matches_the_resident_pass(twins):
    resident, lazy = twins
    for kinds in (None, ("resource",), ("note", "journal")):
        want = {i: n["body"] for i, n in resident.index.iter_notes(kinds)}
        got = {i: n["body"] for i, n in lazy.index.iter_notes(kinds)}
        assert got == want and want, kinds


def test_resident_below_the_threshold(root):
    """The default threshold leaves a small vault exactly as it was: plain dict rows."""
    _gen(root, 60)
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    try:
        assert not idx.lazy_bodies
        assert all(type(n) is dict and "body" in dict.keys(n) for n in idx._notes.values())
        assert [i for i, _ in idx.iter_notes()] == list(idx._notes)
    finally:
        idx._store.release()


def test_threshold_comes_from_the_config_and_rejects_typos(monkeypatch):
    def cfg(value):
        monkeypatch.setattr(taint, "config", lambda: {"index": value})
        return index_store.lazy_above()

    assert "index" in taint._known_keys()  # doctor's unknown-key check knows the key
    assert cfg({"lazy_bodies_above": 5}) == 5 and cfg({"lazy_bodies_above": 0}) == 0
    for bad in (
        {"lazy_bodies_above": True},
        {"lazy_bodies_above": "9"},
        {"lazy_bodies_above": -1},
        {"lazy_bodies_above": 1.5},
        "yes",
        None,
        {},
    ):
        assert cfg(bad) == index_store.LAZY_ABOVE, bad


def test_writes_and_polls_keep_lazy_rows_current(twins):
    """A page rewritten or removed after the load shows the new text, still without a held body."""
    _, lazy = twins
    idx = lazy.index
    p = idx.vault.root / "notes" / "page-1.md"
    idx.vault.write_text(p, '---\ntitle: "Page 1"\nkind: note\n---\n# Page 1\n\nzebra words\n')
    idx.refresh(scan=False)
    row = idx._notes["page-1"]
    assert isinstance(row, LazyRow) and "zebra" in row["body"]
    assert [h["id"] for h in idx.find("zebra")] == ["page-1"]
    p.unlink()
    idx.refresh()
    assert "page-1" not in idx._notes and idx.find("zebra") == []


def test_iter_bodies_is_complete_and_kind_filtered(twins):
    _, lazy = twins
    st = lazy.index._store
    everything = list(st.iter_bodies())
    assert len(everything) == len(st.rows()) and len(dict(everything)) == len(everything)
    res = dict(st.iter_bodies(("resource",)))
    assert res and set(res) == {i for i, n in st.rows().items() if n["kind"] == "resource"}
    assert list(st.iter_bodies(())) == []


class _Spy:
    """What a store is asked for: the size of each `iter_bodies` batch, and the pages read by id."""

    def __init__(self, st, monkeypatch):
        self.batches: list[int] = []
        self.by_id = 0
        batch, body = st._body_batch, st.body

        def counted_batch(*a):
            rows = batch(*a)
            self.batches.append(len(rows))
            return rows

        def counted_body(id):
            self.by_id += 1
            return body(id)

        monkeypatch.setattr(st, "_body_batch", counted_batch)
        monkeypatch.setattr(st, "body", counted_body)


def test_batch_sites_stream(root, tmp_path, monkeypatch):
    """Whole-vault passes (older versions, the prime coverage, harvest's queue and bundle) read
    bodies a batch at a time through `iter_bodies`, never one `body(id)` query per page and never
    more than a batch in hand; their answers equal the resident ones."""
    _gen(root, PAGES)
    build_chats(root)
    other = tmp_path / "lazy"
    shutil.copytree(root, other)
    idx0, t0, stack0 = prep(root)
    _lazy(monkeypatch)
    idx, t, stack = prep(other)
    assert idx.lazy_bodies and not idx0.lazy_bodies
    assert len(idx._notes) > index_store.BATCH * 2  # a batch is a fraction of the vault
    spy = _Spy(idx._store, monkeypatch)

    assert semantic._older_versions(idx) == semantic._older_versions(idx0)
    assert _coverage(idx) == _coverage(idx0)
    q, b = harvest.queue(idx, t, stack, set(), set()), harvest.bundle(idx, t, stack, set(), set())
    assert q == harvest.queue(idx0, t0, stack0, set(), set())
    assert b == harvest.bundle(idx0, t0, stack0, set(), set())
    assert len(spy.batches) > 4 and max(spy.batches) <= index_store.BATCH
    # the passes touch ~2k pages; a by-id read per page would be thousands of queries. What is
    # left reads the few chat pages a bundle shows, never every page.
    assert spy.by_id < 200, spy.by_id
    idx._store.release()
    idx0._store.release()


def _body_reads(store) -> list[str]:
    """The statements `store`'s connection runs that read one page's body (`IndexStore.body`)."""
    seen: list[str] = []
    store.db.set_trace_callback(lambda s: seen.append(s) if "SELECT body FROM pages" in s else None)
    return seen


def test_a_find_reads_its_winners_bodies_once(twins):
    """`_cut` reads the winners' text; the origin tags and anchors that follow in the same find take
    it from there, not one query per hit (R71 fp50)."""
    _, lazy = twins
    store = lazy.index._store
    for q in ("car motor", "Source: ChatGPT", "page"):
        lazy.keepfold_find(q)  # warm
        reads = _body_reads(store)
        try:
            out = lazy.keepfold_find(q)
        finally:
            store.db.set_trace_callback(None)
        assert out, q
        assert reads == [], (q, len(reads))


def test_the_body_memo_is_bounded_and_dies_with_the_generation(twins):
    _, lazy = twins
    store = lazy.index._store
    ids = list(store.rows())[:500]
    rowids = {i: r for r, i in store.rowid_ids().items()}
    store.remember_bodies([rowids[i] for i in ids])
    gen, memo = store._bodies
    assert gen == store.gen and 0 < len(memo) <= index_store.BODY_MEMO_MAX
    assert sum(map(len, memo.values())) <= index_store.BODY_MEMO_BYTES
    store.rows()["page-1"]  # a lookup is no read of the memo's
    store.gen += 1  # a write moved the generation: nothing of the old one is served
    reads = _body_reads(store)
    try:
        store.body(next(iter(memo)))
    finally:
        store.db.set_trace_callback(None)
    assert len(reads) == 1


@pytest.mark.parametrize("writer", ["same", "other"])
def test_a_memoised_body_never_outlives_a_write(twins, writer):
    """After a page is rewritten (here, or by a second store on the same file) the next read of
    its body is the new text, whatever `_cut` memoised before."""
    _, lazy = twins
    idx = lazy.index
    store = idx._store
    assert "page-101" in [h["id"] for h in idx.find("unique101")]
    assert "unique101" in store.body("page-101")  # `_cut` held it
    p = idx.vault.root / "notes" / "page-101.md"
    text = '---\ntitle: "Page 101"\nkind: note\n---\n# Page 101\n\nzebra words\n'
    if writer == "same":
        idx.vault.write_text(p, text)
        idx.refresh(scan=False)
    else:  # another connection to the file, as another process
        other = IndexStore(idx.vault)
        try:
            p.write_text(text, encoding="utf-8")
            other.sync(Catalog.load(idx.vault), [p])
        finally:
            other.release()
        idx.refresh(scan=False)
    assert "zebra" in idx._notes["page-101"]["body"]
    assert [h["id"] for h in idx.find("zebra")] == ["page-101"]
    assert "unique101" not in store.body("page-101")


def test_a_memoised_body_does_not_wait_for_the_store_lock(twins):
    """The scan thread holds the store lock in steps of milliseconds; a find's origin tags read
    memoised bodies and must not queue behind it (R71 fp50: 5-9 ms per memo hit, probed)."""
    _, lazy = twins
    store = lazy.index._store
    rid = next(iter(store.rowid_ids()))
    store.remember_bodies([rid])
    id = next(iter(store._bodies[1]))
    held, release, got = threading.Event(), threading.Event(), []

    def hold():
        with store.lock:
            held.set()
            release.wait(10)

    t = threading.Thread(target=hold)
    t.start()
    held.wait(10)
    try:
        r = threading.Thread(target=lambda: got.append(store.body(id)))
        r.start()
        r.join(5)
        assert got == [store._bodies[1][id]], "the memo hit waited for the lock"
    finally:
        release.set()
        t.join()
