# ruff: noqa: E501
"""The galaxy layout's rules in brain3d.js (`KeepfoldBrain.GALAXY`), run under node: the same input
gives the same bytes, a page's place never depends on the order of the pages, the sun is the most
linked page, recent pages orbit inside old ones, only a busy lobe turns, systems never overlap and
the orphans sit outside them, You and the chat belt sit inside them. Skipped without node. The 50k
timing is a perf test: run it alone with `uv run pytest -m perf tests/test_brain_galaxy_js.py`."""

import json
import shutil
import subprocess

import pytest

from keepfold import dashboard

BRAIN_JS = dashboard.ASSETS / "brain3d.js"

PRELUDE = r"""
globalThis.window = globalThis;
require(process.argv[2]);
const G = window.KeepfoldBrain.GALAXY;
const TODAY = '2026-12-17';
const page = (id, cluster, updated, links) =>
  ({ id, cluster, updated, date: updated, links: links || [] });
// where page `id` is at time t, and its floats (G.stride of them: cx, cy, cz, lean x, radius, phase, speed, lean z), from the arrays the layout returned
const where = (o, id, t) => G.at(o.orbit, o.ids.indexOf(id), t || 0, [0, 0, 0]);
const row = (o, id) => {
  const b = G.stride * o.ids.indexOf(id);
  return Array.from(o.orbit.subarray(b, b + G.stride));
};
const radius = (o, id) => row(o, id)[4], speed = (o, id) => row(o, id)[6];
const same = (x, y) => Buffer.compare(Buffer.from(x.buffer), Buffer.from(y.buffer)) === 0;
// the links of each page as the engine counts them: undirected, once, between known pages
function degreesOf(pages) {
  const n = pages.length, at = new Map(pages.map((p, i) => [p.id, i])), seen = new Set();
  const deg = new Int32Array(n);
  pages.forEach((p, i) => {
    for (const t of p.links) {
      const j = at.get(t), key = Math.min(i, j) * n + Math.max(i, j);
      if (j === undefined || j === i || seen.has(key)) continue;
      seen.add(key);
      deg[i]++; deg[j]++;
    }
  });
  return deg;
}
// a small galaxy: lobes a, b (busy), c (quiet), chats (archive); You; orphans; a page with no lobe
function small() {
  const lobes = [{ id: 'a' }, { id: 'b' }, { id: 'c' }, { id: 'chats', archive: true }];
  const pages = [
    page('a/hub', 'a', '2026-12-01', ['a/new', 'a/mid', 'a/old', 'a/none']),
    page('a/new', 'a', '2026-12-16'), page('a/mid', 'a', '2026-11-01'),
    page('a/old', 'a', '2025-01-01'), page('a/none', 'a', '', ['a/hub']),
    page('b/x', 'b', '2026-12-17', ['b/y']), page('b/y', 'b', '2026-12-15', ['b/x']),
    page('b/z', 'b', '2026-12-10', ['b/x']),
    page('c/x', 'c', '2026-01-01', ['c/y']), page('c/y', 'c', '2025-05-05', ['c/x']),
    page('chat/1', 'chats', '2026-12-17'), page('chat/2', 'chats', '2026-12-16'),
    page('me/profile', 'a', '2026-12-17'), page('me/goals', 'b', '2026-12-17'),
    page('lone/1', 'a', '2026-12-17'), page('lone/2', 'b', '2026-12-17'),
    page('free/1', null, '2026-12-17', ['a/hub']),
  ];
  return { pages, lobes };
}
// a big synthetic galaxy: n pages over k lobes (the last is the chats), two links each (a tenth
// have none)
function big(n, k) {
  let s = 12345;
  const rnd = () => (s = (Math.imul(s, 1664525) + 1013904223) >>> 0) / 4294967296;
  const lobes = Array.from({ length: k }, (_, j) => ({ id: 'L' + j, archive: j === k - 1 }));
  const ids = Array.from({ length: n }, (_, i) => 'p' + i);
  const pages = ids.map((id, i) => {
    const ago = Math.floor(rnd() * rnd() * 400);
    const d = new Date(Date.UTC(2026, 11, 17) - ago * 864e5).toISOString().slice(0, 10);
    // a vault's links are mostly to neighbours (the same part of the vault), not to random pages
    const near = () => ids[Math.min(n - 1, Math.max(0, i + Math.floor(rnd() * 200) - 100))];
    return page(id, 'L' + (i % k), d, rnd() < 0.1 ? [] : [near(), near()]);
  });
  return { pages, lobes };
}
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


def test_same_input_same_bytes_and_order_free(tmp_path):
    o = run(
        r"""
const { pages, lobes } = small();
const a = G.layout(pages, lobes, TODAY), b = G.layout(pages, lobes, TODAY);
// the pages arrive in another order (5 is coprime to 17: a permutation): every page is still in
// the same place, now and later
const other = pages.map((p, i) => pages[(i * 5) % pages.length]);
const c = G.layout(other, lobes, TODAY);
const moved = pages.filter((p) => [0, 90].some((t) =>
  where(a, p.id, t).some((v, q) => v !== where(c, p.id, t)[q])));
console.log(JSON.stringify({ orbit: same(a.orbit, b.orbit), sys: same(a.sys, b.sys),
  ids: JSON.stringify(a.ids) === JSON.stringify(b.ids), n: new Set(other).size,
  reordered: c.ids[1] !== a.ids[1], moved: moved.map((p) => p.id) }));
""",
        tmp_path,
    )
    assert o["orbit"] and o["sys"] and o["ids"]
    assert o["n"] == 17 and o["reordered"]  # the test really did reorder
    assert o["moved"] == []


def test_sun_and_orbit_ranks(tmp_path):
    o = run(
        r"""
const { pages, lobes } = small();
const lay = G.layout(pages, lobes, TODAY);
// t/a and t/b have one link each, t/c none: the sun is the lowest id of the tie
const tie = G.layout([page('t/b', 't', '2026-12-01', ['t/a']),
  page('t/a', 't', '2026-12-02', ['t/b']), page('t/c', 't', '2026-12-02')], [{ id: 't' }], TODAY);
const sysA = lay.sys.slice(0, 5), e = where(lay, 'a/hub');
console.log(JSON.stringify({ sunR: radius(lay, 'a/hub'), sunAt: [e[0], e[2]],
  centre: [sysA[0], sysA[2]],
  days: ['a/new', 'a/mid', 'a/old', 'a/none'].map((id) => radius(lay, id)),
  tieSun: radius(tie, 't/a'), tieOther: radius(tie, 't/b'), R: sysA[3],
  b: ['b/x', 'b/y', 'b/z'].map((id) => radius(lay, id)) }));
""",
        tmp_path,
    )
    assert o["sunR"] == 0  # a/hub has four links
    assert o["sunAt"] == pytest.approx(o["centre"], abs=1e-3)
    new, mid, old, none = o["days"]
    assert 0 < new < mid < old < none <= o["R"] + 1e-3  # newest innermost, no date outermost
    assert o["tieSun"] == 0 and o["tieOther"] > 0
    b_x, b_y, b_z = o["b"]
    assert b_x == 0 and 0 < b_y < b_z  # b/x has two links; b/y is newer than b/z


def test_only_a_busy_lobe_turns(tmp_path):
    o = run(
        r"""
const { pages, lobes } = small();
const lay = G.layout(pages, lobes, TODAY);
const of = (ids) => ids.map((id) => speed(lay, id));
console.log(JSON.stringify({
  quiet: of(['c/x', 'c/y']),  // nothing touched in 7 days
  busy: of(['b/x', 'b/y', 'b/z']),  // all touched within 7 days
  partlyBusy: of(['a/hub', 'a/new', 'a/mid', 'a/old', 'a/none']),
  act: [lay.sys[4], lay.sys[9], lay.sys[14]],
  inner: speed(lay, 'a/new') > speed(lay, 'a/mid') }));
""",
        tmp_path,
    )
    assert o["quiet"] == [0, 0]
    assert all(s > 0 for s in o["busy"])
    assert all(s > 0 for s in o["partlyBusy"])
    assert o["act"] == pytest.approx([1 / 5, 1, 0])  # a: 1 of 5 pages; b: 3 of 3; c: none
    assert o["inner"]  # Kepler: a nearer orbit is faster


def test_systems_clear_orphans_outside_you_and_chats_inside(tmp_path):
    o = run(
        r"""
const { pages, lobes } = big(3000, 41);
pages.push(page('me/a', 'L0', '2026-12-17'), page('me/b', 'L1', '2026-12-17'),
  page('nolobe', 'zzz', '2026-12-17', ['p1']));
const lay = G.layout(pages, lobes, TODAY);
const S = [];
for (let k = 0; k < lobes.length; k++) {
  const R = lay.sys[5 * k + 3];
  if (R > 0) S.push({ x: lay.sys[5 * k], z: lay.sys[5 * k + 2], R });
}
const far = (s) => Math.hypot(s.x, s.z);
let gap = Infinity;
for (let i = 0; i < S.length; i++) {
  for (let j = i + 1; j < S.length; j++) {
    gap = Math.min(gap, Math.hypot(S[i].x - S[j].x, S[i].z - S[j].z) - S[i].R - S[j].R);
  }
}
const edge = Math.max(...S.map((s) => far(s) + s.R));
const inner = Math.min(...S.map((s) => far(s) - s.R));
const drift = lay.ids.filter((_, i) => lay.drift[i]);
const driftIn = drift.filter((id) => {
  const p = where(lay, id, 123);
  return Math.hypot(p[0], p[2]) <= edge;
});
// each page's lobe, to tell the chats and You from the planets
const lobeOf = (i) => lobes.find((l) => l.id === pages[i].cluster);
const radii = (f) => lay.ids.filter((id, i) => f(id, lobeOf(i))).map((id) => radius(lay, id));
// a planet never leaves its system, whatever the time
let out = 0;
lay.ids.forEach((id, i) => {
  const k = lobes.indexOf(lobeOf(i));
  if (lay.drift[i] || id.startsWith('me/') || lobes[k].archive) return;
  const q = where(lay, id, 5000);
  const away = Math.hypot(q[0] - lay.sys[5 * k], q[2] - lay.sys[5 * k + 2]);
  if (away > lay.sys[5 * k + 3] + 1e-2) out++;
});
console.log(JSON.stringify({ systems: S.length, gap, inner, near: Math.min(...S.map(far)),
  me: radii((id) => id.startsWith('me/')),
  chats: radii((id, l) => l && l.archive && !id.startsWith('me/')),
  drift: drift.length, driftIn: driftIn.length, noLobeDrifts: drift.includes('nolobe'), out }));
""",
        tmp_path,
    )
    assert o["systems"] >= 35
    assert o["gap"] > 0  # centre distance > Ri + Rj for every pair
    assert o["drift"] > 20 and o["driftIn"] == 0 and o["noLobeDrifts"]
    assert o["out"] == 0
    me, chats = o["me"], o["chats"]
    assert len(me) == 2 and len(chats) > 50
    assert all(0.2 * o["near"] - 1e-3 <= r <= 0.3 * o["near"] + 1e-3 for r in me)
    assert max(me) < min(chats) and max(chats) < o["inner"]  # You, then the belt, then the systems


def test_link_count_matches_the_engines(tmp_path):
    o = run(
        r"""
const { pages, lobes } = big(3000, 9);
// two-way links, a link to nobody, a link to itself: none may change the count
pages[5].links.push('p6', 'nobody', 'p5'); pages[6].links.push('p5');
const a = G.layout(pages, lobes, TODAY), b = G.layout(pages, lobes, TODAY, degreesOf(pages));
console.log(JSON.stringify({ same: same(a.orbit, b.orbit),
  drift: a.drift.reduce((n, v) => n + v, 0) }));
""",
        tmp_path,
    )
    assert o["same"] and o["drift"] > 10


@pytest.mark.perf
def test_layout_50k_pages_40_lobes_under_65_ms(tmp_path):
    # with the links already counted (the brain has them, and passes them), and from `links` alone
    o = run(
        r"""
const { pages, lobes } = big(50000, 40);
const deg = degreesOf(pages), median = (d) => {
  const ms = [];
  for (let r = 0; r < 5; r++) {
    const t = performance.now();
    G.layout(pages, lobes, TODAY, d);
    ms.push(performance.now() - t);
  }
  return ms.sort((a, b) => a - b)[2];
};
console.log(JSON.stringify({ counted: median(deg), alone: median(undefined) }));
""",
        tmp_path,
    )
    # 50 before g7; the 8-float orbit rows (the leans) cost about 5 % warm and more cold: 33 ms steady, 58 cold here
    assert o["counted"] < 65, o
    assert o["alone"] < 100, o


# ---- G3: the look's numbers: the halo of websites, the suns, the comets, the haze ----


def test_websites_form_a_leaning_ring_past_the_drift_in_category_arcs(tmp_path):
    o = run(
        r"""
const CATS = ['docs', 'video', 'code'];
const site = (id, i) => ({ id, kind: 'site', category: CATS[i % 3] === 'code' && i % 2 ? 'docs' : CATS[i % 3], visits: (i * 7) % 23 });
const lobes = [{ id: 'a' }, { id: 'chats', archive: true }];
const tiny = [page('a/hub', 'a', '2026-12-17', ['a/x']), page('a/x', 'a', '2026-12-16'),
  page('c/1', 'chats', '2026-12-17'), site('s1', 0), site('s2', 1), site('s3', 2)];
const t = G.layout(tiny, lobes, TODAY);
const { pages, lobes: many } = big(3000, 41);
const sites = Array.from({ length: 90 }, (_, i) => site('site:' + i, i));
const all = pages.concat(sites), lay = G.layout(all, many, TODAY);
const again = G.layout(all, many, TODAY);
// 13 is coprime to 3090: the pages arrive in another order
const flip = G.layout(all.map((p, i) => all[(i * 13) % all.length]), many, TODAY);
let edge = 0;
for (let k = 0; k < many.length; k++) {
  const R = lay.sys[5 * k + 3];
  if (R > 0) edge = Math.max(edge, Math.hypot(lay.sys[5 * k], lay.sys[5 * k + 2]) + R);
}
const idx = (id) => lay.ids.indexOf(id);
const halo = sites.map((s) => radius(lay, s.id));
const drift = lay.ids.filter((_, i) => lay.drift[i]).map((id) => radius(lay, id));
const moved = sites.filter((s) => row(lay, s.id).some((v, q) => v !== row(flip, s.id)[q])).length;
const speeds = new Set(sites.map((s) => speed(lay, s.id)));
// the angle each site starts at, by category: a category is one arc (no other category's site inside it)
const phase = (s) => row(lay, s.id)[5];
const arcs = {};
for (const s of sites) (arcs[s.category] = arcs[s.category] || []).push(phase(s));
const span = Object.values(arcs).map((v) => Math.max(...v) - Math.min(...v));
const spans = Object.entries(arcs).map(([c, v]) => [c, Math.min(...v), Math.max(...v)]);
const mixed = spans.some(([c, lo, hi]) => sites.some((s) => s.category !== c && phase(s) > lo && phase(s) < hi));
// the ring's three points off a line: the biggest triangle among the sites' places at t = 0
const P = sites.map((s) => where(lay, s.id, 0));
const sub = (a, b) => a.map((v, i) => v - b[i]);
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
let far = P[0];
for (const p of P) if (Math.hypot(...sub(p, P[0])) > Math.hypot(...sub(far, P[0]))) far = p;
let area = 0;
for (const p of P) area = Math.max(area, Math.hypot(...cross(sub(far, P[0]), sub(p, P[0]))));
const ys = P.map((p) => p[1]);
const lean = row(lay, sites[0].id);
console.log(JSON.stringify({
  tinyWho: Array.from(t.who), tinyRadius: ['s1', 's2', 's3'].map((id) => radius(t, id)),
  edge, halo: [Math.min(...halo), Math.max(...halo)], driftMax: Math.max(...drift),
  haloWho: sites.every((s) => lay.who[idx(s.id)] === 4), notDrift: sites.every((s) => !lay.drift[idx(s.id)]),
  speeds: speeds.size, mixed, arcs: Object.keys(arcs).length, widest: Math.max(...span),
  area, reach: Math.hypot(...sub(far, P[0])), ySpread: Math.max(...ys) - Math.min(...ys),
  lean: Math.hypot(lean[3], lean[7]), leanAt: Math.atan2(lean[7], lean[3]),
  same: same(lay.orbit, again.orbit), moved, comets: sites.some((s) => lay.comet[idx(s.id)]) }));
""",
        tmp_path,
    )
    assert o["tinyWho"] == [0, 0, 2, 4, 4, 4]
    assert all(r > 0 for r in o["tinyRadius"])
    # a ring just past the drift: 1.34 x the outer edge, 2 % each way
    assert (
        o["halo"][0] >= 1.34 * 0.98 * o["edge"] - 1e-2
        and o["halo"][1] <= 1.34 * 1.02 * o["edge"] + 1e-2
    )
    assert o["halo"][0] > o["driftMax"]  # outside the drift
    assert o["haloWho"] and o["notDrift"] and o["comets"] is False
    assert o["speeds"] == 1  # one speed: the ring turns as one, so its arcs stay arcs
    assert o["arcs"] == 3 and not o["mixed"]  # a category is one arc, no other category inside it
    assert o["widest"] < 2 * 3.14159  # and none is the whole ring
    # not a stick: the sites span a plane (a triangle with area), a ring's width, and its lean (20 degrees) lifts the far side
    assert o["area"] > 0.2 * o["reach"] ** 2
    assert (
        o["ySpread"] > 0.5 * o["reach"] * 0.34
    )  # 2 sin 20 deg of the ring's radius, minus the sampling
    assert o["lean"] == pytest.approx(0.364, abs=1e-3)  # tan 20 deg
    assert o["leanAt"] == pytest.approx(2.0, abs=1e-3)
    assert o["same"] and o["moved"] == 0  # same bytes, and the order of the pages never matters


def test_systems_sit_at_different_heights_and_their_planets_orbit_in_leaning_planes(tmp_path):
    o = run(
        r"""
const { pages, lobes } = big(3000, 41);
const lay = G.layout(pages, lobes, TODAY);
const again = G.layout(pages, lobes, TODAY);
const live = [];
for (let k = 0; k < lobes.length; k++) if (lay.sys[5 * k + 3] > 0) live.push(k);
const high = live.map((k) => lay.sys[5 * k + 1]);
let edge = 0;
for (const k of live) edge = Math.max(edge, Math.hypot(lay.sys[5 * k], lay.sys[5 * k + 2]) + lay.sys[5 * k + 3]);
// inside the oblate spheroid: |y| <= flat * sqrt(edge^2 - d^2)
const inside = live.every((k) => Math.abs(lay.sys[5 * k + 1]) <= G.K.flat * Math.sqrt(Math.max(0, edge * edge - lay.sys[5 * k] ** 2 - lay.sys[5 * k + 2] ** 2)) + 1e-3);
const deg = live.map((k) => Math.atan(Math.hypot(lay.tilt[2 * k], lay.tilt[2 * k + 1])) * 180 / Math.PI);
// a planet's height over the time of one lap: it swings by r * lean, and 
const planet = lay.ids.find((id) => radius(lay, id) > 20 && speed(lay, id) > 0 && lay.who[lay.ids.indexOf(id)] === 0);
const k = lobes.findIndex((l) => l.id === pages.find((p) => p.id === planet).cluster);
const tilt = Math.hypot(lay.tilt[2 * k], lay.tilt[2 * k + 1]);
const swing = [];
for (let q = 0; q < 200; q++) swing.push(where(lay, planet, q * 2 * Math.PI / speed(lay, planet) / 200)[1]);
const belt = lay.ids.filter((id, i) => lay.who[i] === 2).map((id) => row(lay, id)[1] / radius(lay, id));
const drift = lay.ids.filter((id, i) => lay.who[i] === 3).map((id) => row(lay, id)[1] / radius(lay, id));
console.log(JSON.stringify({ n: live.length, high: [Math.min(...high), Math.max(...high)], spread: new Set(high.map((v) => v.toFixed(1))).size,
  inside, deg: [Math.min(...deg), Math.max(...deg)], K: { flat: G.K.flat, thick: G.K.thick },
  swing: Math.max(...swing) - Math.min(...swing), want: 2 * radius(lay, planet) * tilt,
  belt: [Math.min(...belt), Math.max(...belt)], drift: [Math.min(...drift), Math.max(...drift)],
  same: same(lay.orbit, again.orbit) && same(lay.tilt, again.tilt) && same(lay.sys, again.sys) }));
""",
        tmp_path,
    )
    assert o["n"] >= 35
    assert o["high"][0] < -10 and o["high"][1] > 10  # above and below the middle plane
    assert o["spread"] >= o["n"] // 2  # here and there: most systems have a height of their own
    assert o["inside"]  # inside the oblate spheroid
    assert o["deg"][0] >= 7.9 and o["deg"][1] <= 25.1  # every plane leans 8 to 25 degrees
    assert o["deg"][1] - o["deg"][0] > 5  # not all the same
    assert o["swing"] == pytest.approx(
        o["want"], rel=0.02
    )  # a planet rises and falls by 2 r tan(lean) over a lap
    assert (
        o["belt"][0] >= -0.125 - 1e-3 and o["belt"][1] <= 0.125 + 1e-3 and o["belt"][1] > 0.1
    )  # the belt is thick (0.25)
    assert (
        o["drift"][0] >= -0.225 - 1e-3 and o["drift"][1] <= 0.225 + 1e-3 and o["drift"][1] > 0.2
    )  # the drift is a cloud (0.45)
    assert o["same"]  # heights and leans come from the ids: same bytes


def test_the_sun_is_the_most_linked_member_and_ties_go_to_the_lowest_id(tmp_path):
    o = run(
        r"""
const { pages, lobes } = small();
const lay = G.layout(pages, lobes, TODAY);
const tie = G.layout([page('t/b', 't', '2026-12-01', ['t/a']),
  page('t/a', 't', '2026-12-02', ['t/b']), page('t/c', 't', '2026-12-02')], [{ id: 't' }], TODAY);
const name = (l, k) => (l.sun[k] < 0 ? null : l.ids[l.sun[k]]);
console.log(JSON.stringify({ suns: lobes.map((_, k) => name(lay, k)), tie: name(tie, 0),
  count: Array.from(lay.count),
  who: lay.ids.map((id, i) => [id, lay.who[i]]).filter(([, w]) => w) }));
""",
        tmp_path,
    )
    # a/hub has 4 links; b/x has 2 (b/y, b/z); c/x and c/y tie on 1: the lower id; no chats system
    assert o["suns"] == ["a/hub", "b/x", "c/x", None]
    assert o["tie"] == "t/a"
    assert o["count"] == [5, 3, 2, 0]  # pages in each system (You, the drift, the belt: in none)
    assert dict(o["who"]) == {
        "me/profile": 1,
        "me/goals": 1,
        "lone/1": 3,
        "lone/2": 3,
        "free/1": 3,
        "chat/1": 2,
        "chat/2": 2,
    }


def test_comets_are_exactly_the_pages_born_today(tmp_path):
    o = run(
        r"""
const mk = (id, cluster, x) => Object.assign({ id, cluster, links: [] }, x);
const pages = [
  mk('a/dated', 'a', { date: '2026-12-17T08:00:00', updated: '2026-12-17' }),  // dated today
  mk('a/born', 'a', { date: '2020-01-01', born: '2026-12-17' }),  // Python's stamp beats the date
  mk('a/rewritten', 'a', { date: '2026-12-17', born: '2025-05-05', updated: '2026-12-17' }),
  mk('a/touched', 'a', { updated: '2026-12-17' }),  // edited today, born at no known day
  mk('a/yesterday', 'a', { date: '2026-12-16' }),
  mk('a/tomorrow', 'a', { date: '2026-12-18' }),
  mk('a/none', 'a', {}),
  mk('a/bad', 'a', { date: 'soon' }),
  mk('me/today', 'a', { date: '2026-12-17' }),
  mk('chat/today', 'chats', { date: '2026-12-17' }),
  mk('lone/today', 'zzz', { date: '2026-12-17' }),
  { id: 'site:x', kind: 'site', date: '2026-12-17' },
];
const lobes = [{ id: 'a' }, { id: 'chats', archive: true }];
const lay = G.layout(pages, lobes, TODAY), next = G.layout(pages, lobes, '2026-12-18');
const set = (l) => l.ids.filter((_, i) => l.comet[i]);
const none = set(G.layout(pages, [], 'never'));
console.log(JSON.stringify({ today: set(lay), next: set(next), none }));
""",
        tmp_path,
    )
    assert o["today"] == ["a/dated", "a/born", "me/today", "chat/today", "lone/today"]
    assert o["next"] == ["a/tomorrow"]  # the clock moves the set; a website never is one
    assert o["none"] == []  # no clock, no comets


def test_a_systems_haze_grows_with_its_page_count(tmp_path):
    o = run(
        r"""
const pages = [], lobes = [{ id: 'small' }, { id: 'mid' }, { id: 'large' }, { id: 'few' }];
for (const [c, n] of [['small', 20], ['mid', 45], ['large', 80], ['few', 3]]) {
  for (let i = 0; i < n; i++) {
    pages.push(page(c + '/' + i, c, '2026-12-01', [c + '/' + ((i + 1) % n)]));
  }
}
const lay = G.layout(pages, lobes, TODAY);
const R = [0, 1, 2, 3].map((k) => lay.sys[5 * k + 3]);
console.log(JSON.stringify({ count: Array.from(lay.count), R }));
""",
        tmp_path,
    )
    assert o["count"] == [20, 45, 80, 3]
    small, mid, large, few = o[
        "R"
    ]  # the haze is a multiple of this radius, which grows with sqrt(pages)
    assert 0 < small < mid < large
    assert mid / small == pytest.approx(1.5, rel=0.01)
    assert large / small == pytest.approx(2, rel=0.01)
    assert 0 < few < small and few == pytest.approx(6 * 16**0.5)  # a topic of 3 pages counts as 16
