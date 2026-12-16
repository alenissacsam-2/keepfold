"""Brain groups, mutual similar fibres and bridges (brainmap.py): a fixture vault with a fake
vector cache only."""

import json
import re

import numpy as np
import pytest
from test_brainmap import (  # noqa: F401  (made: a fixture)
    NOW,
    _arr,
    _note,
    _overlaps,
    _unit,
    _write_vectors,
    _xyz,
    made,
)

from keepfold import brainmap, dashboard, semantic
from keepfold.vault import Vault

DIM = 32
WORDS = (("alpha", "kinetics"), ("beta", "optics"), ("gamma", "lattice"))


@pytest.fixture
def grouped(tmp_path):
    """A big lobe (a hub and 3 sub-topics of 45 pages, titled by sub-topic; one more page with
    no vector, linked to its hub and a page of sub-topic 0) and a small lobe of 20 pages."""
    r = tmp_path / "g"
    r.mkdir()
    (r / "catalog.yaml").write_text("schema: 1\ndomains: []\n", encoding="utf-8")
    rng = np.random.default_rng(1)
    vecs = {}
    for lobe, subs in (("big", 3), ("small", 1)):
        cent = _unit(rng.normal(size=DIM))
        _note(
            r, "notes", f"hub-{lobe}", {"kind": "note", "title": f'"Hub {lobe}"', "tags": "[topic]"}
        )
        vecs[f"hub-{lobe}"] = cent
        centres = [_unit(cent + 0.8 * _unit(rng.normal(size=DIM))) for _ in range(subs)]
        for i in range(45 * subs if subs > 1 else 20):
            s = i % subs
            title = f"{WORDS[s][0].title()} {WORDS[s][1]} {i} <b>&amp;</b> the"
            _note(
                r,
                "notes",
                f"{lobe}-{i:03d}",
                {"kind": "note", "title": f'"{title}"', "related": f'["[[hub-{lobe}]]"]'},
            )
            vecs[f"{lobe}-{i:03d}"] = _unit(centres[s] + 0.3 * _unit(rng.normal(size=DIM)))
    _note(r, "notes", "big-novec", {"kind": "note", "related": '["[[hub-big]]"]'}, "[[big-000]]\n")
    _write_vectors(r, vecs)
    return r


def _build(root):
    d = dashboard.build_data(Vault(root), now=NOW)
    return d, d["brain"]


def test_big_lobes_split_into_named_groups_small_ones_do_not(grouped):
    d, b = _build(grouped)
    ids = b["nodes"]["ids"]
    grp = dict(zip(ids, _arr(b["nodes"]["group"], "u1").tolist(), strict=True))
    assert len(grp) == len(ids)
    big = [i for i in ids if i.startswith("big-") or i == "hub-big"]
    assert all(grp[i] < 3 for i in big)  # 136 embedded pages: round(sqrt(136 / 15)) = 3 groups
    assert all(grp[i] == 255 for i in ids if i not in big)
    assert grp["big-novec"] == grp["hub-big"] < 3  # no vector: its most linked neighbour's
    for s in range(3):  # each sub-topic is one group, named by its words
        assert len({grp[f"big-{i:03d}"] for i in range(s, 135, 3)}) == 1
    gs = b["groups"]
    assert [g["lobe"] for g in gs] == ["hub-big"] * 3
    assert sorted(g["label"] for g in gs) == sorted(", ".join(sorted(w)) for w in WORDS)
    for t, g in enumerate(gs):
        assert g["count"] == sum(v == t for v in grp.values())
        xyz = _arr(b["nodes"]["xyz"], "<f4").reshape(-1, 3)[
            [k for k, i in enumerate(ids) if grp[i] == t]
        ]
        assert np.allclose(g["centre"], xyz.mean(0), atol=1e-3)
    st = json.loads((grouped / brainmap.LAYOUT).read_text(encoding="utf-8"))
    assert "groups" not in st and "group" not in json.dumps(st)  # recomputed, never stored


def test_group_labels_are_plain_words(grouped):
    _, b = _build(grouped)
    for g in b["groups"]:
        assert re.fullmatch(r"\w{3,}(, \w{3,})?", g["label"]), g["label"]
        assert not ({"the", "amp"} & set(g["label"].split(", ")))
    assert brainmap._labels([["<script>x</script> 2024 Ohm's law", "ohm"], ["law"]]) == [
        "ohm, script",
        "law",
    ]


def test_groups_are_deterministic(grouped):
    _, b1 = _build(grouped)
    (grouped / brainmap.LAYOUT).unlink()
    _, b2 = _build(grouped)
    assert b1["nodes"]["group"] == b2["nodes"]["group"] and b1["groups"] == b2["groups"]
    v = _unit(np.random.default_rng(5).normal(size=(200, DIM))).astype(np.float32)
    a = brainmap._kmeans(v, 5, "lobe")
    assert (a == brainmap._kmeans(v, 5, "lobe")).all() and set(a.tolist()) == set(range(5))
    assert (np.diff(np.bincount(a)) <= 0).all()  # numbered largest first


def _csls(b, vecs):
    """Each page's r10 (mean cosine to its CSLS_K nearest embedded pages) and csls(a, c)."""
    ids = b["nodes"]["ids"]
    emb = [r for r in range(len(ids)) if ids[r] in vecs]
    v = np.array([vecs[ids[r]] for r in emb])
    s = v @ v.T
    np.fill_diagonal(s, -np.inf)
    r10 = dict(zip(emb, np.sort(s, 1)[:, ::-1][:, : brainmap.CSLS_K].mean(1).tolist(), strict=True))
    return lambda a, c: 2 * float(vecs[ids[a]] @ vecs[ids[c]]) - r10[a] - r10[c]


def test_similar_fibres_are_mutual_capped_and_by_csls(made):  # noqa: F811
    root, vecs = made
    d, b = _build(root)
    ids, n = b["nodes"]["ids"], len(b["nodes"]["ids"])
    at = {i: k for k, i in enumerate(ids)}
    k = _arr(b["fibres"]["k"], "u1")
    fa, fb = _arr(b["fibres"]["a"], "<u4"), _arr(b["fibres"]["b"], "<u4")
    near = _arr(b["near"]["ids"], "<u2").reshape(n, 8)
    links = {
        (min(a, c), max(a, c))
        for p in d["pages"]
        for c in (at[x] for x in p["links"])
        if (a := at[p["id"]]) != c
    }
    similar = [(int(a), int(c)) for a, c, x in zip(fa, fb, k, strict=True) if x == 1]
    assert similar and not {(min(a, c), max(a, c)) for a, c in similar} & links
    for a, c in similar:  # each among the other's nearest by meaning
        assert c in near[a] and a in near[c]
    auto = [(int(a), int(c)) for a, c, x in zip(fa, fb, k, strict=True) if x]
    assert np.bincount(np.ravel(auto), minlength=n).max() <= brainmap.MAX_AUTO
    csls = _csls(b, vecs)
    got = [csls(a, c) for a, c in auto]  # links first, then the automatic ones, strongest first
    assert (k[: len(k) - len(auto)] == 0).all()
    assert all(x >= y - 1e-4 for x, y in zip(got, got[1:], strict=False))


def test_bridges_cross_lobes_and_never_repeat_a_link(made, monkeypatch):  # noqa: F811
    root, vecs = made
    for i in range(3):  # make the closest pair of two lobes a link: it is never a bridge
        p = root / "notes" / f"p-0-{i:02d}.md"
        p.write_text(p.read_text(encoding="utf-8") + f"[[p-1-{i:02d}]]\n", encoding="utf-8")
    monkeypatch.setattr(brainmap, "BRIDGE_MIN", -1.0)
    monkeypatch.setattr(brainmap, "MAX_AUTO", 10**6)  # every bridge drawn
    d, b = _build(root)
    ids = b["nodes"]["ids"]
    at = {i: k for k, i in enumerate(ids)}
    k = _arr(b["fibres"]["k"], "u1")
    fa, fb = _arr(b["fibres"]["a"], "<u4"), _arr(b["fibres"]["b"], "<u4")
    lobe = _arr(b["nodes"]["lobe"], "<u2")
    ring = {x for x, lb in enumerate(b["lobes"]) if lb["archive"]}
    links = {
        (min(a, c), max(a, c))
        for p in d["pages"]
        for c in (at[x] for x in p["links"])
        if (a := at[p["id"]]) != c
    }
    br = [(int(a), int(c)) for a, c, x in zip(fa, fb, k, strict=True) if x == 2]
    assert 0 < len(br) <= brainmap.N_BRIDGES
    pairs = [tuple(sorted((int(lobe[a]), int(lobe[c])))) for a, c in br]
    assert len(set(pairs)) == len(pairs) and all(x != y for x, y in pairs)
    assert not {x for p in pairs for x in p} & ring
    assert not {(min(a, c), max(a, c)) for a, c in br} & links
    csls = _csls(b, vecs)
    cs = [csls(a, c) for a, c in br]
    assert all(x >= y - 1e-4 for x, y in zip(cs, cs[1:], strict=False))
    emb = [r for r in range(len(ids)) if ids[r] in vecs and lobe[r] not in ring]
    for (x, y), c in zip(pairs, cs, strict=True):  # each is its two lobes' best non-link pair
        best = max(
            csls(a, e)
            for a in emb
            if lobe[a] == x
            for e in emb
            if lobe[e] == y and (min(a, e), max(a, e)) not in links
        )
        assert c == pytest.approx(best, abs=1e-4)
    monkeypatch.setattr(brainmap, "BRIDGE_MIN", 2.0)
    (root / brainmap.LAYOUT).unlink()
    assert 2 not in set(_arr(_build(root)[1]["fibres"]["k"], "u1").tolist())


def _old_room(p, move, h, keys, keep, rounds=brainmap.ROOM_ROUNDS):
    """`_room` as it was before groups (commit ae7975a), for the check below."""
    p = np.array(p, float)
    move = np.asarray(move, np.int64)
    moving = np.zeros(len(p), bool)
    moving[move] = True
    ask = move
    for _ in range(rounds):
        a, b, d = brainmap._pairs(p, h, ask)
        if not len(a):
            break
        asked = np.zeros(len(p), bool)
        asked[ask] = True
        m = moving[b] & ~asked[b]
        a, b, d = np.concatenate([a, b[m]]), np.concatenate([b, a[m]]), np.concatenate([d, -d[m]])
        dist = np.linalg.norm(d, axis=1)
        u = d / np.maximum(dist, 1e-12)[:, None]
        z = np.flatnonzero(dist < 1e-9)
        if len(z):
            u[z] = brainmap._unit(
                np.array([brainmap._u(f"room:{keys[i]}", 3) for i in a[z]])
                - np.array([brainmap._u(f"room:{keys[i]}", 3) for i in b[z]])
            )
        dp = np.zeros_like(p)
        np.add.at(dp, a, ((h - dist) * np.where(moving[b], 0.5, 1.0))[:, None] * u)
        ask = np.unique(a)
        p[ask] = keep(p[ask] + dp[ask], ask)
    return p


def test_room_without_groups_is_unchanged_and_groups_keep_apart():
    rng = np.random.default_rng(7)
    p = rng.random((800, 3))
    p[400:410] = p[0]  # some stacked exactly
    keys = [f"k{i}" for i in range(len(p))]
    clip = lambda q, i: np.clip(q, 0, 1)  # noqa: E731
    for move in (np.arange(300, 800), np.arange(800)):
        assert np.array_equal(
            brainmap._room(p, move, 0.05, keys, clip), _old_room(p, move, 0.05, keys, clip)
        )
    grp = np.where(np.arange(800) % 2 == 0, 0, 1)
    out = brainmap._room(
        p, np.arange(800), 0.04, keys, lambda q, i: q, rounds=60, group=grp, gap=1.5
    )
    d = np.linalg.norm(out[:, None] - out[None], axis=2)
    np.fill_diagonal(d, np.inf)
    apart = grp[:, None] != grp[None]
    assert d[apart].min() > 0.9 * 1.5 * 0.04 and d[~apart].min() > 0.9 * 0.04


def test_groups_only_where_seeds_agree(grouped, monkeypatch):
    rng = np.random.default_rng(3)
    centres = _unit(rng.normal(size=(3, DIM)))
    clear = _unit(np.repeat(centres, 40, 0) + 0.2 * _unit(rng.normal(size=(120, DIM))))
    lab = brainmap._stable(clear.astype(np.float32), 3, "clear")
    assert lab is not None and (lab == brainmap._kmeans(clear.astype(np.float32), 3, "clear")).all()
    fog = _unit(rng.normal(size=(120, DIM))).astype(np.float32)  # no structure: seeds disagree
    assert brainmap._stable(fog, 4, "fog") is None
    monkeypatch.setattr(brainmap, "GROUP_JACCARD", 1.01)  # no group holds: lobes stay whole
    _, b = _build(grouped)
    assert set(_arr(b["nodes"]["group"], "u1").tolist()) == {255} and b["groups"] == []


def test_clear_groups_hold_beside_a_noisy_one():
    """4 clear sub-topics of 40 pages and 60 pages of noise, cut into 6: each clear sub-topic is
    one kept group, whole; most noise pages are left ungrouped (-1) rather than splitting it."""
    rng = np.random.default_rng(0)
    centres = _unit(rng.normal(size=(4, DIM)))
    clear = _unit(np.repeat(centres, 40, 0) + 0.2 * _unit(rng.normal(size=(160, DIM))))
    noise = _unit(rng.normal(size=(60, DIM)))
    lab = brainmap._stable(np.r_[clear, noise].astype(np.float32), 6, "mixed")
    assert lab is not None and lab.max() + 1 == 4
    assert sorted(lab[s * 40] for s in range(4)) == [0, 1, 2, 3]
    assert all((lab[s * 40 : (s + 1) * 40] == lab[s * 40]).all() for s in range(4))
    assert (lab[160:] == -1).mean() > 0.6
    assert (np.diff(np.bincount(lab[lab >= 0])) <= 0).all()  # numbered largest first


def test_a_kept_memo_redoes_only_a_changed_lobes_groups(grouped):
    """The app's home keeps a memo between builds: a page embedded again in the small lobe
    keeps the big lobe's groups as they were, one in the big lobe redoes them, and either way
    the blob is a fresh build's, no page moves and no two discs overlap."""
    memo = {}

    def build(**kw):
        return dashboard.build_data(Vault(grouped), now=NOW, **kw)["brain"]

    first = build(memo=memo)
    ids, vec = semantic.heads(grouped)
    rng = np.random.default_rng(3)
    for page in ("small-003", "big-007"):
        kept = dict(memo["brain"]["groups"])
        moved = _unit(vec[ids.index(page)] + 0.05 * _unit(rng.normal(size=DIM)))
        _write_vectors(grouped, {page: moved})
        b = build(memo=memo)
        now = memo["brain"]["groups"]
        if page.startswith("small"):  # the small lobe has no groups: the big one's are reused
            assert now.keys() == kept.keys() and all(now[k] is kept[k] for k in kept)
        else:
            assert now.keys() != kept.keys() and len(now) == 1
        fresh = build()
        assert json.dumps(b) == json.dumps(fresh)
        assert _xyz(b) == _xyz(first) and _overlaps(b) == 0


def test_the_process_that_read_the_blob_reads_its_memo_back(grouped, monkeypatch):
    """MEMO keeps a build's lobe geometry, groups and nearest pages beside its blob, never a
    private page; the process that read the blob reads it back, so a page embedded again needs
    no geometry, no group run and no full nearest-page search, and its blob is a fresh build's
    byte for byte. A MEMO changed since it was written is not read."""
    _note(
        grouped,
        "notes",
        "secret",
        {"kind": "note", "private": "true", "related": '["[[hub-big]]"]'},
    )
    ids, vec = semantic.heads(grouped)
    _write_vectors(grouped, {"secret": vec[ids.index("big-001")]})

    def build(memo=None):
        return dashboard.build_data(Vault(grouped), now=NOW, memo=memo)["brain"]

    build({})
    path = grouped / brainmap.MEMO
    assert "secret" not in path.read_text(encoding="utf-8")
    calls = []

    def counted(name, real):
        def f(*a, **k):
            calls.append(name)
            return real(*a, **k)

        return f

    for name in ("_geometry", "_groups", "_knn"):
        monkeypatch.setattr(brainmap, name, counted(name, getattr(brainmap, name)))
    rng = np.random.default_rng(5)
    for tamper in (False, True):
        memo = {}
        build(memo)  # a new process's first home: the stored blob
        assert calls == []
        if tamper:  # a colour changed (as a forget's sweep may rewrite a cache): not read
            got = json.loads(path.read_text(encoding="utf-8"))
            got["memo"]["geometry"][7][0] = "#000000"
            path.write_text(json.dumps(got), encoding="utf-8")
        moved = _unit(vec[ids.index("small-003")] + 0.05 * _unit(rng.normal(size=DIM)))
        _write_vectors(grouped, {"small-003": moved})
        b = build(memo)
        assert sorted(set(calls)) == (["_geometry", "_groups", "_knn"] if tamper else [])
        calls.clear()
        assert json.dumps(b) == json.dumps(build())
        calls.clear()
        assert "secret" not in path.read_text(encoding="utf-8")


def _old_bridges(vec, rows, pl, links, n, r10):
    """`_bridges` as it was before 4 Dec (a dense CSLS matrix and reduceat), for the check
    below."""
    x, nr, rr = vec[rows], len(rows), r10[rows].astype(np.float32)
    new = np.r_[True, np.diff(pl[rows]) != 0] if nr else np.zeros(0, bool)
    seg, lab = np.flatnonzero(new), np.cumsum(new) - 1
    ends, ns = np.r_[seg[1:], nr], len(seg)
    at = np.full(n, -1, np.int64)
    at[rows] = np.arange(nr)
    la, lb = at[links[:, 0]], at[links[:, 1]]
    ok = (la >= 0) & (lb >= 0)
    la, lb = np.concatenate([la[ok], lb[ok]]), np.concatenate([lb[ok], la[ok]])
    best, arg = np.full((ns, ns), -np.inf, np.float32), np.zeros((ns, ns), np.int64)
    for s in range(0, nr, 1024):
        m = x[s : s + 1024] @ x.T
        hit = (la >= s) & (la < s + len(m))
        m[la[hit] - s, lb[hit]] = -np.inf
        m = np.where(m >= brainmap.BRIDGE_MIN, 2 * m - rr[s : s + len(m), None] - rr[None], -np.inf)
        top = np.maximum.reduceat(m, seg, axis=1)
        for a in np.unique(lab[s : s + len(m)]).tolist():
            r = np.flatnonzero(lab[s : s + len(m)] == a)
            i = top[r].argmax(0)
            v = top[r[i], np.arange(ns)]
            up = v > best[a]
            best[a, up], arg[a, up] = v[up], s + r[i[up]]
    out = []
    for a, b in zip(*np.nonzero(np.triu(np.isfinite(best), 1)), strict=True):
        r = arg[a, b]
        c = x[seg[b] : ends[b]] @ x[r]
        c = np.where(c >= brainmap.BRIDGE_MIN, 2 * c - rr[r] - rr[seg[b] : ends[b]], -np.inf)
        mine = lb[la == r]
        c[mine[(mine >= seg[b]) & (mine < ends[b])] - seg[b]] = -np.inf
        j = int(np.argmax(c))
        out.append((-float(c[j]), int(rows[r]), int(rows[seg[b] + j])))
    out = sorted(out)[: brainmap.N_BRIDGES]
    return (
        np.array([a for _, a, _ in out], np.int64),
        np.array([b for _, _, b in out], np.int64),
        np.array([-c for c, _, _ in out]),
    )


@pytest.mark.parametrize("seed", range(4))
def test_bridges_match_the_dense_computation(seed, monkeypatch):
    """The sparse `_bridges` gives what the dense one gave, bit for bit: across row blocks, with
    links, pages left out, duplicate pages and equal r10 (equal-score ties) and a BRIDGE_MIN that
    some cosine meets exactly. The near ties are the hard part: a matmul's float32 sums move with
    its shape (seed 2 differs when the sparse cosines are trusted as they come, with OpenBLAS on
    a Ryzen 7)."""
    rng = np.random.default_rng(seed)
    n, k, dim = 2600, 12, 384
    c = rng.normal(size=(6, dim))
    vec = c[rng.integers(0, 6, n)] + 0.35 * rng.normal(size=(n, dim))
    vec = (vec / np.linalg.norm(vec, axis=1, keepdims=True)).astype(np.float32)
    to = rng.integers(0, n, 600)
    vec[to] = vec[rng.integers(0, n, 600)]  # duplicates, half of them a rounding error apart
    vec[to[:300]] += (rng.normal(size=(300, dim)) * 3e-8).astype(np.float32)
    pl = rng.integers(0, k, n)
    r10 = np.round(rng.random(n), 1).astype(np.float32)  # few values: more ties
    rows = np.flatnonzero(rng.random(n) > 0.1)
    rows = rows[np.argsort(pl[rows], kind="stable")]
    m = vec[rows[:1024]] @ vec[rows].T
    monkeypatch.setattr(
        brainmap, "BRIDGE_MIN", float(np.quantile(m[m < 0.999], 0.99, method="lower"))
    )
    links = rng.integers(0, n, (4000, 2))
    want, got = (
        _old_bridges(vec, rows, pl, links, n, r10),
        brainmap._bridges(vec, rows, pl, links, n, r10=r10),
    )
    assert len(want[0]) == brainmap.N_BRIDGES
    for w, g in zip(want, got, strict=True):
        assert w.dtype == g.dtype and w.tobytes() == g.tobytes()
    one = rows[pl[rows] == pl[rows[0]]]  # one lobe, and no rows: no bridges
    for r in (one, rows[:0]):
        assert all(len(a) == 0 for a in brainmap._bridges(vec, r, pl, links, n, r10=r10))
