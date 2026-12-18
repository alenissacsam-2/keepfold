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
