"""Brain 3D engine bench (R58 T7): brain3d.js at 10k, 20k and 50k pages in a real headless
Chromium (Chrome or Edge, node 22+ for the DevTools socket), the same way the brain tests
(tests/test_web_dash_brain.py) drive it. Synthetic data only: the pages and lobes come from
`bench_brainmap.make`, the blob from `brainmap.build` (its time is the Python `layout`), nothing
private, nothing fetched.

    uv run python scripts/bench_brain3d.py --sizes 10000 20000 50000 --runs 3
    uv run python scripts/bench_brain3d.py --ref 34c11ddd --sizes 10000     # the JS of an older commit
    uv run python scripts/bench_brain3d.py --sizes 10000 --shot a.raw       # a picture (see --diff)
    uv run python scripts/bench_brain3d.py --diff a.raw b.raw

Per size and run: `mount_ms` (blob in, first draw out: the JS side of "layout"), `frame` (120
frames of a camera drag; each frame timed from its start to the end of a 1 pixel readPixels, so CPU plus
GPU; median and p95 in ms), `frame_cpu` (the same frame without the finish), `pick` (the GPU id
pick under the pointer, clear to readPixels, 40 hovers) and `layout_s` (the Python layout). The
table reports the median of the runs' medians (and the median of their p95s): a loaded box is noisy.
"""

# ruff: noqa: E501  (embedded JavaScript and long result rows)
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "src" / "keepfold" / "assets" / "brain3d.js"
W, H = 1400, 900

PAGE = """<!doctype html><meta charset="utf-8"><style>html,body{margin:0;background:#0b0d12}
#host{position:absolute;left:0;top:0;width:%dpx;height:%dpx}</style><div id="host"></div>
<script type="application/json" id="data">%s</script><script>%s</script>
<script>window.__brainJs = true;</script>
"""

DRIVER = r"""
const { spawn } = require('child_process');
const fs = require('fs'), path = require('path');
const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const J = JSON.stringify;
const proc = spawn(cfg.browser, ['--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + cfg.profile,
  '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--disable-sync',
  '--disable-background-networking', '--mute-audio', '--ignore-gpu-blocklist', '--enable-unsafe-swiftshader',
  '--window-size=' + cfg.w + ',' + cfg.h, 'about:blank'], { stdio: 'ignore' });
const out = { errors: [] };
const kill = () => { try { proc.kill(); } catch (e) { /* gone */ } };
setTimeout(() => { kill(); process.stdout.write(J({ fatal: 'timeout' }) + '\n', () => process.exit(3)); }, cfg.limit * 1000).unref();
(async () => {
  let port = null;
  for (let i = 0; i < 1200 && !port; i++) {
    try { port = fs.readFileSync(path.join(cfg.profile, 'DevToolsActivePort'), 'utf8').split('\n')[0].trim() || null; } catch (e) { /* not yet */ }
    if (!port) await sleep(50);
  }
  if (!port) throw new Error('no DevToolsActivePort');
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
      out.errors.push((d.exception && d.exception.description) || d.text);
    } else if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
      out.errors.push('console.error ' + msg.params.args.map((a) => a.value || a.description).join(' '));
    }
    for (const w of once.splice(0)) if (!w(msg)) once.push(w);
  });
  const send = (method, params) => new Promise((r) => { const i = ++id; waiting.set(i, r); ws.send(J({ id: i, method, params: params || {} })); });
  const ev = async (expression) => {
    const r = (await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result;
    if (r.exceptionDetails) throw new Error((r.exceptionDetails.exception || {}).description || r.exceptionDetails.text);
    return r.result.value;
  };
  await send('Runtime.enable');
  await send('Page.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source: fs.readFileSync(cfg.hook, 'utf8') });
  await send('Emulation.setDeviceMetricsOverride', { width: cfg.w, height: cfg.h, deviceScaleFactor: 1, mobile: false });
  await send('Emulation.setFocusEmulationEnabled', { enabled: true });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: cfg.reduced ? 'reduce' : 'no-preference' }] });
  const loaded = new Promise((r) => once.push((m) => m.method === 'Page.loadEventFired' && (r(), true)));
  await send('Page.navigate', { url: 'file:///' + path.resolve(cfg.page).replace(/\\/g, '/') });
  await loaded;
  if (cfg.prof) { await send('Profiler.enable'); await send('Profiler.setSamplingInterval', { interval: 200 }); await send('Profiler.start'); }
  Object.assign(out, await ev(cfg.script));
  if (cfg.prof) {
    const pr = (await send('Profiler.stop')).result.profile, self = new Map(), byId = new Map(pr.nodes.map((n) => [n.id, n]));
    pr.samples.forEach((sid, i) => {
      const cf = byId.get(sid).callFrame, k = (cf.functionName || '(anon)') + ':' + (cf.lineNumber + 1);
      self.set(k, (self.get(k) || 0) + (pr.timeDeltas[i] || 0) / 1000);
    });
    const lines = new Map();  // the hot lines inside mount(): where its own time goes
    for (const n of pr.nodes) if (n.callFrame.functionName === 'mount') for (const t of n.positionTicks || []) lines.set(t.line, (lines.get(t.line) || 0) + t.ticks);
    out.mount_lines = [...lines.entries()].sort((a, b) => b[1] - a[1]).slice(0, 12).map(([l, t]) => 'line ' + l + ': ' + t + ' ticks');
    out.profile = [...self.entries()].sort((a, b) => b[1] - a[1]).slice(0, 25).map(([k, v]) => k + ' ' + v.toFixed(0) + ' ms');
  }
  if (cfg.shot) {
    out.shot = await ev('window.__shot ? window.__shot : null');
    if (out.shot) { fs.writeFileSync(cfg.shot, Buffer.from(out.shot, 'base64')); out.shot = cfg.shot; }
  }
  process.stdout.write(J(out) + '\n', () => { kill(); setTimeout(() => process.exit(0), 100); });
})().catch((e) => { kill(); process.stdout.write(J({ fatal: String(e && e.stack || e) }) + '\n', () => process.exit(2)); });
"""

# runs before the page: wraps requestAnimationFrame so each engine frame is timed to the end of a
# gl.finish(), and gl.readPixels / gl.clear so the id pick's clear-to-read time is seen
HOOK = r"""
(() => {
  const S = window.__bench = { frames: [], cpu: [], picks: [], on: false, shot: false, draws: 0, sync: false, px: new Uint8Array(4) };
  const raf = window.requestAnimationFrame.bind(window);
  let gl = null;
  const gc = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function (type, ...a) {
    const c = gc.call(this, type, ...a);
    if (type === 'webgl2' && c && !gl) {
      gl = c;
      const clear = gl.clear.bind(gl), rp = gl.readPixels.bind(gl);
      let tClear = 0;
      const dai = gl.drawArraysInstanced.bind(gl);
      gl.drawArraysInstanced = (...q) => { S.draws++; return dai(...q); };
      gl.clear = (m) => { if (m & gl.DEPTH_BUFFER_BIT) tClear = performance.now(); return clear(m); };
      gl.readPixels = (x, y, w, h, f, t, p) => {
        const r = rp(x, y, w, h, f, t, p);
        if (S.on && !S.sync && w === 1 && h === 1 && tClear) S.picks.push(performance.now() - tClear);
        tClear = 0;
        return r;
      };
      const ext = gl.getExtension('WEBGL_debug_renderer_info');
      S.renderer = ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : 'unknown';
    }
    return c;
  };
  window.requestAnimationFrame = (cb) => raf((t) => {
    if (!gl || (!S.on && !S.shot)) { cb(t); return; }
    const t0 = performance.now(), d0 = S.draws;
    cb(t);
    const t1 = performance.now();
    S.sync = true; gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, S.px); S.sync = false;  // finish() does not wait on ANGLE
    const t2 = performance.now();
    if (S.on && S.draws > d0 + 3) { S.cpu.push(t1 - t0); S.frames.push(t2 - t0); }  // a drawn frame, not an idle tick
    if (S.shot && S.draws > d0 + 3) {
      const px = new Uint8Array(gl.drawingBufferWidth * gl.drawingBufferHeight * 4);
      gl.readPixels(0, 0, gl.drawingBufferWidth, gl.drawingBufferHeight, gl.RGBA, gl.UNSIGNED_BYTE, px);
      let s = '';
      for (let i = 0; i < px.length; i += 32768) s += String.fromCharCode.apply(null, px.subarray(i, i + 32768));
      window.__shot = btoa(s);
      S.shot = false;
    }
  });
})();
"""

SCRIPT = r"""
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const nextFrame = () => new Promise((r) => requestAnimationFrame(() => r()));
  const S = window.__bench, D = JSON.parse(document.getElementById('data').textContent);
  const med = (a) => { const s = a.slice().sort((x, y) => x - y); return s.length ? s[s.length >> 1] : null; };
  const p95 = (a) => { const s = a.slice().sort((x, y) => x - y); return s.length ? s[Math.min(s.length - 1, Math.floor(s.length * 0.95))] : null; };
  const t0 = performance.now();
  const b = window.KeepfoldBrain.mount(document.getElementById('host'), {
    brain: D.brain, pages: D.pages, camera: __CAM__ });
  const sync = performance.now() - t0;  // the call alone: the blob read, the tables built, the renderer made
  await nextFrame(); await nextFrame();
  const out = { mount_sync_ms: +sync.toFixed(1), mount_ms: +(performance.now() - t0).toFixed(1), renderer: S.renderer, n: D.pages.length };
  b.setAlive(false);
  const box = document.getElementById('host').firstElementChild;
  const r = box.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2;
  const ptr = (type, x, y) => box.dispatchEvent(new PointerEvent(type, { pointerId: 3, clientX: x, clientY: y, button: 0,
    bubbles: true, cancelable: true, pointerType: 'mouse' }));
  if (__SHOT__) {  // a fixed picture: the preset camera, no motion, no ambient
    await sleep(600);
    S.shot = true;
    for (let k = 0; k < 20 && !window.__shot; k++) { b.hoverId(D.pages[0].id); b.hoverId(null); await nextFrame(); }  // restyle asks for a frame
    return out;
  }
  // frames: a camera drag, one full engine frame per animation frame
  await sleep(300);
  S.on = true; S.frames.length = 0; S.cpu.length = 0; S.picks.length = 0;
  ptr('pointerdown', cx, cy);
  for (let k = 0; k < __FRAMES__; k++) {
    ptr('pointermove', cx + 150 * Math.sin(k / 9), cy + 60 * Math.cos(k / 11));
    await nextFrame();
  }
  ptr('pointerup', cx, cy);
  S.on = false;
  const fr = S.frames.slice(5), cp = S.cpu.slice(5);  // the first frames warm the buffers
  out.frame = { n: fr.length, median: med(fr), p95: p95(fr), max: Math.max(...fr) };
  out.frame_cpu = { median: med(cp), p95: p95(cp) };
  // picks: the pointer rests at a spot (PICK_REST_MS), the next frame runs the id pick
  await sleep(500);
  S.picks.length = 0; S.on = true;
  for (let k = 0; k < __PICKS__; k++) {
    const x = r.left + r.width * (0.25 + 0.5 * ((k * 0.618) % 1)), y = r.top + r.height * (0.25 + 0.5 * ((k * 0.381) % 1));
    ptr('pointermove', x, y);
    await sleep(110);
  }
  S.on = false;
  out.pick = { n: S.picks.length, median: med(S.picks), p95: p95(S.picks), max: S.picks.length ? Math.max(...S.picks) : null };
  // hover change: hoverId() restyles every page (the lit set, the colours, the upload), then one frame
  await sleep(300);
  S.frames.length = 0; S.on = true;
  const calls = [], step = Math.max(1, D.pages.length / __HOVERS__ | 0);
  for (let k = 0; k < __HOVERS__; k++) {
    const id = D.pages[(k * step + 7) % D.pages.length].id, t1 = performance.now();
    b.hoverId(id);
    calls.push(performance.now() - t1);
    await nextFrame();
    const t2 = performance.now();
    b.hoverId(null);
    calls.push(performance.now() - t2);
    await nextFrame();
  }
  S.on = false;
  out.hover = { n: calls.length, call_median: med(calls), call_p95: p95(calls), frame_median: med(S.frames), frame_p95: p95(S.frames) };
  return out;
})()
"""


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def browser() -> str:
    if os.environ.get("KEEPFOLD_TEST_BROWSER"):
        return os.environ["KEEPFOLD_TEST_BROWSER"]
    for name in ("chrome", "msedge", "google-chrome", "chromium"):
        if found := shutil.which(name):
            return found
    for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        for rel in (
            "Google/Chrome/Application/chrome.exe",
            "Microsoft/Edge/Application/msedge.exe",
        ):
            if os.environ.get(var) and (p := Path(os.environ[var]) / rel).is_file():
                return str(p)
    sys.exit("no Chrome or Edge found (KEEPFOLD_TEST_BROWSER)")


def blob_for(n: int, work: Path) -> tuple[dict, float]:
    """The brain blob and pages of `n` synthetic pages, cached on disk (the same input for every
    run and every JS under test); the second value is the Python layout time."""
    cache = work / f"brain-{n}.json"
    if cache.is_file():
        d = json.loads(cache.read_text(encoding="utf-8"))
        return d, d["layout_s"]
    from keepfold import brainmap
    from keepfold.vault import Vault

    bb = load_module("bench_brainmap", ROOT / "scripts" / "bench_brainmap.py")
    tmp = Path(tempfile.mkdtemp(prefix="b3-", dir=work))
    try:
        root = tmp / "v"
        root.mkdir()
        pages, clusters, _ = bb.make(root, n)
        t = time.perf_counter()
        blob = brainmap.build(Vault(root), pages, clusters, relayout=True, memo={})
        layout_s = round(time.perf_counter() - t, 2)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    d = {
        "brain": blob,
        "pages": [
            {
                "id": p["id"],
                "title": p["title"],
                "cluster": p["cluster"],
                "links": p["links"],
                "updated": p["updated"],
                "date": None,
            }
            for p in pages
        ],
        "layout_s": layout_s,
    }
    cache.write_text(json.dumps(d, separators=(",", ":")), encoding="utf-8")
    return d, layout_s


def js_text(ref: str | None) -> str:
    if not ref:
        return JS.read_text(encoding="utf-8")
    return subprocess.run(
        ["git", "-C", str(ROOT), "show", f"{ref}:src/keepfold/assets/brain3d.js"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout


def drive(
    work: Path,
    n: int,
    js: str,
    tag: str,
    *,
    shot: Path | None = None,
    frames: int = 120,
    picks: int = 40,
    reduced: bool = False,
    limit: int = 600,
    camera: str = "undefined",
    prof: bool = False,
) -> dict:
    d, _ = blob_for(n, work)
    blob = json.dumps({"brain": d["brain"], "pages": d["pages"]}, separators=(",", ":")).replace(
        "<", "\\u003c"
    )
    page = work / f"page-{n}-{tag}.html"
    page.write_text(PAGE % (W, H, blob, js), encoding="utf-8")
    run = work / f"run-{n}-{tag}"
    shutil.rmtree(run, ignore_errors=True)
    run.mkdir()
    (run / "driver.cjs").write_text(DRIVER, encoding="utf-8")
    (run / "hook.js").write_text(HOOK, encoding="utf-8")
    script = (
        SCRIPT.replace("__FRAMES__", str(frames))
        .replace("__PICKS__", str(picks))
        .replace("__SHOT__", "true" if shot else "false")
        .replace("__CAM__", camera)
        .replace("__HOVERS__", "20")
    )
    (run / "cfg.json").write_text(
        json.dumps(
            {
                "browser": browser(),
                "profile": str(run / "profile"),
                "page": str(page),
                "hook": str(run / "hook.js"),
                "script": script,
                "w": W,
                "h": H,
                "reduced": reduced,
                "limit": limit,
                "shot": str(shot) if shot else "",
                "prof": prof,
            }
        ),
        encoding="utf-8",
    )
    r = subprocess.run(
        ["node", str(run / "driver.cjs"), str(run / "cfg.json")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=limit + 120,
    )
    line = (r.stdout.strip().splitlines() or ["{}"])[-1]
    out = json.loads(line)
    if "fatal" in out:
        raise RuntimeError(out["fatal"])
    page.unlink(missing_ok=True)
    return out


def diff(a: Path, b: Path) -> dict:
    import numpy as np

    x = np.frombuffer(a.read_bytes(), np.uint8).astype(np.int16)
    y = np.frombuffer(b.read_bytes(), np.uint8).astype(np.int16)
    if x.shape != y.shape:
        return {"error": f"sizes differ {x.size} {y.size}"}
    d = np.abs(x - y).reshape(-1, 4)[:, :3]
    return {
        "mean_abs": round(float(d.mean()), 4),
        "max": int(d.max()),
        "share_over_8": round(float((d.max(axis=1) > 8).mean()), 6),
    }


def med_of(rs: list[dict], *path: str) -> float | None:
    vals = []
    for r in rs:
        v = r
        for k in path:
            v = (v or {}).get(k) if isinstance(v, dict) else None
        if v is not None:
            vals.append(v)
    return round(statistics.median(vals), 2) if vals else None


def _parse_args() -> argparse.Namespace:
    """The command line."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--sizes", type=int, nargs="+", default=[10_000, 20_000, 50_000])
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--frames", type=int, default=120)
    ap.add_argument("--ref", help="a git revision whose brain3d.js is measured instead of the file")
    ap.add_argument("--label", default="")
    ap.add_argument("--out", default=str(ROOT / "docs" / "design" / "v12" / "brain-bench"))
    ap.add_argument(
        "--work",
        default=os.path.join(os.environ.get("TMP", tempfile.gettempdir()), "bench-brain3d"),
    )
    ap.add_argument(
        "--shot", help="write a raw RGBA picture of the preset view (needs one --sizes)"
    )
    ap.add_argument("--diff", nargs=2, metavar=("A", "B"))
    ap.add_argument(
        "--same",
        metavar="REF",
        help="the 10k view of this file against REF's: exit 1 when it differs",
    )
    ap.add_argument("--note", default="")
    ap.add_argument(
        "--profile", action="store_true", help="one run, print the CPU self-time top 25"
    )
    return ap.parse_args()


def _same_view(a: argparse.Namespace, work: Path) -> None:
    """--same: compare the 10k view of this file with REF's; exit 1 when they differ."""
    # same camera, no motion (reduced), 10k pages: two pictures of REF (the noise floor: a few
    # dust sprites use Math.random) and one of this file; mean over 0.05 of 255 or over 0.3 % of the
    # pixels more than 8 off fails
    shots = {k: work / f"same-{k}.raw" for k in ("ref1", "ref2", "new")}
    for k, src in (("ref1", a.same), ("ref2", a.same), ("new", None)):
        drive(work, 10_000, js_text(src), "same", shot=shots[k], reduced=True)
    floor, got = diff(shots["ref1"], shots["ref2"]), diff(shots["ref1"], shots["new"])
    print(json.dumps({"ref_vs_ref": floor, "ref_vs_new": got}))
    sys.exit(0 if got["mean_abs"] < 0.05 and got["share_over_8"] < 3e-3 else 1)


def _measure_size(a: argparse.Namespace, work: Path, js: str, n: int) -> dict:
    """The medians over `--runs` runs at `n` pages."""
    _, layout_s = blob_for(n, work)
    rs = []
    for k in range(a.runs):
        r = drive(work, n, js, f"r{k}", frames=a.frames)
        assert not r["errors"], r["errors"][:3]
        rs.append(r)
        print(
            n,
            k,
            json.dumps({x: r[x] for x in ("mount_sync_ms", "mount_ms", "frame", "pick", "hover")}),
            flush=True,
        )
    return {
        "runs": rs,
        "layout_s": layout_s,
        "mount_ms": med_of(rs, "mount_ms"),
        "mount_sync_ms": med_of(rs, "mount_sync_ms"),
        "frame_median_ms": med_of(rs, "frame", "median"),
        "frame_p95_ms": med_of(rs, "frame", "p95"),
        "frame_cpu_median_ms": med_of(rs, "frame_cpu", "median"),
        "frame_cpu_p95_ms": med_of(rs, "frame_cpu", "p95"),
        "pick_median_ms": med_of(rs, "pick", "median"),
        "pick_p95_ms": med_of(rs, "pick", "p95"),
        "hover_call_median_ms": med_of(rs, "hover", "call_median"),
        "hover_call_p95_ms": med_of(rs, "hover", "call_p95"),
        "hover_frame_median_ms": med_of(rs, "hover", "frame_median"),
        "renderer": rs[0].get("renderer"),
    }


def _write_results(a: argparse.Namespace, res: dict) -> None:
    """Write the JSON and the markdown table into --out, and print the table."""
    text = json.dumps(res, indent=1, sort_keys=True)
    d = Path(a.out)
    d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    (d / f"brain3d-{res['label']}-{stamp}.json").write_text(text, encoding="utf-8")
    rows = [
        "| pages | mount call ms | mount ms | frame med | frame p95 | cpu med | cpu p95 | pick med | pick p95 | hover call med | hover call p95 | layout s (Python) |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for n, s in res["sizes"].items():
        rows.append(
            f"| {n} | {s['mount_sync_ms']} | {s['mount_ms']} | {s['frame_median_ms']} | {s['frame_p95_ms']} | {s['frame_cpu_median_ms']} | "
            f"{s['frame_cpu_p95_ms']} | {s['pick_median_ms']} | {s['pick_p95_ms']} | {s['hover_call_median_ms']} | {s['hover_call_p95_ms']} | {s['layout_s']} |"
        )
    print("\n".join(rows))
    (d / f"brain3d-{res['label']}-{stamp}.md").write_text(
        f"brain3d bench, {res['label']}, median of {a.runs} runs (a loaded box is noisy). {a.note}\n\n"
        + "\n".join(rows)
        + "\n",
        encoding="utf-8",
    )


def main() -> None:
    a = _parse_args()
    if a.diff:
        print(json.dumps(diff(Path(a.diff[0]), Path(a.diff[1]))))
        return
    work = Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    if a.same:
        _same_view(a, work)
    js = js_text(a.ref)
    if a.shot:
        out = drive(work, a.sizes[0], js, "shot", shot=Path(a.shot), reduced=True)
        print(json.dumps({k: v for k, v in out.items() if k != "shot"}))
        return
    if a.profile:
        r = drive(work, a.sizes[0], js, "prof", prof=True, frames=a.frames)
        print("\n".join(r["profile"] + r["mount_lines"]))
        return
    res: dict = {
        "label": a.label or (a.ref or "worktree"),
        "host": f"{platform.processor()} {os.cpu_count()} cpus",
        "note": a.note,
        "runs": a.runs,
        "sizes": {},
    }
    for n in a.sizes:
        res["sizes"][str(n)] = _measure_size(a, work, js, n)
    _write_results(a, res)


if __name__ == "__main__":
    main()
