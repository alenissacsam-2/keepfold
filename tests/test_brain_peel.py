# ruff: noqa: E501
"""Peel, spread and click pulses in the 3D brain (brain3d.js), driven on the Brain tab of the
dashboard snapshot in a headless browser. The engine's spread (0-100 %, `setLobeSpread`; the v4 page has
no slider for it) moves every lobe out
by 0 to 0.35 of the brain's radius; a double-click on a page peels its lobe out by 0.35 (one lobe
at a time), a second
double-click or Esc puts it back, and clicks still pick and grab the moved pages. A click sends at
most 24 comets, once. Reduced motion: lobes jump to place and a click brightens fibres instead of
sending comets. At rest the render loop idles. Skipped without node or a Chromium browser."""

import pytest
from browser_harness import demo_page, demo_vault, engine_run  # noqa: F401  (fixtures)

PROBE = r"""
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  await __T.go('brain');  // the engine is made the first time the Brain page shows
  await __L.ready();
  await sleep(500);
  const b = __L.brain(), o = __L.opts(), out = {};
  b.setAlive(false); b.setSpin(false);  // no ambient comets and no idle turn: the loop may idle
  out.renderer = b.renderer;
  const box = document.querySelector('.brain-host [role=application]');
  const until = async (f) => { for (let i = 0; i < 100 && !f(); i++) await sleep(50); };
  const lb = () => b.lobes;
  // every sample of one number for `ms`, then on while a lobe still moves (up to 20 s: a slow
  // runner draws under 30 frames a second, and each frame steps the springs at most 1/30 s):
  // the values seen, the largest, the last state
  const watch = async (key, ms) => {
    const seen = [];
    for (const t0 = performance.now(); performance.now() - t0 < ms || (lb().moving && performance.now() - t0 < 20000);) {
      await sleep(10); seen.push(lb()[key]);
    }
    return { seen, peak: Math.max(...seen), end: lb() };
  };
  const at = (id) => { const r = box.getBoundingClientRect(), s = b.screenOf(id); return s && [r.left + s.x, r.top + s.y]; };
  const ptr = (type, p) => box.dispatchEvent(new PointerEvent(type, { pointerId: 3, clientX: p[0], clientY: p[1], button: 0,
    bubbles: true, cancelable: true, pointerType: 'mouse' }));
  const click = (p) => { ptr('pointerdown', p); ptr('pointerup', p); };
  const dbl = (p) => box.dispatchEvent(new MouseEvent('dblclick', { clientX: p[0], clientY: p[1], bubbles: true, cancelable: true }));
  // a key press is in the stage: its own Esc takes a level back (the shell lets go of the brain only for an Esc from elsewhere)
  const esc = () => { box.focus(); box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); };
  const slide = (v) => b.setLobeSpread(v / 100);  // the v4 page has no slider: the engine's own call
  out.rest0 = lb();
  slide(50); out.half = await watch('max', 900);
  slide(100); out.full = await watch('max', 900);
  slide(0); out.zero = await watch('max', 900);
  // a click on the chosen page: comets out along its fibres, once
  const hub = o.pages.filter((p) => b.shows(p.id)).sort((x, y) => (y.links || []).length - (x.links || []).length)[0].id;
  b.flyTo(hub);
  await sleep(1200);
  await until(() => !b.busy);
  await sleep(300);
  click(at(hub));
  out.click = { sel: b.selected, comets: lb().comets, flares: lb().flares };
  await sleep(1300);
  await until(() => !lb().comets && !lb().flares);
  out.clickAfter = { comets: lb().comets, flares: lb().flares };
  // a double-click peels its lobe out, then the moved page still picks and grabs
  dbl(at(hub));
  out.peel = await watch('peel', 900);
  const other = o.pages.find((p) => p.id !== hub && b.shows(p.id)).id;
  b.reselect(other);
  click(at(hub));
  out.picked = b.selected;
  await sleep(900);
  // the click flies the camera to the page (SEL_FLY_MS); a pointerdown stops a flight where it
  // is, so on a runner that drew no frame since, the page may be off the canvas: wait it out
  await until(() => !b.busy);
  const hold = at(hub), rect = box.getBoundingClientRect();
  ptr('pointerdown', hold);
  await until(() => b.physics.grabbed);  // HOLD_MS, then a GPU pick: late on a loaded runner
  out.grab = b.physics.grabbed;
  out.grabAt = { at: hold, box: [rect.left, rect.top, rect.width, rect.height], busy: b.busy,
    renderer: b.renderer, camera: b.camera };  // what the press hit, for a failure's message
  ptr('pointerup', at(hub));
  await until(() => !b.physics.active || !b.physics.grabbed);
  // another lobe's page, double-clicked: it peels and the first goes back
  const hubLobe = lb().peeled, hubCl = o.pages.find((q) => q.id === hub).cluster;
  let second = null;
  for (const q of o.pages.filter((x) => b.shows(x.id) && x.cluster !== hubCl)) {
    const s = at(q.id);
    if (!s) continue;
    click(s);
    if (b.selected !== q.id) continue;  // another page lies in front
    dbl(at(q.id));  // the camera may have jumped to it (reduced motion)
    second = q.id;
    break;
  }
  await sleep(900);
  await until(() => !lb().moving);
  out.second = { found: !!second, l: lb(), first: hubLobe };
  esc();
  out.esc = { peeled: lb().peeled, sel: b.selected };
  out.escBack = await watch('max', 900);
  // the second double-click puts it back
  b.flyTo(hub);
  await sleep(1200);
  await until(() => !b.busy);
  dbl(at(hub));
  await sleep(900);
  await until(() => !lb().moving);
  out.again = lb();
  dbl(at(hub));
  out.toggle = await watch('max', 900);
  // nothing peeled or spread, nothing chosen: no frame asked for
  b.overview();
  await until(() => !b.busy);
  await until(() => !b.physics.active && !lb().moving);
  await sleep(2500);
  out.end = lb();
  let frames = 0;
  const raf = window.requestAnimationFrame;
  window.requestAnimationFrame = (f) => { frames++; return raf(f); };
  await sleep(600);
  window.requestAnimationFrame = raf;
  out.frames = frames;
  out.hub = hub;
  return out;
})()
"""

PEEL = 0.35
NEAR = 2e-3  # a settled spring: within 0.2 % of the radius (it snaps a little later)


def _near(a, b):
    return abs(a - b) < NEAR


def _jumps(seen, target):  # every sample at rest or at the target: no frame in between
    return all(abs(v) < 1e-6 or abs(v - target) < 1e-6 for v in seen)


@pytest.mark.xdist_group("browser")
def test_peel_spread_and_click_pulses(tmp_path, demo_page):  # noqa: F811
    reduced = False  # the reduced-motion run is the test below
    out = engine_run(tmp_path, demo_page, PROBE, reduced=reduced)
    assert out["errors"] == []
    p = out["probe"]
    assert p["renderer"] == "webgl2", f"no WebGL in this browser: renderer is {p['renderer']}"
    assert p["rest0"]["max"] == 0 and p["rest0"]["peeled"] is None and not p["rest0"]["moving"]
    # 50 % and 100 % of the slider: every movable lobe at 0.175 and 0.35 of the radius, no wobble
    for k, want in (("half", PEEL / 2), ("full", PEEL)):
        e = p[k]["end"]
        assert _near(e["min"], want) and _near(e["max"], want), (k, e)
        assert p[k]["peak"] <= want * 1.05 + 1e-6, (k, p[k]["peak"])
    assert _near(p["zero"]["end"]["max"], 0)
    if reduced:
        assert _jumps(p["half"]["seen"], PEEL / 2)  # a jump, no animation
    else:
        assert any(0.01 < v < PEEL / 2 - 0.01 for v in p["half"]["seen"])  # it travels
    # a click: at most 24 comets (none under reduced motion: its fibres brighten instead), once
    c = p["click"]
    assert c["sel"] == p["hub"]
    if reduced:
        assert c["comets"] == 0 and 0 < c["flares"] <= 24, c
    else:
        assert 0 < c["comets"] <= 24 and c["flares"] == 0, c
    assert p["clickAfter"] == {"comets": 0, "flares": 0}
    # the double-click peels the page's lobe by 0.35 of the radius
    pe = p["peel"]
    assert pe["end"]["peeled"] is not None and _near(pe["end"]["peel"], PEEL), pe["end"]
    assert pe["peak"] <= PEEL * 1.05 + 1e-6
    assert _near(pe["end"]["max"], PEEL) and pe["end"]["min"] == 0  # one lobe only
    if reduced:
        assert _jumps(pe["seen"], PEEL)
    else:
        assert any(0.01 < v < PEEL - 0.01 for v in pe["seen"])
    # clicks and long presses hit the moved page
    assert p["picked"] == p["hub"] and p["grab"] == p["hub"], p["grabAt"]
    # peeling another lobe puts the first back
    sec = p["second"]
    assert sec["found"]
    assert sec["l"]["peeled"] not in (None, sec["first"]), sec
    assert _near(sec["l"]["peel"], PEEL) and _near(sec["l"]["max"], PEEL)
    assert _near(sec["l"]["min"], 0)
    # Esc puts it back and keeps the chosen page; a second double-click does too
    assert p["esc"]["peeled"] is None and p["esc"]["sel"] is not None
    assert _near(p["escBack"]["end"]["max"], 0)
    assert p["again"]["peeled"] is not None and _near(p["again"]["peel"], PEEL)
    assert p["toggle"]["end"]["peeled"] is None and _near(p["toggle"]["end"]["max"], 0)
    assert p["end"]["max"] == 0 and not p["end"]["moving"] and p["frames"] == 0  # the loop idles


@pytest.mark.xdist_group("browser")
def test_reduced_motion_keeps_the_3d_engine_and_the_view_switch(tmp_path, demo_page):  # noqa: F811
    """Under reduced motion the Brain page still makes the 3D engine (it flies no camera and swaps views with a fade); the map is for a page with no WebGL2."""
    out = engine_run(
        tmp_path,
        demo_page,
        r"""(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  await __T.go('brain');
  await sleep(1500);
  return { map: !!document.querySelector('.bk-map'),
    engine: !!document.querySelector('.brain-host'),
    views: [...document.querySelectorAll('.bk-seg [role=radio]')].map((e) => e.textContent) };
})()""",
        reduced=True,
    )
    assert out["errors"] == []
    assert out["probe"] == {"map": False, "engine": True, "views": ["Brain", "Galaxy", "List"]}


STILL = r"""(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  await __T.go('brain');
  await __L.ready();
  await sleep(300);
  const b = __L.brain(), out = {};
  const box = document.querySelector('.brain-host [role=application]');
  const gap = (a, c) => Math.max(...Object.keys(a).map((k) => Math.abs(a[k] - c[k])));
  b.setAlive(false);
  // the idle turn: spin on, nothing touched
  const y0 = b.camera.yaw;
  b.setSpin(true);
  await sleep(1500);
  out.spin = Math.abs(b.camera.yaw - y0);
  b.setSpin(false);
  await sleep(300);
  // an arrow key: the camera turns by a step, then coasts only when motion is allowed
  box.focus();
  const y1 = b.camera.yaw;
  box.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true, cancelable: true }));
  await sleep(120);
  const y2 = b.camera.yaw;
  await sleep(900);
  out.key = { step: Math.abs(y2 - y1), coast: Math.abs(b.camera.yaw - y2) };
  // a view switch: the camera flies (600 ms, easing out fast), or it jumps (the scene fades). A flight is told from a jump by its
  // first moving frame being short of the end: a software-drawn frame on a busy runner can come after the whole flight, and that
  // frame cannot tell, so the switch is made up to 4 times (back and forth) and the test reads the best of them.
  out.view = [];
  for (let n = 0; n < 4; n++) {
    const c0 = b.camera;
    b.setView(n % 2 ? 'brain' : 'galaxy');
    // the first frame that moves the camera: a timer sleep runs late on a busy runner and by then the flight is nearly over
    const t0 = performance.now();
    while (gap(b.camera, c0) === 0 && performance.now() - t0 < 5000) await new Promise(requestAnimationFrame);
    const cFirst = b.camera;
    await sleep(300);
    const c300 = b.camera;
    await sleep(900);
    out.view.push({ early: gap(cFirst, b.camera), late: gap(c300, b.camera) });
    if (out.view.at(-1).early > 0.01) break;  // a frame inside the flight was seen: that is the claim
  }
  return out;
})()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("reduced", [False, True])
def test_the_3d_scene_is_still_under_reduced_motion(tmp_path, demo_page, reduced):  # noqa: F811
    """Under reduced motion the 3D scene has no idle turn, no key inertia and no camera flight (the view jumps); with motion allowed the same probe sees all three."""
    out = engine_run(tmp_path, demo_page, STILL, reduced=reduced)
    assert out["errors"] == []
    p = out["probe"]
    if reduced:
        assert p["spin"] == 0
        assert p["key"]["step"] > 0 and p["key"]["coast"] == 0
        assert all(
            v["late"] == 0 for v in p["view"]
        )  # it jumped: nothing moves after the first moments
    else:
        assert p["spin"] > 0.01
        assert p["key"]["coast"] > 0.01
        assert (
            max(v["early"] for v in p["view"]) > 0.01
        )  # still flying at a first frame (the best of up to 4 flights)
