// Driver for tests/a11y_harness.py: one headless browser session, every accessibility pass.
// usage: node a11y_driver.cjs cfg.json ; prints one JSON line. See a11y_harness.py.
const { spawn } = require('child_process');
const fs = require('fs'), path = require('path');
const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const axeSource = fs.readFileSync(cfg.axe, 'utf8');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const proc = spawn(cfg.browser, ['--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + cfg.profile,
  '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--disable-sync',
  // CI has no GPU and recent Chrome no longer falls back to software WebGL by itself (local test pages only)
  '--disable-background-networking', '--mute-audio', '--enable-unsafe-swiftshader', '--window-size=1000,700', 'about:blank'], { stdio: 'ignore' });
process.on('exit', () => { try { proc.kill(); } catch (e) { /* gone */ } });  // every exit path, the fatal ones too: a POSIX browser outlives its parent
const out = { errors: [], csp: [], passes: {} };
let lost = 0; // requests the runner dropped (ERR_NO_BUFFER_SPACE)
setTimeout(() => { try { proc.kill(); } catch (e) { /* gone */ }
  process.stdout.write(JSON.stringify({ fatal: 'watchdog: 180 s' }) + '\n', () => process.exit(3));
  // Windows: the write callback may never run when the handles are stuck closing
  setTimeout(() => process.exit(3), 2000).unref(); }, 180000).unref();

// runs in the page: elements whose text is cut off by overflow:hidden|clip
const CLIPPED = `(() => {
  const bad = [];
  for (const el of document.body.querySelectorAll('*')) {
    if (![...el.childNodes].some((n) => n.nodeType === 3 && n.nodeValue.trim())) continue;
    if (el.closest('.visually-hidden')) continue; // clipped on purpose: a screen reader's words (base.css clips them to a 1 px box)
    const s = getComputedStyle(el);
    const hides = (v) => v === 'hidden' || v === 'clip';
    if (!el.clientWidth && !el.clientHeight) continue;
    const w = hides(s.overflowX) && el.scrollWidth > el.clientWidth + 1;
    const h = hides(s.overflowY) && el.scrollHeight > el.clientHeight + 1;
    if (w || h) bad.push(el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (el.className && el.className.baseVal === undefined ? '.' + String(el.className).trim().split(/\\s+/).join('.') : ''));
  }
  return bad;
})()`;
const HSCROLL = `(() => { const e = document.scrollingElement; return e.scrollWidth <= e.clientWidth + 1 ? null : e.scrollWidth + ' > ' + e.clientWidth; })()`;
const SPACING = '*{line-height:1.5 !important;letter-spacing:.12em !important;word-spacing:.16em !important}' +
  'p{margin-bottom:2em !important}';

(async () => {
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
  const waiting = new Map();
  ws.addEventListener('message', (m) => {
    const msg = JSON.parse(m.data);
    if (msg.id && waiting.has(msg.id)) { waiting.get(msg.id)(msg); waiting.delete(msg.id); return; }
    const p = msg.params || {};
    if (msg.method === 'Runtime.exceptionThrown') {
      const d = p.exceptionDetails;
      out.errors.push((d.exception && d.exception.description) || d.text);
    // ERR_NO_BUFFER_SPACE is not an error of the page: the runner's sockets ran out under a parallel suite (Windows CI); it is counted, because a script
    // that lost its request never ran (the ready wait below loads the page once more)
    } else if (msg.method === 'Log.entryAdded' && p.entry.level === 'error' && /ERR_NO_BUFFER_SPACE/.test(p.entry.text)) {
      lost++;
    } else if (msg.method === 'Log.entryAdded' && p.entry.level === 'error') {
      out.errors.push('log ' + p.entry.source + ': ' + p.entry.text);
    }
  });
  const send = async (method, params) => {
    const r = await new Promise((res) => { const i = ++id; waiting.set(i, res); ws.send(JSON.stringify({ id: i, method, params: params || {} })); });
    if (r.error) throw new Error(method + ': ' + r.error.message);
    return r.result;
  };
  const ev = async (expression, awaitPromise) => {
    const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: !!awaitPromise });
    if (r.exceptionDetails) throw new Error('evaluate: ' + ((r.exceptionDetails.exception && r.exceptionDetails.exception.description) || r.exceptionDetails.text));
    return r.result.value;
  };
  for (const d of ['Runtime', 'Log', 'Page', 'DOM', 'CSS']) await send(d + '.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source:
    "window.__csp = []; document.addEventListener('securitypolicyviolation', (e) => window.__csp.push(e.violatedDirective + ' ' + e.blockedURI));" });
  for (const s of cfg.init || []) await send('Page.addScriptToEvaluateOnNewDocument', { source: s });
  const nav = await send('Page.navigate', { url: cfg.url });
  if (nav.errorText) throw new Error('navigate: ' + nav.errorText);
  // a loaded CI runner can take over 10 s to load the bundle, the language file and the first route; the watchdog still caps the run
  const READY_MS = cfg.ready_ms || 40000;
  let ready = false, reloaded = false;
  for (let i = 0; i < READY_MS / 50 && !ready; i++) {
    try { ready = await ev(cfg.ready); } catch (e) { /* page not up yet */ }
    if (!ready) await sleep(50);
    // the page's script lost its request to a full socket table: after 10 s, load it again once
    if (!ready && lost && !reloaded && i * 50 > 10000) { reloaded = true; await send('Page.reload'); }
  }
  if (!ready) {
    const seen = await ev("JSON.stringify([document.readyState, document.documentElement.lang, location.hash, !!document.querySelector('main h1'), document.body.innerText.slice(0, 120)])").catch((e) => String(e));
    throw new Error('ready_js never became true in ' + READY_MS + ' ms; page: ' + seen + '; dropped requests: ' + lost + (reloaded ? ' (reloaded once)' : '') + '; errors: ' + JSON.stringify(out.errors).slice(0, 400));
  }
  await sleep(300);
  if (cfg.setup) { await ev(cfg.setup, true); await sleep(300); } // the state under test

  // wait until the page has the new width and two frames ran (media query listeners and their renders are done)
  const settled = (width) => ev(`new Promise((done) => { const t0 = performance.now(); let n = 0;
    const frame = () => { if (${width ? 'window.innerWidth === ' + width : 'true'}) n++; if (n >= 2 || performance.now() - t0 > 2000) return setTimeout(done, 0); requestAnimationFrame(frame); };
    frame(); setTimeout(done, 2500); })`, true);
  const axePass = async (name) => {
    // a media switch (forced colours, contrast, dark) restyles on the next frame: axe read the page half-switched on a slow runner (bg forced, text not)
    await settled(0);
    // axe audits the settled page: an entrance caught at its first frame (a busy runner draws late) reads as hidden or keeps its unforced colours
    // and nothing starts a fade while axe reads it: a timed change (the Brain key folding to its chip) or a media switch on a slow runner
    // would be measured mid-way. A constructed sheet is CSSOM, so the page CSP allows it; it stays for the later passes.
    await ev("(() => { if (!window.__still) { const s = new CSSStyleSheet(); s.replaceSync('*, *::before, *::after { transition-duration: 0s !important; transition-delay: 0s !important; animation-duration: 0s !important; animation-delay: 0s !important; animation-iteration-count: 1 !important; }'); document.adoptedStyleSheets = [...document.adoptedStyleSheets, s]; window.__still = 1; } return 0; })()");
    await ev("document.getAnimations().forEach((a) => { const t = a.effect && a.effect.getComputedTiming(); if (t && t.endTime !== Infinity) a.finish(); })");
    // a contrast failure names the colours axe measured and whether forced colours reached the element
    const r = await ev('axe.run(document, {resultTypes: ["violations"], elementRef: true}).then((x) => x.violations.map((v) => ({' +
      'id: v.id, impact: v.impact, help: v.help, targets: v.nodes.map((n) => { const d = (n.any[0] || {}).data || {}, t = n.target.join(" ");' +
      ' return d.fgColor && n.element ? t + " [" + d.fgColor + " on " + d.bgColor + ", adjust " + getComputedStyle(n.element).forcedColorAdjust + ", color " + getComputedStyle(n.element).color + "]" : t; }).slice(0, 5)})))', true);
    out.passes[name] = { violations: r };
  };
  const emulate = (features) => send('Emulation.setEmulatedMedia', { features });

  // axe goes in through Runtime.evaluate, which the page CSP does not block; the CSP list proves it
  await ev(axeSource);
  out.axeVersion = await ev('axe.version');
  await axePass('default');
  out.cspAfterAxe = await ev('window.__csp');
  // a light palette: Chrome takes the forced Canvas from the OS scheme, and a dark desktop hid inks that fail on a light one (Linux CI)
  await emulate([{ name: 'forced-colors', value: 'active' }, { name: 'prefers-color-scheme', value: 'light' }]);
  await axePass('forced-colors'); await emulate([]);
  await emulate([{ name: 'prefers-contrast', value: 'more' }]);
  await axePass('prefers-contrast'); await emulate([]);
  await emulate([{ name: 'prefers-color-scheme', value: 'dark' }]);
  await axePass('dark'); await emulate([]);

  const reflow = async (name, width, scale) => {
    await send('Emulation.setDeviceMetricsOverride', { width, height: 700, deviceScaleFactor: scale, mobile: false });
    await settled(width);
    out.passes[name] = { hscroll: await ev(HSCROLL), clipped: await ev(CLIPPED) };
  };
  await reflow('reflow-320', 320, 1);
  await reflow('zoom-200', 640, 2);
  await send('Emulation.clearDeviceMetricsOverride');
  await settled(0);

  // WCAG 1.4.12: an inspector sheet is outside the page CSP, so the app policy stays as it is
  const frame = (await send('Page.getFrameTree')).frameTree.frame.id;
  const sheet = (await send('CSS.createStyleSheet', { frameId: frame })).styleSheetId;
  await send('CSS.setStyleSheetText', { styleSheetId: sheet, text: SPACING });
  await sleep(300);
  const applied = await ev("getComputedStyle(document.body).wordSpacing !== 'normal' && getComputedStyle(document.body).lineHeight !== 'normal'");
  out.passes['text-spacing'] = { applied, hscroll: await ev(HSCROLL), clipped: await ev(CLIPPED) };
  out.csp = await ev('window.__csp');
  process.stdout.write(JSON.stringify(out) + '\n', () => { try { proc.kill(); } catch (e) { /* gone */ } process.exit(0); });
  setTimeout(() => process.exit(0), 2000).unref();
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) }) + '\n', () => process.exit(2)); setTimeout(() => process.exit(2), 2000).unref(); });
