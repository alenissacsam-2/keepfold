"""Brain groups, mutual similar fibres and bridges (brainmap.py): a fixture vault with a fake
vector cache only."""

import json
import re

import numpy as np
import pytest
from test_brainmap import NOW, _arr, _note, _unit, _write_vectors, made  # noqa: F401  (fixture)

from keepfold import brainmap, dashboard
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
        _note(r, "notes", f"hub-{lobe}",
              {"kind": "note", "title": f'"Hub {lobe}"', "tags": "[topic]"})
        vecs[f"hub-{lobe}"] = cent
        centres = [_unit(cent + 0.8 * _unit(rng.normal(size=DIM))) for _ in range(subs)]
        for i in range(45 * subs if subs > 1 else 20):
            s = i % subs
            title = f"{WORDS[s][0].title()} {WORDS[s][1]} {i} <b>&amp;</b> the"
            _note(r, "notes", f"{lobe}-{i:03d}", {"kind": "note", "title": f'"{title}"',
                                                  "related": f'["[[hub-{lobe}]]"]'})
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
        xyz = _arr(b["nodes"]["xyz"], "<f4").reshape(-1, 3)[[k for k, i in enumerate(ids)
                                                             if grp[i] == t]]
        assert np.allclose(g["centre"], xyz.mean(0), atol=1e-3)
    st = json.loads((grouped / brainmap.LAYOUT).read_text(encoding="utf-8"))
    assert "groups" not in st and "group" not in json.dumps(st)  # recomputed, never stored


def test_group_labels_are_plain_words(grouped):
    _, b = _build(grouped)
    for g in b["groups"]:
        assert re.fullmatch(r"\w{3,}(, \w{3,})?", g["label"]), g["label"]
        assert not ({"the", "amp"} & set(g["label"].split(", ")))
    assert brainmap._labels([["<script>x</script> 2024 Ohm's law", "ohm"], ["law"]]) == \
        ["ohm, script", "law"]


def test_groups_are_deterministic(grouped):
    _, b1 = _build(grouped)
    (grouped / brainmap.LAYOUT).unlink()
    _, b2 = _build(grouped)
    assert b1["nodes"]["group"] == b2["nodes"]["group"] and b1["groups"] == b2["groups"]
    v = _unit(np.random.default_rng(5).normal(size=(200, DIM))).astype(np.float32)
    a = brainmap._kmeans(v, 5, "lobe")
    assert (a == brainmap._kmeans(v, 5, "lobe")).all() and set(a.tolist()) == set(range(5))
    assert (np.diff(np.bincount(a)) <= 0).all()  # numbered largest first


def test_similar_fibres_are_mutual_and_strong(made):  # noqa: F811
    root, vecs = made
    d, b = _build(root)
    ids, n = b["nodes"]["ids"], len(b["nodes"]["ids"])
    at = {i: k for k, i in enumerate(ids)}
    k = _arr(b["fibres"]["k"], "u1")
    fa, fb = _arr(b["fibres"]["a"], "<u4"), _arr(b["fibres"]["b"], "<u4")
    near = _arr(b["near"]["ids"], "<u2").reshape(n, 8)[:, :brainmap.N_SIMILAR]
    links = {(min(a, c), max(a, c)) for p in d["pages"] for c in (at[x] for x in p["links"])
             if (a := at[p["id"]]) != c}
    mutual = {(a, c) for a in range(n) for c in near[a].tolist()
              if a < c < n and a in near[c] and (a, c) not in links}
    cos = {p: float(vecs[ids[p[0]]] @ vecs[ids[p[1]]]) for p in mutual}
    cut = np.quantile(list(cos.values()), brainmap.SIMILAR_Q)
    similar = {(min(a, c), max(a, c)) for a, c, x in zip(fa, fb, k, strict=True) if x == 1}
    assert similar == {p for p, c in cos.items() if c >= cut - 1e-6}


def test_bridges_cross_lobes_and_never_repeat_a_link(made, monkeypatch):  # noqa: F811
    root, vecs = made
    for i in range(3):  # make the closest pair of two lobes a link: it is never a bridge
        p = root / "notes" / f"p-0-{i:02d}.md"
        p.write_text(p.read_text(encoding="utf-8") + f"[[p-1-{i:02d}]]\n", encoding="utf-8")
    monkeypatch.setattr(brainmap, "BRIDGE_MIN", -1.0)
    d, b = _build(root)
    ids = b["nodes"]["ids"]
    at = {i: k for k, i in enumerate(ids)}
    k = _arr(b["fibres"]["k"], "u1")
    fa, fb = _arr(b["fibres"]["a"], "<u4"), _arr(b["fibres"]["b"], "<u4")
    lobe = _arr(b["nodes"]["lobe"], "<u2")
    ring = {x for x, lb in enumerate(b["lobes"]) if lb["archive"]}
    links = {(min(a, c), max(a, c)) for p in d["pages"] for c in (at[x] for x in p["links"])
             if (a := at[p["id"]]) != c}
    br = [(int(a), int(c)) for a, c, x in zip(fa, fb, k, strict=True) if x == 2]
    assert 0 < len(br) <= brainmap.N_BRIDGES
    pairs = [tuple(sorted((int(lobe[a]), int(lobe[c])))) for a, c in br]
    assert len(set(pairs)) == len(pairs) and all(x != y for x, y in pairs)
    assert not {x for p in pairs for x in p} & ring
    assert not {(min(a, c), max(a, c)) for a, c in br} & links
    cs = [float(vecs[ids[a]] @ vecs[ids[c]]) for a, c in br]
    assert cs == sorted(cs, reverse=True)
    emb = [r for r in range(len(ids)) if ids[r] in vecs and lobe[r] not in ring]
    for (x, y), c in zip(pairs, cs, strict=True):  # each is its two lobes' closest non-link pair
        best = max(float(vecs[ids[a]] @ vecs[ids[e]]) for a in emb if lobe[a] == x
                   for e in emb if lobe[e] == y and (min(a, e), max(a, e)) not in links)
        assert c == pytest.approx(best, abs=1e-5)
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
            u[z] = brainmap._unit(np.array([brainmap._u(f"room:{keys[i]}", 3) for i in a[z]])
                                  - np.array([brainmap._u(f"room:{keys[i]}", 3) for i in b[z]]))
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
        assert np.array_equal(brainmap._room(p, move, 0.05, keys, clip),
                              _old_room(p, move, 0.05, keys, clip))
    grp = np.where(np.arange(800) % 2 == 0, 0, 1)
    out = brainmap._room(p, np.arange(800), 0.04, keys, lambda q, i: q, 60, grp, 1.5)
    d = np.linalg.norm(out[:, None] - out[None], axis=2)
    np.fill_diagonal(d, np.inf)
    apart = grp[:, None] != grp[None]
    assert d[apart].min() > 0.9 * 1.5 * 0.04 and d[~apart].min() > 0.9 * 0.04
