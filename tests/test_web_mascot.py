# ruff: noqa: E501, F811
"""P2-4: the mascot component (web/src/Mascot.tsx, mascot.css) in the story page `#mascot`. Static
checks on the built files (no <style> in an SVG, the keyframes sit in the built next.css, the reduced
rule), then a real headless Chrome or Edge opens the snapshot (hash-only CSP) and the story page under
the app CSP: each state shows its own pose, reduced motion leaves no animation and no blink, normal
motion does blink. Skipped without node 22+ or a Chromium browser."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from browser_harness import BROWSER, BROWSER_ENV
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_skeleton import live  # noqa: F401  (live is a fixture)

from keepfold.app import server

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
WEB = server.WEB
STATES = ["idle", "wake", "saving", "recall", "sleep"]

DRIVER = r"""
const { spawn } = require('child_process');
const fs = require('fs'), path = require('path');
const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const proc = spawn(cfg.browser, ['--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + cfg.profile,
  '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--disable-sync',
  // CI has no GPU and recent Chrome no longer falls back to software WebGL by itself (local test pages only)
  '--disable-background-networking', '--mute-audio', '--enable-unsafe-swiftshader', '--window-size=1000,700', 'about:blank'], { stdio: 'ignore' });
process.on('exit', () => { try { proc.kill(); } catch (e) { /* gone */ } });  // every exit path, the fatal ones too: a POSIX browser outlives its parent
setTimeout(() => { try { proc.kill(); } catch (e) {}
  process.stdout.write(JSON.stringify({ fatal: 'watchdog: 180 s' }) + '\n', () => process.exit(3)); }, 180000).unref();
(async () => {
  let port = null;
  for (let i = 0; i < 1200 && !port; i++) {
    try { port = fs.readFileSync(path.join(cfg.profile, 'DevToolsActivePort'), 'utf8').split('\n')[0].trim() || null; }
    catch (e) {}
    if (!port) await sleep(50);
  }
  if (!port) throw new Error('no DevToolsActivePort');
  const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const ws = new WebSocket(list.find((t) => t.type === 'page').webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener('open', r));
  let id = 0; const waiting = new Map(); const errors = [];
  ws.addEventListener('message', (m) => {
    const msg = JSON.parse(m.data);
    if (msg.id && waiting.has(msg.id)) { waiting.get(msg.id)(msg); waiting.delete(msg.id); return; }
    const p = msg.params || {};
    if (msg.method === 'Runtime.exceptionThrown') errors.push(p.exceptionDetails.text);
    else if (msg.method === 'Log.entryAdded' && p.entry.level === 'error') errors.push(p.entry.text);
  });
  const send = (method, params) => new Promise((r) => { const i = ++id; waiting.set(i, r); ws.send(JSON.stringify({ id: i, method, params: params || {} })); });
  const ev = async (e) => (await send('Runtime.evaluate', { expression: e, returnByValue: true, awaitPromise: true })).result.result.value;
  for (const d of ['Runtime', 'Log', 'Page']) await send(d + '.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source: `
    window.__csp = []; window.__blinks = 0;
    document.addEventListener('securitypolicyviolation', (e) => window.__csp.push(e.violatedDirective));
    // a headless page draws no frame while nothing asks for one, and its animation clock stands still between frames, so
    // a transition or an animation read then shows its start value: a heartbeat on the browser's own frame call (taken
    // before any test wraps it to count the mascot's frames) keeps the clock moving
    { const beat = window.requestAnimationFrame.bind(window); const tick = () => beat(tick); tick(); }
    document.addEventListener('DOMContentLoaded', () => new MutationObserver((rs) => rs.forEach((r) => {
      if (r.attributeName === 'data-blinking' && r.target.getAttribute('data-blinking') === 'true') window.__blinks++;
    })).observe(document.getElementById('root'), { subtree: true, attributes: true }));` + (cfg.init || '') });
  await send('Emulation.setEmulatedMedia', { features: [
    { name: 'prefers-color-scheme', value: 'light' },
    { name: 'prefers-reduced-motion', value: cfg.reduced ? 'reduce' : 'no-preference' }] });
  await send('Page.navigate', { url: cfg.url });
  for (let i = 0; i < 200 && !(await ev("!!document.querySelector('.mk-story .mascot')")); i++) await sleep(50);
  await sleep(cfg.wait);
  const out = { errors, csp: await ev('window.__csp') };
  out.cells = await ev(`[...document.querySelectorAll('.mascot')].map((s) => ({
    state: s.dataset.state, crop: s.dataset.crop, aria: s.getAttribute('aria-hidden'), vb: s.getAttribute('viewBox'),
    w: s.getAttribute('width'), h: s.getAttribute('height'),
    poses: [...s.querySelectorAll('[data-pose]')].map((g) => g.dataset.pose),
    eyes: s.querySelectorAll('.mk-eye').length, arcs: s.querySelectorAll('.mk-arcs path').length, glad: s.querySelectorAll('.mk-glad path').length,
    ear: s.querySelectorAll('.mk-ear').length, note: s.querySelectorAll('.note').length, big: s.querySelectorAll('.eye').length,
    lidg: s.querySelectorAll('.lidg').length, clips: s.querySelectorAll('clipPath').length,
    recallBits: s.querySelectorAll('.link, .ring, .node, .mk-recall-arcs, .arc1, .arc2').length,
    shadow: s.querySelectorAll('ellipse.shadow').length, legs: s.querySelectorAll('.leg-l, .leg-m, .leg-r').length,
    styles: s.querySelectorAll('style').length }))`);
  out.pets = await ev(`(() => { const pets = [...document.querySelectorAll('.mk-pet')];
    return { count: pets.length, names: [...new Set(pets.map((b) => b.getAttribute('aria-label')))], types: [...new Set(pets.map((b) => b.type))],
      hiddenArt: pets.filter((b) => b.querySelector('svg').getAttribute('aria-hidden') === 'true').length, tabbable: pets.filter((b) => b.tabIndex === 0).length }; })()`);
  out.blinks = await ev('window.__blinks');
  out.animations = await ev(`document.getAnimations().filter((a) => a.effect && a.effect.target &&
    a.effect.target.closest && a.effect.target.closest('.mascot')).length`);
  out.reduced = await ev("matchMedia('(prefers-reduced-motion: reduce)').matches");
  out.styleEls = await ev("document.querySelectorAll('style').length");
  out.steps = [];
  for (const st of cfg.steps || []) {  // a short script: wait, move or click the real mouse (a trusted event), press a key, evaluate, or take a still
    let v = null;  // one entry per step, so a result sits at its step's index
    if (st.wait) await sleep(st.wait);
    else if (st.move) await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: st.move[0], y: st.move[1] });
    else if (st.click) for (const type of ['mousePressed', 'mouseReleased']) await send('Input.dispatchMouseEvent', { type, x: st.click[0], y: st.click[1], button: 'left', clickCount: 1 });
    else if (st.at) {  // [selector, 'click' | 'down' | 'up' | 'move']: the real mouse at the middle of that element
      const [x, y] = await ev(`(() => { const r = document.querySelector(${JSON.stringify(st.at[0])}).getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()`);
      const kinds = { click: ['mousePressed', 'mouseReleased'], down: ['mousePressed'], up: ['mouseReleased'], move: ['mouseMoved'] }[st.at[1]];
      for (const type of kinds) await send('Input.dispatchMouseEvent', { type, x, y, button: type === 'mouseMoved' ? 'none' : 'left', clickCount: 1 });
    }
    else if (st.key) for (const type of ['keyDown', 'keyUp']) await send('Input.dispatchKeyEvent', { type, key: st.key, code: st.key === ' ' ? 'Space' : st.key, windowsVirtualKeyCode: { Enter: 13, ' ': 32 }[st.key], text: type === 'keyDown' ? (st.key === 'Enter' ? '\r' : st.key) : undefined });
    else if (st.view) await send('Emulation.setDeviceMetricsOverride', { width: st.view[0], height: st.view[1], deviceScaleFactor: st.view[2], mobile: false });
    else if (st.shot) {  // a still of the page (or of a clip of it), written where the step says
      const r = await send('Page.captureScreenshot', { format: 'png', clip: st.clip ? { x: st.clip[0], y: st.clip[1], width: st.clip[2], height: st.clip[3], scale: 1 } : undefined });
      fs.writeFileSync(st.shot, Buffer.from(r.result.data, 'base64'));
    }
    else v = await ev(st.ev);
    out.steps.push(v);
  }
  out.inkFill = await ev("getComputedStyle(document.querySelector('.mk-fill-ink')).fill");
  process.stdout.write(JSON.stringify(out) + '\n', () => { try { proc.kill(); } catch (e) {} process.exit(0); });
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) }) + '\n', () => process.exit(2)); });
"""


def _story(
    tmp_path, url: str, reduced: bool = False, wait: int = 300, steps=None, init: str = ""
) -> dict:
    node = shutil.which("node")
    if node is None or BROWSER is None:
        pytest.skip("needs node and a Chromium browser (Chrome or Edge)")
    major = subprocess.run([node, "--version"], capture_output=True, text=True).stdout
    if int((major.strip().lstrip("v").split(".") or ["0"])[0] or 0) < 22:
        pytest.skip("needs node 22 or newer (a global WebSocket)")
    run = tmp_path / f"run-{len(list(tmp_path.glob('run-*')))}"
    run.mkdir()
    (run / "driver.cjs").write_text(DRIVER, encoding="utf-8")
    (run / "cfg.json").write_text(
        json.dumps(
            {
                "browser": BROWSER,
                "profile": str(run / "profile"),
                "url": url,
                "reduced": reduced,
                "wait": wait,
                "steps": steps or [],
                "init": init,
            }
        ),
        encoding="utf-8",
    )
    r = subprocess.run(
        [node, str(run / "driver.cjs"), str(run / "cfg.json")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=BROWSER_ENV,
        timeout=300,
    )
    crashed_on_exit = sys.platform == "win32" and "UV_HANDLE_CLOSING" in (r.stderr or "")
    assert r.returncode == 0 or crashed_on_exit, r.stderr or r.stdout[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert "fatal" not in out, out["fatal"]
    return out


# ---- the built files (no browser) ----


def test_no_style_element_in_the_mascot_source_or_the_built_svg_strings():
    src = (ROOT / "web" / "src" / "Mascot.tsx").read_text(encoding="utf-8")
    assert "<style" not in src and "style=" not in src and 'aria-hidden="true"' in src
    js = (WEB / "next.js").read_text(encoding="utf-8")
    assert (
        js.count("createElement(`style`)") == 1
    )  # React's own hoist path, as test_web_skeleton pins
    assert not re.search(r"<style[^>]*>[^<]*(mk-|mascot)", js)


def test_the_built_css_holds_the_keyframes_and_the_reduced_motion_rule():
    css = (WEB / "next.css").read_text(encoding="utf-8")
    for name in ("blink", "wake-eye", "scan", "happy", "blink-fade"):  # the eyes-only crop
        assert f"@keyframes mascot-{name}" in css, name
    for name in (
        "w-top",
        "s-drop",
        "r-peek",
        "z-lid",
        "breath",
        "hop-sq",
        "hop-h",
        "rattle",
        "stretch",
        "chomp",
        "yawn-lid",
        "shift",
        "peek",
        "glance",
        "twitch",
    ):  # the owner's full box (ported from keepfold.svg), then the reactions and micro-behaviours
        assert f"@keyframes mk-{name}" in css, name
    # reduced motion: the mascot's own selectors get animation none (not the global 120 ms rule)
    m = re.search(
        r"@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{\s*\.mascot[^{]*\{([^}]*)\}", css
    )
    assert m and "animation:none!important" in m[1].replace(" ", "")
    assert re.search(r"@media\s*\(forced-colors:\s*active\)\s*\{\s*\.mascot", css)
    # the palette of the art, fixed (the box's own fill is mixed from two of these, no hex of its own)
    for hexv in ("#141414", "#ddd6c9", "#f3efe6", "#b9b1a1", "#e2492b", "#f6f2ea"):
        assert hexv in css


def test_recall_has_no_tether_no_waves_no_ring_in_the_source_or_the_css():
    src = (ROOT / "web" / "src" / "Mascot.tsx").read_text(encoding="utf-8")
    for gone in ("link", "ring", "node", "mk-recall-arcs", "arc1", "arc2", "rarcs"):
        assert f'className="{gone}' not in src and f'"{gone} ' not in src, gone
    css = (WEB / "next.css").read_text(encoding="utf-8")
    for gone in ("mk-r-link", "mk-r-arc", "mk-r-ring", "mk-r-node", "mk-r-ear"):
        assert f"@keyframes {gone}" not in css, gone


def test_the_mascot_css_stays_within_its_palette_and_animates_no_layout():
    raw = (ROOT / "web" / "src" / "mascot.css").read_text(encoding="utf-8")
    css = re.sub(r"/\*.*?\*/", "", raw, flags=re.DOTALL)
    allowed = {"#141414", "#ddd6c9", "#f3efe6", "#b9b1a1", "#e2492b", "#f6f2ea", "#1b1917"}
    assert {h.lower() for h in re.findall(r"#[0-9a-fA-F]{6}\b", css)} <= allowed
    layout = ("width", "height", "top", "left", "margin", "padding", "filter", "box-shadow")
    for frames in re.findall(r"@keyframes[^{]+\{((?:[^{}]*\{[^}]*\})+)\s*\}", css):
        for prop in layout:
            assert not re.search(rf"(?<![\w-]){prop}\s*:", frames), prop


# ---- the story page in a real browser ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_each_state_renders_its_own_pose_in_both_crops_and_themes(tmp_path, live):
    out = _story(tmp_path, f"http://127.0.0.1:{live.port}/manage?t={live.token}&sky=day#mascot")
    assert out["errors"] == [] and out["csp"] == [] and out["styleEls"] == 0  # next.css is a file
    cells = out["cells"]
    assert len(cells) == 5 * 2 * 2  # states x crops x themes
    for s in STATES:
        for crop in ("full", "eyes"):
            mine = [c for c in cells if c["state"] == s and c["crop"] == crop]
            assert len(mine) == 2
            for c in mine:
                assert c["aria"] == "true" and c["poses"] == [s] and c["styles"] == 0
                full = crop == "full"
                if not full:
                    assert (c["vb"], c["w"], c["h"]) == ("186 145 64 48", "64", "48")
                    assert c["shadow"] == 0 and c["legs"] == 0 and c["ear"] == 1
                else:
                    assert c["vb"] == "100 0 190 268" and c["shadow"] == 1 and c["legs"] == 3
                    assert c["ear"] == 0
                # what each pose shows: the eyes crop has eyes (and ^ ^ to swap in), or shut or happy arcs; the full
                # box is awake in idle (closed lid, open eyes) and has its eyes in every state, the slip, no recall bits
                eyes_pose = s in ("idle", "wake", "recall")
                assert c["eyes"] == (2 if eyes_pose and not full else 0)
                assert c["glad"] == (2 if eyes_pose and not full else 0)
                assert c["arcs"] == (2 if s in ("saving", "sleep") and not full else 0)
                assert c["big"] == (2 if full else 0)
                assert c["lidg"] == (1 if s == "idle" and full else 0)
                assert c["note"] == (1 if s in ("saving", "recall") and full else 0)
                assert c["recallBits"] == 0 and c["clips"] == (1 if full else 0)
    assert out["inkFill"] == "rgb(20, 20, 20)"
    # pettable: the big mascots are buttons named "Say hi to Keepfold"; the art inside stays hidden from a reader
    assert out["pets"] == {
        "count": 10,
        "names": ["Say hi to Keepfold"],
        "types": ["button"],
        "hiddenArt": 10,
        "tabbable": 10,
    }


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_light_lid_has_a_stone_outline_and_a_box_a_touch_brighter_than_the_face_tone(
    tmp_path, live
):
    probe = (
        "[...document.querySelectorAll('.mk-panel')].map((p) => { "
        "const b = p.querySelector('.mascot[data-state=idle][data-crop=full] .lidg .mk-box');"
        " const c = getComputedStyle(b); return [p.dataset.theme, c.stroke, c.strokeWidth, c.fill]; })"
    )
    out = _story(tmp_path, _page(live), steps=[{"ev": probe}])
    (light, light_stroke, light_w, light_fill), (dark, _, _, dark_fill) = out["steps"][0]
    assert (light, dark) == ("light", "dark")
    assert light_stroke == "rgb(185, 177, 161)" and light_w == "1.25px"  # the crease tone
    assert dark_fill == "rgb(221, 214, 201)"  # the dark theme keeps the art's face tone
    assert light_fill != dark_fill  # the light box leans to the ivory of the flap


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_recall_in_the_browser_has_one_slip_and_no_tether_waves_ring_or_node(tmp_path, live):
    probe = (
        "[...document.querySelectorAll('.mascot[data-state=recall][data-crop=full]')].map((s) => "
        "[s.querySelectorAll('.link, .ring, .node, .mk-recall-arcs, .arc1, .arc2').length, "
        "s.querySelectorAll('.note').length, getComputedStyle(s.querySelector('.note path')).fill])"
    )
    out = _story(tmp_path, _page(live), steps=[{"ev": probe}])
    assert out["steps"][0] == [[0, 1, "rgb(226, 73, 43)"]] * 2  # one vermilion slip, in both themes


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_reduced_motion_keeps_only_the_blink_as_a_quick_fade_and_no_frame_or_gaze(tmp_path, live):
    """A still face is still: with the preference on, the mascots ask for no frame though the pointer moves, the eyes never
    leave the centre, no breath or micro-behaviour runs (every layer's animation-name is none); only the blink stays, as a fade."""
    layers = (
        "[...document.querySelectorAll('.mascot[data-crop=full] :is(.breath, .body, .rig, .act, .lidg, .shadow)')]"
        ".map((e) => getComputedStyle(e).animationName)"
    )
    names = (
        "[...new Set(document.getAnimations().filter((a) => a.effect.target.closest('.mascot'))"
        ".map((a) => a.animationName))]"
    )
    fidget = "[...document.querySelectorAll('.mascot[data-state=idle]')].map((m) => m.dataset.fidget || '')"
    out = _story(
        tmp_path,
        _page(live),
        reduced=True,
        init=COUNT,
        steps=[
            RESET,
            {"move": [950, 40]},
            {"wait": 1500},
            COUNTS,
            {"ev": GAZE},
            {"ev": layers},
            {"ev": names},
            {"ev": fidget},
        ],
    )
    s = out["steps"]
    assert out["errors"] == [] and s[3][1] == 0  # no frame
    assert all(g == ["", ""] for g in s[4])
    assert set(s[5]) == {"none"}
    assert set(s[6]) <= {"mascot-blink-fade"}  # the blink fade is all that runs
    assert out["blinks"] >= 2  # the blink wait is 150-250 ms here: it fires many times in 1.5 s
    assert set(s[7]) == {""}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_reduced_motion_a_tap_swaps_the_expression_and_plays_the_sound_with_no_movement(
    tmp_path, live
):
    face = (
        f"(() => {{ const s = document.querySelector('{PET} .mascot'); return [s.dataset.react || '', "
        "getComputedStyle(s.querySelector('.glad')).opacity, getComputedStyle(s.querySelector('.eyes')).opacity, "
        "getComputedStyle(s.querySelector('.act')).transform, getComputedStyle(s.querySelector('.act')).animationName]; })()"
    )
    out = _story(
        tmp_path,
        _page(live),
        reduced=True,
        init=COUNT + HOLD + "localStorage.setItem('keepfold-sound', 'subtle');",
        steps=[
            {"at": [PET, "click"]},
            until(
                f"getComputedStyle(document.querySelector('{PET} .mascot .glad')).opacity === '1'",
                face,
            ),
            until("window.__ac >= 1", "window.__ac"),
            RELEASE,
            until(f"!{REACT}", face),
            {"ev": face},
        ],
    )
    s = out["steps"]
    assert s[1][0:3] == ["hop", "1", "0"]  # ^ ^ in, the open eyes out...
    assert (
        s[1][3] in ("none", "matrix(1, 0, 0, 1, 0, 0)") and s[1][4] == "none"
    )  # ...and the body still
    assert s[2] == 1  # the tap sound still plays: its AudioContext was made by that gesture
    assert s[4][0] == ""  # and once its timer runs, the reaction is over


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_normal_motion_blinks_breathes_and_animates_under_the_app_csp(tmp_path, live):
    """The control for the tests above: the same page without the preference does move."""
    breath = (
        "[...document.querySelectorAll('.mascot[data-state=idle][data-crop=full] .breath')]"
        ".map((e) => e.getAnimations().map((a) => a.animationName + ':' + a.playState).join())"
    )
    out = _story(
        tmp_path,
        f"http://127.0.0.1:{live.port}/manage?t={live.token}&sky=day#mascot-fast",
        reduced=False,
        wait=1500,
        steps=[{"ev": breath}],
    )
    assert out["reduced"] is False and out["errors"] == [] and out["csp"] == []
    # 4 idle mascots (full box and eyes crop, two themes), each blinking at least once in 1.5 s
    assert out["blinks"] >= 4
    assert out["animations"] >= 1  # the recall scan runs for as long as the state is recall
    assert out["steps"][0] == ["mk-breath:running"] * 2  # the chest breathes in both themes
    assert out["styleEls"] == 0  # the app serves next.css as a file: no inline style


# ---- the six states: pausing, gaze, rest, moods and the sound gate (the story page, real mouse events) ----

COUNT = """
  window.__t = 0; window.__f = 0; window.__ac = 0; window.__micro = 0;
  const st = window.setTimeout.bind(window);
  window.setTimeout = (f, ms, ...a) => { if (ms >= 100 && ms <= 20000) window.__t++; if (ms >= 15000 && ms <= 30000) window.__micro++; return st(f, ms, ...a); };
  const rf = window.requestAnimationFrame.bind(window);
  window.requestAnimationFrame = (f) => { window.__f++; return rf(f); };
  const AC = window.AudioContext;
  window.AudioContext = class extends AC { constructor(...a) { super(...a); window.__ac++; } };
"""
RESET = {"ev": "window.__t = 0; window.__f = 0; 0"}
COUNTS = {"ev": "[window.__t, window.__f]"}
IDLE_EYES = ".mascot[data-state=idle][data-crop=eyes]"
IDLE_FULL = ".mascot[data-state=idle][data-crop=full]"
GAZE = f"[...document.querySelectorAll('{IDLE_EYES}')].map((m) => [m.style.getPropertyValue('--gx'), m.style.getPropertyValue('--gy')])"
MOODS = f"[...document.querySelectorAll('{IDLE_EYES}')].map((m) => m.dataset.mood || '')"
# the light panel's first big mascot, a button: where the real mouse taps
PET = ".mk-panel[data-theme=light] .mk-pet:first-of-type"
REACT = f"document.querySelector('{PET} .mascot').dataset.react || ''"
PRESS = f"document.querySelector('{PET} .mascot').dataset.press || ''"

# a wait longer than the 240 ms transition: the eyes have arrived
SETTLE = {"wait": 600}


def until(cond: str, value: str | None = None, ms: int = 5000) -> dict:
    """Poll the JS expression `cond` every 30 ms (up to `ms`), then evaluate `value` (by default `cond` itself). A loaded
    machine draws its frames late, so a transition or an animation is waited for, not timed."""
    return {
        "ev": "new Promise((r) => { const t0 = Date.now(); "
        f"const f = () => ({cond}) || Date.now() - t0 > {ms} ? r({value or cond}) : setTimeout(f, 30); f(); }})"
    }


# A reaction, a mood or a yawn is held by a page timer of 0.3 to 1.8 s, and a starved renderer stalls for a second at a
# time: a value read after a fixed wait, or one polled for, can be gone before it is read. HOLD keeps those timers until
# the test lets them go (window.__release), so the state it asks about stays put and the clear is waited for after.
HOLD = """
  window.__held = []; window.__hold = true;
  { const st = window.setTimeout.bind(window);
    window.setTimeout = (f, ms, ...a) => (window.__hold && [300, 900, 1000, 1100, 1600, 1800].includes(ms)) ? (window.__held.push(() => f(...a)), 0) : st(f, ms, ...a); }
  window.__release = () => { window.__hold = false; window.__held.splice(0).forEach((f) => f()); };
"""
RELEASE = {"ev": "window.__release(); 0"}


SOUND_BUILT = until(
    "window.__ac >= 1", "window.__ac"
)  # a sound is made after the press paints, not inside the click


# built with the DOM and CSSOM: the app CSP refuses a style attribute written as markup
KEEP_BUTTON = (
    "(() => { const b = document.createElement('button'); b.dataset.sound = 'keep'; b.textContent = 'k'; "
    "Object.assign(b.style, { position: 'fixed', left: '10px', top: '10px', width: '90px', height: '44px', zIndex: 9 }); "
    "document.body.append(b); })(); 0"
)


def _page(live) -> str:
    # the day sky, whatever the clock says: after dusk the mascot rests and a tap stretches
    return f"http://127.0.0.1:{live.port}/manage?t={live.token}&sky=day#mascot-fast"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_eyes_follow_the_pointer_within_the_cap(tmp_path, live):
    tilt = f"[...document.querySelectorAll('{IDLE_FULL}')].map((m) => parseFloat(m.style.getPropertyValue('--tilt')))"
    turn = f"getComputedStyle(document.querySelector('{IDLE_EYES} .mk-eyes')).transform"
    out = _story(
        tmp_path,
        _page(live),
        steps=[
            {"move": [980, 10]},
            SETTLE,
            {"ev": GAZE},
            until(
                f"{turn} !== 'matrix(1, 0, 0, 1, 0, 0)'", turn
            ),  # the transition runs on frames: wait for it
            {"ev": tilt},
        ],
    )
    gaze = [[float(x), float(y)] for x, y in out["steps"][2]]
    assert len(gaze) == 2 and all(0 < x <= 4 and abs(y) <= 3 for x, y in gaze)
    assert out["steps"][3] not in ("none", "matrix(1, 0, 0, 1, 0, 0)")
    assert all(0 < t <= 2.5 for t in out["steps"][4])  # the box turns a couple of degrees toward it


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_lid_cracks_in_curiosity_only_when_the_pointer_is_close(tmp_path, live):
    crack = f"parseFloat(document.querySelector('{PET} .mascot').style.getPropertyValue('--curious') || 0)"
    lid = f"getComputedStyle(document.querySelector('{PET} .mascot .lidg')).transform"
    out = _story(
        tmp_path,
        _page(live),
        steps=[
            {"move": [980, 600]},
            SETTLE,
            {"ev": crack},
            {"at": [PET, "move"]},
            SETTLE,
            {"ev": crack},
            until(
                f"{lid} !== 'matrix(1, 0, 0, 1, 0, 0)'", lid
            ),  # the lid's transition runs on frames: wait for it
        ],
    )
    far, near, matrix = out["steps"][2], out["steps"][5], out["steps"][6]
    assert far == 0 and 8 <= near <= 11  # about 10 degrees of lift when the pointer is on it
    assert matrix.startswith("matrix(") and matrix != "matrix(1, 0, 0, 1, 0, 0)"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_blurred_window_and_an_off_screen_mascot_pause_everything_and_focus_wakes_it(
    tmp_path, live
):
    paused = "[...document.querySelectorAll('.mascot')].map((m) => m.dataset.paused === 'true')"
    running = (
        "document.getAnimations().filter((a) => a.playState === 'running' && a.effect && a.effect.target && "
        "a.effect.target.closest && a.effect.target.closest('.mascot')).length"
    )
    breath = (
        f"[...document.querySelectorAll('{IDLE_FULL} .breath')]"
        ".map((e) => e.getAnimations().map((a) => a.playState).join())"
    )
    out = _story(
        tmp_path,
        _page(live),
        init=COUNT,
        steps=[
            {"ev": breath},
            {"ev": "window.dispatchEvent(new Event('blur')); 0"},
            until(
                f"{paused}.every(Boolean)"
            ),  # the pause lands after a render: count only once it has
            RESET,
            {"wait": 900},
            COUNTS,
            {"ev": paused},
            {"ev": running},
            {"ev": breath},
            {"ev": "window.dispatchEvent(new Event('focus')); 0"},
            until("window.__t >= 1", "window.__t"),
            until(f"!{paused}.some(Boolean)", paused),
            until(f"{breath}.every((b) => b === 'running')", breath),
            {"ev": "document.querySelector('.mk-panel').style.display = 'none'; 0"},
            until(f"{paused}.filter(Boolean).length === 10", paused),
        ],
    )
    s = out["steps"]
    assert s[0] == ["running"] * 2  # the chest breathes while the mascot is awake
    assert s[5] == [0, 0]  # no new timer and no frame while the window has no focus
    assert all(s[6]) and s[7] == 0  # every mascot paused, no animation running
    assert s[8] == ["paused"] * 2  # and the breath with them
    assert s[10] >= 1 and not any(s[11])  # focus again: timers resume, nothing is paused
    assert s[12] == ["running"] * 2
    assert (
        s[14] == [True] * 10 + [False] * 10
    )  # the hidden panel's ten are off-screen, the other ten are not


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_hidden_page_pauses_every_mascot_and_stops_its_timers(tmp_path, live):
    flip = (
        "Object.defineProperty(document, 'hidden', { configurable: true, get: () => %s }); "
        "document.dispatchEvent(new Event('visibilitychange')); 0"
    )
    paused = "[...document.querySelectorAll('.mascot')].map((m) => m.dataset.paused === 'true')"
    out = _story(
        tmp_path,
        _page(live),
        init=COUNT,
        steps=[
            {"ev": flip % "true"},
            until(
                f"{paused}.every(Boolean)"
            ),  # the pause lands after a render: count only once it has
            RESET,
            {"wait": 900},
            COUNTS,
            {"ev": paused},
            {"ev": flip % "false"},
            until("window.__t >= 1", "window.__t"),
            until(f"!{paused}.some(Boolean)", paused),
        ],
    )
    s = out["steps"]
    assert s[4] == [0, 0] and all(s[5])
    assert s[7] >= 1 and not any(s[8])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(("pref", "micro"), [(None, True), ("on", True), ("off", False)])
def test_the_micro_behaviours_are_on_by_default_and_off_when_the_pref_says_off(
    tmp_path, live, pref, micro
):
    init = COUNT + (f"localStorage.setItem('keepfold-fidget', '{pref}');" if pref else "")
    out = _story(tmp_path, _page(live), init=init, steps=[{"ev": "window.__micro"}])
    assert out["errors"] == []
    # the micro-behaviour timer waits 15-30 s: one is scheduled per awake idle mascot, or none at all
    assert (out["steps"][0] >= 1) is micro and (micro or out["steps"][0] == 0)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_tap_squishes_then_reacts_then_clears_and_never_blocks_the_click(tmp_path, live):
    seen = (
        "window.__seen = []; for (const t of ['pointerdown', 'pointerup', 'click']) "
        "document.addEventListener(t, (e) => window.__seen.push([t, e.defaultPrevented]), { passive: false }); 0"
    )
    act = f"getComputedStyle(document.querySelector('{PET} .mascot .act')).transform"
    out = _story(
        tmp_path,
        _page(live),
        init=COUNT + HOLD,
        steps=[
            {"ev": seen},
            {"at": [PET, "down"]},
            until(f"{act} === 'matrix(1.08, 0, 0, 0.9, 0, 0)'", f"[{PRESS}, {act}]"),
            {"at": [PET, "up"]},
            {"ev": f"[{PRESS}, {REACT}]"},
            RELEASE,
            until(f"!{REACT}", REACT),
            {"ev": "window.__seen"},
        ],
    )
    s = out["steps"]
    assert s[2] == ["true", "matrix(1.08, 0, 0, 0.9, 0, 0)"]  # pressed: squished from the feet
    assert s[4] == ["", "hop"]  # released: the press ends, the hop begins
    assert s[6] == ""  # and once its timer runs, the react state has cleared
    # the page saw every event, none of them cancelled: a mascot inside a link or a button never swallows the click
    assert [e[0] for e in s[7]] == ["pointerdown", "pointerup", "click"]
    assert not any(e[1] for e in s[7])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_five_quick_taps_make_it_flustered_then_taps_only_squish_for_a_while(tmp_path, live):
    tab = f"getComputedStyle(document.querySelector('{PET} .mascot .tab')).opacity"
    click = {"at": [PET, "click"]}
    # the streak and the cool-down are measured on performance.now, which a starved driver stretches: the page's clock is
    # a manual one that stands still for the five taps and then only `at(ms)` moves it (ms after the fifth tap)
    clock = """
      { let now = 1e6; performance.now = () => now; window.__t5 = now; window.__at = (ms) => { now = window.__t5 + ms; }; }
    """
    at = lambda ms: {"ev": f"window.__at({ms}); 0"}  # noqa: E731
    out = _story(
        tmp_path,
        _page(live),
        init=HOLD + clock,
        steps=[
            click,
            click,
            click,
            click,
            {"ev": REACT},
            click,
            until(f"{tab} === '1'", f"[{REACT}, {tab}]"),  # the tab out like a little tongue
            RELEASE,  # the rattle (1.1 s) is over: it straightened up
            until(f"!{REACT}", REACT),
            at(1300),
            click,  # inside the 1.5 s cool-down: it squishes, nothing more
            {"ev": REACT},
            RELEASE,
            until(f"!{REACT}", REACT),
            at(2800),  # the cool-down is over
            {"ev": "window.__hold = true; 0"},
            click,
            {"ev": REACT},
        ],
    )
    s = out["steps"]
    assert s[4] == "hop" and s[6] == ["flustered", "1"]
    assert s[8] == "" and s[11] == "" and s[13] == "" and s[17] == "hop"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_new_tap_retargets_the_running_reaction_and_taps_never_queue(tmp_path, live):
    anim = f"document.querySelector('{PET} .mascot .act').getAnimations().find((a) => a.animationName === 'mk-hop-sq')"
    out = _story(
        tmp_path,
        _page(live),
        init=HOLD,
        steps=[
            {"at": [PET, "click"]},
            until(
                f"{anim} && !{anim}.pending && {anim}.currentTime >= 100",
                f"(window.__t1 = {anim}.startTime)",
            ),
            {"at": [PET, "click"]},
            # a new animation, started after the first one, though the first had not ended: the tap retargeted it
            until(
                f"{anim} && !{anim}.pending && {anim}.startTime > window.__t1",
                f"{anim}.startTime > window.__t1",
            ),
            RELEASE,
            until(
                f"!{REACT}",
                f"[{REACT}, document.querySelector('{PET} .mascot .act').getAnimations().length]",
            ),
        ],
    )
    s = out["steps"]
    assert s[1] > 0 and s[3] is True
    assert s[5] == ["", 0]  # one reaction ran, and nothing is waiting behind it


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_enter_and_space_on_the_pettable_button_are_one_tap_each(tmp_path, live):
    focus = f"document.querySelector('{PET}').focus(); document.activeElement === document.querySelector('{PET}')"
    label = f"[document.querySelector('{PET}').getAttribute('aria-label'), document.querySelector('{PET}').type]"
    out = _story(
        tmp_path,
        _page(live),
        init=HOLD,
        steps=[
            {"ev": focus},
            {"ev": label},
            {"key": "Enter"},
            {"ev": REACT},
            RELEASE,
            until(f"!{REACT}", REACT),
            {"ev": "window.__hold = true; 0"},
            {"key": " "},
            {"ev": REACT},
        ],
    )
    s = out["steps"]
    assert s[0] is True and s[1] == ["Say hi to Keepfold", "button"]
    assert s[3] == "hop" and s[5] == "" and s[8] == "hop"  # Enter and Space are each one tap


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_eye_crops_only_swap_the_expression_and_flash_the_dog_ear(tmp_path, live):
    crop = ".mk-panel[data-theme=light] .mascot[data-state=idle][data-crop=eyes]"
    ear = f"getComputedStyle(document.querySelector('{crop} .mk-ear')).opacity"
    glad = f"getComputedStyle(document.querySelector('{crop} .mk-glad')).opacity"
    react = f"document.querySelector('{crop}').dataset.react || ''"
    probe = f"[{react}, {ear}, {glad}]"
    out = _story(
        tmp_path,
        _page(live),
        init=HOLD,
        steps=[
            {"ev": probe},
            {"at": [crop, "click"]},
            until(f"{ear} === '1' && {glad} === '1'", probe),
            RELEASE,
            until(f"!{react}", probe),
        ],
    )
    s = out["steps"]
    assert (
        s[0] == ["", "0", "0"] and s[2] == ["glad", "1", "1"] and s[4][0] == ""
    )  # and it lets go again


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_at_night_it_yawns_then_rests_and_a_tap_wakes_it_for_a_stretch(tmp_path, live):
    rest = (
        f"[...document.querySelectorAll('{IDLE_FULL}')]"
        ".map((m) => [m.dataset.yawn || '', m.dataset.rest || ''])"
    )
    sink = f"getComputedStyle(document.querySelector('{PET} .mascot .body')).translate"
    out = _story(
        tmp_path,
        _page(live),
        # the yawn must end by itself: the stretch's timer is held from the tap on
        init=HOLD + "window.__hold = false;",
        steps=[
            {"ev": "document.documentElement.dataset.sky = 'night'; 0"},
            until(
                f"{rest}.every((m) => m[0] === 'true')", rest
            ),  # the yawn first: standing, not yet resting
            until(f"{rest}.every((m) => m[1] === 'true')", rest),  # then the crouched rest
            until(f"{sink} === '0px 12px'", sink),  # the body sits lower on its half-folded legs
            {"ev": "window.__hold = true; 0"},
            {"at": [PET, "click"]},
            {"ev": REACT},
            RELEASE,
            until(
                f"!{REACT}",
                f"[{REACT}, document.querySelector('{PET} .mascot').dataset.rest || '']",
            ),
        ],
    )
    s = out["steps"]
    assert all(y == "true" and r == "" for y, r in s[1])
    assert all(y == "" and r == "true" for y, r in s[2])
    assert s[3] == "0px 12px"
    assert s[6] == "stretch" and s[8] == [
        "",
        "true",
    ]  # a tap wakes it for a stretch, then back to rest


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_drag_over_the_window_makes_it_hungry_and_dragleave_lets_go(tmp_path, live):
    drag = (
        "(type, x, y) => { const dt = new DataTransfer(); dt.setData('text/plain', 'a link'); "
        "document.body.dispatchEvent(new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt, clientX: x, clientY: y })); }"
    )
    hungry = (
        "[...document.querySelectorAll('.mascot[data-crop=full]')].filter((m) => m.dataset.hungry === 'true')"
        ".map((m) => m.dataset.state)"
    )
    looks = f"[...document.querySelectorAll('{IDLE_FULL}')].map((m) => parseFloat(m.style.getPropertyValue('--gx')))"
    lid = f"getComputedStyle(document.querySelector('{PET} .mascot .lidg')).transform"
    keep_over = "window.__iv = setInterval(() => window.__drag('dragover', 900, 300), 100); 0"  # a drag repeats dragover
    out = _story(
        tmp_path,
        _page(live),
        steps=[
            {"ev": f"window.__drag = {drag}; window.__drag('dragenter', 900, 300); {keep_over}"},
            until(f"{hungry}.length >= 4", hungry),
            until(
                f"{looks}.every((g) => g > 0)", looks
            ),  # the eyes lock on the drag (to the right of the mascots)
            until(f"{lid} !== 'matrix(1, 0, 0, 1, 0, 0)'", lid),  # the lid pops open
            {"ev": "clearInterval(window.__iv); window.__drag('dragleave', 0, 0); 0"},
            until(f"{hungry}.length === 0", hungry),
            {"ev": "window.__drag('dragover', 900, 300); 0"},
            until(f"{hungry}.length >= 4", hungry),
            {"ev": "window.__drag('drop', 900, 300); 0"},  # a drop that nothing accepts
            until(f"{hungry}.length === 0", hungry),
            {"ev": REACT},
        ],
    )
    s = out["steps"]
    assert out["errors"] == []
    assert (
        set(s[1]) == {"idle", "wake"} and len(s[1]) == 4
    )  # the awake idle and wake boxes lean in, in both themes
    assert all(g > 0 for g in s[2]) and s[3] != "matrix(1, 0, 0, 1, 0, 0)"
    assert s[5] == [] and set(s[7]) == {"idle", "wake"} and s[9] == []
    assert s[10] == ""  # nothing took the drop: no chomp, no faked save


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_drop_that_an_existing_zone_takes_is_a_chomp(tmp_path, live):
    zone = (
        "(() => { const z = document.createElement('div'); z.className = 'drop'; z.textContent = 'zone'; "
        "Object.assign(z.style, { position: 'fixed', right: '10px', top: '300px', width: '120px', height: '80px' }); "
        "document.body.append(z); })(); 0"
    )
    drop = (
        "(() => { const dt = new DataTransfer(); dt.items.add(new File(['x'], 'note.txt')); "
        "document.querySelector('.drop').dispatchEvent(new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt })); })(); 0"
    )
    out = _story(
        tmp_path,
        _page(live),
        init=HOLD,
        steps=[{"ev": zone}, {"ev": drop}, {"ev": REACT}, RELEASE, until(f"!{REACT}", REACT)],
    )
    assert out["steps"][2] == "chomp" and out["steps"][4] == ""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_night_rests_a_keep_folds_and_typing_listens(tmp_path, live):
    rest = "[...document.querySelectorAll('.mascot')].filter((m) => m.dataset.rest === 'true').map((m) => m.dataset.state)"
    press = "document.querySelector('button[data-sound]').dispatchEvent(new PointerEvent('pointerdown', { bubbles: true })); 0"
    dock = (
        "(() => { const d = document.createElement('div'); d.setAttribute('data-dock', ''); "
        "Object.assign(d.style, { position: 'fixed', left: '10px', top: '70px' }); "
        "d.innerHTML = '<input id=dk>'; document.body.append(d); })(); 0"
    )

    def typed(text, data):  # one typed change: the value, then an input event
        value, kind = json.dumps(text), json.dumps(data)
        return {
            "ev": f"(() => {{ const f = document.getElementById('dk'); f.value = {value}; "
            f"f.dispatchEvent(new InputEvent('input', {{ bubbles: true, data: {kind} }})); }})(); 0"
        }

    gx = f"[...document.querySelectorAll('{IDLE_FULL}')].map((m) => parseFloat(m.style.getPropertyValue('--gx')))"
    ear = f"getComputedStyle(document.querySelector('{PET} .mascot .lidg')).transform"
    # data-twitch lasts 240 ms, so a read 60 ms after the space can land after it is gone on a slow runner: count the times it was set instead
    watch = (
        "window.__tw = 0; new MutationObserver((rs) => rs.forEach((r) => { if (r.oldValue === null) window.__tw++; })).observe("
        "document.body, { subtree: true, attributes: true, attributeOldValue: true, attributeFilter: ['data-twitch'] }); 0"
    )
    twitch = "window.__tw"
    # a fold lasts 300 ms and a starved page can read it a second late: every mood the idle mascots take is logged as it is set
    # (one snapshot per change, after React has set them all) and the steps wait for the log
    moods = (
        "window.__moods = []; document.addEventListener('DOMContentLoaded', () => new MutationObserver(() => { "
        f"const m = {MOODS}; if (m.some(Boolean)) window.__moods.push(m); "
        "}).observe(document.getElementById('root'), { subtree: true, attributes: true, attributeFilter: ['data-mood'] })); "
    )
    out = _story(
        tmp_path,
        _page(live),
        init=moods,
        steps=[
            {"ev": "document.documentElement.dataset.sky = 'night'; 0"},
            {"wait": 200},
            {"ev": rest},
            {"ev": "document.documentElement.dataset.sky = 'day'; 0"},
            {"ev": KEEP_BUTTON},
            {"ev": dock + "; " + watch},
            {"ev": press},
            until("window.__moods.length >= 1", "window.__moods[0]"),
            {"ev": "document.querySelector('button[data-sound]').click(); 0"},
            until("window.__moods.length >= 2", "window.__moods[1]"),
            until(f"{MOODS}.every((m) => !m)", MOODS),
            typed("ab", "b"),
            until("window.__moods.length >= 3", "window.__moods[2]"),
            {"ev": gx},
            until(
                f"{ear} !== 'matrix(1, 0, 0, 1, 0, 0)'", ear
            ),  # the lid's transition runs on frames: wait for it
            {"ev": "window.__tw = 0; " + typed("ab cd", " ")["ev"]},
            {"wait": 60},
            {"ev": twitch},
            typed("x" * 60, "x"),
            {"wait": 100},
            {"ev": gx},
            {
                "ev": "document.getElementById('dk').dispatchEvent(new FocusEvent('focusout', { bubbles: true })); 0"
            },
            {"wait": 100},
            {"ev": MOODS},
        ],
    )
    s = out["steps"]
    assert out["errors"] == []
    assert s[2] and set(s[2]) == {"idle"}  # night: only the calm idle mascots rest
    assert set(s[7]) == {"anticipate"} and set(s[9]) == {"fold"} and set(s[10]) == {""}
    assert set(s[12]) == {"listen"}
    assert all(-4 <= g < -3 for g in s[13])  # a short text: the eyes at the far left
    assert s[14] not in (
        "none",
        "matrix(1, 0, 0, 1, 0, 0)",
    )  # the lid cracks open like a perked ear
    assert s[17] >= 1  # a space twitches the lid
    assert all(g == 4 for g in s[20])  # a long text: the eyes at the far right, never past the cap
    assert set(s[23]) == {""}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(("mode", "made"), [("subtle", 1), ("tactile", 1), ("off", 0)])
def test_no_audio_context_before_a_real_gesture_and_none_at_all_when_off(
    tmp_path, live, mode, made
):
    out = _story(
        tmp_path,
        _page(live),
        init=COUNT + f"localStorage.setItem('keepfold-sound', '{mode}');",
        steps=[
            {"ev": KEEP_BUTTON},
            {
                "ev": "document.querySelector('button[data-sound]').click(); window.__ac"
            },  # a script's click is no gesture
            {"wait": 100},
            {"click": [50, 30]},  # the real mouse
            SOUND_BUILT if made else {"wait": 150},  # the sound is made after the press paints
            {"ev": "window.__ac"},
            {"click": [50, 30]},
            {"wait": 150},
            {"ev": "window.__ac"},
        ],
    )
    s = out["steps"]
    assert out["errors"] == [] and out["csp"] == []
    assert s[1] == 0 and s[5] == made and s[8] == made  # one context for the whole page, never more


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(("mode", "made"), [("subtle", 1), ("off", 0)])
def test_a_tap_on_the_mascot_plays_the_tap_sound_unless_the_mode_is_off(tmp_path, live, mode, made):
    out = _story(
        tmp_path,
        _page(live),
        init=COUNT + f"localStorage.setItem('keepfold-sound', '{mode}');",
        steps=[
            {"ev": "window.__ac"},
            {"at": [PET, "click"]},
            SOUND_BUILT if made else {"wait": 150},
            {"ev": "window.__ac"},
        ],
    )
    assert out["steps"][0] == 0 and out["steps"][3] == made


# ---- the shots page ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_shots_page_shows_every_state_and_reaction_in_both_themes(tmp_path, live):
    url = f"http://127.0.0.1:{live.port}/manage?t={live.token}&sky=day#mascot-shots-still"
    names = (
        "[...document.querySelectorAll('.mk-panel')]"
        ".map((p) => [...p.querySelectorAll('[data-cell]')].map((c) => c.dataset.cell))"
    )
    attrs = (
        "[...document.querySelectorAll('.mk-panel[data-theme=light] [data-cell]')].map((c) => { const m = c.querySelector('.mascot');"
        " return [c.dataset.cell, m.dataset.state, m.dataset.react || '', m.dataset.fidget || '', m.dataset.hungry || '',"
        " m.dataset.mood || '', m.dataset.rest || '', m.dataset.press || '', m.dataset.yawn || '']; })"
    )
    # a held reaction lapses after 1 s (the still plays each once), and the headless page mounts 42 mascots late: HOLD keeps them
    out = _story(tmp_path, url, wait=100, init=HOLD, steps=[{"ev": names}, {"ev": attrs}])
    assert out["errors"] == []
    light, dark = out["steps"][0]
    assert light == dark and len(light) == 21
    for want in (
        "idle", "wake", "saving", "recall", "sleep", "yawn", "rest", "shift", "glance", "peek", "press",
        "tap", "flustered", "night tap", "chomp", "hungry", "listening", "eyes idle", "eyes saving",
        "eyes recall", "eyes tap",
    ):  # fmt: skip
        assert want in light, want
    by = {row[0]: row for row in out["steps"][1]}
    assert by["shift"][3] == "shift" and by["glance"][3] == "glance" and by["peek"][3] == "peek"
    assert by["hungry"][4] == "true" and by["listening"][5] == "listen" and by["rest"][6] == "true"
    assert by["press"][7] == "true" and by["yawn"][8] == "true"
    assert by["tap"][2] == "hop" and by["flustered"][2] == "flustered" and by["chomp"][2] == "chomp"
    assert by["night tap"][2] == "stretch" and by["eyes tap"][2] == "glad"


def test_the_resting_box_shows_a_sliver_of_the_vermilion_tab_at_the_lid_seam_and_no_other_pose_does():
    """Review 21 Dec: at 40 px the closed box read as a flat cube. At rest (idle, full box) a sliver of the tab shows below the seam
    crease, inside the lid group so it lifts with the lid; it is static, so reduced motion needs nothing; wake, sleep, saving and recall
    draw none, and the tab itself still shows only in the flustered face."""
    src = (ROOT / "web" / "src" / "Mascot.tsx").read_text(encoding="utf-8")
    assert src.count('className="sliver mk-fill-red"') == 1
    idle = src.split("case 'idle':")[1].split("case 'wake':")[0]
    assert '<g className="lidg"><Top /><path className="sliver mk-fill-red"' in idle
    assert "sliver" not in src.split("case 'wake':")[1]
    css = (ROOT / "web" / "src" / "mascot.css").read_text(encoding="utf-8")
    assert "sliver" not in css  # no animation, no opacity rule: it is just drawn
    assert (
        ".mascot[data-state='idle'] :is(.glad, .pop, .tab){opacity:0}" in css
    )  # the real tab stays hidden at rest
