"""The built React page (web/, committed in src/keepfold/assets/web) under the app's real CSP.
`/manage` serves it with the app header and the {{V}}/{{REOPEN}}/{{READONLY}} templating; the page
keeps the key and opens on the section /api/status names (the shell itself is tested in
test_web_shell_*.py); the old pages and their routes are gone; the dashboard snapshot's inlining is
tested here against the build's own escapes; the committed build is not stale; the bundle holds no
eval. The page tests run in a real headless Chrome or Edge (a small
CDP driver in node) and are skipped without node 22+ or a Chromium browser."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from a11y_harness import check_a11y
from browser_harness import BROWSER, BROWSER_ENV
from test_app import _serve, call, fakes  # noqa: F401  (a fixture: nothing real runs)

from keepfold import dashboard
from keepfold.app import server
from keepfold.dashboard import export as dash_export

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
WEB = server.WEB
HEX = re.compile(r"[0-9a-f]+")

# node driver: open the page in a headless browser and print one JSON line with what happened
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
const out = { errors: [], csp: [], urls: [], headers: {}, main: null };
setTimeout(() => { try { proc.kill(); } catch (e) { /* gone */ }
  process.stdout.write(JSON.stringify({ fatal: 'watchdog: 90 s' }) + '\n', () => process.exit(3)); }, 90000).unref();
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
    } else if (msg.method === 'Runtime.consoleAPICalled' && p.type === 'error') {
      out.errors.push('console.error ' + p.args.map((a) => a.value || a.description).join(' '));
    } else if (msg.method === 'Log.entryAdded' && p.entry.level === 'error') {
      out.errors.push('log ' + p.entry.source + ': ' + p.entry.text);  // a blocked load or CSP report
    } else if (msg.method === 'Network.requestWillBeSent') {
      out.urls.push(p.request.url);
      if (p.request.url.includes('/api/')) out.headers[p.request.url] = p.request.headers;
    } else if (msg.method === 'Network.responseReceived' && p.type === 'Document' && !out.main) {
      out.main = { url: p.response.url, status: p.response.status, headers: p.response.headers };
    }
  });
  const send = (method, params) => new Promise((r) => { const i = ++id; waiting.set(i, r); ws.send(JSON.stringify({ id: i, method, params: params || {} })); });
  const ev = async (expression) => (await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })).result.result.value;
  for (const d of ['Runtime', 'Log', 'Page', 'Network']) await send(d + '.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source:
    "window.__csp = []; document.addEventListener('securitypolicyviolation', (e) => window.__csp.push(e.violatedDirective + ' ' + e.blockedURI));" });
  await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: 'light' }] });
  await send('Page.navigate', { url: cfg.url });
  // the page is up when a section shows (its h1); the section is the hash (Status's land, then the banner if the key is wrong)
  for (let i = 0; i < 200 && !(await ev("!!document.querySelector('main h1')")); i++) await sleep(50);
  // the status answer (a snapshot has none), then a moment for a late report or error
  for (let i = 0; i < 200 && !(await ev("!!document.getElementById('data') || performance.getEntriesByType('resource').some((e) => e.name.includes('/api/status'))")); i++) await sleep(50);
  await sleep(400);
  out.land = await ev("location.hash.slice(1) || null");
  out.gone = await ev("(document.getElementById('gone') || {}).textContent || null");
  out.title = await ev('document.title');
  out.csp = await ev('window.__csp');
  out.href = await ev('location.href');
  out.stored = await ev("sessionStorage.getItem('keepfold.key')");
  out.styleEls = await ev("document.querySelectorAll('style').length");
  out.rootKids = await ev("document.getElementById('root').children.length");
  // the placeholder sheet, or a built screen's board band: the landing route may be either
  out.bg = await ev("getComputedStyle(document.querySelector('.sheet, .st-head')).paddingLeft");
  out.ground = await ev('getComputedStyle(document.body).backgroundColor');
  out.sheet = await ev("getComputedStyle(document.querySelector('.sheet, .st-panel')).backgroundColor");
  out.ink = await ev("getComputedStyle(document.querySelector('h1')).color");
  out.family = await ev("getComputedStyle(document.querySelector('h1')).fontFamily");
  out.fontCheck = await ev("document.fonts.ready.then(() => document.fonts.check('16px \"Mona Sans\"'))");
  out.faces = await ev("[...document.fonts].map((f) => f.family.replace(/\"/g, '') + '|' + f.status)");
  process.stdout.write(JSON.stringify(out) + '\n', () => { try { proc.kill(); } catch (e) { /* gone */ } process.exit(0); });
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) }) + '\n', () => process.exit(2)); });
"""  # noqa: E501  (JavaScript)


def _page(tmp_path, url: str) -> dict:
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
        json.dumps({"browser": BROWSER, "profile": str(run / "profile"), "url": url}),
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
    # node on Windows can abort while the browser's handles close, after the line was flushed
    crashed_on_exit = sys.platform == "win32" and "UV_HANDLE_CLOSING" in (r.stderr or "")
    assert r.returncode == 0 or crashed_on_exit, r.stderr or r.stdout[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert "fatal" not in out, out["fatal"]
    return out


def welcome_seen(request) -> None:
    """A fresh test home answers welcome_done false and the welcome guide would open over every page
    under test. Seed what the guide's Done or Skip writes (`app.welcome_done`), unless the test
    carries @pytest.mark.first_run (the guide's own tests, which also stub the route)."""
    if request.node.get_closest_marker("first_run") is None:
        from keepfold.app import desktop

        desktop._merge_app(lambda a: {**a, "welcome_done": True})


@pytest.fixture
def live(root_committed, request):
    (root_committed / ".keepfold").mkdir(exist_ok=True)
    welcome_seen(request)
    srv, app = _serve(root_committed)
    yield app
    srv.shutdown()
    srv.server_close()


# ---- the files and the route (no browser) ----


def test_the_build_is_fixed_names_plus_hashed_fonts_with_no_inline_code():
    assert sorted(p.name for p in WEB.iterdir()) == [
        "capture-next.js",
        "capture.html",
        "dash.css",
        "dash.html",
        "dash.js",
        "fonts",
        "index.html",
        "next-shared.js",
        "next.css",
        "next.js",
    ]
    fonts = sorted(p.name for p in (WEB / "fonts").iterdir())
    assert len(fonts) == 4
    assert all(re.fullmatch(r"(anek|mona)-[a-z0-9-]+-[\w-]{8}\.woff2", n) for n in fonts)
    assert [re.split(r"-(?:normal|italic)-", n)[0] for n in fonts] == [
        "anek-devanagari-devanagari-wght",
        "anek-malayalam-malayalam-wght",
        "mona-sans-latin-ext-standard",
        "mona-sans-latin-standard",
    ]
    css = (WEB / "next.css").read_text(encoding="utf-8")
    assert sorted(re.findall(r"url\(\./fonts/([^)]+)\)", css)) == fonts
    # four fonts, no other url, no data: font; one data: image, the sky's inline noise tile
    assert len(re.findall(r"url\((?!data:)", css)) == 4
    assert re.findall(r"url\(data:[\w/+;]+,", css) == ["url(data:image/svg+xml;base64,"]
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert re.findall(r"<script\b[^>]*>", html) == [
        '<script type="application/json" id="strings">',  # The language table, data not code
        '<script type="module" blocking="render" crossorigin src="./next.js?v={{V}}">',
    ]
    assert "<style" not in html and 'style="' not in html
    assert 'href="./next.css?v={{V}}"' in html
    # the three tokens /manage has, for the server to fill
    assert "{{READONLY}}" in html and 'data-reopen="{{REOPEN}}"' in html


def test_manage_serves_the_build_under_the_app_csp_with_the_templating_filled(live):
    st, _, raw, r = call(live, "GET", f"/manage?t={live.token}", token=False)
    assert st == 200 and r.getheader("Content-Security-Policy") == server.CSP
    assert r.getheader("Content-Type") == "text/html; charset=utf-8"
    assert r.getheader("Cache-Control") == "no-store"
    assert b"{{" not in raw and f'src="./next.js?v={server.build_id()}"'.encode() in raw
    assert f'href="./next.css?v={server.build_id()}"'.encode() in raw
    assert server.reopen().encode() in raw
    fonts = sorted((WEB / "fonts").iterdir())
    assert fonts and {"/fonts/" + p.name for p in fonts} <= set(server.STATIC)
    for p in fonts:  # a built font: 200, font/woff2, the file's bytes, no key needed
        st, _, body, r = call(live, "GET", "/fonts/" + p.name, token=False)
        assert st == 200 and body == p.read_bytes() and r.getheader("Content-Type") == "font/woff2"
        assert r.getheader("Content-Security-Policy") == server.CSP
    for bad in ("/fonts/nope.woff2", "/fonts/", "/fonts/../next.js", "/fonts/%2e%2e/next.js"):
        assert call(live, "GET", bad, token=False)[0] in (400, 404, 401)
    for name, ctype in (("next.js", server._JS), ("next.css", server._CSS)):
        st, _, body, r = call(live, "GET", f"/{name}?t={live.token}", token=False)
        assert st == 200 and body == (WEB / name).read_bytes()
        assert r.getheader("Content-Type") == ctype
        assert r.getheader("Content-Security-Policy") == server.CSP
    # without the key in the link, none goes into the page
    raw = call(live, "GET", "/manage", token=False)[2]
    assert (
        live.token.encode() not in raw
        and f"next.js?v={server.build_id()}".encode() in raw
        and b"{{" not in raw
    )
    raw = call(live, "GET", "/manage?t=wrong", token=False)[2]
    assert live.token.encode() not in raw
    # the retired pages and scripts are not routes any more; the API still needs the key
    for gone in ("/app.js", "/app.css", "/capture.js", "/next", "/capture-next"):
        assert gone not in server.STATIC
        assert call(live, "GET", f"{gone}?t={live.token}", token=False)[0] in (401, 404), gone
    assert call(live, "GET", "/api/status", token=False)[0] == 401


def test_manage_shows_the_read_only_banner(live, monkeypatch):
    monkeypatch.setattr(type(live), "banner", lambda self: b'<p class="readonly">R</p>')
    raw = call(live, "GET", f"/manage?t={live.token}", token=False)[2]
    assert b'<p class="readonly">R</p>' in raw and b"{{READONLY}}" not in raw


# one entry per string a reader of the bundle would flag: what it is and why it is there
BUNDLE_URLS = {
    "http://www.w3.org/2000/svg": "SVG namespace, an identifier React sets on elements",
    "http://www.w3.org/1998/Math/MathML": "MathML namespace, same",
    "http://www.w3.org/1999/xlink": "XLink namespace, same",
    "http://www.w3.org/XML/1998/namespace": "XML namespace, same",
    "https://react.dev/errors/": "the text of React's minified error message, never fetched",
    "https://base-ui.com/production-error": "Base UI's minified error text, never fetched",
    "https://lmstudio.ai/download": "Local model: the Get LM Studio link, opened by the user",
    "https://lmstudio.ai/models": "Local model: the Get models link",
    "https://ollama.com/library": "Local model: the ollama.com/library link",
    "https://claude.ai/download": "Setup: the Get Claude Desktop link, opened by the user",
}


def test_the_bundle_has_no_eval_and_no_url_that_could_be_fetched():
    js = (WEB / "next.js").read_text(encoding="utf-8")
    assert not re.search(r"\beval\s*\(|new\s+Function\b|\bFunction\s*\(", js)
    assert not re.search(r"\b(XMLHttpRequest|WebSocket|sendBeacon|importScripts|EventSource)\b", js)
    assert not re.search(r"setAttribute\(\s*[`'\"]style", js)
    found = set(re.findall(r"https?://[^`'\"\s)]*", js))
    assert found == set(BUNDLE_URLS), found ^ set(BUNDLE_URLS)
    # React can hoist a <style precedence> element; this page renders none (the one `style`
    # element it creates is that path), so a style the CSP would block cannot appear here
    assert js.count("createElement(`style`)") == 1
    for p in sorted((ROOT / "web" / "src").glob("*.ts*")):
        assert "<style" not in p.read_text(encoding="utf-8"), p.name
    # the app's own calls are api.ts (the key header, gone() on a refusal) and its /api/job probe
    # (is the app up when a request got no answer); Chat's two raw ones are
    # the NDJSON answer stream and the file upload (a body that is not JSON, a stream
    # that is read), both to /api; dash/api.ts (the dashboard group's calls) is the fifth;
    # capture.ts has its own bundle
    assert len(re.findall(r"\bfetch\(", js)) == 5
    src = ROOT / "web" / "src"
    named = [
        p.relative_to(src).as_posix()
        for p in sorted(src.rglob("*.ts*"))
        if re.search(r"\bfetch\(", p.read_text(encoding="utf-8"))
    ]
    assert named == ["api.ts", "capture.ts", "chat/state.tsx", "dash/api.ts"]


# ---- the page in a real browser ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_page_mounts_under_the_app_csp_and_renders_the_status_field(tmp_path, live):
    out = _page(tmp_path, f"http://127.0.0.1:{live.port}/manage?t={live.token}&sky=day")
    assert out["errors"] == [] and out["csp"] == []
    assert out["main"]["status"] == 200
    sent = {k.lower(): v for k, v in out["main"]["headers"].items()}
    assert sent["content-security-policy"] == server.CSP
    expected = call(live, "GET", "/api/status")[1]["land"]
    # the section /api/status names
    assert out["land"].split("/")[-1] == expected and out["gone"] is None
    assert out["title"] == "Keepfold" and out["rootKids"] >= 1
    assert out["bg"] == "24px"  # the built CSS applied: next.css was loaded and allowed
    assert out["styleEls"] == 0
    # the tokens applied: field ground, a sheet in paper, ink text, Mona Sans first in the stack
    assert (out["ground"], out["sheet"], out["ink"]) == (
        "rgb(214, 230, 255)",  # the day sky's ground (the run loads at ?sky=day)
        "rgb(255, 253, 251)",
        "rgb(23, 21, 28)",
    )
    assert out["family"].startswith('"Mona Sans"') and out["fontCheck"] is True
    # Latin is on screen, so only its file came, from this origin; Indic files wait for their script
    fonts = [u for u in out["urls"] if "/fonts/" in u]
    assert len(fonts) == 1 and "/fonts/mona-sans-latin-standard-normal-" in fonts[0], fonts
    assert "Mona Sans|loaded" in out["faces"] and "Anek Devanagari|loaded" not in out["faces"]
    # the key flow (P5-095): the 302 moved the key into an HttpOnly cookie, so the address bar is
    # clean and no script holds it: the tab stores none and every call sends an empty header
    assert (
        out["stored"] is None
        and out["href"] == f"http://127.0.0.1:{live.port}/manage#settings/{expected}"
    )
    api = [h for u, h in out["headers"].items() if u.endswith("/api/status")]
    assert len(api) == 1
    heads = [{k.lower(): v for k, v in h.items()} for h in out["headers"].values()]
    assert heads and {h.get("x-keepfold-token", "") for h in heads} == {""}
    # nothing was asked of any origin but this one
    assert all(u.startswith((f"http://127.0.0.1:{live.port}/", "data:")) for u in out["urls"]), out[
        "urls"
    ]
    assert not any("t=" in u and live.token in u for u in out["urls"] if "/api/" in u)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_wrong_key_shows_the_lost_its_key_banner(tmp_path, live):
    out = _page(tmp_path, f"http://127.0.0.1:{live.port}/manage?t=wrong")
    assert out["gone"] == "This page lost its key. " + server.reopen()
    assert out["csp"] == []  # the 401 is an answer, not a CSP report
    # the bad key is off the bar
    assert out["href"] == f"http://127.0.0.1:{live.port}/manage#settings/status"


# ---- the committed build is the one the source makes ----


def test_the_committed_build_is_not_stale():
    node = shutil.which("node")
    if node is None:
        pytest.skip("needs node (the web job in CI runs this check too)")
    if not (ROOT / "web" / "node_modules" / "vite").is_dir():
        pytest.skip("web/node_modules is absent: run `npm ci --ignore-scripts` in web/ first")
    r = subprocess.run(
        [node, "scripts/check.mjs"],
        cwd=ROOT / "web",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )
    assert r.returncode == 0, (r.stderr or r.stdout)[-1500:]


def test_the_inlined_bundle_has_no_script_close_or_comment_open_and_still_parses(
    tmp_path, monkeypatch
):
    """The snapshot's inlining (dashboard._escape_script), on the dashboard's own build."""
    web = tmp_path / "web"
    shutil.copytree(dashboard.WEB, web)
    evil = (
        'const a="</SCRIPT>", b=`</ScRiPt>`, c=/<!--|<\\/script>/u, d="</script>", e="<!--";\n'
        "export default [a, b, c, d, e];\n"
    )
    (web / "dash.js").write_text(evil, encoding="utf-8")
    monkeypatch.setattr(dash_export, "WEB", web)
    html = dashboard.render_dash_snapshot({"pages": []})
    m = re.search(r'<script type="module">(.*?)</script>', html, re.DOTALL)
    js = m.group(1)
    assert "</script" not in js.lower() and "<!--" not in js
    assert js.count("\\x3C/") == 3 and js.count("\\x3C!--") == 2
    node = shutil.which("node")
    if node is None:
        return
    run = Path("D:/tmp/pt") / "escape"
    run.mkdir(parents=True, exist_ok=True)
    f = run / "bundle.mjs"
    f.write_text(js, encoding="utf-8")
    r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ---- accessibility (the P2-2 harness, tests/a11y_harness.py) ----

READY = "!!document.querySelector('main h1')"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_manage_passes_the_accessibility_harness_under_the_app_csp(tmp_path, live):
    url = f"http://127.0.0.1:{live.port}/manage?t={live.token}"
    report = check_a11y(url, tmp_path, ready_js=READY)
    assert report["problems"] == [], report["problems"]
