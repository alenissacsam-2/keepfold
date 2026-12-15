"""R71 B8: while a tool call runs, the background loops (index scan, graph fill, embedding fill)
rest between units of work, so the call does not wait for the GIL behind them. The gate is a
counter; a loop rests a bounded number of times and goes on. No test here reads a clock: a
patched sleep counts the rests."""

# ruff: noqa: F811  (mk is a fixture, taken from test_index_store)
import threading

import pytest
from conftest import FakeEmbed, note
from test_index_store import mk, page  # noqa: F401

from keepfold import callgate, graph, index_store, mcp_server, semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def rests(monkeypatch):
    """The sleeps taken, counted; none really sleeps."""
    got: list[float] = []
    monkeypatch.setattr(callgate, "sleep", got.append)
    return got


@pytest.fixture(autouse=True)
def _gate_is_clear():
    assert not callgate.busy()
    yield
    assert not callgate.busy()


# ---- the counter -----------------------------------------------------------------------------


def test_nested_calls_hold_the_gate_until_the_last_one_leaves():
    with callgate.running():
        with callgate.running():
            assert callgate.busy()
        assert callgate.busy()
    assert not callgate.busy()


def test_two_threads_calling_at_once_count_both():
    a_in, b_in, a_go, b_go = (threading.Event() for _ in range(4))

    def call(entered, go):
        with callgate.running():
            entered.set()
            go.wait(10)

    ta = threading.Thread(target=call, args=(a_in, a_go))
    tb = threading.Thread(target=call, args=(b_in, b_go))
    ta.start(), tb.start()
    assert a_in.wait(10) and b_in.wait(10)
    assert callgate.busy()
    a_go.set()
    ta.join(10)
    assert callgate.busy()  # the other call still runs
    b_go.set()
    tb.join(10)
    assert not callgate.busy()


def test_a_call_that_raises_leaves_the_gate():
    with pytest.raises(ValueError), callgate.running():
        raise ValueError
    assert not callgate.busy()


def test_the_core_holds_the_gate_for_the_length_of_a_call(tmp_path):
    seen, root = [], tmp_path / "v"
    root.mkdir(parents=True)
    core = mcp_server.Keepfold(Vault(root))

    def fn(**kw):
        seen.append(callgate.busy())
        return {"ok": True}

    core._call("keepfold_find", fn, {"query": "x"})
    assert seen == [True] and not callgate.busy()

    def boom(**kw):
        seen.append(callgate.busy())
        raise RuntimeError("tool bug")

    with pytest.raises(RuntimeError):
        core._call("keepfold_find", boom, {"query": "x"})
    assert seen == [True, True] and not callgate.busy()


# ---- resting, bounded ------------------------------------------------------------------------


def test_no_rest_off_a_background_thread_or_with_no_call(rests):
    with callgate.running():
        callgate.yield_now()  # this thread is no background loop
        assert list(callgate.paced(range(1000), 1)) == list(range(1000))
    with callgate.background():
        callgate.yield_now()  # no call is running
        assert list(callgate.paced(range(1000), 1)) == list(range(1000))
    assert rests == []


def test_no_rest_inside_no_rest(rests):
    with callgate.background(), callgate.running():
        with callgate.no_rest():
            with callgate.no_rest():
                callgate.yield_now()
            assert list(callgate.paced(range(30), 1)) == list(range(30))
        assert rests == []
        callgate.yield_now()
    assert len(rests) == callgate.MAX_SLEEPS


def test_a_full_sync_under_the_lock_never_rests(mk, rests):
    v, st, cat = mk()
    for i in range(30):
        page(v.root, f"notes/p{i}.md", f"body {i}", id=f"p{i}", title=f"P{i}")
    with callgate.background(), callgate.running():
        st.sync(cat)  # a stat scan of every file, the lock held
    assert rests == [] and st.count() == 30


def test_paced_off_a_background_thread_is_the_iterable_itself():
    it = [1, 2, 3]
    assert callgate.paced(it) is it


def test_a_loop_rests_before_each_slice_while_a_call_runs(rests):
    with callgate.background(), callgate.running():
        assert list(callgate.paced(range(10), 5)) == list(range(10))
    assert len(rests) == 2 * callgate.MAX_SLEEPS  # slices 0-4 and 5-9, each after M rests


def test_a_call_held_forever_still_lets_the_loop_finish(rests):
    with callgate.background(), callgate.running():
        done = list(callgate.paced(range(50), 1))
    assert done == list(range(50))
    assert len(rests) == 50 * callgate.MAX_SLEEPS  # bounded: never more than M rests a slice


def test_the_loop_goes_on_at_once_when_the_call_ends_midway(monkeypatch):
    left = []

    def end_the_call(_s):
        left.append(1)
        gate.__exit__(None, None, None)

    gate = callgate.running()
    gate.__enter__()
    monkeypatch.setattr(callgate, "sleep", end_the_call)
    with callgate.background():
        callgate.yield_now()
    assert left == [1] and not callgate.busy()


# ---- the loops: same results with and without a call -----------------------------------------


def test_scan_loop_runs_on_a_marked_thread(mk, monkeypatch):
    v, st, cat = mk()
    page(v.root, "notes/a.md", "x", id="a", title="A")
    st.sync(cat)
    stop, seen = threading.Event(), []

    def scan(self, stop=None):
        seen.append(callgate.is_background())
        stop.set()
        return 0

    monkeypatch.setattr(index_store.IndexStore, "scan_outside", scan)
    st._scan_loop(stop, 0.0)
    assert seen == [True] and not callgate.is_background()  # marked inside, clear after


def scanned(mk, held: bool, monkeypatch):
    v, st, cat = mk()
    for i in range(30):
        page(v.root, f"notes/p{i}.md", f"body {i}", id=f"p{i}", title=f"P{i}")
    st.sync(cat)
    st.catalog = cat
    page(v.root, "notes/new.md", "outside edit", id="new", title="New", old=False)
    page(v.root, "notes/p3.md", "changed body", id="p3", title="P3 again", old=False)
    (v.root / "notes" / "p4.md").unlink()
    monkeypatch.setattr(callgate, "EVERY", 5)
    with callgate.background():
        if held:
            with callgate.running():
                n = st.scan_outside()
        else:
            n = st.scan_outside()
    with st.lock:
        rows = sorted(st.db.execute("SELECT id, title FROM pages WHERE state = 0"))
    return n, rows


def test_the_scan_gives_the_same_result_with_a_call_running(mk, rests, monkeypatch):
    plain = scanned(mk, False, monkeypatch)
    assert rests == []
    held = scanned(mk, True, monkeypatch)
    assert held == plain and plain[0] == 3  # new, changed, dropped
    assert rests  # it rested for the call


def graph_rows(st):
    with st.lock:
        return sorted(tuple(r) for r in st.db.execute("SELECT key, src FROM ment"))


def graph_filled(mk, held: bool):
    v, st, cat = mk()
    for i in range(12):
        page(
            v.root,
            f"notes/g{i}.md",
            f"We met Fenwick Bay and Taldrick {i % 3} Hall.",
            id=f"g{i}",
            title=f"G{i}",
        )
    st.sync(cat)
    graph.BATCH, was = 4, graph.BATCH
    try:
        if held:
            with callgate.running():
                graph._run(st)
        else:
            graph._run(st)
    finally:
        graph.BATCH = was
    return graph_rows(st)


def test_the_graph_fill_gives_the_same_keys_with_a_call_running(mk, rests, monkeypatch):
    monkeypatch.setattr(graph, "PAUSE_S", 0)
    plain = graph_filled(mk, held=False)
    assert plain and rests == []
    held = graph_filled(mk, held=True)
    assert held == plain
    assert rests  # the fill rested for the call, with a call held "forever"


def test_a_graph_fill_called_by_a_tool_never_rests(mk, rests):
    v, st, cat = mk()
    for i in range(6):
        page(v.root, f"notes/g{i}.md", f"We met Fenwick Bay {i}.", id=f"g{i}", title=f"G{i}")
    st.sync(cat)
    with callgate.running():  # `ensure` fills on the call's own thread: resting would only delay it
        graph.fill(st)
    assert rests == [] and graph.pending(st) == 0


def vault_with_notes(tmp_path):
    root = tmp_path / "vault"
    root.mkdir(parents=True)
    for i in range(8):
        note(root, f"notes/n{i}.md", f'id: "n{i}"\ntitle: "N{i}"\n', f"# N{i}\n\nCar motor {i}.")
    return Vault(root)


def embedded(tmp_path, held: bool):
    v = vault_with_notes(tmp_path / ("held" if held else "plain"))
    idx = Index(v, Catalog.load(v))
    fake = FakeEmbed()
    if held:
        with callgate.running():
            semantic._fill(idx, fake, 4)
    else:
        semantic._fill(idx, fake, 4)
    return sorted(fake.texts), sorted(semantic._pages(idx))


def test_the_embedding_fill_gives_the_same_vectors_with_a_call_running(
    tmp_path, rests, monkeypatch
):
    monkeypatch.setattr(semantic, "BATCH", 2)
    monkeypatch.setattr(semantic, "FILL_SAVE_S", 0.0)
    plain = embedded(tmp_path, held=False)
    assert plain[0] and rests == []
    held = embedded(tmp_path, held=True)
    assert [t for t in held[0]] == [t for t in plain[0]]
    assert rests
