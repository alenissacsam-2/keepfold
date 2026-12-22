# ruff: noqa: E501
"""The morph between the brain and the galaxy in brain3d.js (`KeepfoldBrain.MORPH`,
`mount().setView`), run under node: the shader's position formula against `GALAXY.at`, the plan of
a view switch (reduced motion crossfades instead of flying), the easing, and a mount on a stand-in
page (a WebGL2 context that accepts every call) whose `setView` changes `view()`. What the GPU
draws is checked in a real browser by test_web_dash_brain.py. Skipped without node."""

import json
import re
import shutil
import subprocess

import pytest

from keepfold import dashboard

BRAIN_JS = dashboard.ASSETS / "brain3d.js"

HARNESS = r"""
globalThis.window = globalThis;
require(process.argv[2]);
const K = window.KeepfoldBrain, out = {};

// the formula the shaders carry, run as JavaScript against GALAXY.at on the same Float32 orbits
const g = K.MORPH.glsl;
const glsl = new Function(
  'c', 'r', 't', 'vec3', 'cos', 'sin', 'const a = ' + g.phase + '; return ' + g.at + ';');
const vec3 = (x, y, z) => [x, y, z];
const orbit = new Float32Array(K.GALAXY.stride * 5);
let s = 7;
const rnd = () => (s = (Math.imul(s, 1664525) + 1013904223) >>> 0) / 4294967296;
for (let i = 0; i < orbit.length; i++) orbit[i] = (rnd() - 0.5) * 4;
let worst = 0;
for (let i = 0; i < 5; i++) {
  for (const t of [0, 0.5, 3.7, 120, 900.25]) {
    const b = K.GALAXY.stride * i, want = K.GALAXY.at(orbit, i, t, [0, 0, 0]);
    const c = { x: orbit[b], y: orbit[b + 1], z: orbit[b + 2], w: orbit[b + 3] };  // texel 1: centre, lean x
    const r = { x: orbit[b + 4], y: orbit[b + 5], z: orbit[b + 6], w: orbit[b + 7] };  // texel 2: radius, phase, speed, lean z
    const got = glsl(c, r, t, vec3, Math.cos, Math.sin);
    for (let d = 0; d < 3; d++) worst = Math.max(worst, Math.abs(want[d] - got[d]));
  }
}
out.worst = worst;
out.glsl = g;

out.plan = { still: K.MORPH.plan(false), reduced: K.MORPH.plan(true) };
const e = K.MORPH.ease, xs = [0, 0.1, 0.25, 0.5, 0.75, 0.9, 1];
out.ease = xs.map(e);

// a mount on a page that accepts everything: the view switch is state, so it needs no GPU
function dummy(over) {
  const f = function () {};
  return new Proxy(f, {
    get: (t, k) => (over && k in over ? over[k] : k === Symbol.toPrimitive ? () => 1 : dummy()),
    apply: () => dummy(),
    construct: () => dummy(),
    set: () => true,
  });
}
const el = () => dummy({ clientWidth: 800, clientHeight: 600, getContext: () => dummy() });
globalThis.document = {
  createElement: el, createElementNS: el, addEventListener() {}, removeEventListener() {},
  hidden: false, body: el(),
};
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
globalThis.IntersectionObserver = class { observe() {} disconnect() {} };
globalThis.getComputedStyle = () => ({ fontFamily: 'sans-serif', top: '0px' });
globalThis.matchMedia = (q) => ({
  matches: out.reduced === true, addEventListener() {}, removeEventListener() {},
});
globalThis.requestAnimationFrame = () => 1;
globalThis.cancelAnimationFrame = () => {};
globalThis.location = { search: '' };
globalThis.devicePixelRatio = 1;
const b64 = (a) => Buffer.from(a.buffer, a.byteOffset, a.byteLength).toString('base64');
const n = 12, xyz = new Float32Array(3 * n), lobe = new Uint16Array(n);
for (let i = 0; i < n; i++) {
  xyz.set([Math.cos(i), Math.sin(i * 1.7) * 0.5, Math.sin(i)], 3 * i);
  lobe[i] = i % 3;
}
const blob = {
  version: 3,
  lobes: [{ id: 'a', title: 'A' }, { id: 'b', title: 'B' }, { id: 'c', title: 'C' }],
  nodes: { ids: Array.from({ length: n }, (_, i) => 'p' + i), xyz: b64(xyz), lobe: b64(lobe) },
};
const pages = blob.nodes.ids.map((id, i) => ({
  id, title: id, cluster: 'abc'[i % 3], updated: '2026-12-1' + (i % 8),
  links: i ? ['p' + (i - 1)] : [],
}));
function mount(extra) {
  const host = el();
  const base = { brain: blob, pages, today: '2026-12-17', colors: {} };
  return K.mount(host, Object.assign(base, extra || {}));
}
try {
  const m = mount();
  out.renderer = m.renderer;
  out.v0 = m.view();
  out.bad = m.setView('nonsense');
  out.afterBad = m.view();
  out.toGalaxy = m.setView('galaxy');
  out.v1 = m.view();
  out.morph1 = m.morph;
  out.back = m.setView('brain', true);
  out.v2 = m.view();
  out.morph2 = m.morph;
  out.still = (m.setView('galaxy', true), [m.view(), m.morph]);
  m.destroy();
  const g2 = mount({ view: 'galaxy' });
  out.startsIn = g2.view();
  g2.destroy();
} catch (err) {
  out.error = String(err && err.stack || err);
}
process.stdout.write(JSON.stringify(out));
"""


@pytest.fixture(scope="module")
def run(tmp_path_factory) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    script = tmp_path_factory.mktemp("morph") / "h.cjs"
    script.write_text(HARNESS, encoding="utf-8")
    done = subprocess.run(
        [node, str(script), str(BRAIN_JS)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_shader_formula_is_galaxy_at(run):
    """GLSL text run as JavaScript gives GALAXY.at's place (to float32 rounding), at several
    times."""
    assert run["worst"] < 1e-5


def test_both_vertex_shaders_carry_that_formula():
    """The text of the formula is in the shader block, and the point and fibre shaders both use
    it, the page's own place being the page index the offset texture is read by."""
    js = BRAIN_JS.read_text(encoding="utf-8")
    g = re.search(r"const GAL_PHASE = '([^']+)', GAL_AT = '([^']+)';", js)
    assert g, "the formula's two strings are named in one place"
    assert "float a = ${GAL_PHASE};" in js and "return ${GAL_AT};" in js
    # the point and the fibre shader share the block that holds galaxyAt
    assert js.count("${ARR}") == 2
    assert "wp = morphed(wp, float(gl_InstanceID))" in js  # a page, by its instance
    assert "A = morphed(A0, aI.x); B = morphed(B0, aI.y);" in js  # a fibre's ends, by their pages
    # at 0: the brain's own place
    assert "uMorph > 0.0 && i > -0.5 ? mix(p, galaxyAt(i, uGT), uMorph) : p" in js


def test_the_formula_matches_the_engine_constants(run):
    assert run["glsl"]["phase"] == "r.y + r.z * t"
    assert run["glsl"]["at"].startswith(
        "vec3(c.x + cos(a) * r.x, c.y + r.x * (c.w * cos(a) + r.w * sin(a)),"
    )


def test_a_view_switch_flies_unless_motion_is_reduced(run):
    assert run["plan"]["still"] == {"ms": 600, "fly": True, "fade": False}
    assert run["plan"]["reduced"] == {"ms": 200, "fly": False, "fade": True}


def test_the_easing_is_ease_in_out(run):
    e = run["ease"]
    assert e[0] == 0 and abs(e[-1] - 1) < 1e-6 and abs(e[3] - 0.5) < 1e-3
    assert all(a < b for a, b in zip(e, e[1:], strict=False))
    assert e[1] < 0.1 and e[-2] > 0.9  # slow at both ends


def test_set_view_changes_view(run):
    assert "error" not in run, run.get("error")
    assert run["renderer"] == "webgl2"
    assert (run["v0"], run["bad"], run["afterBad"]) == ("brain", "brain", "brain")
    assert (run["toGalaxy"], run["v1"]) == ("galaxy", "galaxy")
    assert run["morph1"] == 0  # the morph is animated: no frame has run yet
    assert (run["back"], run["v2"], run["morph2"]) == ("brain", "brain", 0)
    assert run["still"] == ["galaxy", 1]
    assert run["startsIn"] == "galaxy"
