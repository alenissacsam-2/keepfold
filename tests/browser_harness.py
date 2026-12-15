# ruff: noqa: E501
"""The shared headless-browser helpers of the tests: the Chromium found at import (`BROWSER`,
`BROWSER_ENV`), `ROOT`, the demo vault and its snapshot page, and `engine_run`, which opens a page
of the new dashboard and runs a probe against the 3D brain engine (brain3d.js, mounted by
web/src/dash/brain/host.ts). Moved out of test_dashboard_js.py, which retired with the old
dashboard (C3)."""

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


def _browser() -> str | None:
    """A Chromium browser (read at import, before conftest points the app-data folders at a
    temp home): KEEPFOLD_TEST_BROWSER, one on PATH, or the usual install places."""
    if os.environ.get("KEEPFOLD_TEST_BROWSER"):
        return os.environ["KEEPFOLD_TEST_BROWSER"]
    for name in ("chrome", "msedge", "google-chrome", "chromium", "chromium-browser"):
        if found := shutil.which(name):
            return found
    places = [
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    ]
    for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        if os.environ.get(var):
            base = Path(os.environ[var])
            places += [
                base / "Google/Chrome/Application/chrome.exe",
                base / "Microsoft/Edge/Application/msedge.exe",
            ]
    return next((str(p) for p in places if p.is_file()), None)


BROWSER = _browser()
# the browser runs with the real environment: conftest's temp app-data folders confuse it (its
# profile is a fresh folder under tmp_path all the same)
BROWSER_ENV = dict(os.environ)

# the engine's mount is hooked before the bundle runs, so a probe reaches the controller
# (`__L.brain()`) and the options the host gave it (`__L.opts()`: the pages and the blob)
ENGINE_HOOK = r"""
window.__L = (() => {
  const mounts = [], sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let real = null, opts = null;
  Object.defineProperty(window, 'KeepfoldBrain', { configurable: true, get: () => real, set(v) {
    real = v;
    const mount = v.mount;
    v.mount = (c, o) => { opts = o; const b = mount(c, o); mounts.push(b); return b; };
  } });
  const same = (a, b) => Object.keys(a).every((k) => Math.abs(a[k] - b[k]) < 1e-6);
  async function ready() {  // the brain mounted and the camera still
    for (let i = 0; i < 200 && !mounts.length; i++) await sleep(100);
    let a = mounts[mounts.length - 1].camera;
    for (let i = 0; i < 50; i++) { await sleep(150); const c = mounts[mounts.length - 1].camera; if (same(a, c) && !mounts[mounts.length - 1].busy) return; a = c; }
  }
  return { ready, brain: () => mounts[mounts.length - 1], opts: () => opts };
})();
window.__T = { go: async (name) => { const t = document.getElementById('tab-' + name); if (t) t.click(); await new Promise((r) => setTimeout(r, 400)); } };
"""  # noqa: E501  (JavaScript)


def engine_run(tmp_path, page: Path, probe: str, *, reduced: bool = False) -> dict:
    """Open `page` (a snapshot file of the dashboard) in headless Chrome or Edge and evaluate `probe`,
    an async expression that may use `__L` and `__T`. {"errors": the page's console errors, "probe": its value}."""
    node = shutil.which("node")
    if node is None or BROWSER is None:
        pytest.skip("needs node and a Chromium browser (Chrome or Edge)")
    major = subprocess.run([node, "--version"], capture_output=True, text=True).stdout
    if int((major.strip().lstrip("v").split(".") or ["0"])[0] or 0) < 22:
        pytest.skip("needs node 22 or newer (a global WebSocket)")
    run = tmp_path / f"engine-{len(list(tmp_path.glob('engine-*')))}"
    run.mkdir()
    steps = [
        {"op": "until", "js": "!!document.querySelector('#view-home h1')", "ms": 20000},
        {"op": "eval", "js": probe.strip()},
    ]
    (run / "cfg.json").write_text(
        json.dumps(
            {
                "browser": BROWSER,
                "profile": str(run / "profile"),
                "url": Path(page).as_uri(),
                "steps": steps,
                "init": [ENGINE_HOOK],
                "reduced": reduced,
                "limit": 280,
            }
        ),
        encoding="utf-8",
    )
    r = subprocess.run(
        [shutil.which("node"), str(ROOT / "tests" / "shell_driver.cjs"), str(run / "cfg.json")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=BROWSER_ENV,
        timeout=300,
    )
    # Node 22-24 on Windows can abort in process.exit while the browser's handles close, after the
    # result line was flushed; that crash is forgiven, a cut-off result still fails to parse
    crashed_on_exit = sys.platform == "win32" and "UV_HANDLE_CLOSING" in (r.stderr or "")
    assert r.returncode == 0 or crashed_on_exit, r.stderr or r.stdout[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert "fatal" not in out, out["fatal"]
    return {"errors": out["errors"], "probe": out["results"][-1]}


@pytest.fixture
def demo_vault(tmp_path, monkeypatch) -> Path:
    """A throwaway demo vault (scripts/make_demo_vault.py: the packaged sample plus made-up study
    history), so every board, list and brain view has rows."""
    spec = importlib.util.spec_from_file_location(
        "make_demo_vault", ROOT / "scripts" / "make_demo_vault.py"
    )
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
    """The dashboard snapshot of the demo vault."""
    page = tmp_path / "snapshot.html"
    page.write_text(dashboard.snapshot(Vault(demo_vault), now=datetime.now(UTC)), encoding="utf-8")
    return page
