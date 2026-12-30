// Scripted browser driver for tests/test_web_shell.py: one headless Chrome/Edge session runs the
// steps in cfg.steps and prints one JSON line {errors, csp, styles, results}.
// usage: node shell_driver.cjs cfg.json
// cfg: browser, profile, url, width, height, dpr (device scale, default 1), launch (true: play the cold launch, else the window counts as launched), reduced, scheme, timezone, useragent, platform, init[] (scripts run in every new
// document), steps[]. A step is {op, ...}; every op adds one entry to results.
//   eval js | until js ms | wait ms | goto url | reload | viewport w h | media [{name,value}]
//   click sel | clickxy x y | move sel | down sel | up | key key code vk | keydown ... | keyup ... | shot path
const { spawn } = require('child_process');
const fs = require('fs'), path = require('path');
const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const launch = () => spawn(cfg.browser, ['--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + cfg.profile,
  '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--disable-sync',
  // CI has no GPU and recent Chrome no longer falls back to software WebGL by itself (local test pages only)
  '--disable-background-networking', '--mute-audio', '--enable-unsafe-swiftshader', '--window-size=1440,900', 'about:blank'], { stdio: 'ignore' });
let proc = launch();
process.on('exit', () => { try { proc.kill(); } catch (e) { /* gone */ } });  // every exit path, the fatal ones too: a POSIX browser outlives its parent
// timeouts: the `until` steps that gave up and are marked "soft": true (any other `until` that gives up ends the run, naming the wait)
let lostLoad = false;
const out = { errors: [], csp: [], styles: 0, results: [], timeouts: [] };
// `where` is the step running and `lastCall` the CDP call sent last: a watchdog that names them tells a page that never loaded from a
// step that never settled, and a browser that is gone from one that hangs
let where = 'start', lastCall = 'nothing';
setTimeout(() => { const alive = proc.exitCode === null && !proc.signalCode; try { proc.kill(); } catch (e) { /* gone */ }
  process.stdout.write(JSON.stringify({ fatal: 'watchdog: ' + (cfg.limit || 120) + ' s (at ' + where + ', last call ' + lastCall + ', browser ' + (alive ? 'running' : 'gone') + ')' }) + '\n', () => process.exit(3));
  // Windows: the write callback may never run when the handles are stuck closing
  setTimeout(() => process.exit(3), 2000).unref(); }, (cfg.limit || 120) * 1000).unref();

const BUILTIN = `
window.__csp = []; window.__styles = 0;
document.addEventListener('securitypolicyviolation', (e) => window.__csp.push(e.violatedDirective + ' ' + e.blockedURI));
new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach((n) => {
  if (n.nodeName === 'STYLE' || (n.querySelectorAll && n.querySelectorAll('style').length)) window.__styles++;
}))).observe(document, { childList: true, subtree: true });`;

(async () => {
  let port = null;
  // a cold browser on a loaded CI Mac sometimes never writes the file: wait 30 s, start it once more, wait 30 s again
  for (let tries = 0; tries < 2 && !port; tries++) {
    if (tries) { try { proc.kill(); } catch (e) { /* gone */ } await sleep(500); proc = launch(); }
    for (let i = 0; i < 600 && !port; i++) {
      try { port = fs.readFileSync(path.join(cfg.profile, 'DevToolsActivePort'), 'utf8').split('\n')[0].trim() || null; }
      catch (e) { /* not written yet */ }
      if (!port) await sleep(50);
    }
  }
  if (!port) throw new Error('the browser wrote no DevToolsActivePort in 2 x 30 s');
  const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const ws = new WebSocket(list.find((t) => t.type === 'page').webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener('open', r));
  let id = 0;
  const waiting = new Map(), once = [];
  ws.addEventListener('message', (m) => {
    const msg = JSON.parse(m.data);
    if (msg.id && waiting.has(msg.id)) { waiting.get(msg.id)(msg); waiting.delete(msg.id); return; }
    const p = msg.params || {};
    if (msg.method === 'Runtime.exceptionThrown') {
      const d = p.exceptionDetails;
      out.errors.push((d.exception && d.exception.description) || d.text);
    } else if (msg.method === 'Runtime.consoleAPICalled' && p.type === 'error') {
      out.errors.push('console.error ' + p.args.map((a) => a.value || a.description).join(' '));
    // ERR_NO_BUFFER_SPACE is skipped: the runner's sockets ran out under a parallel suite (Windows CI), nothing about the page
    } else if (msg.method === 'Log.entryAdded' && p.entry.level === 'error' && /ERR_NO_BUFFER_SPACE/.test(p.entry.text)) {
      lostLoad = true;  // a file of the page never arrived: its script may never have run
    } else if (msg.method === 'Log.entryAdded' && p.entry.level === 'error') {
      out.errors.push('log ' + p.entry.source + ': ' + p.entry.text + (p.entry.url ? ' (' + p.entry.url + ')' : ''));
    }
    for (const w of once.splice(0)) if (!w(msg)) once.push(w);
  });
  const send = async (method, params) => {
    lastCall = method;
    const r = await new Promise((res) => { const i = ++id; waiting.set(i, res); ws.send(JSON.stringify({ id: i, method, params: params || {} })); });
    if (r.error) throw new Error(method + ': ' + r.error.message);
    return r.result;
  };
  const ev = async (expression) => {
    const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error('evaluate: ' + ((r.exceptionDetails.exception && r.exceptionDetails.exception.description) || r.exceptionDetails.text) + ' in ' + expression.slice(0, 120));
    return r.result.value;
  };
  for (const d of ['Runtime', 'Log', 'Page']) await send(d + '.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source: BUILTIN });
  // the cold launch (P2-053) unfolds the surface for 260 ms, which scales every rect a test reads at once: a fresh
  // profile would play it in every test, so the window counts as launched already unless cfg.launch asks for it
  if (!cfg.launch) await send('Page.addScriptToEvaluateOnNewDocument', { source: "try { sessionStorage.setItem('keepfold-launched', '1'); } catch (e) { /* storage off */ }" });
  for (const s of cfg.init || []) await send('Page.addScriptToEvaluateOnNewDocument', { source: s });
  // KEEPFOLD_TEST_PLATFORM=MacIntel: the page reads another navigator.platform (the keys it names: Command, not Ctrl); _web_shell_helpers.MOD follows
  if (process.env.KEEPFOLD_TEST_PLATFORM) await send('Page.addScriptToEvaluateOnNewDocument', { source: `Object.defineProperty(navigator, 'platform', { get: () => ${JSON.stringify(process.env.KEEPFOLD_TEST_PLATFORM)} })` });
  // a headless page is not focused: focus() and :focus-visible need this
  await send('Emulation.setFocusEmulationEnabled', { enabled: true });
  // cfg.timezone: an IANA zone for every Date in the page (a day that is not the UTC one)
  if (cfg.timezone) await send('Emulation.setTimezoneOverride', { timezoneId: cfg.timezone });
  // cfg.useragent + cfg.platform: the user agent and navigator.platform of another computer (Linux, a Mac)
  if (cfg.useragent) await send('Emulation.setUserAgentOverride', { userAgent: cfg.useragent, platform: cfg.platform || '' });
  // KEEPFOLD_TEST_CPU_SLOWDOWN=4: run the page on a CPU four times slower (a CI runner without a GPU), to reproduce a race that only a slow machine shows
  const slow = Number(process.env.KEEPFOLD_TEST_CPU_SLOWDOWN || 0);
  if (slow > 1) await send('Emulation.setCPUThrottlingRate', { rate: slow });
  // a wait for a condition (`until`) gives a slow machine more time: CI runners (a Mac without a GPU) and a throttled CPU take several times as long; a soft wait is a check that
  // something does not happen, so it keeps its own limit
  const patience = Math.max(process.env.CI ? 3 : 1, slow || 1);
  const NEUTRAL = [{ name: 'prefers-contrast', value: 'no-preference' }, { name: 'prefers-reduced-transparency', value: 'no-preference' }];
  const media = async (features) => send('Emulation.setEmulatedMedia', { features });
  await media([{ name: 'prefers-color-scheme', value: cfg.scheme || 'light' },
    { name: 'prefers-reduced-motion', value: cfg.reduced ? 'reduce' : 'no-preference' },
    // a CI Mac reports reduced transparency (no GPU): the glass tests read the full-glass look, so say so
    ...NEUTRAL]);
  // After a viewport change wait until the page has the new width and two frames ran, so the media
  // query listeners and the renders they cause (React's useMedia) are done before the next step.
  const view = async (w, h) => {
    await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: cfg.dpr || 1, mobile: false });
    await ev(`new Promise((done) => { const t0 = performance.now(); let n = 0;
      const frame = () => { if (window.innerWidth === ${w}) n++; if (n >= 2 || performance.now() - t0 > 2000) return setTimeout(done, 0); requestAnimationFrame(frame); };
      frame(); setTimeout(done, 2500); })`).catch(() => {});  // a page that is not up yet has no frames to wait for
  };
  await view(cfg.width || 1440, cfg.height || 900);
  let pressed = [5, 5];  // where the last 'down' pressed
  // Where to click: scroll the element in, then wait until it has stood still for two frames with no
  // finite animation or transition running on it or an ancestor (a popup places itself, opens and
  // flips after it mounts; a click on the first measure lands on the wrong item). Gives up after 2 s.
  const centre = async (sel) => {
    const r = await ev(`new Promise((done) => {
      const sel = ${JSON.stringify(sel)};
      const busy = (e) => { for (; e; e = e.parentElement) if (e.getAnimations().some((a) => a.playState === 'running' && isFinite(a.effect.getComputedTiming().endTime))) return true; return false; };
      const t0 = performance.now(); let last = '', same = 0, scrolled = false;
      const frame = () => {
        const e = document.querySelector(sel);
        // a slow mount has no element yet: keep polling to the deadline, then give up
        if (!e) return performance.now() - t0 > ${2000 * patience} ? done(null) : requestAnimationFrame(frame);
        if (!scrolled) { e.scrollIntoView({ block: 'center' }); scrolled = true; }
        const b = e.getBoundingClientRect(), key = [b.left, b.top, b.width, b.height].join();
        same = !busy(e) && key === last ? same + 1 : 0; last = key;
        if (same >= 2 || performance.now() - t0 > ${2000 * patience}) return done([b.left + b.width / 2, b.top + b.height / 2]);
        requestAnimationFrame(frame);
      };
      frame();
      setTimeout(() => done((() => { const e = document.querySelector(sel); if (!e) return null; const b = e.getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; })()), ${2500 * patience});
    })`);
    if (!r) throw new Error('no element for ' + sel);
    return r;
  };
  const mouse = (type, x, y, extra) => send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1, ...extra });
  const key = (type, s) => send('Input.dispatchKeyEvent', { type, key: s.key, code: s.code || s.key, windowsVirtualKeyCode: s.vk || 0,
    text: type === 'keyDown' && s.key.length === 1 ? s.key : undefined, modifiers: s.mod || 0 });
  // The sky follows the sun, so the clock would pick the theme: every page loads with ?sky= set from cfg.scheme (day for light,
  // night for dark) unless the URL already asks for one, and a test sees the same colours at any hour.
  const skied = (url) => {
    const u = new URL(url);
    if (!u.searchParams.has('sky')) u.searchParams.set('sky', cfg.scheme === 'dark' ? 'night' : 'day');
    return u.href;
  };
  async function load(url) {
    url = skied(url);
    const loaded = new Promise((r) => once.push((m) => (m.method === 'Page.loadEventFired' || m.method === 'Page.navigatedWithinDocument') && (r(), true)));
    await send('Page.navigate', { url });
    await loaded;
  }
  where = 'load';
  await load(cfg.url);
  for (const [n, s] of cfg.steps.entries()) {
    where = 'step ' + n + ' ' + s.op;
    let v = null;
    switch (s.op) {
      case 'eval': v = await ev(s.js); break;
      case 'until': {
        v = false;
        const ms = (s.ms || 5000) * (s.soft ? 1 : patience);
        const poll = async () => { for (let i = 0; i < ms / 50 && !v; i++) { try { v = await ev(s.js); } catch (e) { /* not up yet */ } if (!v) await sleep(50); } };
        await poll();
        // the runner's sockets ran out while the page loaded (ERR_NO_BUFFER_SPACE, Windows CI): the page is not broken, a file of it is missing. Load it once more, as a person would.
        if (!v && !s.soft && lostLoad) { lostLoad = false; await send('Page.reload'); await sleep(500); await poll(); }
        if (!v && !s.soft) throw new Error('until timed out after ' + ms + ' ms at step ' + n + ': ' + s.js.slice(0, 200) + ' (page errors: ' + JSON.stringify(out.errors.slice(0, 5)) + ')');
        if (!v) out.timeouts.push({ step: n, js: s.js.slice(0, 160) });
        break;
      }
      case 'wait': await sleep(s.ms); break;
      case 'goto': await load(s.url); break;
      case 'reload': { const l = new Promise((r) => once.push((m) => m.method === 'Page.loadEventFired' && (r(), true))); await send('Page.reload'); await l; break; }
      case 'useragent': await send('Emulation.setUserAgentOverride', { userAgent: s.ua, platform: s.platform || '' }); break; // another computer, from here on
      case 'viewport': await view(s.w, s.h); break;
      case 'media': {
        await media([...s.features, ...NEUTRAL.filter((f) => !s.features.some((g) => g.name === f.name))]);
        // a dark or light device in a test stands for a night or a day sky: the page follows the sun, not the device's setting
        const scheme = s.features.find((f) => f.name === 'prefers-color-scheme');
        if (scheme) await ev(`document.documentElement.dataset.sky = ${JSON.stringify(scheme.value === 'dark' ? 'night' : 'day')}`);
        break;
      }
      case 'click': {
        const once = async () => {
          // the browser hit-tests a running view transition (a theme wash, a fade between places), not the page under it: a click in that time hits nothing, so wait it out as a patient user would
          try { await ev(`new Promise((r) => { const t0 = performance.now(), h = document.documentElement; const f = () => (!h.dataset.vt || performance.now() - t0 > 4000 ? r(0) : setTimeout(f, 20)); f(); })`); } catch (e) { /* not up yet */ }
          // a dialog or sheet that was just answered keeps its scrim over the page for its exit fade (it takes pointer events until it is gone): a person
          // clicks the next control after it, so wait it out too (a slow runner reaches this click inside the fade)
          try { await ev(`new Promise((r) => { const t0 = performance.now(); const f = () => (!document.querySelector('.scrim[data-ending-style]') || performance.now() - t0 > 4000 ? r(0) : setTimeout(f, 20)); f(); })`); } catch (e) { /* not up yet */ }
          // hovering can move things (a hover transition, a list's scroll arrow): measure again once the pointer is there
          let [x, y] = await centre(s.sel); await mouse('mouseMoved', x, y, { button: 'none', clickCount: 0 });
          [x, y] = await centre(s.sel); await mouse('mouseMoved', x, y, { button: 'none', clickCount: 0 });
          await mouse('mousePressed', x, y); await mouse('mouseReleased', x, y);
          // a click on a place (a cross-fade, Shell.tsx) or on the sidebar's fold (swap.ts) runs inside a view transition: the page changes in its callback, a frame after
          // the click (a slow runner: well after it), and no document animation shows a transition that has not started. The click is over when the transition is, so
          // a step that reads the page next sees the new one (a page that is leaving, a new document, answers nothing: ignored).
          try { await ev(`new Promise((r) => { const t0 = performance.now(), h = document.documentElement; const f = () => (!['screen', 'fold'].includes(h.dataset.vt) || performance.now() - t0 > 4000 ? r(0) : setTimeout(f, 20)); f(); })`); } catch (e) { /* navigating */ }
        };
        await once();
        // s.until (js): the click should have made it true (a dialog opened). A press that did not land (a control re-drawn between press and release, a toast over it on a slow runner) is made again, up to s.tries (3) times; a click that still did nothing is left to the next step's own wait to report
        for (let n = 1; s.until && n < (s.tries || 3); n++) {
          let ok = false;
          for (let i = 0; i < 60 * patience && !ok; i++) { try { ok = await ev(s.until); } catch (e) { /* navigating */ } if (!ok) await sleep(50); }
          if (ok) break;
          await once();
        }
        break;
      }
      case 'clickxy': await mouse('mouseMoved', s.x, s.y, { button: 'none', clickCount: 0 }); await mouse('mousePressed', s.x, s.y); await mouse('mouseReleased', s.x, s.y); break; // a click at a point (the backdrop: its centre is under the sheet)
      case 'move': { const [x, y] = await centre(s.sel); await mouse('mouseMoved', x, y, { button: 'none', clickCount: 0 }); break; }
      case 'moveaway': await mouse('mouseMoved', 5, 5, { button: 'none', clickCount: 0 }); break;
      case 'down': { const [x, y] = await centre(s.sel); pressed = [x, y]; await mouse('mouseMoved', x, y); await mouse('mousePressed', x, y); break; }
      // no sel: let go where the press was (a hold that fired may have closed its dialog already)
      case 'up': { const [x, y] = s.sel ? await centre(s.sel) : pressed; await mouse('mouseReleased', x, y); break; }
      case 'key': await key('keyDown', s); await key('keyUp', s); break;
      case 'keydown': await key('keyDown', s); break;
      case 'keyup': await key('keyUp', s); break;
      case 'ax': {
        // the page's accessibility tree: each StaticText holding s.contains, with its ancestors' roles
        await send('Accessibility.enable');
        const tree = await send('Accessibility.getFullAXTree');
        const byId = new Map(tree.nodes.map((n) => [n.nodeId, n]));
        const role = (n) => n.role && n.role.value;
        const live = (n) => (n.properties || []).filter((x) => /live/.test(x.name)).map((x) => x.name + '=' + x.value.value);
        v = [];
        for (const n of tree.nodes) {
          const name = n.name && n.name.value;
          if (role(n) !== 'StaticText' || !name || !name.includes(s.contains)) continue;
          const anc = [];
          for (let p = byId.get(n.parentId); p; p = byId.get(p.parentId)) anc.push({ role: role(p), ignored: !!p.ignored, live: live(p) });
          v.push({ ignored: !!n.ignored, ancestors: anc });
        }
        break;
      }
      case 'shot': {
        const r = await send('Page.captureScreenshot', { format: 'png' });
        fs.writeFileSync(s.path, Buffer.from(r.data, 'base64'));
        break;
      }
      default: throw new Error('unknown op ' + s.op);
    }
    out.results.push(v);
  }
  out.csp = await ev('window.__csp');
  out.styles = await ev('window.__styles');
  process.stdout.write(JSON.stringify(out) + '\n', () => { try { proc.kill(); } catch (e) { /* gone */ } process.exit(0); });
  setTimeout(() => process.exit(0), 2000).unref();
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) }) + '\n', () => process.exit(2)); setTimeout(() => process.exit(2), 2000).unref(); });
