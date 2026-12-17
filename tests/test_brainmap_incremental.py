"""R58 T6: the brain's nearest-page table and bridge pairs after a few changed pages equal a full
search's; MEMO keeps the table across a restart; the night pass `brain` refreshes it; the first
rows come from the mapped float32 file. Fixture vaults and synthetic vectors only."""

import json
import time

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from test_brainmap import _brain, _unit, _write_vectors, made  # noqa: F401

from keepfold import brainmap, semantic, vecmap
from keepfold.night import health, passes

DIM, K = 12, 4


def _vecs(rng, n, dim=DIM):
    return _unit(rng.normal(size=(n, dim))).astype(np.float32)


def _full(x, k):
    return brainmap._knn(x, k)


def _same(got, want, x=None):
    """Equal tables. Given the vectors `x`, a neighbour may differ where float32 rounding ties
    two pages (seed 117: 0.48596072 against 0.48596075), if its own score is the same."""
    assert np.allclose(got[1], want[1], atol=1e-6)
    rows, cols = np.nonzero(got[0] != want[0])
    assert x is not None or rows.size == 0, "neighbour ids differ"
    for r, c in zip(rows, cols, strict=True):
        assert abs(float(x[r] @ x[got[0][r, c]]) - float(want[1][r, c])) < 1e-6
    assert all(len(set(row)) == len(row) for row in got[0].tolist())


# ---- the nearest-page table ----------------------------------------------------------------

EDIT = st.tuples(st.sampled_from(["change", "add", "drop"]), st.integers(0, 10**6))


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(0, 10**6),
    steps=st.lists(st.lists(EDIT, min_size=1, max_size=3), min_size=1, max_size=4),
)
def test_patched_neighbours_equal_a_full_search_after_random_edits(seed, steps):
    rng = np.random.default_rng(seed)
    pages = {f"p{i}": v for i, v in enumerate(_vecs(rng, 150))}
    nxt, memo = 150, {}
    keys = list(pages)
    brainmap._near(memo, keys, np.array([pages[i] for i in keys]), K)
    for step in steps:
        for op, r in step:
            ids = sorted(pages)
            if op == "change":
                i = ids[r % len(ids)]
                pages[i] = _unit(pages[i] + 0.5 * _vecs(rng, 1)[0]).astype(np.float32)
            elif op == "add":
                pages[f"p{nxt}"] = _vecs(rng, 1)[0]
                nxt += 1
            elif len(ids) > 40:
                del pages[ids[r % len(ids)]]
        keys = list(pages)
        if len(step) > 1:
            keys = keys[::-1]  # the order of the pages is not part of a page's neighbours
        x = np.array([pages[i] for i in keys])
        idx, sim = brainmap._near(memo, keys, x, K)
        want = _full(x, K)
        _same((idx, sim), want, x)
        assert memo["knn"][1] == keys


def test_one_changed_page_searches_only_its_own_and_its_holders_rows(monkeypatch):
    rng = np.random.default_rng(3)
    x = _vecs(rng, 400)
    keys = [f"p{i}" for i in range(len(x))]
    memo = {}
    brainmap._near(memo, keys, x, K)
    y = x.copy()
    y[7] = _unit(y[7] + 0.4 * _vecs(rng, 1)[0])
    seen = []
    real = brainmap._knn_rows
    monkeypatch.setattr(
        brainmap,
        "_knn_rows",
        lambda a, rows, *r, **k: (seen.append(len(rows)), real(a, rows, *r, **k))[1],
    )
    monkeypatch.setattr(brainmap, "_knn", lambda *a, **k: pytest.fail("a full search"))
    got = brainmap._near(memo, keys, y, K)
    _same(got, real(y, None, K))
    assert len(seen) == 1 and 1 <= seen[0] < 40  # a few rows of 400, not all of them


def test_many_changed_pages_fall_back_to_a_full_search(monkeypatch):
    rng = np.random.default_rng(4)
    x = _vecs(rng, 300)
    keys = [f"p{i}" for i in range(300)]
    memo = {}
    brainmap._near(memo, keys, x, K)
    y = _vecs(rng, 300)
    calls = []
    real = brainmap._knn
    monkeypatch.setattr(brainmap, "_knn", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    _same(brainmap._near(memo, keys, y, K), real(y, K))
    assert calls


def test_a_search_out_of_time_goes_on_from_its_finished_blocks(monkeypatch):
    rng = np.random.default_rng(5)
    x = _vecs(rng, 100)
    clock = iter([0, 0, 0, 10, 10, 10])
    monkeypatch.setattr(brainmap.time, "monotonic", lambda: next(clock, 10))
    part = {}
    assert brainmap._knn(x, K, block=10, until=5, part=part) is None
    assert part["at"] == 30
    monkeypatch.undo()
    _same(brainmap._knn(x, K, block=10, until=None, part=part), _full(x, K))


# ---- the bridge pairs ----------------------------------------------------------------------


def _bridge_state(rng, n=160, lobes=6):
    """Pages near a few directions in `lobes` lobes, so many cross-lobe pairs pass BRIDGE_MIN."""
    base = _vecs(rng, 3, 8)
    vec = _unit(base[rng.integers(0, 3, n)] + 0.25 * rng.normal(size=(n, 8))).astype(np.float32)
    return {f"p{i}": (f"l{rng.integers(0, lobes)}", vec[i]) for i in range(n)}


def _bridges(state, memo, r10_of):
    """What build does: rows in lobe order, then `_bridges`."""
    ids = list(state)
    lobe_ids = sorted({lobe for lobe, _ in state.values()})
    pl = np.array([lobe_ids.index(state[i][0]) for i in ids])
    vec = np.array([state[i][1] for i in ids])
    rows = np.argsort(pl, kind="stable")
    r10 = np.array([r10_of(i) for i in ids], np.float32)
    links = np.array([(a, a + 1) for a in range(0, len(ids) - 1, 7)]).reshape(-1, 2)
    names = [ids[r] for r in rows]
    got = brainmap._bridges(
        vec,
        rows,
        pl,
        links,
        len(ids),
        r10=r10,
        memo=memo,
        names=names,
        lobes=np.array([lobe_ids[pl[r]] for r in rows]),
    )
    return [(ids[a], ids[b], round(float(s), 5)) for a, b, s in zip(*got, strict=True)]


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    seed=st.integers(0, 10**6),
    steps=st.lists(st.lists(EDIT, min_size=1, max_size=3), min_size=1, max_size=3),
)
def test_kept_bridge_pairs_equal_a_full_search_after_random_edits(seed, steps):
    keep, brainmap.N_BRIDGES = brainmap.N_BRIDGES, 12
    try:
        _kept_bridges(seed, steps)
    finally:
        brainmap.N_BRIDGES = keep


def _kept_bridges(seed, steps):
    rng = np.random.default_rng(seed)
    state, memo, nxt = _bridge_state(rng), {}, 1000

    def r10_of(i):
        return 0.4 + (sum(map(ord, i)) % 97) / 970

    assert _bridges(state, memo, r10_of) == _bridges(state, None, r10_of)
    for step in steps:
        for op, r in step:
            ids = sorted(state)
            if op == "change":
                i = ids[r % len(ids)]
                lobe, v = state[i]
                state[i] = (
                    lobe if r % 3 else f"l{r % 6}",
                    _unit(v + 0.3 * rng.normal(size=8)).astype(np.float32),
                )
            elif op == "add":
                state[f"p{nxt}"] = (f"l{r % 6}", _bridge_state(rng, 1)["p0"][1])
                nxt += 1
            elif len(ids) > 80:
                del state[ids[r % len(ids)]]
        got = _bridges(state, memo, r10_of)
        assert got == _bridges(state, None, r10_of)


def test_a_changed_page_does_not_search_every_pair_again(monkeypatch):
    monkeypatch.setattr(brainmap, "N_BRIDGES", 12)
    rng = np.random.default_rng(8)
    state, memo = _bridge_state(rng, 300), {}
    _bridges(state, memo, lambda i: 0.5)
    state["p5"] = (state["p5"][0], _unit(state["p5"][1] + 0.2).astype(np.float32))
    monkeypatch.setattr(brainmap, "_bridge_hits", lambda *a: pytest.fail("every pair again"))
    got = _bridges(state, memo, lambda i: 0.5)
    monkeypatch.undo()
    monkeypatch.setattr(brainmap, "N_BRIDGES", 12)
    assert got == _bridges(state, None, lambda i: 0.5)


# ---- MEMO, the night pass, the mapped file ---------------------------------------------------


def test_a_restart_after_a_change_patches_the_stored_table(made, monkeypatch):  # noqa: F811
    root, vecs = made
    _brain(root, memo={})
    assert len(json.loads((root / brainmap.MEMO).read_text(encoding="utf-8"))["memo"]["knn"]) == 5
    vecs["p-0-01"] = _unit(vecs["p-0-01"] + 0.3)
    _write_vectors(root, {"p-0-01": vecs["p-0-01"]})  # a change while the app was closed
    monkeypatch.setattr(brainmap, "_knn", lambda *a, **k: pytest.fail("a full search"))
    again = _brain(root, memo={})
    monkeypatch.undo()
    assert json.dumps(again) == json.dumps(_brain(root))


def test_a_damaged_table_is_not_trusted(made):  # noqa: F811
    root, _ = made
    _brain(root, memo={})
    path = root / brainmap.MEMO
    got = json.loads(path.read_text(encoding="utf-8"))
    assert brainmap._memo_knn(root) is not None
    k, keys, dig, idx, sim = got["memo"]["knn"]
    with pytest.raises(ValueError):
        brainmap._knn_load([k, keys[:-1], dig, idx, sim])  # shapes are not the keys'
    bad = np.full(len(keys) * k, len(keys), "<u4")
    import base64

    with pytest.raises(ValueError):  # an index past the last page
        brainmap._knn_load([k, keys, dig, base64.b64encode(bad.tobytes()).decode(), sim])
    got["memo"]["knn"][3] = got["memo"]["knn"][3][:-4]  # edited without its digest
    path.write_text(json.dumps(got), encoding="utf-8")
    assert brainmap._memo_knn(root) is None
    assert json.dumps(_brain(root, memo={})) == json.dumps(_brain(root))


def test_the_night_pass_is_registered():
    assert "brain" in passes._passes and health.PASSES["brain"] == "Brain map"


def test_the_night_pass_keeps_the_table_current(made, monkeypatch):  # noqa: F811
    root, vecs = made
    _brain(root, memo={})  # a layout is stored: only the table below is searched
    out = brainmap.refresh(root, time.monotonic() + 60)
    assert out["left"] == 0 and out["pages"] == len(vecs) - 1  # not the private page
    table = brainmap._memo_knn(root)
    ids, unit = semantic.heads(root)
    assert sorted(table[1]) == sorted(str(i) for i in ids if i != "secret")
    x = np.array([unit[list(map(str, ids)).index(i)] for i in table[1]])
    want = _full(x / np.linalg.norm(x, axis=1, keepdims=True), table[0])
    assert np.allclose(table[4], want[1], atol=1e-6)  # (the fixture has equal rows: ties)
    assert brainmap.refresh(root, time.monotonic() + 60)["saved"] == 0  # nothing changed
    _write_vectors(root, {"p-0-01": _unit(vecs["p-0-01"] + 0.3)})
    monkeypatch.setattr(brainmap, "_knn", lambda *a, **k: pytest.fail("a full search"))
    assert brainmap.refresh(root, time.monotonic() + 60)["saved"] == 1
    monkeypatch.undo()
    # a build after the pass reads that table: the stale blob does not matter
    monkeypatch.setattr(brainmap, "_knn", lambda *a, **k: pytest.fail("a full search"))
    _brain(root, memo={})


def test_a_pass_out_of_time_reports_what_is_left_and_goes_on(made):  # noqa: F811
    root, vecs = made
    assert brainmap.refresh(root, time.monotonic() - 1) == {
        "pages": len(vecs) - 1,
        "left": 1,
        "saved": 0,
    }
    assert brainmap.refresh(root, time.monotonic() + 60)["left"] == 0


def test_the_first_rows_come_from_the_mapped_file_when_it_holds_the_store(made):  # noqa: F811
    root, vecs = made
    key = semantic.stamp(root)
    want = semantic.heads(root)
    p = root / semantic.store_rel(semantic.CACHE, semantic.active_model(root))
    assert vecmap.Matrix.open(p, want[1].shape[1]).heads(key[1], key[2]) is None  # not built
    vecmap.Matrix.open(p, want[1].shape[1]).sync()
    got = brainmap._heads(root, key)
    assert dict(zip(got[0], map(bytes, got[1]), strict=True)) == dict(
        zip(want[0], map(bytes, want[1]), strict=True)
    )
    called = []
    real = semantic.heads
    brainmap.semantic.heads = lambda *a, **k: (called.append(1), real(*a, **k))[1]
    try:
        brainmap._heads(root, key)
        assert not called  # the store was not read
        _write_vectors(root, {"p-0-01": _unit(vecs["p-0-01"] + 0.3)})  # the file is behind now
        new = semantic.stamp(root)
        got = dict(zip(*brainmap._heads(root, new), strict=True))
        assert called and not np.array_equal(got["p-0-01"], dict(zip(*want, strict=True))["p-0-01"])
    finally:
        brainmap.semantic.heads = real


def _forget_after_near(monkeypatch, root, page):
    """`_near` as it is, then the page's vectors are deleted (a forget's, mid-run)."""
    from contextlib import closing

    from keepfold import vecstore

    real = brainmap._near

    def near(*a, **k):
        got = real(*a, **k)
        with closing(vecstore.connect(root / semantic.CACHE)) as con:
            vecstore.delete(con, [page])
        return got

    monkeypatch.setattr(brainmap, "_near", near)


def test_a_forget_between_the_read_and_the_write_leaves_no_id_in_memo(made, monkeypatch):  # noqa: F811
    root, _ = made
    with monkeypatch.context() as m:
        _forget_after_near(m, root, "p-0-01")
        assert brainmap.refresh(root, time.monotonic() + 60)["saved"] == 0
    assert not (root / brainmap.MEMO).exists()
    assert brainmap.refresh(root, time.monotonic() + 60)["saved"] == 1  # the next run is sound
    assert "p-0-01" not in (root / brainmap.MEMO).read_text(encoding="utf-8")


def test_a_build_does_not_store_a_blob_over_a_forget(made, monkeypatch):  # noqa: F811
    root, _ = made
    _forget_after_near(monkeypatch, root, "p-0-01")
    _brain(root, memo={})
    assert not (root / brainmap.BLOB).exists() and not (root / brainmap.MEMO).exists()


def test_the_night_table_has_a_builds_rows_so_a_restart_patches(made, monkeypatch):  # noqa: F811
    root, vecs = made
    _brain(root, memo={})
    built = json.loads((root / brainmap.MEMO).read_text(encoding="utf-8"))["memo"]["knn"][1]
    assert "secret" not in built  # a private page has a vector but no row in a build
    _write_vectors(root, {"p-0-01": _unit(vecs["p-0-01"] + 0.3)})  # the app was closed
    brainmap.refresh(root, time.monotonic() + 60)
    assert sorted(brainmap._memo_knn(root)[1]) == sorted(built)
    patched = []
    real = brainmap._patch
    monkeypatch.setattr(brainmap, "_patch", lambda *a: (patched.append(1), real(*a))[1])
    monkeypatch.setattr(brainmap, "_knn", lambda *a, **k: pytest.fail("a full search"))
    _brain(root, memo={})
    assert patched


def test_a_forget_removes_brain_caches_written_before_its_prune(made, monkeypatch):  # noqa: F811
    """A refresh or build that read the vectors before a forget passes its stamp check until the
    prune: a cache it wrote after the forget's sweep is removed once the prune ran."""
    from keepfold import forget
    from keepfold.vault import Vault

    root, _ = made

    def late_write(vault):  # a racing write that passed its check: the stamp is not changed yet
        for rel in (brainmap.BLOB, brainmap.MEMO):  # (the fixture's fake manifests: no real prune)
            (root / rel).write_text('{"knn": ["p-0-01"]}', encoding="utf-8")
        return 0

    monkeypatch.setattr(semantic, "prune", late_write)
    forget.forget(Vault(root), "p-0-01")
    assert not (root / brainmap.BLOB).exists() and not (root / brainmap.MEMO).exists()
