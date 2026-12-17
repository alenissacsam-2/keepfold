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
  process.stdout.write(JSON.stringify({ fatal: 'watchdog: 90 s' }) + '\n', () => process.exit(3)); }, 90000).unref();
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
    document.addEventListener('DOMContentLoaded', () => new MutationObserver((rs) => rs.forEach((r) => {
      if (r.attributeName === 'data-blinking' && r.target.getAttribute('data-blinking') === 'true') window.__blinks++;
    })).observe(document.getElementById('root'), { subtree: true, attributes: true }));` });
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
    eyes: s.querySelectorAll('.mk-eye').length, arcs: s.querySelectorAll('.mk-arcs path').length,
    note: s.querySelectorAll('.note').length, big: s.querySelectorAll('.eye').length, peek: s.querySelectorAll('.peek').length, recallArcs: s.querySelectorAll('.mk-recall-arcs').length,
    legs: s.querySelectorAll('ellipse').length, styles: s.querySelectorAll('style').length }))`);
  out.blinks = await ev('window.__blinks');
  out.animations = await ev(`document.getAnimations().filter((a) => a.effect && a.effect.target &&
    a.effect.target.closest && a.effect.target.closest('.mascot')).length`);
  out.reduced = await ev("matchMedia('(prefers-reduced-motion: reduce)').matches");
  out.styleEls = await ev("document.querySelectorAll('style').length");
  out.inkFill = await ev("getComputedStyle(document.querySelector('.mk-fill-ink')).fill");
  process.stdout.write(JSON.stringify(out) + '\n', () => { try { proc.kill(); } catch (e) {} process.exit(0); });
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) }) + '\n', () => process.exit(2)); });
"""


def _story(tmp_path, url: str, reduced: bool = False, wait: int = 300) -> dict:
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
    for name in ("blink", "wake-eye", "scan", "happy"):  # the eyes-only crop
        assert f"@keyframes mascot-{name}" in css, name
    for name in (
        "w-top",
        "s-drop",
        "r-peek",
        "i-peek",
        "z-lid",
    ):  # the owner's full box, ported from keepfold.svg
        assert f"@keyframes mk-{name}" in css, name
    # reduced motion: the mascot's own selectors get animation none (not the global 120 ms rule)
    m = re.search(
        r"@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{\s*\.mascot[^{]*\{([^}]*)\}", css
    )
    assert m and "animation:none!important" in m[1].replace(" ", "")
    assert re.search(r"@media\s*\(forced-colors:\s*active\)\s*\{\s*\.mascot", css)
    # the five palette values of the art, fixed
    for hexv in ("#141414", "#ddd6c9", "#f3efe6", "#b9b1a1", "#e2492b", "#f6f2ea"):
        assert hexv in css


# ---- the story page in a real browser ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_each_state_renders_its_own_pose_in_both_crops_and_themes(tmp_path, live):
    out = _story(tmp_path, f"http://127.0.0.1:{live.port}/manage?t={live.token}#mascot")
    assert out["errors"] == [] and out["csp"] == [] and out["styleEls"] == 0  # next.css is a file
    cells = out["cells"]
    assert len(cells) == 5 * 2 * 2  # states x crops x themes
    for s in STATES:
        for crop in ("full", "eyes"):
            mine = [c for c in cells if c["state"] == s and c["crop"] == crop]
            assert len(mine) == 2
            for c in mine:
                assert c["aria"] == "true" and c["poses"] == [s] and c["styles"] == 0
                if crop == "eyes":
                    assert (c["vb"], c["w"], c["h"]) == ("186 145 64 48", "64", "48") and c[
                        "legs"
                    ] == 0
                else:
                    assert c["vb"] == "100 0 190 268" and c["legs"] == 1
                # what each pose shows: the eyes crop has eyes, or shut or happy arcs (mk-eye, mk-arcs); the full
                # box is the owner's art: open eyes (not idle, which sleeps and peeks), the slip, the recall arcs
                full = crop == "full"
                assert c["eyes"] == (2 if s in ("idle", "wake", "recall") and not full else 0)
                assert c["arcs"] == (2 if s in ("saving", "sleep") and not full else 0)
                assert c["big"] == (2 if s != "idle" and full else 0) and c["peek"] == (
                    1 if s == "idle" and full else 0
                )
                assert c["note"] == (1 if s in ("saving", "recall") and full else 0)
                assert c["recallArcs"] == (1 if s == "recall" and full else 0)
    assert out["inkFill"] == "rgb(20, 20, 20)"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_reduced_motion_leaves_no_animation_and_no_blink(tmp_path, live):
    out = _story(
        tmp_path,
        f"http://127.0.0.1:{live.port}/manage?t={live.token}#mascot-fast",
        reduced=True,
        wait=1500,
    )  # the blink wait is 150-250 ms here: it would fire ~6 times
    assert out["reduced"] is True and out["errors"] == [] and out["csp"] == []
    assert out["blinks"] == 0 and out["animations"] == 0
    assert len(out["cells"]) == 20


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_normal_motion_blinks_and_animates_under_the_app_csp(tmp_path, live):
    """The control for the test above: the same page without the preference does move."""
    out = _story(
        tmp_path,
        f"http://127.0.0.1:{live.port}/manage?t={live.token}#mascot-fast",
        reduced=False,
        wait=1500,
    )
    assert out["reduced"] is False and out["errors"] == [] and out["csp"] == []
    assert (
        out["blinks"] >= 2
    )  # 2 idle eyes-crop mascots (the full box idles in CSS), each blinking at least once in 1.5 s
    assert out["animations"] >= 1  # the recall scan runs for as long as the state is recall
    assert out["styleEls"] == 0  # the app serves next.css as a file: no inline style
