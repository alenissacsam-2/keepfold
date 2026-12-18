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
    for old in ("tractogram2", "nebula2t", "tractogram", "nebula2s", "golgi", "challenger1", "nebula", "challenger2", "atlas", "connectome", "ember", "v3"):
        assert old in o["ids"], old
    assert len(o["ids"]) == 14 and o["complete"] and o["frozen"]
    # only Night and Dusk draw squares and a haze; the older looks keep dots and no haze
    for pid, marks, haze in o["marks"]:
        assert (marks, haze) == (("square", "warm") if pid == "night" else ("square", "violet") if pid == "dusk" else ("dot", "off")), pid
    assert o["night"]["saturation"] == 0.15 and o["night"]["background"] == "black" and o["night"]["spinSpeed"] == 0.1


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
