"""One accessibility harness for every screen test of the new React UI.

    from a11y_harness import check_a11y
    report = check_a11y(url_or_file_uri, tmp_path, ready_js="!!document.getElementById('land')")
    assert report["problems"] == [], report["problems"]

One headless Chrome/Edge session (the CDP driver in a11y_driver.cjs) runs:
  - axe-core (vendored in tests/vendor/axe-core, no network) at default, then under forced-colors,
    prefers-contrast: more and prefers-color-scheme: dark; serious and critical violations fail
    (lesser ones are kept in report["minor"]);
  - reflow (WCAG 1.4.10): 320 CSS px wide, and 200 % zoom (640 CSS px at scale 2): no horizontal
    scroll and no text clipped by overflow;
  - text spacing (WCAG 1.4.12) then the same clipped-text check.
CSP: axe goes in through Runtime.evaluate (the page CSP does not govern it) and the page's own
violation list must stay empty; the spacing sheet is a CDP inspector sheet. Page.setBypassCSP is
never used, so the app CSP is exactly what the page ran under.
report["problems"] is the list of readable failures; report["passes"] holds each pass's raw data.
Skips (pytest.skip) without node 22+ or a Chromium browser, like the other browser tests."""

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from browser_harness import BROWSER, BROWSER_ENV

HERE = Path(__file__).resolve().parent
AXE = HERE / "vendor" / "axe-core" / "axe.min.js"
DRIVER = HERE / "a11y_driver.cjs"
BLOCKING = ("serious", "critical")


def axe_sha512() -> str:
    return hashlib.sha512(AXE.read_bytes()).hexdigest()


def check_a11y(
    url: str, tmp_path, *, ready_js: str | None = None, init=(), setup: str | None = None
) -> dict:
    """init: scripts run in every new document (stubs); setup: JS run once the page is ready,
    before the passes (it may return a promise), to put a screen into the state under test."""
    node = shutil.which("node")
    if node is None or BROWSER is None:
        pytest.skip("needs node and a Chromium browser (Chrome or Edge)")
    major = subprocess.run([node, "--version"], capture_output=True, text=True).stdout
    if int((major.strip().lstrip("v").split(".") or ["0"])[0] or 0) < 22:
        pytest.skip("needs node 22 or newer (a global WebSocket)")
    run = Path(tmp_path) / f"a11y-{len(list(Path(tmp_path).glob('a11y-*')))}"
    run.mkdir()
    (run / "cfg.json").write_text(
        json.dumps(
            {
                "browser": BROWSER,
                "profile": str(run / "profile"),
                "url": url,
                "axe": str(AXE),
                "ready": ready_js or "document.readyState === 'complete'",
                "init": list(init),
                "setup": setup,
            }
        ),
        encoding="utf-8",
    )
    r = subprocess.run(
        [node, str(DRIVER), str(run / "cfg.json")],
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
    return _report(out)


def _report(out: dict) -> dict:
    problems, minor = [], []
    if out["axeVersion"] != "4.14.1":
        problems.append(f"axe version {out['axeVersion']}")
    problems += [f"page error: {e}" for e in out["errors"]]
    problems += [f"CSP violation: {v}" for v in out["csp"]]
    for name, p in out["passes"].items():
        for v in p.get("violations", []):
            line = (
                f"[{name}] axe {v['id']} ({v['impact']}): {v['help']} at {'; '.join(v['targets'])}"
            )
            (problems if v["impact"] in BLOCKING else minor).append(line)
        if p.get("hscroll"):
            problems.append(f"[{name}] horizontal scroll: {p['hscroll']}")
        if p.get("clipped"):
            problems.append(f"[{name}] clipped text in: {', '.join(p['clipped'])}")
        if name == "text-spacing" and not p["applied"]:
            problems.append("[text-spacing] the inspector sheet did not apply")
    return {"problems": problems, "minor": minor, "passes": out["passes"]}
