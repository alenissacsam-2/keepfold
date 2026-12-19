# ruff: noqa: E501
"""The Brain view's pure helpers in brain3d.js, run under node: which hubs get a callout (one a screen cell, the most
important first, a cap, near a point on a phone) and the Memory lens's brightness. Skipped without node."""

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


def test_callouts_keep_one_a_cell_the_most_important_first_and_a_cap(tmp_path):
    o = run(
        r"""
const h = (i, x, y) => ({ i, x, y });
// importance order: 0 first. 0 and 1 share the cell (0..88, 0..88); 2 is next door; 3 is far off
const c = [h(0, 10, 10), h(1, 80, 80), h(2, 100, 10), h(3, 700, 500), h(4, 690, 480), h(5, 300, 300)];
const ids = (l) => l.map((x) => x.i);
console.log(JSON.stringify({
  all: ids(B.CALLOUT.pick(c, 88, 99)),
  cap: ids(B.CALLOUT.pick(c, 88, 3)),
  none: ids(B.CALLOUT.pick([], 88, 3)),
  zero: ids(B.CALLOUT.pick(c, 88, 0)),
  near: ids(B.CALLOUT.pick(c, 88, 99, [300, 300, 140])),
  nearEdge: ids(B.CALLOUT.pick(c, 88, 99, [700, 500, 10])),
  // the input is not touched
  kept: c.length,
}));
""",
        tmp_path,
    )
    assert o["all"] == [0, 2, 3, 5]  # 1 loses its cell to 0, 4 to 3
    assert o["cap"] == [0, 2, 3]
    assert o["none"] == [] and o["zero"] == []
    assert o["near"] == [5]
    assert o["nearEdge"] == [3]  # 4 is within reach but in 3's cell
    assert o["kept"] == 6


def test_the_memory_ramp_brightens_with_retrievability_and_keeps_one_hue(tmp_path):
    o = run(
        r"""
const M = B.MEMORY, rs = [0, 0.1, 0.25, 0.5, 0.75, 0.9, 1];
// the light a page gives: its brightest channel times its alpha
const light = (r) => Math.max(...M.colour(r)) * M.alpha(r);
const hue = (c) => { const [r, g, b] = c.map((v) => v / 255), mx = Math.max(r, g, b), mn = Math.min(r, g, b);
  return mx === mn ? 0 : 60 * (mx === r ? ((g - b) / (mx - mn)) % 6 : mx === g ? (b - r) / (mx - mn) + 2 : (r - g) / (mx - mn) + 4); };
console.log(JSON.stringify({
  light: rs.map(light), ends: [M.colour(0), M.colour(1)], stops: M.stops,
  clamped: [M.colour(-3), M.colour(7), M.alpha(-1), M.alpha(2)], bad: [M.alpha(NaN), M.alpha('x')],
  hues: M.stops.map(hue), keys: B.STYLE_SCHEMA.length > 0,
}));
""",
        tmp_path,
    )
    assert (
        o["light"] == sorted(o["light"]) and len(set(o["light"])) == 7
    )  # fading memories dim, strictly
    assert o["ends"] == [o["stops"][0], o["stops"][-1]]
    assert o["clamped"] == [o["stops"][0], o["stops"][-1], 0.35, 1.0]
    assert o["bad"] == [0.35, 0.35]  # no number: as faded as it goes
    assert max(o["hues"]) - min(o["hues"]) < 15  # one hue, light to dark
