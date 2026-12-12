// Scripted browser driver for tests/test_web_shell.py: one headless Chrome/Edge session runs the
// steps in cfg.steps and prints one JSON line {errors, csp, styles, results}.
// usage: node shell_driver.cjs cfg.json
// cfg: browser, profile, url, width, height, reduced, scheme, init[] (scripts run in every new
// document), steps[]. A step is {op, ...}; every op adds one entry to results.
//   eval js | until js ms | wait ms | goto url | reload | viewport w h | media [{name,value}]
//   click sel | move sel | down sel | up | key key code vk | keydown ... | keyup ... | shot path
const { spawn } = require('child_process');
const fs = require('fs'), path = require('path');
const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const proc = spawn(cfg.browser, ['--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + cfg.profile,
  '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--disable-sync',
  '--disable-background-networking', '--mute-audio', '--window-size=1440,900', 'about:blank'], { stdio: 'ignore' });
const out = { errors: [], csp: [], styles: 0, results: [] };
setTimeout(() => { try { proc.kill(); } catch (e) { /* gone */ }
  process.stdout.write(JSON.stringify({ fatal: 'watchdog: ' + (cfg.limit || 120) + ' s' }) + '\n', () => process.exit(3)); }, (cfg.limit || 120) * 1000).unref();

const BUILTIN = `
window.__csp = []; window.__styles = 0;
document.addEventListener('securitypolicyviolation', (e) => window.__csp.push(e.violatedDirective + ' ' + e.blockedURI));
new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach((n) => {
  if (n.nodeName === 'STYLE' || (n.querySelectorAll && n.querySelectorAll('style').length)) window.__styles++;
}))).observe(document, { childList: true, subtree: true });`;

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
    } else if (msg.method === 'Log.entryAdded' && p.entry.level === 'error') {
      out.errors.push('log ' + p.entry.source + ': ' + p.entry.text);
    }
    for (const w of once.splice(0)) if (!w(msg)) once.push(w);
  });
  const send = async (method, params) => {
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
  for (const s of cfg.init || []) await send('Page.addScriptToEvaluateOnNewDocument', { source: s });
  // a headless page is not focused: focus() and :focus-visible need this
  await send('Emulation.setFocusEmulationEnabled', { enabled: true });
  const media = async (features) => send('Emulation.setEmulatedMedia', { features });
  await media([{ name: 'prefers-color-scheme', value: cfg.scheme || 'light' },
    { name: 'prefers-reduced-motion', value: cfg.reduced ? 'reduce' : 'no-preference' }]);
  const view = (w, h) => send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile: false });
  await view(cfg.width || 1440, cfg.height || 900);
  let pressed = [5, 5];  // where the last 'down' pressed
  const centre = async (sel) => {
    const r = await ev(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); if (!e) return null;
      e.scrollIntoView({ block: 'center' }); const b = e.getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; })()`);
    if (!r) throw new Error('no element for ' + sel);
    return r;
  };
  const mouse = (type, x, y, extra) => send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1, ...extra });
  const key = (type, s) => send('Input.dispatchKeyEvent', { type, key: s.key, code: s.code || s.key, windowsVirtualKeyCode: s.vk || 0,
    text: type === 'keyDown' && s.key.length === 1 ? s.key : undefined, modifiers: s.mod || 0 });
  async function load(url) {
    const loaded = new Promise((r) => once.push((m) => (m.method === 'Page.loadEventFired' || m.method === 'Page.navigatedWithinDocument') && (r(), true)));
    await send('Page.navigate', { url });
    await loaded;
  }
  await load(cfg.url);
  for (const s of cfg.steps) {
    let v = null;
    switch (s.op) {
      case 'eval': v = await ev(s.js); break;
      case 'until': {
        v = false;
        for (let i = 0; i < (s.ms || 5000) / 50 && !v; i++) { try { v = await ev(s.js); } catch (e) { /* not up yet */ } if (!v) await sleep(50); }
        break;
      }
      case 'wait': await sleep(s.ms); break;
      case 'goto': await load(s.url); break;
      case 'reload': { const l = new Promise((r) => once.push((m) => m.method === 'Page.loadEventFired' && (r(), true))); await send('Page.reload'); await l; break; }
      case 'viewport': await view(s.w, s.h); break;
      case 'media': await media(s.features); break;
      case 'click': { const [x, y] = await centre(s.sel); await mouse('mouseMoved', x, y); await mouse('mousePressed', x, y); await mouse('mouseReleased', x, y); break; }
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
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) }) + '\n', () => process.exit(2)); });
