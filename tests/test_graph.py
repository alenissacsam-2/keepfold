"""the name-key table `ment` in index.db: keys from cascade.names, an incremental fill
that follows page generations, drops done with the page, a table added to an old file, and
neighbours with the df cap and the withheld filter."""

# ruff: noqa: F811  (mk is a fixture, taken from _index_store_helpers)
import hashlib
import random
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from _index_store_helpers import mk, page  # noqa: F401

from keepfold import cascade, graph, index_admin, index_store
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

# the sha256 of src/keepfold/cascade.py with LF endings: graph.RULE stands for its `names`
# (moved its claims and review imports into the functions: `names` is unchanged, no bump;
# added the chat-page fold below it: `names` is unchanged, no bump; perf let ChatFlags
# run another fold in its thread: `names` is unchanged, no bump; the 17 Dec readability split moved
# its steps into helpers: `names` is unchanged, no bump; the language packs' stopwords join the
# words `names` skips (Bengali, Urdu, Marathi, Telugu, Tamil, Nepali): RULE 3; the chat fold
# thread rests for a running tool call: `names` is unchanged, no bump; the Latin packs'
# (Swahili, Indonesian, Vietnamese) join them for a line in their language: RULE 4; Meitei
# Mayek's vowel signs and apun iyek join a name's word characters: RULE 6; edited-citation
# flags (stale_citation) join the cascade: `names` is unchanged, no bump; a name phrase holds at
# most RUN_WORDS words, so one long line of capitals stays linear: RULE 7; `_strong` and
# `_run_names` linear in line length, graph reads LINE_CHARS a line and PAGE_CHARS a page: RULE 8)
CASCADE_SHA = "29e4349bd31e1f28415ad1ca0676519ac0bc97ae872a9afc8899eb877dbb2f53"


@pytest.fixture(autouse=True)
def _inline(monkeypatch):
    monkeypatch.setattr(graph, "FILL_LATER", False)


def rows(st, src=None):
    with st.lock:
        q = "SELECT key, src FROM ment" + (" WHERE src = ?" if src else "")
        return {tuple(r) for r in st.db.execute(q, (src,) if src else ())}


def built(mk, **pages):
    """(vault, store, catalog, root) with each `id=body` page synced, the graph not yet filled."""
    v, st, cat = mk()
    for id, body in pages.items():
        page(v.root, f"notes/{id}.md", body, id=id, title=id.upper())
    st.sync(cat)
    return v, st, cat, v.root


def test_rule_pins_cascade_names():
    src = Path(cascade.__file__).read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(src).hexdigest() == CASCADE_SHA, (
        "src/keepfold/cascade.py changed: bump graph.RULE (so every index refills its name "
        "keys) and update CASCADE_SHA in tests/test_graph.py"
    )


def test_keys_shares_multiword_bridge():
    a = graph.keys("my cousin has settled in Fenwick Bay")
    b = graph.keys("The post office in Fenwick Bay has moved")
    assert "fenwick bay" in a & b


def test_keys_line_start_label_words_are_no_names():
    page_text = (
        "Date: 5 May 2026\nSource: chat\n- Timeline of the move\n# Notes\n"
        "1. Claude helped with the packing\n> Quote from a friend\n**Bold** opener\n"
        "We asked Claude about Fenwick Bay\n"
    )
    got = graph.keys(page_text)
    assert not got & {"date", "source", "timeline", "notes", "claude helped", "quote", "bold"}
    assert "claude" in got and "fenwick bay" in got  # mid-sentence names stay


def test_keys_markdown_prefix_ends_before_the_first_word():
    got = graph.keys("- **Source:** the chat\n  * Timeline: later")
    assert not got & {"source", "timeline"}


def test_keys_no_lowercase_latin_pairs():
    got = graph.keys("The car motor failed and two things broke. Car motor again.")
    assert not {k for k in got if " " in k}


def test_keys_caseless_pair_kept():
    got = graph.keys("गोदावरी हॉल में मिले। സുധ പെരിയാർ ലൈബ്രറി")
    assert "गोदावरी हॉल" in got and "പെരിയാർ ലൈബ്രറി" in got


def test_keys_s18_hop_names():
    got = graph.keys("Met Taldrick today.\nYsolde Parrish called 梁书衡 and सुधा मेहरोत्रा")
    assert {"taldrick", "ysolde parrish", "梁书衡", "सुधा मेहरोत्रा"} <= got


def test_keys_han_folded():
    trad, simp = graph.keys("我認識梁書衡先生"), graph.keys("我认识梁书衡先生")
    assert "梁书衡" in trad and "梁书衡" in simp


def test_keys_max_keys_caps_multiword_first(monkeypatch):
    text = "We like Fenwick Bay and Rookfield Lane and Taldrick"
    monkeypatch.setattr(graph, "MAX_KEYS", 2)
    got = graph.keys(text)
    assert len(got) == 2 and all(" " in k for k in got)


def test_keys_long_capitalised_line_is_linear():
    """SECREV6 H1: runs of capitals and numbers were cubic (400 words took 15 s)."""
    t = time.process_time()  # CPU time of this process: other jobs on a busy box do not count
    words = graph.keys(" ".join(f"Wordy{i:04d}" for i in range(2000)))
    nums = graph.keys(" ".join(map(str, range(2000))))
    assert time.process_time() - t < 0.5
    assert words and all(k.count(" ") < cascade.RUN_WORDS for k in words | nums)


def test_keys_one_megabyte_line_is_cheap():
    """SECREV7 M1: one 1 MB line of short capitalised words took ~54 s per cascade.names call."""
    t = time.process_time()  # CPU time: a loaded box does not count
    got = graph.keys("Ab " * 350_000)
    assert time.process_time() - t < 1.5  # ~0.1 s alone; slack for a busy machine
    assert got


def test_keys_read_a_line_and_a_page_to_a_cap(monkeypatch):
    seen = []
    real = cascade.names
    monkeypatch.setattr(cascade, "names", lambda s: seen.append(len(s)) or real(s))
    graph.keys("Ab " * 100_000)
    assert max(seen) <= graph.LINE_CHARS + 2  # the "x " the key pass puts before a segment
    seen.clear()
    graph.keys("\n".join(["Ab Cd " * 3000] * 100))  # 100 lines of 18,000 characters
    assert sum(seen) <= 2 * graph.PAGE_CHARS + 2 * 100 * 2


def test_cascade_names_scan_gives_the_same_phrases():
    """SECREV7 M1: the linear `_strong` and `_run_names` change no phrase (old forms inline)."""

    def strong(text, m):
        w = m.group()
        if len(w) < 2 or w.isdigit() or w == w.lower():
            return False
        before = text[: m.start()].rstrip()
        first = not before or before[-1] in ".!?;:"
        return not first or w.isupper() or w[1:] != w[1:].lower() or any(c.isdigit() for c in w)

    def run_names(text, run):
        out = set()
        for i in range(len(run)):
            for j in range(i + 1, min(len(run), i + cascade.RUN_WORDS) + 1):
                part = run[i:j]
                p = " ".join(text[part[0][0].start() : part[-1][0].end()].split())
                if any(s for _, s in part) and (
                    j - i > 1 or len(p) >= 3 and p not in cascade._MONTHS
                ):
                    out.add(p)
        return out

    rng = random.Random(7)
    pool = [
        "Ana",
        "Maria",
        "GATE",
        "2027",
        "the",
        "of",
        "May",
        "NCLEX",
        "uWorld",
        "x",
        ".",
        ",",
        "  ",
    ]
    for _ in range(300):
        text = " ".join(rng.choice(pool) for _ in range(rng.randint(1, 30)))
        toks = [(m, strong(text, m), m.group().isdigit()) for m in cascade._TOKEN.finditer(text)]
        want = set()
        for run in cascade._capital_runs(text, toks):
            want |= run_names(text, run)
        got = set()
        for run in cascade._capital_runs(text, toks):
            got |= cascade._run_names(run)
        assert got == want, text
        assert all(cascade._strong(text, m) == st for (m, st, _) in toks), text


def test_keys_default_cap_bounds_one_page():
    """SECREV6 M2: no cap let one page hold 150k keys (2 s a seed under the store lock)."""
    assert 0 < graph.MAX_KEYS <= 1000
    text = "\n".join(f"Alpha{i} Beta{i}" for i in range(3000))
    assert len(graph.keys(text)) == graph.MAX_KEYS


def test_keys_caseless_words_switch(monkeypatch):
    word = "आटुवञ्चि"
    assert word not in graph.keys(f"मैं {word} में हूं")
    monkeypatch.setattr(graph, "CASELESS_WORDS", True)
    assert word in graph.keys(f"मैं {word} में हूं")


def test_fill_open_pages_only(mk):
    v, st, cat = mk()
    page(v.root, "notes/pub.md", "met Quillanerith Moss", id="pub", title="Pub")
    page(v.root, "notes/priv.md", "met Quillanerith Moss", id="priv", title="Priv", private=True)
    st.sync(cat)
    assert graph.fill(st) == 1
    assert {s for _, s in rows(st)} == {"pub"}
    assert graph.pending(st) == 0


def test_put_drops_old_keys(mk):
    v, st, cat, root = built(mk, a="we visited Fenwick Bay")
    graph.fill(st)
    assert ("fenwick bay", "a") in rows(st)
    page(root, "notes/a.md", "we visited Rookfield Lane", id="a", title="A")
    st.sync(cat)
    assert not any(k.startswith("fenwick") for k, _ in rows(st, "a"))  # gone before any refill
    assert graph.pending(st) == 1
    graph.fill(st)
    assert ("rookfield lane", "a") in rows(st)


def test_drop_page_removes_rows(mk):
    v, st, cat, root = built(mk, a="we visited Fenwick Bay", b="Fenwick Bay again")
    graph.fill(st)
    (root / "notes" / "a.md").unlink()
    st.sync(cat)
    assert {s for _, s in rows(st)} == {"b"}


def test_rule_change_refills(mk, monkeypatch):
    v, st, cat, _ = built(mk, a="we visited Fenwick Bay")
    graph.fill(st)
    good = rows(st)
    with st._tx():
        st.db.execute("INSERT INTO ment VALUES ('zzstale', 'a')")
    monkeypatch.setattr(graph, "RULE", "next")
    assert graph.pending(st) == 1
    graph.fill(st)
    assert rows(st) == good and graph.pending(st) == 0


def test_second_fill_is_idle(mk):
    v, st, cat, _ = built(mk, a="we visited Fenwick Bay")
    assert graph.fill(st) == 1 and graph.fill(st) == 0


def test_old_store_gets_table_two_procs(mk, tmp_path):
    v, st, cat, root = built(mk, a="we visited Fenwick Bay")
    st.release()
    path = root / ".keepfold" / index_store.DB_FILE
    con = sqlite3.connect(path)  # a 0.9.x file: no ment table, no graph keys
    con.execute("DROP TABLE ment")
    con.execute("DELETE FROM meta WHERE k LIKE 'graph%'")
    con.commit()
    con.close()
    stores, errs, gate = [], [], threading.Barrier(2)

    def open_one():
        try:
            s = index_store.IndexStore(Vault(root))
            stores.append(s)
            gate.wait(5)
            s.db  # noqa: B018
        except BaseException as e:  # noqa: BLE001
            errs.append(e)

    ts = [threading.Thread(target=open_one) for _ in range(2)]
    [t.start() for t in ts]
    [t.join(10) for t in ts]
    try:
        assert not errs and len(stores) == 2
        for s in stores:
            assert s._meta("format") == "1" and s._meta("graph") == "1"
            assert s.db.execute("SELECT count(*) FROM ment").fetchone()[0] == 0
            assert s.count() == 1  # the pages are kept
        assert not list(path.parent.glob("index.db.bad-*"))
    finally:
        for s in stores:
            s.release()


def test_fill_skips_changed_mid_batch(mk, monkeypatch):
    v, st, cat, root = built(mk, a="we visited Oldname Place", b="Fenwick Bay is far")
    real, seen = graph.keys, []

    def spy(text):
        out = real(text)
        if "Oldname" in text:  # the page changes between its read and the write of its keys
            seen.append(1)
            page(root, "notes/a.md", "we visited Newname Place", id="a", title="A")
            st.sync(cat)
        return out

    monkeypatch.setattr(graph, "keys", spy)
    graph.fill(st)
    got = {k for k, _ in rows(st, "a")}
    assert seen and "newname place" in got and "oldname place" not in got
    assert ("fenwick bay", "b") in rows(st)


def test_index_rebuild_fills_graph(root):
    from conftest import note

    note(root, "notes/g1.md", "id: g1\ntitle: One\n", "# One\n\nI live near Fenwick Bay\n")
    note(root, "notes/g2.md", "id: g2\ntitle: Two\n", "# Two\n\nthe Fenwick Bay post office\n")
    v = Vault(root)
    Index(v, Catalog.load(v))
    out = index_admin.rebuild(v)
    assert out["graph"] == out["pages"] > 2
    st = index_store.IndexStore.open(v)
    assert {("fenwick bay", "g1"), ("fenwick bay", "g2")} <= rows(st)
    assert graph.pending(st) == 0


def test_ensure_inline_then_background(mk, monkeypatch):
    v, st, cat, _ = built(mk, a="Fenwick Bay one", b="Fenwick Bay two")
    monkeypatch.setattr(graph, "INLINE", 1)
    monkeypatch.setattr(graph, "FILL_LATER", True)
    ran = []
    monkeypatch.setattr(graph, "fill_later", lambda s: ran.append(s))
    graph.ensure(st)  # 2 pending > INLINE: nothing inline, the thread is asked
    assert ran == [st] and not rows(st)
    monkeypatch.setattr(graph, "INLINE", 5)
    graph.ensure(st)  # under INLINE: filled before it returns
    assert len(ran) == 1 and rows(st)


def test_fill_later_thread_fills(mk, monkeypatch):
    v, st, cat, _ = built(mk, a="Fenwick Bay one", b="Fenwick Bay two")
    monkeypatch.setattr(graph, "FILL_LATER", True)
    t = graph.fill_later(st)
    assert t is not None
    t.join(10)
    assert graph.pending(st) == 0 and ("fenwick bay", "b") in rows(st)


def test_ready_never_waits_on_a_big_fill(mk, monkeypatch):
    """The pair's check: a few pending pages are filled inline, a lot are the scan thread's (no
    thread starts in the query of a big store) and the pair then runs without partners."""
    v, st, cat, _ = built(mk, a="Fenwick Bay one", b="Fenwick Bay two")
    ix = Index(v, Catalog.load(v))
    monkeypatch.setattr(graph, "FILL_LATER", True)
    monkeypatch.setattr(graph, "INLINE", 1)
    monkeypatch.setattr(ix._store, "big", lambda: True)
    st = ix._store
    ran = []
    monkeypatch.setattr(graph, "fill_later", lambda s: ran.append(s))
    assert not graph.ready(ix) and not rows(st) and not ran
    assert graph.step(st, threading.Event())  # the scan thread's step fills a batch
    assert graph.ready(ix) and rows(st)
    monkeypatch.setattr(graph, "INLINE", 0)
    assert graph.ready(ix)  # once ready, kept for the generation


def view(tmp_path, withhold=None, **pages):
    """An Index (and so the registry's store) over `id=body` pages, the graph filled."""
    root = tmp_path / "nv"
    root.mkdir()
    for id, body in pages.items():
        page(root, f"notes/{id}.md", body, id=id, title=id.upper())
    v = Vault(root)
    ix = Index(v, Catalog.load(v), withhold=withhold)
    graph.fill(ix._store)
    return ix


def test_neighbours_shares_rare_key_and_skips_hub(tmp_path, monkeypatch):
    ix = view(
        tmp_path,
        a="Fenwick Bay and Taldrick",
        b="Fenwick Bay again",
        c="We saw Taldrick too, with Fenwick Bay",
        d="gadgets here",
        e="weather there",
    )
    got = graph.neighbours(ix, ["a"])
    assert {i for i, _ in got["a"]} == {"b", "c"}
    assert max(p for _, p in got["a"]) == 1.0
    assert dict(got["a"])["c"] == 1.0 > dict(got["a"])["b"]  # c shares more keys
    monkeypatch.setattr(graph, "DF_CAP", 2)  # 'fenwick bay' now has df 3: a hub
    got = graph.neighbours(ix, ["a"])
    assert {i for i, _ in got["a"]} == {"c"}  # taldrick (df 2) only
    assert graph.neighbours(ix, ["nobody"]) == {"nobody": []}


def test_neighbours_exclude_seeds_and_withheld(tmp_path):
    ix = view(
        tmp_path,
        withhold=lambda _: {"c"},
        a="Fenwick Bay one",
        b="Fenwick Bay two",
        c="Fenwick Bay three",
        d="gadgets here",
        e="weather there",
    )
    assert graph.neighbours(ix, ["a", "b"]) == {"a": [], "b": []}  # b is a seed, c withheld
    assert [i for i, _ in graph.neighbours(ix, ["a"])["a"]] == ["b"]


def test_neighbours_weigh_a_bridge_by_its_own_strength_not_the_seeds_best(tmp_path):
    # q050: a seed whose only shared key is a hub (Claude, df 10 of 14) got p = 1.0, the same
    # as a seed that shares one name between two pages, so hub pages took the bridge slots
    ix = view(
        tmp_path,
        x="See Fenwick Bay",
        y="Then Fenwick Bay again",
        **{f"h{i}": f"Ask Claude {i}" for i in range(10)},
        z="gadgets here",
    )
    got = graph.neighbours(ix, ["h0", "x"])
    assert got["x"] == [("y", 1.0)]  # one df-2 name is a full bridge
    assert got["h0"] and max(p for _, p in got["h0"]) < 0.1  # a hub is a faint one


def test_ensure_once_retries_after_a_busy_file(mk, monkeypatch):
    """NITFIX N7: a fill that met a busy file is not memoised for the generation: the next
    call of the same generation fills, and only then is the generation kept."""
    v, st, cat, _ = built(mk, a="Fenwick Bay one", b="Fenwick Bay two")
    ix = Index(v, Catalog.load(v))
    st = ix._store
    real = graph.pending
    busy = [True]

    def pending(store, *a):
        if busy[0]:
            raise sqlite3.OperationalError("database is locked")
        return real(store, *a)

    monkeypatch.setattr(graph, "pending", pending)
    graph.ensure_once(ix)
    assert not rows(st)
    busy[0] = False
    graph.ensure_once(ix)
    assert rows(st)
    monkeypatch.setattr(graph, "ensure", lambda s: pytest.fail("kept generation asked again"))
    graph.ensure_once(ix)
