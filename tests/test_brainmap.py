"""Brain v3 layout (docs/design/brain-v3.md, brain-v2.md): fixture vaults with a fake vector
cache only."""

import base64
import hashlib
import itertools
import json
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st_
from typer.testing import CliRunner

from keepfold import brainmap, dashboard, vecstore
from keepfold.cli import app
from keepfold.dashboard import data as dash_data
from keepfold.events import EventLog
from keepfold.semantic import CACHE
from keepfold.vault import Vault

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
# 12 topic lobes in 4 families of 3 (hub-0..hub-2, hub-3..hub-5, ...): the lobes of a family
# are about the same thing. (Lobes all unrelated to each other are equidistant: no 3D map can
# keep more than four of them apart, so the fixture gives the map some structure.)
LOBES, PER, DIM = 12, 30, 32
CHAT = "Timeline: [[2026-03-01]] · Source: Gemini · Date: 2026-03-05\n"


def _unit(v):
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def _note(root: Path, folder: str, id: str, fields: dict, body: str = "x\n") -> None:
    (root / folder).mkdir(exist_ok=True)
    fm = "".join(f"{k}: {v}\n" for k, v in fields.items())
    (root / folder / f"{id}.md").write_text(f"---\n{fm}---\n{body}", encoding="utf-8")


def _write_vectors(root: Path, vecs: dict) -> None:
    with closing(vecstore.connect(root / CACHE)) as con:
        vecstore.prepare(con, {"model": "fake", "dim": len(next(iter(vecs.values())))})
        # the manifest names the vector, so a changed one replaces the stored row
        vecstore.put(
            con,
            {
                i: (
                    hashlib.md5(np.asarray(v).tobytes()).hexdigest(),
                    True,
                    np.zeros(1, np.int32),
                    np.asarray(v)[None],
                )
                for i, v in vecs.items()
            },
        )


@pytest.fixture
def made(tmp_path):
    """A vault of LOBES topic hubs with PER pages each in 3 sub-topics, 12 unsorted
    chats, 3 journal pages and a private page, plus its vectors."""
    r = tmp_path / "v"
    r.mkdir()
    (r / "catalog.yaml").write_text("schema: 1\ndomains: []\n", encoding="utf-8")
    rng = np.random.default_rng(0)
    family = [_unit(rng.normal(size=DIM)) for _ in range(LOBES // 3)]
    cent = [_unit(family[k // 3] + 0.4 * _unit(rng.normal(size=DIM))) for k in range(LOBES)]
    vecs = {}
    for k in range(LOBES):
        _note(r, "notes", f"hub-{k}", {"kind": "note", "title": f'"Hub {k}"', "tags": "[topic]"})
        vecs[f"hub-{k}"] = cent[k]
        subs = [_unit(cent[k] + 0.6 * _unit(rng.normal(size=DIM))) for _ in range(3)]
        for i in range(PER):
            _note(r, "notes", f"p-{k}-{i:02d}", {"kind": "note", "related": f'["[[hub-{k}]]"]'})
            vecs[f"p-{k}-{i:02d}"] = _unit(subs[i % 3] + 0.25 * _unit(rng.normal(size=DIM)))
    for i in range(12):
        _note(r, "resources", f"chat-{i:02d}", {"kind": "resource"}, CHAT)
        vecs[f"chat-{i:02d}"] = _unit(cent[i % 3] + 0.2 * _unit(rng.normal(size=DIM)))
    for i in range(3):
        _note(r, "journal", f"2026-11-0{i + 1}", {"kind": "journal"})
        vecs[f"2026-11-0{i + 1}"] = _unit(rng.normal(size=DIM))
    _note(r, "notes", "secret", {"kind": "note", "private": "true", "related": '["[[hub-0]]"]'})
    vecs["secret"] = cent[0]
    _write_vectors(r, vecs)
    return r, vecs


def _brain(root: Path, **kw) -> dict:
    return dashboard.build_data(Vault(root), now=NOW, **kw)["brain"]


def _arr(b64: str, dtype: str) -> np.ndarray:
    return np.frombuffer(base64.b64decode(b64), dtype)


def _xyz(brain: dict) -> dict:
    p = _arr(brain["nodes"]["xyz"], "<f4").reshape(-1, 3)
    return dict(zip(brain["nodes"]["ids"], map(tuple, p.tolist()), strict=True))


def test_contract_arrays_and_mesh(made):
    root, _ = made
    d = dashboard.build_data(Vault(root), now=NOW)
    b = d["brain"]
    assert set(b) == {
        "version",
        "legend",
        "nodes",
        "lobes",
        "mesh",
        "fibres",
        "tracts",
        "near",
        "beacons",
        "stats",
        "groups",
    }
    assert b["version"] == 3 and b["legend"].startswith("a colour separates the topics that touch")
    assert "bright fibres = your links; faint fibres = similar meaning" in b["legend"]
    ids = b["nodes"]["ids"]
    n, nl = len(ids), len(b["lobes"])
    assert ids == [p["id"] for p in d["pages"]] and "secret" not in ids  # private: absent
    assert [x["id"] for x in b["lobes"]] == [c["id"] for c in d["clusters"]]
    assert set(b["lobes"][0]) == {
        "id",
        "title",
        "kind",
        "count",
        "anchor",
        "normal",
        "centre",
        "color",
        "slot",
        "archive",
        "area",
    }
    xyz = _arr(b["nodes"]["xyz"], "<f4").reshape(-1, 3)
    assert len(xyz) == n
    lobe = _arr(b["nodes"]["lobe"], "<u2")
    assert len(lobe) == n and lobe.max() < nl
    assert [b["lobes"][x]["id"] for x in lobe] == [p["cluster"] for p in d["pages"]]
    ring = np.array([b["lobes"][x]["archive"] for x in lobe])
    assert brainmap.inside(xyz[~ring]).all() and not brainmap.inside(xyz[ring]).any()
    for x in b["lobes"]:
        if not x["archive"]:
            assert brainmap.inside([x["anchor"], x["centre"]]).all()
    assert len(_arr(b["nodes"]["depth"], "<f4")) == n
    w = _arr(b["nodes"]["weight"], "<f4")
    assert len(w) == n and (w >= 0).all() and (w <= 1).all()
    assert w[ids.index("hub-0")] > np.percentile(w, 90)  # the most linked weigh most
    assert _arr(b["nodes"]["embedded"], "u1").tolist() == [1] * n
    assert _arr(b["nodes"]["group"], "u1").tolist() == [255] * n and b["groups"] == []  # lobes < 60
    near = _arr(b["near"]["ids"], "<u2").reshape(n, 8)
    assert near.max() < n and all(r not in row for r, row in enumerate(near))
    assert b["stats"] == {"embedded": n, "unembedded": 0, "relayout": True, "vectors": True}
    (m,) = b["mesh"]
    assert m["name"] == "brain"
    pos, nrm = (_arr(m[k], "<f4").reshape(-1, 3) for k in ("pos", "nrm"))
    assert nrm.shape == pos.shape and np.isfinite(pos).all() and np.isfinite(nrm).all()
    tri = _arr(m["idx"], "<u4").reshape(-1, 3)
    assert tri.max() < len(pos) and len(tri) <= 40_000
    assert np.abs(brainmap._field(pos.astype(float))).max() < 1e-3  # on the surface
    a, bb, c = pos[tri[:, 0]], pos[tri[:, 1]], pos[tri[:, 2]]
    face = (np.cross(bb - a, c - a) * (nrm[tri[:, 0]] + nrm[tri[:, 1]] + nrm[tri[:, 2]])).sum(1)
    assert (face > 0).mean() > 0.99  # counter-clockwise seen from outside, smooth normals
    ml = _arr(m["lobe"], "<u2")
    assert len(ml) == len(pos) and ((ml < nl) | (ml == 65535)).all() and (ml < nl).mean() > 0.9
    text = json.dumps(b)
    assert "secret" not in text
    for part in (b["nodes"], m, b["fibres"]):
        for v in part.values():
            if isinstance(v, str):
                assert "<" not in v and "://" not in v
    journal = next(x for x in b["lobes"] if x["id"] == "journal")
    assert journal["anchor"][2] < -0.3 and journal["anchor"][1] < -0.1  # in the cerebellum


def test_rebuild_is_byte_identical_and_persisted(made):
    root, _ = made
    first = _brain(root)
    layout = root / brainmap.LAYOUT
    stamp = layout.stat().st_mtime_ns
    second, third = _brain(root), _brain(root)
    assert first["stats"]["relayout"] and not second["stats"]["relayout"]
    assert json.dumps(second) == json.dumps(third)
    assert json.dumps(first | {"stats": None}) == json.dumps(second | {"stats": None})
    assert layout.stat().st_mtime_ns == stamp  # an unchanged layout is not rewritten
    st = json.loads(layout.read_text(encoding="utf-8"))
    assert st["version"] == 3 and st["params_hash"] == brainmap.PARAMS_HASH
    assert st["pages"]["p-0-00"][3] == "hub-0" and "secret" not in st["pages"]


def test_new_page_moves_nothing_and_lands_by_its_neighbour(made):
    root, vecs = made
    before = _xyz(_brain(root))
    _note(root, "notes", "p-0-new", {"kind": "note", "related": '["[[hub-0]]"]'})
    vecs["p-0-new"] = _unit(vecs["p-0-05"] + 0.01)
    _write_vectors(root, vecs)
    b = _brain(root)
    after = _xyz(b)
    assert not b["stats"]["relayout"]
    assert {i: after[i] for i in before} == before
    new = np.array(after["p-0-new"])
    lobe0 = [i for i in before if i.startswith("p-0-")]
    dist = sorted((np.linalg.norm(np.array(before[i]) - new), i) for i in lobe0)
    assert "p-0-05" in [i for _, i in dist[:5]]


def test_added_stamps_only_new_pages_and_keeps_them(made, monkeypatch):
    root, vecs = made
    layout = root / brainmap.LAYOUT
    assert _brain(root)["nodes"]["added"] == {}  # a first layout: nothing is new
    stamps = iter(["2026-11-20T09:00:00.000Z", "2026-11-20T10:00:00.000Z"])
    monkeypatch.setattr(brainmap, "_now", lambda: next(stamps))
    monkeypatch.setattr(brainmap, "_recent", dict)  # the fixed stamps above are kept
    _note(root, "notes", "p-0-new", {"kind": "note", "related": '["[[hub-0]]"]'})
    vecs["p-0-new"] = _unit(vecs["p-0-05"] + 0.01)
    _write_vectors(root, vecs)
    assert _brain(root)["nodes"]["added"] == {"p-0-new": "2026-11-20T09:00:00.000Z"}
    _note(root, "notes", "p-1-new", {"kind": "note", "related": '["[[hub-1]]"]'})
    b = _brain(root)
    assert b["nodes"]["added"] == {
        "p-0-new": "2026-11-20T09:00:00.000Z",
        "p-1-new": "2026-11-20T10:00:00.000Z",
    }
    st = json.loads(layout.read_text(encoding="utf-8"))
    assert st["added"] == b["nodes"]["added"]
    assert _brain(root, relayout=True)["nodes"]["added"] == b["nodes"]["added"]  # survives
    (root / "notes" / "p-1-new.md").unlink()
    assert _brain(root)["nodes"]["added"] == {"p-0-new": "2026-11-20T09:00:00.000Z"}


def test_an_old_layout_has_no_added_stamps(made):
    root, _ = made
    _brain(root)
    layout = root / brainmap.LAYOUT
    st = json.loads(layout.read_text(encoding="utf-8"))
    del st["added"]  # a layout written before the stamps
    layout.write_text(json.dumps(st), encoding="utf-8")
    b = _brain(root)
    assert b["nodes"]["added"] == {} and not b["stats"]["relayout"]
    st["added"] = {"p-0-00": 5, "p-0-01": "2000-01-01T00:00:00.000Z"}  # odd values: ignored
    layout.write_text(json.dumps(st), encoding="utf-8")
    assert _brain(root)["nodes"]["added"] == {}  # too old for the blob
    kept = json.loads(layout.read_text(encoding="utf-8"))["added"]
    assert kept == {"p-0-01": "2000-01-01T00:00:00.000Z"}


def test_related_lobes_lie_together(made):
    """By the 3-D distance between region centres, every lobe's nearest family is its own,
    its region touches a family member's, and a family lies together at under 0.7 of the mean
    distance of all pairs (equal regions packed in a volume: adjacent centres already sit at
    about 0.55 of it, so §7's 0.5 for angles on a surface is out of reach here)."""
    root, _ = made
    lobes = _brain(root)["lobes"]
    c = {x["id"]: np.array(x["centre"]) for x in lobes if x["kind"] == "topic"}
    st = json.loads((root / brainmap.LAYOUT).read_text(encoding="utf-8"))
    at = {x["id"]: k for k, x in enumerate(lobes)}
    adj = brainmap._adjacent(brainmap._regions(st["lobes"], list(at))[1], len(lobes))
    families = [[f"hub-{3 * f + i}" for i in range(3)] for f in range(LOBES // 3)]

    def dist(i, j):
        return np.linalg.norm(c[i] - c[j])

    every = np.mean([dist(a, b) for k, a in enumerate(c) for b in list(c)[k + 1 :]])
    for family in families:
        for i in family:
            near = min(families, key=lambda f: np.mean([dist(i, j) for j in f if j != i]))
            assert near is family
            assert any(adj[at[i], at[j]] for j in family if j != i)
        inside = np.mean(
            [dist(family[0], family[1]), dist(family[0], family[2]), dist(family[1], family[2])]
        )
        assert inside < 0.7 * every


def test_pages_in_a_lobe_keep_their_neighbours(made):
    root, _ = made
    b = _brain(root)
    ids = b["nodes"]["ids"]
    vec, has, ok = brainmap._vectors(root, ids)
    lobe = _arr(b["nodes"]["lobe"], "<u2")
    ring = [k for k, x in enumerate(b["lobes"]) if x["archive"]]
    xyz = _arr(b["nodes"]["xyz"], "<f4").reshape(-1, 3).astype(float)
    assert ok and brainmap.preservation(xyz, vec, has, lobe, skip=ring) >= 0.6


def test_regions_are_round(made):
    """Each region (its share of the volume samples) is a rounded cloud, not a slab: v3's
    fixed sites left cells down to 0.22 smallest-to-largest axis (mean 0.36). (Hubs are no
    longer pulled to the centre: they sit by meaning.)"""
    root, _ = made
    b = _brain(root)
    st = json.loads((root / brainmap.LAYOUT).read_text(encoding="utf-8"))
    _, lab = brainmap._regions(st["lobes"], [x["id"] for x in b["lobes"]])
    p = brainmap._samples()[0]
    ratio = []
    for k, x in enumerate(b["lobes"]):
        if not x["archive"] and (lab == k).sum() >= 50:
            ev = np.linalg.eigvalsh(np.cov(p[lab == k].T))
            ratio.append(np.sqrt(ev[0] / ev[2]))
    assert len(ratio) >= 12 and min(ratio) > 0.33 and np.mean(ratio) > 0.5


def test_unsorted_chats_form_the_ring_with_beacons(made):
    root, _ = made
    b = _brain(root)
    ids = b["nodes"]["ids"]
    k = next(i for i, x in enumerate(b["lobes"]) if x["id"] == "chats")
    assert b["lobes"][k]["archive"] and b["lobes"][k]["area"] == 0
    assert not any(x["archive"] for x in b["lobes"] if x["id"] != "chats")
    xyz = _xyz(b)
    chats = [i for i in ids if i.startswith("chat-")]
    band = np.array([xyz[i] for i in chats])
    off = np.hypot(np.hypot(band[:, 0], band[:, 2]) - brainmap.RING_R, band[:, 1] - brainmap.RING_Y)
    assert (off <= brainmap.RING_W + 0.1).all() and band[:, 1].max() <= brainmap.RING_Y + 0.08
    assert np.ptp(band[:, 1]) > brainmap.RING_W  # a band with depth, not a flat line
    for i in chats:
        beacons = b["beacons"][str(ids.index(i))]
        assert len(beacons) == 3 and k not in beacons
        assert b["lobes"][beacons[0]]["id"] == f"hub-{int(i[-2:]) % 3}"
    assert len(b["beacons"]) == len(chats)
    assert all(t["a"] != k and t["b"] != k for t in b["tracts"])


def test_without_vectors_everything_is_unembedded(made):
    root, _ = made
    (root / CACHE).unlink()
    b = _brain(root)
    n = len(b["nodes"]["ids"])
    assert b["stats"] == {"embedded": 0, "unembedded": n, "relayout": True, "vectors": False}
    assert set(_arr(b["near"]["ids"], "<u2").tolist()) == {65535}
    assert _arr(b["nodes"]["embedded"], "u1").sum() == 0 and not b["beacons"]
    assert np.isfinite(_arr(b["nodes"]["xyz"], "<f4")).all()
    (root / CACHE).write_bytes(b"not a zip file")  # unreadable: the same, and no error
    b2 = _brain(root)
    assert b2["stats"]["vectors"] is False and not b2["stats"]["relayout"]
    assert b2["nodes"] == b["nodes"]
    assert set(_arr(b["fibres"]["k"], "u1").tolist()) <= {0}  # no vectors: links only


def test_links_draw_tracts_between_lobes(made):
    root, _ = made
    for i in range(3):
        p = root / "notes" / f"p-3-{i:02d}.md"
        p.write_text(
            p.read_text(encoding="utf-8") + f"[[p-4-{i:02d}]] [[p-4-1{i}]]\n", encoding="utf-8"
        )
    b = _brain(root)
    k3, k4 = (next(i for i, x in enumerate(b["lobes"]) if x["id"] == h) for h in ("hub-3", "hub-4"))
    (t,) = b["tracts"]
    assert {t["a"], t["b"]} == {k3, k4} and t["n"] == 6 and len(t["p"]) == 4
    assert t["p"][0] == b["lobes"][t["a"]]["anchor"] and t["p"][3] == b["lobes"][t["b"]]["anchor"]


def _touching(root: Path, lobes: list[dict]) -> list[tuple[int, int]]:
    """The touching pairs of tinted lobes, from the stored layout's regions."""
    st = json.loads((root / brainmap.LAYOUT).read_text(encoding="utf-8"))
    _, lab = brainmap._regions(st["lobes"], [x["id"] for x in lobes])
    adj = brainmap._adjacent(lab, len(lobes))
    tinted = [k for k, x in enumerate(lobes) if x["slot"]]
    return [(i, j) for i in tinted for j in tinted if i < j and adj[i, j]]


def _score(lobes, i, j) -> float:
    return brainmap.SLOT_DE[lobes[i]["slot"] - 1][lobes[j]["slot"] - 1]


def test_lobe_colours_come_from_the_8_slots_and_touching_regions_differ(made, capsys):
    root, _ = made
    lobes = _brain(root)["lobes"]
    assert all(len(x["color"]) == 7 and x["color"][0] == "#" for x in lobes)
    tinted = [x for x in lobes if not x["archive"] and x["kind"] in ("topic", "domain", "group")]
    assert tinted and all(
        1 <= x["slot"] <= 8 and x["color"] == brainmap.DARK[x["slot"] - 1] for x in tinted
    )  # the dark hex of its slot: the engine needs no change
    pairs = _touching(root, lobes)
    assert len(pairs) >= len(tinted)  # the check is not vacuous
    scores = [_score(lobes, i, j) for i, j in pairs]
    # no colouring of a 4-clique reaches 6 (the pairs at 6 or more have none): only those may fall
    # short, and each lobe still meets its neighbours at the floor or the clique forces it not to
    adj = {frozenset(p) for p in pairs}
    forced = {
        frozenset(q)
        for c in itertools.combinations(sorted({k for p in pairs for k in p}), 4)
        if all(frozenset(q) in adj for q in itertools.combinations(c, 2))
        for q in itertools.combinations(c, 2)
    }
    short = [(i, j) for (i, j), x in zip(pairs, scores, strict=True) if x < brainmap.SLOT_FLOOR]
    print(
        f"{len(pairs)} touching pairs, {sum(x < 8 for x in scores)} under 8, {len(short)} "
        f"under 6, {len(forced)} pairs in a 4-clique"
    )
    assert all(frozenset(p) in forced for p in short), [
        (lobes[i]["id"], lobes[j]["id"]) for i, j in short
    ]
    chats = next(x for x in lobes if x["id"] == "chats")
    r, g, bb = (int(chats["color"][i : i + 2], 16) for i in (1, 3, 5))
    assert r == g == bb and chats["slot"] == 0  # the archive is grey, with no slot
    st = json.loads((root / brainmap.LAYOUT).read_text(encoding="utf-8"))["lobes"]
    assert {i: e.get("slot", 0) for i, e in st.items() if e["body"] != "ring"} == {
        x["id"]: x["slot"] for x in tinted
    }  # the layout keeps the slots, a ring lobe has none


def test_slots_are_the_same_on_a_rerun_and_kept_in_the_layout(made):
    root, _ = made
    first = [(x["id"], x["slot"], x["color"]) for x in _brain(root)["lobes"]]
    text = (root / brainmap.LAYOUT).read_text(encoding="utf-8")
    assert [(x["id"], x["slot"], x["color"]) for x in _brain(root)["lobes"]] == first
    assert (root / brainmap.LAYOUT).read_text(encoding="utf-8") == text
    # a layout from before the slots: coloured once, then kept (the stored slots win)
    st = json.loads(text)
    for e in st["lobes"].values():
        e.pop("slot", None)
    (root / brainmap.LAYOUT).write_text(
        json.dumps(st, sort_keys=True, separators=(",", ":")), encoding="utf-8"
    )
    assert [(x["id"], x["slot"], x["color"]) for x in _brain(root)["lobes"]] == first
    kept = (root / brainmap.LAYOUT).read_text(encoding="utf-8")
    assert '"slot"' in kept
    assert [(x["id"], x["slot"], x["color"]) for x in _brain(root)["lobes"]] == first
    assert (root / brainmap.LAYOUT).read_text(encoding="utf-8") == kept
    # a stored slot is the lobe's own while it scores at the floor against its neighbours' slots
    lobes = _brain(root)["lobes"]
    pairs = _touching(root, lobes)
    k = next(i for i, x in enumerate(lobes) if x["id"] == "hub-0")
    nb = [j if i == k else i for i, j in pairs if k in (i, j)]
    st = json.loads(kept)
    for want in (s for s in range(1, 9) if s != lobes[k]["slot"]):
        st["lobes"]["hub-0"]["slot"] = want
        (root / brainmap.LAYOUT).write_text(
            json.dumps(st, sort_keys=True, separators=(",", ":")), encoding="utf-8"
        )
        got = next(x for x in _brain(root)["lobes"] if x["id"] == "hub-0")["slot"]
        held = min(SLOT_D[want - 1][lobes[j]["slot"] - 1] for j in nb) >= brainmap.SLOT_FLOOR
        assert got == want or not held, (want, got)


def test_a_new_lobe_moves_no_old_lobe(made):
    root, vecs = made
    lobes0 = _brain(root)["lobes"]
    before = {x["id"]: (x["slot"], x["color"]) for x in lobes0}
    pairs0 = _touching(root, lobes0)
    # a lobe under the floor (a 4-clique forces some) may choose again; the others hold
    sure = {
        lobes0[k]["id"]
        for k in range(len(lobes0))
        if lobes0[k]["slot"]
        and all(_score(lobes0, i, j) >= brainmap.SLOT_FLOOR for i, j in pairs0 if k in (i, j))
    }
    rng = np.random.default_rng(5)
    _note(root, "notes", "hub-new", {"kind": "note", "title": '"Hub new"', "tags": "[topic]"})
    vecs["hub-new"] = _unit(vecs["hub-3"] + 0.5 * _unit(rng.normal(size=DIM)))
    for i in range(6):
        _note(root, "notes", f"p-new-{i}", {"kind": "note", "related": '["[[hub-new]]"]'})
        vecs[f"p-new-{i}"] = _unit(vecs["hub-new"] + 0.3 * _unit(rng.normal(size=DIM)))
    _write_vectors(root, vecs)
    b = _brain(root)
    assert not b["stats"]["relayout"] and "hub-new" in {x["id"] for x in b["lobes"]}
    after = {x["id"]: (x["slot"], x["color"]) for x in b["lobes"]}
    # a lobe that met the floor everywhere holds, unless the new lobe touches it: a pair that
    # the 4-cliques force under the floor frees both lobes to choose again
    lobes1 = b["lobes"]
    new = next(k for k, x in enumerate(lobes1) if x["id"] == "hub-new")
    near_new = {
        lobes1[i if j == new else j]["id"] for i, j in _touching(root, lobes1) if new in (i, j)
    }
    assert {i: after[i] for i in sure - near_new} == {i: before[i] for i in sure - near_new}
    assert after["hub-new"][0] in range(1, 9)


def test_fibres_are_the_links_mutual_nearest_and_bridges(made):
    root, _ = made
    for i in range(3):  # a few cross-lobe links, one of them written twice
        p = root / "notes" / f"p-3-{i:02d}.md"
        p.write_text(
            p.read_text(encoding="utf-8") + f"[[p-4-{i:02d}]] [[p-4-{i:02d}]]\n", encoding="utf-8"
        )
    d = dashboard.build_data(Vault(root), now=NOW)
    b = d["brain"]
    ids = b["nodes"]["ids"]
    n, at = len(ids), {i: k for k, i in enumerate(ids)}
    f = {k: _arr(b["fibres"][k], t) for k, t in (("a", "<u4"), ("b", "<u4"), ("k", "u1"))}
    ctrl = _arr(b["fibres"]["c"], "<f4").reshape(-1, 3)
    m = len(f["k"])
    assert len(f["a"]) == len(f["b"]) == len(ctrl) == m and set(f["k"].tolist()) <= {0, 1, 2}
    assert max(f["a"].max(), f["b"].max()) < n and (f["a"] != f["b"]).all()
    assert np.isfinite(ctrl).all()
    pair = [(min(a, c), max(a, c)) for a, c in zip(f["a"].tolist(), f["b"].tolist(), strict=True)]
    wiki = {
        (min(a, c), max(a, c))
        for p in d["pages"]
        if (a := at[p["id"]]) is not None
        for c in (at[x] for x in p["links"] if x in at)
        if a != c
    }
    linked = [x for x, k in zip(pair, f["k"], strict=True) if k == 0]
    similar = [x for x, k in zip(pair, f["k"], strict=True) if k == 1]
    bridges = [x for x, k in zip(pair, f["k"], strict=True) if k == 2]
    assert len(linked) == len(set(linked)) and set(linked) == wiki
    assert len(similar) == len(set(similar)) and not set(similar) & wiki
    assert not set(bridges) & (wiki | set(similar))
    near = _arr(b["near"]["ids"], "<u2").reshape(n, 8)
    for a, c in zip(f["a"][f["k"] == 1], f["b"][f["k"] == 1], strict=True):  # mutual nearest
        assert c in near[a, : brainmap.N_SIMILAR] and a in near[c, : brainmap.N_SIMILAR]
    xyz = _arr(b["nodes"]["xyz"], "<f4").reshape(-1, 3)
    mid = (xyz[f["a"]] + xyz[f["b"]]) / 2  # a control point bends its fibre, never far
    assert np.linalg.norm(ctrl - mid, axis=1).max() < 1.0


def _spacings(b: dict, root: Path) -> np.ndarray:
    """Each page's region spacing: its region's volume over every page in it (guests too)."""
    st = json.loads((root / brainmap.LAYOUT).read_text(encoding="utf-8"))
    lobes = b["lobes"]
    host = [st["lobes"][x["id"]].get("host", x["id"]) for x in lobes]
    area = {x["id"]: x["area"] for x in lobes if x["area"]}
    count: dict = {}
    for h, x in zip(host, lobes, strict=True):
        count[h] = count.get(h, 0) + x["count"]
    vol = brainmap.SAMPLES * brainmap._samples()[2]
    per = [(area[h] * vol / count[h]) ** (1 / 3) if h in area else np.nan for h in host]
    return np.array(per)[_arr(b["nodes"]["lobe"], "<u2")]


def _nn(xyz: np.ndarray) -> np.ndarray:
    d = np.linalg.norm(xyz[:, None] - xyz[None], axis=2)
    np.fill_diagonal(d, np.inf)
    return d.min(1)


def test_new_hub_and_near_copies_never_stack(made):
    """Gate Q5: a new 40-page topic (a guest lobe) and 40 near-copies of one page, placed
    without a relayout, keep every page at least 0.3 x its region's spacing from any other;
    nothing placed before moves; each copy stays within 3 spacings of its original."""
    root, vecs = made
    before = _xyz(_brain(root))
    rng = np.random.default_rng(7)
    hub = _unit(rng.normal(size=DIM))
    _note(root, "notes", "hub-new", {"kind": "note", "title": '"Hub new"', "tags": "[topic]"})
    vecs["hub-new"] = hub
    for i in range(40):
        _note(root, "notes", f"q-{i:02d}", {"kind": "note", "related": '["[[hub-new]]"]'})
        vecs[f"q-{i:02d}"] = _unit(hub + 0.3 * _unit(rng.normal(size=DIM)))
        _note(root, "notes", f"copy-{i:02d}", {"kind": "note", "related": '["[[hub-0]]"]'})
        vecs[f"copy-{i:02d}"] = _unit(vecs["p-0-05"] + 1e-4 * rng.normal(size=DIM))
    _write_vectors(root, vecs)
    b = _brain(root, auto_relayout=False)
    assert not b["stats"]["relayout"]
    after = _xyz(b)
    assert {i: after[i] for i in before} == before
    st = json.loads((root / brainmap.LAYOUT).read_text(encoding="utf-8"))
    assert "host" in st["lobes"]["hub-new"] and st["room"] == 1  # the new topic is a guest
    ids = b["nodes"]["ids"]
    ring = np.array([b["lobes"][x]["archive"] for x in _arr(b["nodes"]["lobe"], "<u2")])
    xyz = _arr(b["nodes"]["xyz"], "<f4").reshape(-1, 3).astype(float)
    assert brainmap.inside(xyz[~ring]).all()
    sp = _spacings(b, root)
    nn = _nn(xyz[~ring])
    assert np.isfinite(sp[~ring]).all() and (nn >= 0.3 * sp[~ring]).all(), (nn / sp[~ring]).min()
    p05, s05 = xyz[ids.index("p-0-05")], sp[ids.index("p-0-05")]
    for i in range(40):
        assert np.linalg.norm(xyz[ids.index(f"copy-{i:02d}")] - p05) <= 3 * s05


def test_old_pages_do_not_move(made, tmp_path):
    """A stored layout without the "room" mark (written before it) has its stacked pages
    moved once, the same way every time; every other page keeps its stored place."""
    import shutil

    root, _ = made
    _brain(root)
    layout = root / brainmap.LAYOUT
    st = json.loads(layout.read_text(encoding="utf-8"))
    del st["room"]
    stack = [f"p-1-{i:02d}" for i in range(6)]
    for i in stack[1:]:  # five pages on top of p-1-00, as incremental placement left them
        st["pages"][i][:3] = st["pages"][stack[0]][:3]
    layout.write_text(json.dumps(st), encoding="utf-8")
    twin = tmp_path / "twin"
    shutil.copytree(root, twin)
    b = _brain(root)
    assert not b["stats"]["relayout"]
    got = json.loads(layout.read_text(encoding="utf-8"))
    assert got["room"] == 1
    assert {i: v for i, v in got["pages"].items() if i not in stack} == {
        i: v for i, v in st["pages"].items() if i not in stack
    }
    xyz = _xyz(b)
    pts = np.array([xyz[i] for i in stack])
    sp = _spacings(b, root)[b["nodes"]["ids"].index(stack[0])]
    assert _nn(pts).min() >= 0.3 * sp and brainmap.inside(pts).all()
    text = layout.read_text(encoding="utf-8")
    assert _xyz(_brain(root)) == xyz and layout.read_text(encoding="utf-8") == text  # once
    _brain(twin)
    assert (twin / brainmap.LAYOUT).read_text(encoding="utf-8") == text  # deterministic


def _overlaps(b: dict) -> int:
    """Pairs of pages whose discs overlap as drawn: radii as brain3d.js sizes them, each lobe
    TIGHT of the way to its centre (distances here over 1 - TIGHT, as the radii are)."""
    lobe = _arr(b["nodes"]["lobe"], "<u2").astype(np.int64)
    cen = np.array([lb["centre"] for lb in b["lobes"]])[lobe]
    xyz = (
        _arr(b["nodes"]["xyz"], "<f4").reshape(-1, 3).astype(float)
        + brainmap.TIGHT / (1 - brainmap.TIGHT) * cen
    )
    k = _arr(b["fibres"]["k"], "u1")
    ends = np.r_[_arr(b["fibres"]["a"], "<u4")[k == 0], _arr(b["fibres"]["b"], "<u4")[k == 0]]
    rad = brainmap._radii(
        _arr(b["nodes"]["weight"], "<f4"),
        np.bincount(ends.astype(np.int64), minlength=len(xyz)),
        lobe,
    )
    d = np.linalg.norm(xyz[:, None] - xyz[None], axis=2)
    np.fill_diagonal(d, np.inf)
    return int((d < rad[:, None] + rad[None]).sum() // 2)


@pytest.mark.parametrize("px", [1, 2])
def test_no_two_pages_overlap_after_a_layout_or_adds(made, monkeypatch, px):
    """At rest no two pages' drawn discs overlap (hubs included, the ring too): after a full
    layout and after pages added one by one; without the apart pass they would."""
    root, vecs = made
    monkeypatch.setattr(brainmap, "DRAWN_PX", brainmap.DRAWN_PX * px)
    assert _overlaps(_brain(root)) == 0
    for i in range(6):  # near-copies of a page beside a hub, then pages linking the hub
        _note(root, "notes", f"copy-{i}", {"kind": "note", "related": '["[[hub-0]]"]'})
        vecs[f"copy-{i}"] = _unit(vecs["p-0-05"] + 1e-3 * i)
        _write_vectors(root, vecs)
        b = _brain(root, auto_relayout=False)
        assert not b["stats"]["relayout"] and _overlaps(b) == 0
    if px > 1:  # at twice the size, hubs crowd this small vault
        monkeypatch.setattr(brainmap, "_apart_many", lambda p, *a, **k: p)
        assert _overlaps(_brain(root, relayout=True)) > 0


@pytest.mark.perf
def test_placing_20k_points_is_fast():
    """Batch placement (nearest 3 by one block matmul) and room for 20k new points among 5k
    placed ones in a unit cube, under 4 s (1.5-2.1 s measured on a PC loaded to 100 % by other
    work; the push alone 0.6-0.9 s, the rest the 20k x 5k matmul). Afterwards almost no new
    point is within 0.3 spacing of another, and none within 0.2: ROOM_ROUNDS can leave a few
    boxed-in points short of ROOM. (No region here: `keep` leaves points where they are pushed.)"""
    import time

    rng = np.random.default_rng(3)
    old, new = 5_000, 20_000
    s = (1 / (old + new)) ** (1 / 3)
    ov = _unit(rng.normal(size=(old, DIM))).astype(np.float32)
    nv = _unit(ov[rng.integers(0, old, new)] + 0.05 * rng.normal(size=(new, DIM)))
    nv = nv.astype(np.float32)
    p = np.concatenate([rng.random((old, 3)), np.zeros((new, 3))])
    keys = [f"p{i}" for i in range(old + new)]
    t = time.perf_counter()
    best, sims = brainmap._top(nv, ov, 3)
    w = np.exp(50 * (sims - sims[:, :1]))
    p[old:] = (w[..., None] * p[best]).sum(1) / w.sum(1, keepdims=True)
    out = brainmap._room(p, np.arange(old, old + new), brainmap.ROOM * s, keys, lambda q, i: q)
    took = time.perf_counter() - t
    assert (out[:old] == p[:old]).all()
    fresh = np.arange(old, old + new)  # the old points are random: some lie close together
    assert len(np.unique(brainmap._pairs(out, 0.3 * s, fresh)[0])) <= new // 1000
    assert not len(brainmap._pairs(out, 0.2 * s, fresh)[0])
    assert took < 4, took


def test_a_cold_start_reads_the_stored_blob_while_nothing_changed(made, monkeypatch):
    """A build with a memo (the app's home) stores its blob under a digest of what it was built
    from; the next process's first build reads it back, a fresh build's blob byte for byte,
    without laying anything out; a changed vector or constant builds again. Nothing moves
    and no two discs overlap."""
    root, vecs = made
    first = _brain(root, memo={})
    blob = root / brainmap.BLOB
    key = json.loads(blob.read_text(encoding="utf-8"))["key"]
    fresh = _brain(root)  # no memo: built, the stored blob neither read nor written

    def boom(*a, **k):
        raise AssertionError("laid out again")

    with monkeypatch.context() as m:
        m.setattr(brainmap, "_geometry", boom)
        m.setattr(brainmap, "_near", boom)
        got = _brain(root, memo={})
    assert json.dumps(got) == json.dumps(fresh) and not got["stats"]["relayout"]
    assert _xyz(got) == _xyz(first) and _overlaps(got) == 0
    vecs["p-0-01"] = _unit(vecs["p-0-01"] + 0.1)
    _write_vectors(root, vecs)
    again = _brain(root, memo={})
    assert json.dumps(again) == json.dumps(_brain(root)) and _overlaps(again) == 0
    assert json.loads(blob.read_text(encoding="utf-8"))["key"] != key
    key = json.loads(blob.read_text(encoding="utf-8"))["key"]
    monkeypatch.setattr(brainmap, "N_BRIDGES", 1)
    _brain(root, memo={})
    assert json.loads(blob.read_text(encoding="utf-8"))["key"] != key


def test_cli_relayout(made, monkeypatch):
    root, _ = made
    monkeypatch.delenv("KEEPFOLD_VAULT", raising=False)
    v, now = Vault(root), datetime.now(UTC)
    assert dashboard.build(v, now=now)["brain"]["stats"]["relayout"] is True  # the first lays out
    plain = dashboard.build(v, now=now)["brain"]
    assert plain["stats"]["relayout"] is False
    seen, real = [], dashboard.build_data

    def build_data(*a, **k):
        out = real(*a, **k)
        seen.append(out["brain"])
        return out

    monkeypatch.setattr(dash_data, "build_data", build_data)
    for flags in ((), ("--relayout",)):  # only --relayout builds the brain
        r = CliRunner().invoke(app, ["dashboard", "--no-open", "--vault", str(root), *flags])
        assert r.exit_code == 0, r.output
    assert len(seen) == 1
    assert seen[0]["stats"]["relayout"] is True and seen[0]["nodes"] == plain["nodes"]


# ---- G1: a page's true birth day ------------------------------------------------------------


def _born(blob: dict) -> dict:
    """page id -> its `born` day as an ISO date (the blob counts days from 2000-01-01 as 1)."""
    days = np.frombuffer(base64.b64decode(blob["nodes"]["born"]), "<u2").tolist()
    return {
        i: (date(2000, 1, 1) + timedelta(days=d - 1)).isoformat()
        for i, d in zip(blob["nodes"]["ids"], days, strict=True)
    }


def _touch(root: Path, page: str, when: datetime) -> None:
    EventLog(Vault(root)).append(
        session="cli",
        kind="log",
        source="external",
        now=when,
        fields={"payload": {"kind": "touch", "ids": [page]}},
    )


def test_born_is_the_earliest_day_not_the_files(made):
    root, _ = made
    _note(root, "notes", "by-event", {"kind": "note"})  # rewritten today, first named last year
    _note(root, "notes", "by-date", {"kind": "note", "date": "2025-06-02"})
    _note(root, "notes", "plain", {"kind": "note"})
    _touch(root, "by-event", datetime(2025, 3, 10, 12, tzinfo=UTC))
    _touch(root, "by-event", datetime(2025, 9, 1, 12, tzinfo=UTC))  # only the first counts
    data = dashboard.build_data(Vault(root), now=NOW)
    born = _born(data["brain"])
    row = {p["id"]: p for p in data["pages"]}
    assert row["by-event"]["updated"] > "2026" and born["by-event"] == "2025-03-10"
    assert born["by-date"] == "2025-06-02"
    assert born["plain"] == row["plain"]["updated"]  # nothing older to go by: its file's day
    assert born["chat-00"] == "2026-03-05"  # a chat's start, from its Timeline line


def test_born_is_stamped_once_in_the_layout_and_never_in_a_note(made):
    root, _ = made
    _note(root, "notes", "reborn", {"kind": "note"})
    _touch(root, "reborn", datetime(2025, 3, 10, 12, tzinfo=UTC))
    notes = {f: f.read_bytes() for f in root.glob("*/*.md")}
    first = _born(_brain(root))
    st = json.loads((root / brainmap.LAYOUT).read_text(encoding="utf-8"))
    assert set(st["born"]) == set(first) and first["reborn"] == "2025-03-10"
    assert {f: f.read_bytes() for f in root.glob("*/*.md")} == notes  # no note gained a field
    # a rewrite, a later event, a new date and a relayout all leave it
    _note(root, "notes", "reborn", {"kind": "note", "date": "2026-11-01"}, "rewritten\n")
    _touch(root, "reborn", datetime(2026, 11, 10, 12, tzinfo=UTC))
    assert _born(_brain(root))["reborn"] == "2025-03-10"
    assert _born(_brain(root, relayout=True)) == first
    # an old layout without `born` is stamped in place, with no relayout
    st = json.loads((root / brainmap.LAYOUT).read_text(encoding="utf-8"))
    del st["born"]
    (root / brainmap.LAYOUT).write_text(json.dumps(st), encoding="utf-8")
    b = _brain(root)
    assert not b["stats"]["relayout"] and _born(b)["reborn"] == "2025-03-10"


def test_a_neutral_grey_ends_even_when_every_darker_shade_is_taken():  # `_shade`: ring, archive
    # The old loop made a clashing lobe a shade darker until it was unique. A grey lobe darkens
    # to black, which never becomes unique, so with that many grey lobes the build never ended.
    taken = [brainmap._hex(light / 100, 0, 0) for light in range(-110, 80)]
    assert brainmap._shade(0.70, 0, 0, taken) in taken  # it ends; a repeat beats a hang
    assert brainmap._shade(0.70, 0, 0, []) == brainmap._hex(0.70, 0, 0)  # no clash: unchanged
    assert brainmap._shade(0.70, 0, 0, [brainmap._hex(0.70, 0, 0)]) == brainmap._hex(0.67, 0, 0)


# ---- the slots: properties over random planar-ish touch graphs ------------------------------

SLOT_D = np.array(brainmap.SLOT_DE, float)


def test_slot_table_and_palettes():
    assert SLOT_D.shape == (8, 8) and (SLOT_D == SLOT_D.T).all() and not np.diag(SLOT_D).any()
    assert len(brainmap.LIGHT) == len(brainmap.DARK) == 8
    for hexes in (brainmap.LIGHT, brainmap.DARK):
        assert len(set(hexes)) == 8 and all(len(h) == 7 and int(h[1:], 16) >= 0 for h in hexes)
    assert int((np.triu(SLOT_D, 1) >= 8).sum()) == 16  # the 16 pairs the spec counts


def _min_score(adj, slot) -> float:
    return min(
        (SLOT_D[slot[i], slot[j]] for i in slot for j in slot if i < j and adj[i, j]),
        default=np.inf,
    )


@st_.composite
def touch_graphs(draw, goal=None):
    """Up to 60 points on a plane, each joined to its 3 nearest where their planted slots are
    `goal` apart (so a colouring at `goal` exists, and the graph has no 4-clique); the order is
    a random permutation, as an angle order is."""
    n = draw(st_.integers(1, 60))
    goal = goal or draw(st_.sampled_from([6, 8]))
    pts = np.array(
        draw(
            st_.lists(
                st_.tuples(st_.floats(0, 1), st_.floats(0, 1)), min_size=n, max_size=n, unique=True
            )
        )
    )
    planted = draw(st_.lists(st_.integers(0, 7), min_size=n, max_size=n))
    adj = np.zeros((n, n), bool)
    d = ((pts[:, None] - pts[None]) ** 2).sum(-1) + np.eye(n) * 9
    for i in range(n):
        for j in np.argsort(d[i], kind="stable")[:3].tolist():
            if SLOT_D[planted[i], planted[j]] >= goal:
                adj[i, j] = adj[j, i] = True
    return adj, draw(st_.permutations(range(n))), goal


@given(touch_graphs())
@settings(max_examples=60, deadline=None)
def test_slots_hold_the_floor_when_one_colouring_does(g):
    adj, order, goal = g
    slot = brainmap._slots(adj, list(order), {})
    assert set(slot) == set(order) and all(0 <= s < 8 for s in slot.values())
    assert _min_score(adj, slot) >= goal


# saved Hypothesis counterexamples: 45 lobes, 10-11 of them touching, a goal-8 colouring exists;
# the DSatur search spent the whole SLOT_BUDGET at the goal and fell back to 6.9
_PLANTED = (
    [
        (7, 22),
        (7, 25),
        (7, 29),
        (11, 14),
        (11, 22),
        (11, 28),
        (11, 29),
        (11, 35),
        (11, 39),
        (14, 35),
        (22, 26),
        (25, 26),
        (26, 28),
        (26, 39),
    ],
    [
        (6, 7),
        (6, 30),
        (7, 22),
        (7, 29),
        (11, 14),
        (11, 22),
        (11, 28),
        (11, 29),
        (11, 35),
        (11, 39),
        (14, 35),
        (22, 26),
        (22, 30),
        (26, 28),
        (26, 39),
        (29, 30),
    ],
)
_PLANTED_ORDER = [
    28,
    21,
    42,
    18,
    22,
    19,
    31,
    39,
    3,
    30,
    5,
    40,
    14,
    8,
    38,
    9,
    26,
    11,
    2,
    34,
    33,
    16,
    25,
    35,
    36,
    43,
    27,
    6,
    23,
    1,
    29,
    15,
    24,
    4,
    0,
    41,
    32,
    10,
    37,
    17,
    44,
    7,
    13,
    20,
    12,
]


@pytest.mark.parametrize("edges", _PLANTED)
def test_slots_find_a_planted_goal_colouring_within_budget(edges):
    adj = np.zeros((45, 45), bool)
    for i, j in edges:
        adj[i, j] = adj[j, i] = True
    slot = brainmap._slots(adj, list(_PLANTED_ORDER), {})
    assert _min_score(adj, slot) >= 8


@given(touch_graphs(goal=6), st_.data())
@settings(max_examples=60, deadline=None)
def test_a_new_lobe_moves_no_old_slot_when_it_can_reach_the_floor(g, data):
    adj, order, _ = g
    n = len(order)
    old = brainmap._slots(adj, list(order), {})
    near = data.draw(st_.sets(st_.integers(0, n - 1), max_size=3))
    big = np.zeros((n + 1, n + 1), bool)
    big[:n, :n] = adj
    for j in near:
        big[n, j] = big[j, n] = True
    at = data.draw(st_.integers(0, n))
    new = brainmap._slots(big, [*order[:at], n, *order[at:]], old)
    if any(all(SLOT_D[s, old[j]] >= 6 for j in near) for s in range(8)):
        assert {k: new[k] for k in old} == old
        assert _min_score(big, new) >= 6
    assert set(new) == {*old, n}


@given(touch_graphs(goal=6))
@settings(max_examples=40, deadline=None)
def test_slots_are_deterministic_and_a_stored_colouring_holds(g):
    adj, order, _ = g
    slot = brainmap._slots(adj, list(order), {})
    assert brainmap._slots(adj, list(order), {}) == slot
    assert brainmap._slots(adj, list(order), dict(slot)) == slot  # kept while at the floor


@pytest.mark.parametrize("n, p, seed", [(20, 0.5, 3), (30, 0.3, 1), (40, 0.5, 0)])
def test_a_dense_map_is_a_fixed_point_of_its_own_stored_slots(n, p, seed):
    """R58: at 50k pages (60 lobes, 286 touching pairs) the restart's layout differed from the
    stored one: the greedy rounds moved lobes of a stored colouring and made the map worse, and
    the next rebuild moved them back. A colouring read back from the layout must come back."""
    a = np.triu(np.random.default_rng(seed).random((n, n)) < p, 1)
    adj, order = a | a.T, list(range(n))
    slot = brainmap._slots(adj, order, {})
    assert brainmap._slots(adj, order, dict(slot)) == slot


def test_slots_with_a_4_clique_still_colour_every_lobe_and_spread_the_worst():
    adj = ~np.eye(5, dtype=bool)  # K5: no colouring reaches 6; the pass takes the best it finds
    slot = brainmap._slots(adj, list(range(5)), {})
    assert len(set(slot.values())) == 5
    assert brainmap._slots(adj, [], {}) == {}


def test_slots_survive_a_full_relayout_and_a_params_change(made, monkeypatch):
    root, _ = made
    first = {x["id"]: x["slot"] for x in _brain(root)["lobes"]}
    assert any(first.values())
    seen = []
    real = brainmap._slots

    def spy(adj, order, stored, *a, **k):
        seen.append(dict(stored))
        return real(adj, order, stored, *a, **k)

    monkeypatch.setattr(brainmap, "_slots", spy)
    # a full relayout: the slots are read from the old layout by lobe id and handed to `_slots`
    assert _brain(root, relayout=True)["stats"]["relayout"] is True
    assert len(seen[-1]) == sum(1 for v in first.values() if v)
    assert {x["id"]: x["slot"] for x in _brain(root)["lobes"]} == first
    # a layout from other parameters is read as none, and laid out again: the same
    path = root / brainmap.LAYOUT
    st = json.loads(path.read_text(encoding="utf-8"))
    st["params_hash"] = "0" * 16
    path.write_text(json.dumps(st, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    seen.clear()
    b = _brain(root)
    assert b["stats"]["relayout"] is True and len(seen[-1]) > 0
    assert {x["id"]: x["slot"] for x in b["lobes"]} == first
    assert json.loads(path.read_text(encoding="utf-8"))["params_hash"] == brainmap.PARAMS_HASH


def test_the_fixture_colouring_is_the_best_the_worst_pair_allows(made):
    """The worst touching pair is as far apart as any colouring of this map can make it (3.9; no
    one reaches 4.4), and with it fewest pairs under 6. Colourings with 5 pairs under 6 exist
    (worked out by search) but put two touching lobes at 2.5 or less."""
    root, _ = made
    lobes = _brain(root)["lobes"]
    scores = [_score(lobes, i, j) for i, j in _touching(root, lobes)]
    assert min(scores) >= 3.9 and sum(x < brainmap.SLOT_FLOOR for x in scores) <= 9


def _value(adj, slot):
    d = [SLOT_D[slot[i], slot[j]] for i in slot for j in slot if i < j and adj[i, j]]
    return min(d, default=np.inf), sum(x < brainmap.SLOT_FLOOR for x in d)


@st_.composite
def any_touch_graphs(draw):
    """Up to 60 points, each joined to its 3 nearest: dense enough for 4-cliques."""
    n = draw(st_.integers(1, 60))
    pts = np.array(
        draw(
            st_.lists(
                st_.tuples(st_.floats(0, 1), st_.floats(0, 1)), min_size=n, max_size=n, unique=True
            )
        )
    )
    adj = np.zeros((n, n), bool)
    d = ((pts[:, None] - pts[None]) ** 2).sum(-1) + np.eye(n) * 9
    for i in range(n):
        for j in np.argsort(d[i], kind="stable")[:4].tolist():
            adj[i, j] = adj[j, i] = True
    return adj, draw(st_.permutations(range(n)))


@given(any_touch_graphs())
@settings(max_examples=60, deadline=None)
def test_the_improvement_pass_never_lowers_the_worst_pair(g):
    adj, order = g
    greedy = brainmap._slots(adj, list(order), {}, improve=False)
    better = brainmap._slots(adj, list(order), {})
    (m0, c0), (m1, c1) = _value(adj, greedy), _value(adj, better)
    assert m1 >= m0  # the worst pair never gets worse
    assert m1 > m0 or c1 <= c0  # at the same worst pair, no more pairs under the floor
    # a stored colouring at the floor is kept as it is
    assert _min_score(adj, better) < 6 or brainmap._slots(adj, list(order), better) == better
