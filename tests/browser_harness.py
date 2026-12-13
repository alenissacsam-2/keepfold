"""The shared headless-browser helpers of the tests: the Chromium found at import (`BROWSER`,
`BROWSER_ENV`), `ROOT`, the demo vault and its snapshot page, and the old CDP driver with its
page helpers (`_run`) that the brain engine probes still use. Moved out of test_dashboard_js.py,
which retired with the old dashboard (C3)."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from keepfold import dashboard, taint
from keepfold.cli import _init  # noqa: F401  (re-exported: the vault a test makes)
from keepfold.vault import Vault

ROOT = Path(__file__).resolve().parents[1]
CHECK = "M5 12.5l4.5 4.5L19 7.5"  # the check icon's path
COPY = "M9 9h10v10H9z"


def _browser() -> str | None:
    """A Chromium browser (read at import, before conftest points the app-data folders at a
    temp home): KEEPFOLD_TEST_BROWSER, one on PATH, or the usual install places."""
    if os.environ.get("KEEPFOLD_TEST_BROWSER"):
        return os.environ["KEEPFOLD_TEST_BROWSER"]
    for name in ("chrome", "msedge", "google-chrome", "chromium", "chromium-browser"):
        if found := shutil.which(name):
            return found
    places = [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
              Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")]
    for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        if os.environ.get(var):
            base = Path(os.environ[var])
            places += [base / "Google/Chrome/Application/chrome.exe",
                       base / "Microsoft/Edge/Application/msedge.exe"]
    return next((str(p) for p in places if p.is_file()), None)


BROWSER = _browser()
# the browser runs with the real environment: conftest's temp app-data folders confuse it (its
# profile is a fresh folder under tmp_path all the same)
BROWSER_ENV = dict(os.environ)

# node driver: start the browser headless, open the page, run the phases, print one JSON line
DRIVER = r"""
const { spawn } = require('child_process');
const fs = require('fs'), path = require('path');
const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const J = JSON.stringify;
const proc = spawn(cfg.browser, ['--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + cfg.profile,
  '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--disable-sync',
  '--disable-background-networking', '--mute-audio', '--window-size=1400,900', 'about:blank'], { stdio: 'ignore' });
const out = { errors: [], scopes: {}, walk: {} };
let cur = 'load', last = 'nothing', closing = false;
// a page that hangs must not hold node and the browser until pytest's timeout: kill both. The
// limit is on one step with no progress (cur changes at every step), not on the whole run: the
// sweep clicks ~460 controls, which takes 110 s on a fast machine and over 300 s on a loaded CI
// runner, and a slow run is not a hung one
let seen = cur, since = Date.now();
setInterval(() => {
  if (cur !== seen) { seen = cur; since = Date.now(); return; }
  if (Date.now() - since < (cfg.limit || 300) * 1000) return;
  try { proc.kill(); } catch (e) { /* already gone */ }
  // `last`: the CDP call sent last, `browser`: whether it still runs; a watchdog at `load` otherwise says nothing of why
  process.stdout.write(J({ fatal: `watchdog: no progress in ${cfg.limit || 300} s (at ${cur}, last call ${last}, browser ${proc.exitCode === null && !proc.signalCode ? 'running' : 'gone'})` }) + '\n', () => process.exit(3));
}, 250).unref();
// a browser that dies mid-run answers nothing again: say so now, not after the watchdog's limit
proc.on('exit', (code, sig) => {
  if (closing) return;
  process.stdout.write(J({ fatal: `the browser exited (code ${code}, signal ${sig}) at ${cur}, last call ${last}` }) + '\n', () => process.exit(3));
});
(async () => {
  // a cold CI runner can take well over 20 s to start the browser; an empty file means "not yet"
  let port = null;
  for (let i = 0; i < 1200 && !port; i++) {
    try { port = fs.readFileSync(path.join(cfg.profile, 'DevToolsActivePort'), 'utf8').split('\n')[0].trim() || null; }
    catch (e) { /* not written yet */ }
    if (!port) await sleep(50);
  }
  if (!port) throw new Error('the browser wrote no DevToolsActivePort in 60 s');
  const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const ws = new WebSocket(list.find((t) => t.type === 'page').webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener('open', r));
  let id = 0;
  const waiting = new Map(), once = [];
  ws.addEventListener('message', (m) => {
    const msg = JSON.parse(m.data);
    if (msg.id && waiting.has(msg.id)) { waiting.get(msg.id)(msg); waiting.delete(msg.id); return; }
    if (msg.method === 'Runtime.exceptionThrown') {
      const d = msg.params.exceptionDetails;
      out.errors.push(cur + ': ' + ((d.exception && d.exception.description) || d.text));
    } else if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
      out.errors.push(cur + ': console.error ' + msg.params.args.map((a) => a.value || a.description).join(' '));
    }
    for (const w of once.splice(0)) if (!w(msg)) once.push(w);
  });
  const send = (method, params) => new Promise((r) => { const i = ++id; last = method; waiting.set(i, r); ws.send(J({ id: i, method, params: params || {} })); });
  const ev = async (expression) => {
    const r = (await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result;
    if (r.exceptionDetails) throw new Error(cur + ': ' + (r.exceptionDetails.exception || {}).description);
    return r.result.value;
  };
  await send('Runtime.enable');
  await send('Page.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source: fs.readFileSync(cfg.helpers, 'utf8') });
  await send('Emulation.setDeviceMetricsOverride', { width: 1400, height: 900, deviceScaleFactor: 1, mobile: false });
  // a headless page is not focused, so focus() fires no focus event unless this says it is
  if (cfg.focus) await send('Emulation.setFocusEmulationEnabled', { enabled: true });
  // pinned either way: a host with animations off (a CI server) would otherwise report reduce
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: cfg.reduced ? 'reduce' : 'no-preference' }] });
  if (cfg.narrow) await send('Emulation.setDeviceMetricsOverride', { width: cfg.narrow, height: 812, deviceScaleFactor: 1, mobile: false });
  const url = cfg.url || 'file:///' + path.resolve(cfg.page).replace(/\\/g, '/');
  async function load() {
    // a URL with a #hash loaded again is a same-document navigation: no load event
    const loaded = new Promise((r) => once.push((m) => (m.method === 'Page.loadEventFired'
      || m.method === 'Page.navigatedWithinDocument') && (r(), true)));
    await send('Page.navigate', { url });
    await loaded;
    for (let i = 0; i < 100 && !(await ev('!!document.body.dataset.brainReadyMs')); i++) await sleep(50);
  }
  const key = async (k, code, vk) => {
    await send('Input.dispatchKeyEvent', { type: 'keyDown', key: k, code, windowsVirtualKeyCode: vk });
    await send('Input.dispatchKeyEvent', { type: 'keyUp', key: k, code, windowsVirtualKeyCode: vk });
  };
  await load();
  if (cfg.sweep) {
    for (const scope of await ev('__T.scopes()')) {
      await load();
      cur = scope;
      const keys = await ev(`__T.keys(${J(scope)})`);
      out.scopes[scope] = {};
      for (const k of keys) {
        cur = scope + ' / ' + k;
        const hit = async (fail) => {
          const r = await ev(`__T.hit(${J(scope)}, ${J(k)}, ${fail})`);
          if (!r.gone) return r;
          await load();  // an earlier control filtered it away, or it still says Copied
          return ev(`__T.hit(${J(scope)}, ${J(k)}, ${fail})`);
        };
        const r = await hit(false);
        if (r.copied && r.copied.length) r.bad = await hit(true);
        out.scopes[scope][k] = r;
      }
    }
  }
  if (cfg.walk) {  // real Tab presses from each section's tab round the page
    for (const s of await ev('__T.SECTIONS')) {
      await load();
      cur = 'walk ' + s;
      await ev(`__T.go(${J(s)}).then(() => document.getElementById('tab-${s}').focus())`);
      const seen = [];
      for (let i = 0; i < 250; i++) {
        await key('Tab', 'Tab', 9);
        const f = await ev('__T.focused()');
        if (f && seen.length && f.path === seen[0].path) break;
        if (f) seen.push(f);
      }
      out.walk[s] = seen;
    }
  }
  if (cfg.checks) { await load(); cur = 'checks'; out.checks = await ev('__T.checks()'); }
  if (cfg.texts) { await load(); cur = 'texts'; out.texts = await ev('__T.texts()'); }
  if (cfg.stem) {  // the brain stem: a picture of it, then a site chosen and its panel read
    cur = 'stem';
    const shot = async (file) => { const s = await send('Page.captureScreenshot', { format: 'png' }); fs.writeFileSync(file, Buffer.from(s.result.data, 'base64')); };
    await ev('__L.ready()');
    await shot(cfg.stem.shots[0]);
    out.stem = await ev(`__L.stem(${J(cfg.stem)})`);
    await sleep(2500);
    await shot(cfg.stem.shots[1]);
    // a first visit in a 1024x768 window: the legend starts folded so it leaves the stem clear
    await ev("localStorage.removeItem('keepfold.legend')");
    await send('Emulation.setDeviceMetricsOverride', { width: 1024, height: 768, deviceScaleFactor: 1, mobile: false });
    await load();
    out.stem.smallLegend = await ev("__T.go('brain').then(() => [document.getElementById('legend-toggle').getAttribute('aria-expanded'), document.getElementById('legend').hidden, localStorage.getItem('keepfold.legend')])");
  }
  if (cfg.probe) { await load(); cur = 'probe'; out.probe = await ev(cfg.probe); }  // a test's own script
  for (const [expr, file] of cfg.shots || []) {  // pictures after the probe: [setup expression, png]
    cur = 'shot ' + file;
    await ev(expr);
    const s = await send('Page.captureScreenshot', { format: 'png' });
    fs.writeFileSync(file, Buffer.from(s.result.data, 'base64'));
  }
  if (cfg.live) {  // the page as loaded: move the camera, let the test add a note, watch
    cur = 'live';
    const before = await ev('__L.before()');
    fs.writeFileSync(cfg.ready, '1');
    out.live = { before, after: await ev(`__L.after(${J(cfg.live)})`), leak: await ev('__L.leak(30)') };
  }
  const v = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json();
  closing = true;  // the browser is meant to go now
  const bws = new WebSocket(v.webSocketDebuggerUrl);
  await new Promise((r) => bws.addEventListener('open', r));
  bws.send(J({ id: 1, method: 'Browser.close' }));
  await sleep(300);
})().catch((e) => { out.fatal = String(e && e.stack || e); }).finally(() => {
  process.stdout.write(J(out) + '\n', () => process.exit(0));  // a pipe write is async on POSIX: exit once flushed
  closing = true;
  try { proc.kill(); } catch (e) { /* gone */ }
});
"""  # noqa: E501  (JavaScript)

# in the page from its first line: the clipboard stub, error capture and the sweep's helpers
HELPERS = r"""
window.__T = (() => {
  const clip = [], errs = [];
  let failCopy = false;
  addEventListener('error', (e) => errs.push(String(e.error && e.error.stack || e.message)));
  addEventListener('unhandledrejection', (e) => errs.push(String(e.reason && e.reason.stack || e.reason)));
  if (navigator.clipboard) navigator.clipboard.writeText = async (t) => { if (failCopy) throw new Error('denied'); clip.push(t); };
  // a download link (Save picture) is recorded, never followed: no file lands in a real Downloads
  const downloads = [], aclick = HTMLAnchorElement.prototype.click;
  HTMLAnchorElement.prototype.click = function () {
    if (this.hasAttribute('download')) { downloads.push({ name: this.download, href: this.href }); return; }
    return aclick.call(this);
  };
  const exec = Document.prototype.execCommand;
  Document.prototype.execCommand = function (...a) { return failCopy ? false : exec.apply(this, a); };
  const $ = (id) => document.getElementById(id);
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  // the page's own tabs (no Study tab for someone who does not study)
  const sections = () => [...document.querySelectorAll('#tabs [role="tab"]')].map((t) => t.id.slice(4));
  const visible = (e) => e.getClientRects().length > 0 && !e.closest('[hidden]') && !e.disabled;
  const go = async (s) => { const t = $('tab-' + s); if (t) t.click(); await sleep(40); };
  const view = async (v) => {
    await go('brain');
    const b = $('viewswitch').querySelector(`[data-view="${v}"]`);
    if (b && visible(b)) b.click();
    await sleep(80);
  };
  const first = async (root, sel) => { const e = [...root.querySelectorAll(sel)].find(visible); if (e) e.click(); await sleep(80); };
  const section = (s) => [() => $('view-' + s), () => go(s)];
  const SCOPES = {
    header: [() => $('top'), () => go('home')],
    home: section('home'),
    'brain 3d': [() => $('view-brain'), () => view('3d')],
    'brain growth': [() => $('brain-tools'), async () => { await view('3d'); await first($('brain-tools'), '[data-mode="growth"]'); }],
    'brain 2d': [() => $('view-brain'), () => view('2d')],
    'brain list': [() => $('view-brain'), () => view('list')],
    library: section('library'), you: section('you'), timeline: section('timeline'), ideas: section('ideas'),
    study: section('study'), help: section('help'),
    reader: [() => $('reader'), async () => { await go('home'); await first($('departures'), '.ttl.linkbtn'); }],
    'reader note': [() => $('reader'), async () => { await go('ideas'); await first($('view-ideas'), '.ttl.linkbtn'); }],
    inspector: [() => $('reader'), async () => { await view('3d'); await first($('outline'), '.lobe'); }],
    'inspector page': [() => $('reader'), async () => {
      await view('3d'); await first($('outline'), '.lobe'); await first($('reader'), '.ilist .linkbtn'); }],
    look: [() => $('look'), async () => { await view('3d'); await first($('brain-tools'), '[aria-controls="look"]'); }],
    palette: [() => $('palette'), async () => {
      $('open-search').click(); $('pq').value = 'review'; $('pq').dispatchEvent(new Event('input')); await sleep(250); }],
  };
  const SEL = 'button, input, select, [role="button"], [role="treeitem"], summary';
  const label = (e) => {
    const own = e.matches('[role="treeitem"]') ? e.firstElementChild : e;
    return (e.getAttribute('aria-label') || own.textContent.trim() || e.title || e.id || e.tagName).replace(/\s+/g, ' ').slice(0, 60);
  };
  function controls(scope) {
    const root = SCOPES[scope][0](), seen = {}, found = [];
    if (!root || !visible(root)) return found;
    for (const e of root.querySelectorAll(SEL)) {
      if (!visible(e)) continue;
      const k = label(e);
      seen[k] = (seen[k] || 0) + 1;
      found.push({ key: seen[k] > 1 ? `${k} #${seen[k]}` : k, el: e });
    }
    return found;
  }
  const sig = () => [document.body.innerText, location.hash, document.documentElement.dataset.theme, clip.length,
    [...document.querySelectorAll('[aria-pressed],[aria-expanded],[aria-selected],[aria-current]')]
      .map((e) => ['aria-pressed', 'aria-expanded', 'aria-selected', 'aria-current'].map((a) => e.getAttribute(a)).join()).join(';'),
    [...document.querySelectorAll('input, select')].map((i) => i.value + i.checked).join(';'),
    document.querySelectorAll('.dim, .hide, .sel, .show').length, $('brain-live').textContent].join('\u0001');
  function act(e) {
    const fire = (t) => e.dispatchEvent(new Event(t, { bubbles: true }));
    if (e.tagName === 'INPUT' && e.type === 'search') { e.value = e.value === 'binary' ? 'loop' : 'binary'; fire('input'); }
    else if (e.tagName === 'INPUT' && e.type === 'range') { e.value = e.value === e.min ? e.max : e.min; fire('input'); fire('change'); }
    else if (e.tagName === 'SELECT') { const o = [...e.options].find((x) => x.value !== e.value); if (o) e.value = o.value; fire('change'); }
    else if (e instanceof HTMLElement) e.click();
    else e.dispatchEvent(new MouseEvent('click', { bubbles: true }));
  }
  async function hit(scope, key, fail) {
    for (let i = 0; i < 3; i++) document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    $('toast').hidden = true;
    await SCOPES[scope][1]();
    const c = controls(scope).find((x) => x.key === key);
    if (!c) return { gone: true };
    const e = c.el, before = sig(), clip0 = clip.length, err0 = errs.length;
    const current = e.getAttribute('aria-pressed') === 'true' || e.getAttribute('aria-selected') === 'true' || e.hasAttribute('aria-current');
    failCopy = fail;
    act(e);
    let changed = false;
    for (let t = 0; t < 25 && !changed; t++) { await sleep(20); changed = sig() !== before; }
    await sleep(30);
    failCopy = false;
    return { changed, current, copied: clip.slice(clip0), face: e.isConnected ? e.textContent.trim() : null,
      check: e.isConnected && !!e.querySelector(`path[d="CHECK"]`), toast: $('toast').hidden ? null : $('toast').textContent,
      toastCls: $('toast').className, toastRole: $('toast').getAttribute('role'), errors: errs.slice(err0) };
  }
  function focused() {
    const a = document.activeElement;
    if (!a || a === document.body) return null;
    const t = a.matches('[role="treeitem"]') ? a.firstElementChild : a, cs = getComputedStyle(t);
    return { path: [...document.querySelectorAll('*')].indexOf(a), key: label(a), fv: a.matches(':focus-visible'),
      ring: cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) >= 2 };
  }
  async function checks() {
    const r = {}, key = (k) => document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true }));
    await go('home');
    r.tabs = [...$('tabs').children].map((t) => [t.getAttribute('role'), t.getAttribute('aria-selected'), t.tabIndex]);
    $('tab-home').focus();
    const step = async (k) => { key(k); await sleep(40); const a = document.activeElement.id; return [a, $(a).getAttribute('aria-selected'), $(a.replace('tab-', 'view-')).hidden]; };
    r.keys = [await step('ArrowRight'), await step('End'), await step('Home'), await step('ArrowLeft')];
    const sel = $('section-select');
    sel.value = 'study';
    sel.dispatchEvent(new Event('change'));
    await sleep(40);
    r.select = [$('tab-study').getAttribute('aria-selected'), $('view-study').hidden];
    // an icon-only copy button: a check and the toast, then the copy icon again after 1.5 s
    await go('home');
    const ib = [...$('view-home').querySelectorAll('button.act')].find((b) => (b.getAttribute('aria-label') || '').startsWith('Copy'));
    ib.click();
    await sleep(60);
    r.icon = [!!ib.querySelector('path[d="CHECK"]'), ib.textContent, $('toast').hidden ? null : $('toast').textContent];
    await sleep(1600);
    r.iconAfter = [!!ib.querySelector('path[d="CHECK"]'), !!ib.querySelector('path[d="COPY"]')];
    // a labelled copy button: a check and Copied, announced; a second click keeps the old face
    await go('study');
    const cb = [...$('coming').querySelectorAll('button.btn')][0];
    cb.click();
    await sleep(60);
    r.text = [cb.textContent.trim(), !!cb.querySelector('path[d="CHECK"]'), $('announce').textContent];
    cb.click();
    await sleep(60);
    r.again = cb.textContent.trim();
    await sleep(1600);
    r.textAfter = cb.textContent.trim();
    failCopy = true;
    cb.click();
    await sleep(60);
    failCopy = false;
    r.fail = [$('toast').textContent, $('toast').className, $('toast').getAttribute('role'), cb.textContent.trim()];
    await view('3d');
    const spin = [...$('brain-tools').querySelectorAll('button')].find((b) => b.textContent === 'Spin');
    r.motion = [getComputedStyle($('tab-home')).transitionDuration, getComputedStyle($('view-brain')).animationName,
      spin && spin.getAttribute('aria-pressed')];
    return r;
  }
  async function texts() {  // every visible empty-state line, per section and brain view
    const out = {};
    const grab = (root) => [...root.querySelectorAll('.empty, .foot')].filter(visible).map((e) => e.textContent.trim());
    for (const s of sections()) { await go(s); out[s] = grab($('view-' + s)); }
    await view('2d'); out['brain 2d'] = grab($('view-brain'));
    await view('list'); out['brain list'] = grab($('view-brain'));
    return out;
  }
  return { downloads, view, get SECTIONS() { return sections(); }, go, scopes: () => Object.keys(SCOPES), keys: async (s) => { await SCOPES[s][1](); return controls(s).map((c) => c.key); }, hit, focused, checks, texts };
})();
""".replace("CHECK", CHECK).replace("COPY", COPY)  # noqa: E501  (JavaScript)


# the live page's extras: every brain mounted (through window.KeepfoldBrain), camera and feed probes
LIVE = r"""
window.__L = (() => {
  const mounts = [], sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let real = null, opts = null;
  Object.defineProperty(window, 'KeepfoldBrain', { configurable: true, get: () => real, set(v) {
    real = v;
    const mount = v.mount;
    v.mount = (c, o) => { opts = o; const b = mount(c, o); mounts.push(b); return b; };
  } });
  const cam = () => mounts[mounts.length - 1].camera;
  const same = (a, b) => Object.keys(a).every((k) => Math.abs(a[k] - b[k]) < 1e-6);
  const feed = () => (document.querySelector('.feed') || {}).textContent || '';
  async function settle() {  // until the camera stops moving
    let a = cam();
    for (let i = 0; i < 50; i++) { await sleep(150); const b = cam(); if (same(a, b) && !mounts[mounts.length - 1].busy) return b; a = b; }
    return a;
  }
  async function before() {
    for (let i = 0; i < 200 && !mounts.length; i++) await sleep(100);
    const lobe = (opts.brain.lobes || [])[0];  // a focused lobe stays focused through the remount
    if (lobe) { mounts[mounts.length - 1].focusCluster(lobe.id); await settle(); }
    const start = await settle();
    const box = document.querySelector('.brain-host').firstElementChild, r = box.getBoundingClientRect();
    box.dispatchEvent(new WheelEvent('wheel', { deltaY: -400, clientX: r.left + r.width / 3,
      clientY: r.top + r.height / 3, bubbles: true, cancelable: true }));
    const cam = await settle();
    return { moved: !same(start, cam), cam, feed: feed(), focused: mounts[mounts.length - 1].focused };
  }
  async function after(title) {
    const n = mounts.length, t0 = Date.now();
    // 60 s: under a loaded full suite the brain's rebuild can lag the feed by 20 s and more
    while (Date.now() - t0 < 60000 && !(feed().includes(title) && mounts.length > n)) await sleep(100);
    const waited = Date.now() - t0;
    await sleep(400);
    return { waited, feed: feed().includes(title), mounts: mounts.length - n, cam: cam(),
      focused: mounts[mounts.length - 1].focused,
      fresh: [...document.querySelectorAll('.feed .brow.fresh')].map((e) => e.textContent),
      stale: document.getElementById('stale').hidden,
      grown: growLabels(), seen: localStorage.getItem('keepfold.brain.seenAt'),
      llm: !!document.querySelector('.quick-chat a[href="/manage#llm"]'),
      settings: !!document.querySelector('a[aria-label="Settings"][href="/manage"]') };
  }
  // the growth moment's labels showing now ("+N · Lobe" plates in the brain's overlay)
  const growLabels = () => [...document.querySelectorAll('.brain-host svg text')]
    .filter((t) => /^\+\d/.test(t.textContent) && t.parentNode.style.display !== 'none').map((t) => t.textContent);
  async function leak(n) {  // n more mounts and destroys must not cost the page its WebGL context
    const cv = document.querySelector('.brain-host canvas'), gl = cv && cv.getContext('webgl2');
    const box = document.createElement('div');
    box.style.width = '320px'; box.style.height = '240px';
    document.body.append(box);
    for (let i = 0; i < n; i++) {
      const b = real.mount(box, { brain: opts.brain, pages: opts.pages, today: opts.today });
      await sleep(20);
      b.destroy();
    }
    box.remove();
    await sleep(300);
    return { webgl2: !!gl, lost: gl ? gl.isContextLost() : null, connected: !!(cv && cv.isConnected) };
  }
  async function ready() {  // Home, its brain mounted and still
    for (let i = 0; i < 200 && !mounts.length; i++) await sleep(100);
    await settle();
  }
  async function stem(c) {  // a site chosen as a click would: the inspector fills from the app's route
    const b = mounts[mounts.length - 1], box = document.querySelector('.brain-host').firstElementChild;
    const n = b.node(c.pick), out = { label: box.getAttribute('aria-label'), absent: c.absent.map((id) => b.node(id)),
      node: n && { kind: n.kind, title: n.title, private: n.private } };
    opts.onSelect(n, b.explore(c.pick));
    const r = document.getElementById('reader');
    // up to 20 s: a slow Windows CI runner took over 5 s for /api/home/site (Full suite 48979606518)
    for (let i = 0; i < 400 && !r.querySelector('h4'); i++) await sleep(50);
    out.reader = { text: r.textContent, tags: [...r.querySelectorAll('*')].map((e) => e.tagName.toLowerCase()),
      heads: [...r.querySelectorAll('h4')].map((h) => h.textContent) };
    await __T.go('brain');
    out.legend = document.getElementById('legend').textContent;
    // the legend: open on the first visit (stored closed for the next), a click toggles and keeps it
    const lt = document.getElementById('legend-toggle'), lg = document.getElementById('legend');
    const lstate = () => [lt.getAttribute('aria-expanded'), lg.hidden, localStorage.getItem('keepfold.legend')];
    out.legendUi = { first: lstate(), dots: lg.querySelectorAll('.sw .dot').length };
    lt.click();
    out.legendUi.closed = lstate();
    lt.click();
    out.legendUi.reopened = lstate();
    // the Stem button flies to the stem and, pressed again, back
    const sb = [...document.querySelectorAll('button')].find((x) => x.textContent.trim() === 'Stem' && x.offsetParent);
    out.stemBtn = [!!sb];
    if (sb) {
      const c0 = await settle();
      sb.click();
      const c1 = await settle();
      out.stemBtn.push(sb.getAttribute('aria-pressed'), b.atStem, !same(c0, c1));
      sb.click();
      await settle();
      out.stemBtn.push(sb.getAttribute('aria-pressed'), b.atStem);
    }
    // the outline's Browsing group, by keyboard: open it, step to a site, Enter opens its panel
    const ri = document.querySelector('#outline [data-id="region:browsing"]');
    const key_ = (k) => document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }));
    out.outline = { region: !!ri };
    if (ri) {
      ri.focus();
      out.outline.closed = ri.getAttribute('aria-expanded');
      key_('ArrowRight');
      out.outline.opened = ri.getAttribute('aria-expanded');
      key_('ArrowDown');
      const li = document.activeElement;
      out.outline.sites = ri.querySelectorAll('.site').length;
      out.outline.id = li.dataset.id;
      r.replaceChildren();
      key_('Enter');
      // up to 20 s: a slow Windows CI runner took over 5 s for /api/home/site (Full suite 48979606518)
      for (let i = 0; i < 400 && !r.querySelector('h4'); i++) await sleep(50);
      out.outline.panel = r.textContent.includes(li.dataset.id.slice(5));
      out.outline.selected = li.getAttribute('aria-selected');
    }
    const key = sessionStorage.getItem('keepfold.key');
    out.codes = [];
    for (const s of c.sites) out.codes.push((await fetch('/api/home/site?site=' + encodeURIComponent(s), { headers: { 'X-Keepfold-Token': key } })).status);
    return out;
  }
  return { before, after, leak, ready, stem, growLabels, brain: () => mounts[mounts.length - 1], opts: () => opts };
})();
"""  # noqa: E501  (JavaScript)


def _run(tmp_path, page: Path | None, **cfg) -> dict:
    node = shutil.which("node")
    if node is None or BROWSER is None:
        pytest.skip("needs node and a Chromium browser (Chrome or Edge)")
    major = subprocess.run([node, "--version"], capture_output=True, text=True).stdout
    if int((major.strip().lstrip("v").split(".") or ["0"])[0] or 0) < 22:
        pytest.skip("needs node 22 or newer (a global WebSocket)")
    run = tmp_path / ("run-" + "-".join(sorted(cfg)))
    run.mkdir()
    (run / "driver.cjs").write_text(DRIVER, encoding="utf-8")
    (run / "helpers.js").write_text(HELPERS + (LIVE if cfg.get("live") or cfg.get("stem")
                                               or cfg.get("probe") else ""),
                                    encoding="utf-8")
    (run / "cfg.json").write_text(json.dumps({
        "browser": BROWSER, "profile": str(run / "profile"), "page": str(page or ""),
        "helpers": str(run / "helpers.js"), **cfg}), encoding="utf-8")
    r = subprocess.run([node, str(run / "driver.cjs"), str(run / "cfg.json")], capture_output=True,
                       text=True, encoding="utf-8", env=BROWSER_ENV,
                       timeout=1200)  # a last resort: the driver's watchdog ends a hang
    # Node 22-24 on Windows can abort in process.exit while the browser's pipe or socket handle
    # closes (libuv's `!(handle->flags & UV_HANDLE_CLOSING)` in src\win\async.c), after the
    # result line was flushed; that crash is forgiven, a cut-off result still fails to parse
    crashed_on_exit = sys.platform == "win32" and "UV_HANDLE_CLOSING" in (r.stderr or "")
    assert r.returncode == 0 or crashed_on_exit, r.stderr or r.stdout[-2000:]
    (run / "out.json").write_text(r.stdout, encoding="utf-8")  # kept for a failing run
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert "fatal" not in out, out["fatal"]
    return out


@pytest.fixture
def demo_vault(tmp_path, monkeypatch) -> Path:
    """A throwaway demo vault (scripts/make_demo_vault.py: the packaged sample plus made-up study
    history), so every board, list and brain view has rows."""
    spec = importlib.util.spec_from_file_location("make_demo_vault",
                                                  ROOT / "scripts" / "make_demo_vault.py")
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    root = tmp_path / "vault"
    # no git: nothing here reads the history, and a `git init` per test timed out (60 s, a hung
    # git on a loaded Windows runner) in CI
    monkeypatch.setattr(taint, "config", lambda: {"git": {"enabled": False}})
    _init(root)
    monkeypatch.setattr(taint, "config", lambda: {})
    demo.main([str(root)])
    return root


@pytest.fixture
def demo_page(tmp_path, demo_vault) -> Path:
    """The dashboard of the demo vault."""
    page = tmp_path / "snapshot.html"
    page.write_text(dashboard.snapshot(Vault(demo_vault), now=datetime.now(UTC)), encoding="utf-8")
    return page
