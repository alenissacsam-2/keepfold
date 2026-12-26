# ruff: noqa: E501
"""The Brain's label placement in brain3d.js (`KeepfoldBrain.LABELS`, a pure module), run under node: the most important label wins a
collision, nothing keeps less than 8 px from another label, nothing sits in the host's chrome or in the strip above the ask bar, the cap
holds, and a few hundred labels are placed through the grid in a few milliseconds. Skipped without node."""

import json
import shutil
import subprocess

import pytest

from keepfold import dashboard

BRAIN_JS = dashboard.ASSETS / "brain3d.js"

HARNESS = r"""
globalThis.window = globalThis;
require(process.argv[2]);
const L = window.KeepfoldBrain.LABELS, out = {};
const box = (x, y, w = 100, h = 23) => [x, y, x + w, y + h];
const item = (id, rect, pri) => ({ id, rect, pri });
const W = 1000, H = 800;

// the higher count wins a collision, whatever the order the items come in; a tie goes to the earlier item
out.winner = L.solve([item('small', box(100, 100), 5), item('big', box(110, 105), 50)], W, H, []);
out.tie = L.solve([item('a', box(100, 100), 5), item('b', box(110, 105), 5)], W, H, []);
// 8 px between labels: 7 px apart is a collision, 8 px apart stays; the gap counts on either axis
out.gap7 = L.solve([item('a', box(0, 0), 2), item('b', box(107, 0), 1)], W, H, []);
out.gap8 = L.solve([item('a', box(0, 0), 2), item('b', box(108, 0), 1)], W, H, []);
out.gapY7 = L.solve([item('a', box(0, 0), 2), item('b', box(0, 30), 1)], W, H, []);
out.gapY8 = L.solve([item('a', box(0, 0), 2), item('b', box(0, 31), 1)], W, H, []);
// a box that leaves the stage is dropped, one that touches a blocked zone too
out.outside = L.solve([item('left', box(-1, 50), 9), item('right', box(901, 50), 8), item('low', box(50, 790), 7), item('in', box(500, 500), 6)], W, H, []);
out.blocked = L.solve([item('under', box(300, 300), 9), item('clear', box(300, 340), 8)], W, H, [[250, 280, 450, 320]]);
// the safe zone: the strip above the ask bar (92 px, full width) takes no label; none = no strip
const zones = L.zones([[0, 0, 10, 10]], W, H, { top: 112, right: 88, bottom: 92, left: 0 });
out.zones = zones;
out.noStrip = [L.zones([], W, H, null), L.zones([], W, H, { top: 0, right: 0, bottom: 0, left: 0 })];
out.strip = L.solve([item('above', box(400, 650), 3), item('inside', box(400, 690), 9), item('edge', box(400, 684), 8)], W, H, zones);
// the cap keeps the most important
out.cap = L.solve([1, 2, 3, 4, 5].map((n) => item('n' + n, box(n * 150 - 140, 10), n)), W, H, [], 2);
// a few hundred labels: never overlapping, fast, deterministic
let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const many = Array.from({ length: 600 }, (_, n) => item(n, box(rnd() * 900, rnd() * 780, 60 + rnd() * 90), rnd()));
const t0 = process.hrtime.bigint(), kept = L.solve(many, W, H, []), ms = Number(process.hrtime.bigint() - t0) / 1e6;
const by = new Map(many.map((m) => [m.id, m.rect]));
let overlaps = 0, minGap = Infinity;
for (let i = 0; i < kept.length; i++) for (let j = i + 1; j < kept.length; j++) {
  const a = by.get(kept[i]), b = by.get(kept[j]), gap = Math.max(a[0] - b[2], b[0] - a[2], a[1] - b[3], b[1] - a[3]);
  minGap = Math.min(minGap, gap);
  if (gap < 8) overlaps++;
}
out.many = { kept: kept.length, overlaps, minGap, ms, again: JSON.stringify(L.solve(many, W, H, [])) === JSON.stringify(kept) };
// the placer by hand: fits first, add after
const p = L.placer(W, H, []);
out.placer = [p.fits(box(0, 0)), (p.add(box(0, 0)), p.fits(box(50, 10))), p.fits(box(120, 0))];
console.log(JSON.stringify(out));
"""


def test_label_placement(tmp_path):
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
    o = json.loads(r.stdout)
    assert o["winner"] == ["big"]  # the higher count wins whatever the order
    assert o["tie"] == ["a"]  # a tie goes to the earlier item
    assert o["gap7"] == ["a"] and o["gap8"] == ["a", "b"]
    assert o["gapY7"] == ["a"] and o["gapY8"] == ["a", "b"]
    assert o["outside"] == ["in"]  # left of, right of and below the stage are dropped
    assert o["blocked"] == ["clear"]
    assert o["zones"] == [
        [0, 0, 10, 10],
        [0, 708, 1000, 800],
    ]  # the host's boxes and the 92 px strip
    assert o["noStrip"] == [[], []]
    assert o["strip"] == [
        "edge",
        "above",
    ]  # the one that touches the strip goes, the one that ends at its edge stays
    assert o["cap"] == ["n5", "n4"]
    m = o["many"]
    assert m["overlaps"] == 0 and m["minGap"] >= 8 and m["again"]
    assert m["kept"] > 20
    assert m["ms"] < 250, m[
        "ms"
    ]  # a grid, not every pair: 600 labels in a few milliseconds (loose, for a loaded machine)
    assert o["placer"] == [True, False, True]
