"""Touch physics in the 3D brain (brain3d.js), on the Brain tab of the dashboard snapshot in a
headless browser: a hovered or chosen page's partners lean toward it within 0.03; a long press
grabs a page, the drag moves it at most 0.12 from its rest spot and its partners follow; release,
Esc and the end of
a hover bring every page exactly back to rest and the render loop idles. A plain drag still turns
the camera. Reduced motion: no lean and no follow, and a released page snaps back. Skipped
without node or a Chromium browser."""

import pytest
from browser_harness import demo_page, demo_vault, engine_run  # noqa: F401  (fixtures)

PROBE = r"""
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  await __T.go('brain');
  await __L.ready();
  const b = __L.brain(), o = __L.opts(), out = {};
  b.setAlive(false); b.setSpin(false);  // no ambient comets and no idle turn: the loop may idle
  out.renderer = b.renderer;
  const box = document.querySelector('.brain-host [role=application]');
  const until = async (f) => { for (let i = 0; i < 100 && !f(); i++) await sleep(50); };
  const ph = () => b.physics, cam = () => JSON.stringify(b.camera);
  const atRest = () => { const p = ph(); return !p.active && !p.far && !p.held; };
  const hub = o.pages.filter((p) => b.shows(p.id)).sort((x, y) => (y.links || []).length - (x.links || []).length)[0].id;
  // the hovered page's partners lean, then come back
  b.hoverId(hub);
  await until(() => ph().far > 0.01);  // software WebGL draws a frame in ~200 ms: wait for the lean, not a fixed time
  await sleep(300);
  out.hover = ph();
  b.hoverId(null);
  await until(atRest);
  out.unhover = ph();
  // the chosen page sits in the middle of the box: a long press there grabs a page
  b.flyTo(hub);
  await sleep(1200);
  await until(() => !b.busy);
  await sleep(500);
  out.selected = ph();
  const r = box.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2;
  const ptr = (type, x, y) => box.dispatchEvent(new PointerEvent(type, { pointerId: 7, clientX: x, clientY: y, button: 0,
    bubbles: true, cancelable: true, pointerType: 'touch' }));
  const drag = async () => { for (let k = 1; k <= 10; k++) { ptr('pointermove', cx + k * 30, cy - k * 20); await sleep(20); } };
  ptr('pointerdown', cx, cy);
  await sleep(450);
  out.grab = ph();
  out.cursor = box.style.cursor;
  const c0 = cam();
  await drag();
  await sleep(500);
  out.dragged = ph();
  out.camStill = cam() === c0;
  ptr('pointerup', cx + 300, cy - 200);
  await sleep(100);
  out.up = ph();
  await sleep(1500);
  await until(() => !ph().held && ph().far <= 0.0306);  // a slow runner's springs take longer
  out.released = ph();
  out.cursorAfter = box.style.cursor;
  out.selAfter = b.selected;
  // Esc lets go and keeps the chosen page
  ptr('pointerdown', cx, cy);
  await sleep(450);
  out.grab2 = ph().grabbed;
  await drag();
  box.focus();  // a key press is in the stage
  box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
  out.esc = { grabbed: ph().grabbed, selected: b.selected };
  await sleep(1500);
  out.escRest = ph();
  ptr('pointerup', cx + 300, cy - 200);
  // a plain drag turns the camera and grabs nothing
  const c1 = cam();
  ptr('pointerdown', cx, cy);
  await drag();
  await sleep(400);
  out.plain = { grabbed: ph().grabbed, turned: cam() !== c1 };
  ptr('pointerup', cx + 300, cy - 200);
  // nothing chosen: every page back at rest and no frame asked for
  b.overview();
  await until(() => !b.busy);
  await until(atRest);
  await sleep(2500);
  out.end = ph();
  let frames = 0;
  const raf = window.requestAnimationFrame;
  window.requestAnimationFrame = (f) => { frames++; return raf(f); };
  await sleep(600);
  window.requestAnimationFrame = raf;
  out.frames = frames;
  out.hub = hub;
  return out;
})()
"""  # noqa: E501  (JavaScript)

LEAN = 0.03 * 1.02  # the lean cap, plus the springs' overshoot (1.5 % at damping ratio 0.8)
REST = {"active": 0, "grabbed": None, "held": 0, "far": 0, "stray": 0}


@pytest.mark.xdist_group("browser")
# reduced motion shows the map, not the engine: see test_brain_peel.py
@pytest.mark.parametrize("reduced", [False])
def test_touch_physics_leans_drags_and_returns_to_rest(tmp_path, demo_page, reduced):  # noqa: F811
    out = engine_run(tmp_path, demo_page, PROBE, reduced=reduced)
    assert out["errors"] == []
    p = out["probe"]
    assert p["renderer"] == "webgl2", f"no WebGL in this browser: renderer is {p['renderer']}"
    for k in (
        "hover",
        "unhover",
        "selected",
        "grab",
        "dragged",
        "up",
        "released",
        "escRest",
        "end",
    ):
        assert p[k]["stray"] == 0, (k, p[k])  # no page off rest outside the active set
    if reduced:
        assert p["hover"] == REST and p["selected"] == REST  # no lean
    else:
        assert p["hover"]["active"] > 0 and 0 < p["hover"]["far"] <= LEAN
        assert p["selected"]["active"] > 0 and 0 < p["selected"]["far"] <= LEAN
    assert p["unhover"] == REST
    assert p["grab"]["grabbed"] and p["cursor"] == "grabbing"
    d = p["dragged"]
    assert d["grabbed"] == p["grab"]["grabbed"] and 0.11 < d["held"] <= 0.12 + 1e-6, d
    assert p["camStill"]  # the drag moved the page, not the camera
    if reduced:
        assert d["far"] == 0  # no follow
        assert p["up"] == REST  # it snaps back
    elif d["grabbed"] == p["hub"]:
        assert d["far"] > 0.03  # its partners follow past the lean's reach
    assert p["released"]["grabbed"] is None and p["released"]["held"] == 0
    assert p["released"]["far"] <= LEAN  # back to the chosen page's lean (or rest)
    assert p["cursorAfter"] != "grabbing" and p["selAfter"] == p["hub"]  # a grab is not a click
    assert p["grab2"] and p["esc"] == {"grabbed": None, "selected": p["hub"]}
    assert p["escRest"]["held"] == 0 and p["escRest"]["grabbed"] is None
    assert p["plain"] == {"grabbed": None, "turned": True}
    assert p["end"] == REST and p["frames"] == 0  # exactly at rest, and the loop idles
