# ruff: noqa: E501
"""The night look's pure rules in brain3d.js, run under node: the presets and the saved-style fallback, the crisp dust
(seeded, with real gaps), the tier budgets and the orbit motes' count a page. Skipped without node."""

import json
import shutil
import subprocess

import pytest

from keepfold import dashboard

BRAIN_JS = dashboard.ASSETS / "brain3d.js"

PRELUDE = r"""
globalThis.window = globalThis;
require(process.argv[2]);
const B = window.KeepfoldBrain;
"""


def run(body: str, tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("needs node")
    script = tmp_path / "h.cjs"
    script.write_text(PRELUDE + body, encoding="utf-8")
    r = subprocess.run(
        [node, str(script), str(BRAIN_JS)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_night_is_the_default_and_every_older_preset_still_resolves(tmp_path):
    o = run(
        r"""
const ids = B.PRESETS.map((p) => p.id), keys = B.STYLE_SCHEMA.map((s) => s.key);
const complete = B.PRESETS.every((p) => keys.every((k) => k in p.style));
console.log(JSON.stringify({
  ids, first: ids.slice(0, 2), labels: B.PRESETS.slice(0, 2).map((p) => p.label),
  def: B.DEFAULT_STYLE, night: B.PRESETS[0].style, dusk: B.PRESETS[1].style,
  complete, marks: B.PRESETS.map((p) => [p.id, p.style.marks, p.style.haze]),
  frozen: Object.isFrozen(B.PRESETS[0]),
}));
""",
        tmp_path,
    )
    assert o["first"] == ["night", "dusk"] and o["labels"] == ["Night", "Dusk"]
    assert o["def"] == o["night"]  # Night is what a fresh vault shows
    for old in (
        "tractogram2",
        "nebula2t",
        "tractogram",
        "nebula2s",
        "golgi",
        "challenger1",
        "nebula",
        "challenger2",
        "atlas",
        "connectome",
        "ember",
        "v3",
    ):
        assert old in o["ids"], old
    assert len(o["ids"]) == 14 and o["complete"] and o["frozen"]
    # only Night and Dusk draw squares and a haze; the older looks keep dots and no haze
    for pid, marks, haze in o["marks"]:
        assert (marks, haze) == (
            ("square", "warm")
            if pid == "night"
            else ("square", "violet")
            if pid == "dusk"
            else ("dot", "off")
        ), pid
    assert (
        o["night"]["saturation"] == 0.15
        and o["night"]["background"] == "black"
        and o["night"]["spinSpeed"] == 0.1
    )


def test_a_saved_style_with_unknown_or_missing_keys_falls_back_to_the_preset(tmp_path):
    o = run(
        r"""
const D = B.DEFAULT_STYLE, m = B.mergeStyle;
const old = B.PRESETS.find((p) => p.id === 'golgi').style;
const noNew = Object.assign({}, old); delete noNew.marks; delete noNew.haze;  // saved before the night look
console.log(JSON.stringify({
  none: m(D, null), empty: m(D, {}), unknown: m(D, { flavour: 'mint', marks: 'star', haze: 'pink', saturation: 'x' }),
  clamped: m(D, { saturation: -4, spinSpeed: 9 }), keys: m(D, { marks: 'dot', haze: 'violet' }),
  legacy: m(D, noNew), D, golgi: old,
}));
""",
        tmp_path,
    )
    d = o["D"]
    assert o["none"] == d and o["empty"] == d
    # a value that is not an option (or not a number) is ignored: the preset's own stays
    assert o["unknown"] == d and "flavour" not in o["unknown"]
    assert o["clamped"]["saturation"] == 0 and o["clamped"]["spinSpeed"] == 0.3
    assert o["keys"]["marks"] == "dot" and o["keys"]["haze"] == "violet"
    # a style saved before marks and haze existed fills them from the preset it merges onto
    assert o["legacy"]["marks"] == d["marks"] and o["legacy"]["haze"] == d["haze"]
    assert o["legacy"]["shell"] == o["golgi"]["shell"]


# a UV sphere of unit radius with outward normals: enough surface for the dust to land on
SPHERE = r"""
const mk = (nu, nv) => {
  const pos = [], idx = [];
  for (let j = 0; j <= nv; j++) for (let i = 0; i <= nu; i++) {
    const th = Math.PI * j / nv, ph = 2 * Math.PI * i / nu;
    pos.push(Math.sin(th) * Math.cos(ph), Math.cos(th), Math.sin(th) * Math.sin(ph));
  }
  for (let j = 0; j < nv; j++) for (let i = 0; i < nu; i++) {
    const a = j * (nu + 1) + i, b = a + nu + 1;
    idx.push(a, b, a + 1, a + 1, b, b + 1);
  }
  return [{ pos: new Float32Array(pos), nrm: new Float32Array(pos), idx: new Uint32Array(idx) }];
};
const sphere = mk(48, 32), box = { lo: [-1, -1, -1], hi: [1, 1, 1] };
const pts = (d) => { const o = []; for (let i = 0; i < d.length; i += 7) o.push([d[i], d[i + 1], d[i + 2]]); return o; };
"""


def test_the_gyri_dust_is_seeded_and_leaves_real_gaps(tmp_path):
    o = run(
        SPHERE
        + r"""
const a = B.dustOf(sphere, 4000, true), b = B.dustOf(sphere, 4000, true), plain = B.dustOf(sphere, 4000, false);
const same = a.length === b.length && a.every((v, i) => v === b[i]);
const G = B.GYRI, cere = (p) => (p[1] - box.lo[1]) / 2 < G.stemY || ((p[1] - box.lo[1]) / 2 < G.cbY && (p[2] - box.lo[2]) / 2 < G.cbZ);
const cortex = pts(a).filter((p) => !cere(p));
// the field at every kept point of the cortex is at the threshold or above (float32 rounding aside)
const low = cortex.filter((p) => G.field(p[0], p[1], p[2], box) < G.thr - 0.03).length;
// the share of a plain (uniform) sample that the field would have rejected: the gaps
const plainCortex = pts(plain).filter((p) => !cere(p));
const rejected = plainCortex.filter((p) => G.field(p[0], p[1], p[2], box) < G.thr).length / plainCortex.length;
// a gap is real: the kept points leave the cells of a coarse grid empty where the plain sample fills them
const cells = (ps) => new Set(ps.map((p) => Math.floor(p[0] * 12) + ',' + Math.floor(p[1] * 12) + ',' + Math.floor(p[2] * 12))).size;
console.log(JSON.stringify({ same, n: a.length / 7, plainN: plain.length / 7, low, rejected, kept: cortex.length, cellsGyri: cells(cortex), cellsPlain: cells(plainCortex), thr: G.thr }));
""",
        tmp_path,
    )
    assert o["same"] and o["n"] == 4000 and o["plainN"] == 4000  # the same seed, the same dust
    assert o["low"] == 0  # no point sits near a fold's zero line
    assert (
        0.5 < o["rejected"] < 0.75
    )  # about two thirds of the surface is a gap at the chosen threshold
    assert o["cellsGyri"] < o["cellsPlain"]  # and the gaps are empty cells, not dim points


def test_a_too_strict_field_still_gives_every_point(tmp_path):
    o = run(
        SPHERE
        + r"""
B.GYRI.thr = 1.1;  // nothing passes
const d = B.dustOf(sphere, 500, true);
let zero = 0;
for (let i = 0; i < d.length; i += 7) if (!d[i] && !d[i + 1] && !d[i + 2]) zero++;
console.log(JSON.stringify({ n: d.length / 7, zero }));
""",
        tmp_path,
    )
    assert o["n"] == 500 and o["zero"] == 0  # the tries run out and the last points are unfiltered


def test_the_tiers_hold_8k_22k_and_40k_dust_and_the_alpha_cap_follows_the_look(tmp_path):
    o = run(
        r"""
const P = Object.fromEntries(B.PRESETS.map((p) => [p.id, [B.LOOK.crisp(p.style), B.LOOK.dustCap(p.style)]]));
console.log(JSON.stringify({ q: Object.fromEntries(Object.entries(B.QUALITY).map(([k, v]) => [k, v.dust])), P }));
""",
        tmp_path,
    )
    assert o["q"] == {"low": 8000, "balanced": 22000, "high": 40000}
    for pid, (crisp, cap) in o["P"].items():
        assert (crisp, cap) == ((True, 0.85) if pid in ("night", "dusk") else (False, 0.25)), pid


def test_orbit_motes_are_a_tier_budget_spread_over_the_pages_within_8_and_160(tmp_path):
    o = run(
        r"""
const G = B.GAL_MOTES, f = G.perPage;
console.log(JSON.stringify({
  budget: G.budget, min: G.min, max: G.max,
  few: f(G.budget.balanced, 38), mid: f(G.budget.balanced, 1000), many: f(G.budget.balanced, 6000), huge: f(G.budget.low, 50000),
  none: f(G.budget.high, 0), one: f(G.budget.low, 1),
  ladder: [38, 400, 2500, 6000, 20000, 50000].map((n) => f(G.budget.balanced, n)),
}));
""",
        tmp_path,
    )
    assert o["budget"] == {"low": 6000, "balanced": 20000, "high": 40000}
    assert (o["min"], o["max"]) == (8, 160)
    assert o["few"] == 160 and o["one"] == 160 and o["none"] == 160  # a small vault: the most steps
    assert o["mid"] == 20 and o["many"] == 8 and o["huge"] == 8  # budget / pages, never under 8
    assert o["ladder"] == sorted(o["ladder"], reverse=True)  # more pages, fewer steps each


def test_a_label_takes_the_first_place_that_touches_no_placed_name(tmp_path):
    o = run(
        r"""
const placed = [[100, 100, 160, 120]];
const spots = [[110, 105, 170, 125], [200, 105, 260, 125], [110, 140, 170, 160]];
console.log(JSON.stringify({
  second: B.CALLOUT.free(spots, placed),                // the best place is taken: the next free one
  none: B.CALLOUT.free(spots.slice(0, 1), placed),      // nothing is free: the best place, shown anyway
  empty: B.CALLOUT.free(spots, []),                     // nothing placed: the best place
  touching: B.CALLOUT.free([[160, 100, 200, 120], [160.5, 100, 200, 120]], placed),  // an edge that only touches does not count
}));
""",
        tmp_path,
    )
    assert o == {"second": 1, "none": 0, "empty": 0, "touching": 0}


def test_a_system_cut_small_by_the_centre_rings_draws_its_pages_smaller(tmp_path):
    """The first topic sits nearest the centre and is cut to a small disk; a big one packs its pages into a white blob there, so
    its page squares shrink by how far the disk is under what its count needs. Roomy systems lose nothing."""
    o = run(
        r"""
const topic = (id, n) => Array.from({ length: n }, (_, i) => ({ id: id + '/' + i, cluster: id, updated: '2026-12-01', links: [id + '/' + ((i + 1) % n)] }));
const lobes = [{ id: 'big' }, { id: 'mid' }, { id: 'small' }, { id: 'far' }];
const pages = [...topic('big', 400), ...topic('mid', 60), ...topic('small', 20), ...topic('far', 30)];
const K = B.GALAXY.K, lay = B.GALAXY.layout(pages, lobes, '2026-12-17');
const share = lobes.map((_, q) => B.GAL_CROWD.share(lay.sys[5 * q + 3], lay.count[q], K.c, K.few));
console.log(JSON.stringify({ share, code: B.GAL_CROWD.code, max: B.GAL_CROWD.max }));
""",
        tmp_path,
    )
    big, *rest = o["share"]
    assert 0.5 < big <= o["max"]  # 400 pages in a disk of 27, under half of what they ask for
    assert rest == [0, 0, 0]  # a roomy system loses nothing
    assert o["code"] * o["max"] < 0.5  # the class float stays under the shader's class test (0.5)


def test_orbit_motes_of_a_crowded_spot_are_thinned_to_a_cap_a_cell(tmp_path):
    """A belt of 480 pages on a narrow ring piles its motes into a white ring; the keep share counts motes per grid cell at time 0 and
    keeps at most cap of a cell, while a sparse system keeps every mote."""
    o = run(
        r"""
const G = B.GAL_MOTES, M = 8, six = (cx, cz, r, ph) => [cx, 0, cz, 0, r, ph, 0.1, 0];  // cx, cy, cz, lean x, radius, phase, speed, lean z
const orb = [];
for (let i = 0; i < 480; i++) orb.push(...six(0, 0, 40 + (i % 12), i * 2.399));      // the crowded ring
for (let i = 0; i < 40; i++) orb.push(...six(600, 0, 20 + 2 * i, i * 2.399));        // a sparse system far out
const n = 520, g = G.gain(new Float32Array(orb), n, M), again = G.gain(new Float32Array(orb), n, M);
const sum = (a, b) => { let s = 0; for (let k = a; k < b; k++) s += g[k]; return s; };
console.log(JSON.stringify({ cap: G.cap, cells: G.cells, ring: sum(0, 480 * M), ringN: 480 * M, far: sum(480 * M, n * M), farN: 40 * M,
  min: Math.min(...g), max: Math.max(...g), same: Array.from(g).every((v, k) => v === again[k]), len: g.length }));
""",
        tmp_path,
    )
    assert o["len"] == 520 * 8 and o["same"] and 0 < o["min"] <= o["max"] <= 1
    assert o["far"] == o["farN"]  # nothing thinned where it is sparse
    assert o["ring"] < o["ringN"] / 2  # the ring keeps well under half its motes
    assert (
        o["ring"] <= o["cap"] * 80
    )  # a cap a cell over the ring's cells (about 60 of the grid's 160 x 160)


def test_a_label_keeps_off_the_stage_title_and_the_key_strip_when_they_count_as_placed(tmp_path):
    """The host's overlays (title bottom-left, key strip along the bottom) are told to the engine as boxes and joined to the placed
    ones, so the free-place rule skips any place that touches them."""
    o = run(
        r"""
const title = [4, 740, 260, 860], strip = [430, 868, 1010, 900];
const spots = [[20, 760, 140, 780], [300, 760, 420, 780], [500, 872, 620, 890], [600, 300, 700, 320]];
console.log(JSON.stringify({
  title: B.CALLOUT.free(spots, [title, strip]),            // the first place is on the title: the second
  onlyStrip: B.CALLOUT.free(spots.slice(2), [title, strip]),  // the first is on the strip: the next
  clear: B.CALLOUT.free(spots, []),
  allTaken: B.CALLOUT.free(spots.slice(0, 1), [title]),    // nothing is free: the best place, shown anyway
}));
""",
        tmp_path,
    )
    assert o == {"title": 1, "onlyStrip": 1, "clear": 0, "allTaken": 0}
