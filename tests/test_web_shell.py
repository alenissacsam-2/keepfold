# ruff: noqa: E501
"""P2-3: the app shell in the React build (web/src: rail, top bar, header, section frame, job line,
toast, confirm dialog, gone banner), in a real headless Chrome or Edge under the app's CSP, driven by
tests/shell_driver.cjs. Skipped without node 22+ or a Chromium browser."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from a11y_harness import check_a11y
from test_app import call, fakes  # noqa: F401  (a fixture: nothing real runs)
from test_dashboard_js import BROWSER, BROWSER_ENV
from test_web_skeleton import live  # noqa: F401  (a fixture)

from keepfold import dashboard
from keepfold.app import server

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "src" / "keepfold" / "assets"
DRIVER = Path(__file__).resolve().parent / "shell_driver.cjs"
SRC = ROOT / "web" / "src"


def run_page(tmp_path, url, steps, **cfg) -> dict:
    """One browser session: open `url`, run `steps` (see shell_driver.cjs), return its JSON."""
    node = shutil.which("node")
    if node is None or BROWSER is None:
        pytest.skip("needs node and a Chromium browser (Chrome or Edge)")
    major = subprocess.run([node, "--version"], capture_output=True, text=True).stdout
    if int((major.strip().lstrip("v").split(".") or ["0"])[0] or 0) < 22:
        pytest.skip("needs node 22 or newer (a global WebSocket)")
    run = tmp_path / f"shell-{len(list(tmp_path.glob('shell-*')))}"
    run.mkdir()
    (run / "cfg.json").write_text(json.dumps({"browser": BROWSER, "profile": str(run / "profile"),
                                              "url": url, "steps": steps, **cfg}), encoding="utf-8")
    r = subprocess.run([node, str(DRIVER), str(run / "cfg.json")], capture_output=True, text=True,
                       encoding="utf-8", env=BROWSER_ENV, timeout=300)
    crashed_on_exit = sys.platform == "win32" and "UV_HANDLE_CLOSING" in (r.stderr or "")
    assert r.returncode == 0 or crashed_on_exit, r.stderr or r.stdout[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert "fatal" not in out, out["fatal"]
    return out


def ev(js: str) -> dict:
    return {"op": "eval", "js": js}


def until(js: str, ms: int = 5000) -> dict:
    return {"op": "until", "js": js, "ms": ms}


def wait(ms: int) -> dict:
    return {"op": "wait", "ms": ms}


def click(sel: str) -> dict:
    return {"op": "click", "sel": sel}


def key(k: str, code: str | None = None, vk: int = 0) -> dict:
    return {"op": "key", "key": k, "code": code or k, "vk": vk}


UP = f"http://127.0.0.1:%d/next?t=%s"
READY = until("!!document.querySelector('main h1')")


@pytest.fixture
def url(live):
    return UP % (live.port, live.token)


@pytest.mark.skipif(not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots")
def test_screenshots(tmp_path, url):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    steps = [READY, wait(400)]
    for scheme in ("light", "dark"):
        for w, h in ((1440, 900), (320, 700)):
            steps += [{"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                      {"op": "viewport", "w": w, "h": h}, wait(400),
                      {"op": "shot", "path": str(d / f"shell-{scheme}-{w}.png")}]
    out = run_page(tmp_path, url + "#status", steps)
    assert out["errors"] == [] and out["csp"] == []


@pytest.mark.skipif(not os.environ.get("KEEPFOLD_EVAL"), reason="debug only")
def test_debug_eval(tmp_path, url):
    steps = [READY, wait(300)] + [ev(j) for j in os.environ["KEEPFOLD_EVAL"].split("||")]
    out = run_page(tmp_path, url + os.environ.get("KEEPFOLD_HASH", "#status"), steps)
    print("RESULT", json.dumps(out["results"][2:], indent=1), out["errors"], out["csp"])


# ---- accessibility: the P2-2 harness on every section route and on the snapshot ----

def _app_js_sections() -> list[str]:
    m = re.search(r"const SECTIONS = \[([^\]]*)\]", (ASSETS / "app" / "app.js").read_text(encoding="utf-8"))
    return re.findall(r"'([a-z]+)'", m[1])


def _web_sections() -> list[str]:
    m = re.search(r"export const SECTIONS = \[([^\]]*)\]", (SRC / "sections.ts").read_text(encoding="utf-8"))
    return re.findall(r"'([a-z]+)'", m[1])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("section", _app_js_sections())
def test_every_section_route_passes_the_accessibility_harness(tmp_path, url, section):
    report = check_a11y(f"{url}#{section}", tmp_path, ready_js="!!document.querySelector('main h1')")
    assert report["problems"] == [], report["problems"]
