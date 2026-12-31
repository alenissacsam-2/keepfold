# ruff: noqa: E501, F811
"""What the test_web_shell_*.py tests share: stubs, fixtures and helpers.
Nothing here is collected as a test."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from browser_harness import BROWSER, BROWSER_ENV
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

# the key the dock and ask bar name for "keep": the page says Command on a Mac (navigator.platform), Ctrl elsewhere
MOD = (
    "⌘"
    if (os.environ.get("KEEPFOLD_TEST_PLATFORM") or sys.platform).startswith(("Mac", "darwin"))
    else "Ctrl"
)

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
    (run / "cfg.json").write_text(
        json.dumps(
            {"browser": BROWSER, "profile": str(run / "profile"), "url": url, "steps": steps, **cfg}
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
    # the answers of the eval and until steps, in order (the other steps have none)
    out["vals"] = [
        v
        for step, v in zip(steps, out["results"], strict=True)
        if step["op"] in ("eval", "until", "ax") and not step.get("skip")
    ]
    return out


# a dialog that is open and has stopped moving: `.dialog` alone also matches one still closing (it stays in the DOM for its exit)
DIALOG_OPEN = "(() => { const d = document.querySelector('.dialog[data-open]'); return !!d && !d.hasAttribute('data-starting-style') && d.getAnimations().length === 0; })()"


def ev(js: str) -> dict:
    return {"op": "eval", "js": js}


def until(js: str, ms: int = 5000) -> dict:
    return {"op": "until", "js": js, "ms": ms}


def wait(ms: int) -> dict:
    return {"op": "wait", "ms": ms}


def until_skip(js: str, ms: int = 5000) -> dict:
    """A condition wait that adds no answer to out["vals"] (so a test's v[N] indices do not move)."""
    return {"op": "until", "js": js, "ms": ms, "skip": True}


# no transition or animation of finite length is left running (a theme, a sidebar or a sheet that is still easing): a slow machine needs more time than a fixed wait
ANIMS_DONE = "document.getAnimations().every((a) => a.playState !== 'running' || !a.effect || !isFinite(a.effect.getComputedTiming().endTime))"

# the animations that run now and are not a fade: reduced motion keeps the fades (opacity and any colour, 120 ms), and drops every movement
MOVING = "document.getAnimations().filter((a) => !a.effect || !a.effect.getKeyframes().every((k) => Object.keys(k).every((p) => /^(offset|easing|composite|computedOffset|opacity|fill|stroke|color|[a-zA-Z]*Color)$/.test(p))))"


def click(sel: str, until: str | None = None) -> dict:
    """A click. `until` (js): what the click should make true (a dialog open); a press that did not land is made again, up to 3 times."""
    return {"op": "click", "sel": sel} | ({"until": until} if until else {})


def key(k: str, code: str | None = None, vk: int = 0) -> dict:
    return {"op": "key", "key": k, "code": code or k, "vk": vk}


# The days a page shows, far from UTC. Run the page with timezone=<zone> (CDP Emulation.setTimezoneOverride); this init script
# then puts window.__days in it: an item 10 UTC days old at hour `h` (its UTC date and its local date differ), one from local yesterday, and
# the local date and the local calendar distance of the old one, read with Intl (independent of the page's own Date arithmetic).
TIMEZONES = [("America/Los_Angeles", 3), ("Pacific/Auckland", 20)]


def days_init(tz: str, h: int) -> str:
    return """(() => {
  const tz = %s, h = %d;
  const old = new Date(); old.setUTCDate(old.getUTCDate() - 10); old.setUTCHours(h, 0, 0, 0);
  const yday = new Date(); yday.setDate(yday.getDate() - 1); yday.setHours(0, 0, 0, 0); // local yesterday at midnight: always 24 h or more ago (a run at 00:04 local saw "23 hours ago" with 00:05), except across a 23-hour DST day
  const day = (d) => new Intl.DateTimeFormat('en-CA', { timeZone: tz }).format(d);
  const n = (a, b) => Math.round((Date.UTC(...day(a).split('-').map((x, i) => x - (i === 1))) - Date.UTC(...day(b).split('-').map((x, i) => x - (i === 1)))) / 864e5);
  window.__days = { old: old.toISOString(), yday: yday.toISOString(), localOld: day(old), utcOld: old.toISOString().slice(0, 10), nOld: n(new Date(), old), localToday: day(new Date()), zone: Intl.DateTimeFormat().resolvedOptions().timeZone };
})();""" % (json.dumps(tz), h)  # noqa: UP031


UP = "http://127.0.0.1:%d/manage?t=%s"


READY = until("!!document.querySelector('main h1')")


@pytest.fixture
def url(live):
    return UP % (live.port, live.token)


# ---- accessibility: the P2-2 harness on every section route and on the snapshot ----

# the sixteen sections, in the rail's and the boot's order
SECTION_IDS = [
    "tonight",
    "setup",
    "chat",
    "status",
    "review",
    "xray",
    "connect",
    "llm",
    "browse",
    "vault",
    "about",
    "business",
    "appearance",
    "routines",
    "devices",
    "phone",
]


def _web_sections() -> list[str]:
    m = re.search(
        r"export const SECTIONS = \[([^\]]*)\]", (SRC / "sections.ts").read_text(encoding="utf-8")
    )
    return re.findall(r"'([a-z]+)'", m[1])


# ---- the page stub: answers for chosen /api paths (everything else reaches the real app) ----

STUB = r"""
window.__stub = {}; window.__calls = []; window.__kfUndoMs = 0; // no hold: an answer is posted at once (the Undo hold has its own tests)
const real = window.fetch.bind(window);
window.fetch = (u, o) => {
  const p = new URL(u, location.href).pathname;
  window.__calls.push((o && o.method || 'GET') + ' ' + p);
  const s = window.__stub[p];
  if (s === undefined) return real(u, o);
  return Promise.resolve(typeof s === 'function' ? s(o) : s).then((v) => {
    if (v === 'fail') throw new TypeError('Failed to fetch');
    return new Response(JSON.stringify(v.json === undefined ? v : v.json), { status: v.status || 200 });
  });
};
// the story page's two screens ask these routes; a test changes them
window.__stub['/api/status'] = {marker: 'one'}; window.__stub['/api/chat'] = {marker: 'chat'};"""


NEEDS = "window.__stub['/api/app/welcome'] = {vault: true, welcome_done: true}; window.__stub['/api/review'] = {count: 3};"


BUSINESS = "window.__stub['/api/business'] = {edition: 'business'};"


NAV = (
    "[...document.querySelectorAll('nav[aria-label=Sections] a')].map((a) => a.textContent.trim())"
)


YOU = ".ks-tabs .ks-tab[aria-haspopup='dialog']"


def _settle(dark: bool) -> dict:
    js = (
        "matchMedia('(prefers-color-scheme: dark)').matches === "
        + ("true" if dark else "false")
        + " && document.querySelector('.ks-theme') !== null"
    )
    return {"op": "until", "js": js, "ms": 5000, "skip": True}


SETTLE_DARK, SETTLE_LIGHT = _settle(True), _settle(False)


# ---- toast ----

LAB = "#shell-story"


TOASTS = "[...document.querySelectorAll('.toast:not([data-ending-style])')].map((t) => t.querySelector('.toast-msg').textContent)"


# ---- confirm ----

GOT = "(" + TOASTS + ").includes('Forgotten.')"


FOCUSED = {
    "op": "until",
    "js": "!!document.activeElement.closest('.dialog')",
    "ms": 5000,
    "skip": True,
}  # Base UI moves focus in a frame after it opens


# ---- the job line ----

# the page's own first look at /api/job (on open) is in flight for a moment: a "look now" sent
# meanwhile is dropped by design (initial polls do not queue), so tests let it finish first
FIRST_POLL = {
    "op": "until",
    "js": "window.__calls.includes('GET /api/job')",
    "ms": 8000,
    "skip": True,
}


def _job(**kw):
    j = {
        "name": "Indexing your notes",
        "section": "setup",
        "running": True,
        "cancellable": True,
        "line": "note 3",
        "seconds": 4,
        "error": None,
        "result": None,
        "progress": None,
    }
    return json.dumps({"job": {**j, **kw}})


# ---- the glass on floating layers ----

# no finite animation or transition is running on the page (a read taken sooner saw a mid-transition value on a slow runner)
IDLE = "document.getAnimations().filter((a) => a.playState === 'running' && isFinite(a.effect.getComputedTiming().endTime)).length === 0"


# ---- round 2: the acting palette, the space slot, the shared indicators, the warm-up tooltip, the condensing bar ----

CTRL_K = {"op": "key", "key": "k", "code": "KeyK", "vk": 75, "mod": 2}
