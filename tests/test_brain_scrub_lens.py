"""The brain's time scrub (a bar per month above the Growth range; 1 year, All and Play) and the
Focus Lens (a Home row's page and its linked pages stay lit, the rest dims as in Today). The lens
rules run under node on their own; the controls are driven in test_web_dash_brain (the growth row,
the lens) and test_web_dash_cutover (the months and bars). Skipped without node."""

import json
import shutil
import subprocess

import pytest

from keepfold import dashboard

BRAIN_JS = dashboard.ASSETS / "brain3d.js"

HARNESS = r"""
globalThis.window = globalThis;
require(process.argv[2]);
const L = window.KeepfoldBrain.LENS, out = {};
const G = (edges) => {
  const m = new Map();
  const add = (a, b) => { if (!m.has(a)) m.set(a, new Set()); m.get(a).add(b); };
  for (const [a, b] of edges) { add(a, b); add(b, a); }
  return (id) => m.get(id) || [];
};
// 1 link away: five of them are enough, the page first
out.five = L.set('p', G([['p', 'a'], ['p', 'b'], ['p', 'c'], ['p', 'd'], ['p', 'e'], ['a', 'far']]));
// fewer than five: the pages 2 links away join, after the near ones
out.few = L.set('p', G([['p', 'a'], ['p', 'b'], ['a', 'x'], ['b', 'y'], ['x', 'z']]));
out.alone = L.set('p', G([]));
// at most 40 in all
const star = []; for (let i = 0; i < 100; i++) star.push(['p', 'n' + i]);
out.cap = L.set('p', G(star));
out.capN = out.cap.length;
// 4 near pages with 60 behind each: still 40
const wide = []; for (let i = 0; i < 4; i++) { wide.push(['p', 'a' + i]); for (let j = 0; j < 60; j++) wide.push(['a' + i, 'b' + i + '_' + j]); }
out.wideN = L.set('p', G(wide)).length;
// 5k pages, about 6 links each: build the neighbours (once), then take the set, cold and warm
const N = 5000, pages = [];
let s = 7; const rnd = () => (s = (s * 1664525 + 1013904223) % 4294967296) / 4294967296;
for (let i = 0; i < N; i++) { const links = []; for (let k = 0; k < 6; k++) links.push('p' + Math.floor(rnd() * N)); pages.push({ id: 'p' + i, links }); }
const t0 = performance.now();
const adj = new Map(), add = (a, b) => { if (!adj.has(a)) adj.set(a, new Set()); adj.get(a).add(b); };
for (const p of pages) for (const t of p.links) if (t !== p.id) { add(p.id, t); add(t, p.id); }
out.indexMs = performance.now() - t0;
const t1 = performance.now();
const cold = L.set('p42', (id) => adj.get(id) || []);
out.coldMs = performance.now() - t1;
let worst = 0;
for (let i = 0; i < 200; i++) { const t = performance.now(); L.set('p' + i * 7, (id) => adj.get(id) || []); worst = Math.max(worst, performance.now() - t); }
out.warmMs = worst;
out.coldN = cold.length;
console.log(JSON.stringify(out));
"""  # noqa: E501  (JavaScript)


def _node(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("needs node")
    (tmp_path / "h.cjs").write_text(HARNESS, encoding="utf-8")
    r = subprocess.run(
        [node, str(tmp_path / "h.cjs"), str(BRAIN_JS)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_focus_set_rules(tmp_path):
    o = _node(tmp_path)
    assert o["five"] == ["p", "a", "b", "c", "d", "e"]  # 5 are 1 away: no 2-hop pages
    assert o["few"] == ["p", "a", "b", "x", "y"]  # 2 are 1 away: those 2 links further join, not 3
    assert o["alone"] == ["p"]
    assert o["capN"] == 40 and o["cap"][0] == "p"
    assert o["wideN"] == 40


@pytest.mark.perf
def test_focus_set_under_16_ms_on_5k_pages(tmp_path):
    o = _node(tmp_path)
    assert o["coldMs"] < 16, o["coldMs"]  # the first set, before the engine has warmed up
    assert o["indexMs"] < 100, o["indexMs"]  # the neighbours of 5k pages, built once
    assert o["warmMs"] < 16, o["warmMs"]
