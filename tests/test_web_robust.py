# ruff: noqa: F811
"""P1-12: the window does not go blank (error boundary and its crash-log route), a printed page is
the page and not the chrome, the touch and text rules exist, and the built bundles keep a size
budget. The boundary test runs in a real headless browser (skipped without node 22+ and Chrome)."""

import re
from pathlib import Path

import pytest
from _web_shell_helpers import STUB as STUB_JS
from _web_shell_helpers import ev, run_page, until, url  # noqa: F401  (fixtures)
from test_app import call, fakes  # noqa: F401  (a fixture)
from test_web_skeleton import live  # noqa: F401  (a fixture)

from keepfold import crashlog

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
WEB_SRC = ROOT / "web" / "src"
BUILT = ROOT / "src" / "keepfold" / "assets" / "web"


def test_the_crash_log_takes_a_type_and_a_place_and_nothing_else():
    assert crashlog.record_page("TypeError", "next.js:12") is True
    for kind, where in [
        ("TypeError", "my secret note text"),  # a sentence is not a place
        ("TypeError: my note", "next.js:12"),
        ("", "next.js:1"),
        (3, "next.js:1"),
        ("TypeError", None),
    ]:
        assert crashlog.record_page(kind, where) is False
    (line,) = crashlog.path().read_text(encoding="utf-8").splitlines()
    assert line.endswith("window TypeError (next.js:12)")
    assert crashlog.recent() == [("window", "TypeError")]  # doctor reads it back


def test_the_route_needs_the_app_token_and_writes_the_line(live):
    assert (
        call(live, "POST", "/api/crashlog", {"type": "TypeError", "where": "next.js:9"})[0] == 200
    )
    assert call(live, "POST", "/api/crashlog", {}, token=False)[0] == 401
    assert call(live, "POST", "/api/crashlog", {"type": "E", "where": "a b"})[1] == {"ok": False}
    assert "window TypeError (next.js:9)" in crashlog.path().read_text(encoding="utf-8")


# sets window.__crashSaved once the crash report's POST has been answered (after STUB_JS)
DONE = (
    "const was = window.fetch; window.fetch = (u, o) => { const r = was(u, o);"
    " if (String(u).includes('/api/crashlog'))"
    " r.then(() => { window.__crashSaved = true; }, () => {});"
    " return r; };"
)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_page_that_throws_shows_the_fallback_and_logs_only_the_type_and_place(tmp_path, url):
    secret = "my private diary line"
    # Status gets rows that are not a list: its render throws, the boundary catches it
    bad = f"window.__stub['/api/status'] = {{rows: {{ message: '{secret}' }}}};"
    out = run_page(
        tmp_path,
        url + "#status",
        [
            until("!!document.querySelector('.k-crash')", 8000),
            ev("document.querySelector('.k-crash').textContent"),
            ev("document.querySelector('.k-crash button').textContent"),
            # the browser closes when the steps end: wait for the server's answer, not just the call
            until("window.__crashSaved === true", 4000),
        ],
        init=[STUB_JS, bad, DONE],
    )
    text, button = out["vals"][1], out["vals"][2]
    assert "Something went wrong." in text and "Your notes are safe." in text
    assert button == "Reload"
    line = crashlog.path().read_text(encoding="utf-8")
    assert re.search(r"window \w+ \([\w.-]+:\d+\)", line) and secret not in line


def test_a_print_stylesheet_hides_the_chrome_and_both_pages_load_it():
    css = (WEB_SRC / "print.css").read_text(encoding="utf-8")
    assert "@media print" in css and "break-inside: avoid" in css
    assert all(w in css for w in ("nav", ".jobline", ".toasts", "button"))
    for entry in ("main.tsx", "dash.tsx"):
        assert "import './print.css';" in (WEB_SRC / entry).read_text(encoding="utf-8")


def test_the_touch_text_and_figure_rules_are_in_the_base_sheet():
    css = (WEB_SRC / "base.css").read_text(encoding="utf-8")
    assert re.search(r"@media \(pointer: coarse\)\s*\{[^}]*min-block-size: 40px", css)
    assert "text-wrap: balance" in css and "overflow-wrap: anywhere" in css
    assert "font-variant-numeric: tabular-nums" in css


# The built files, measured 25 Dec at the end of P1-12, plus 5 percent; the two css caps were
# re-measured 26 Dec on the 0.22 train (next.css 273,583, dash.css 193,954, plus 2 KB; no
# duplicated rules, only new screens). A change that grows one of
# them by more has to say so here. The live bundle is over 1 MB; splitting it was cut (it would
# need shared chunks the dashboard snapshot cannot inline), so this budget stops it growing.
# The two css caps were re-measured 27 Dec after the UI top-20 rows
# (dash.css 196,065, next.css 276,091, plus 2 KB). next.js was re-measured 29 Dec after the
# Devices "How your computers meet" panel (1,518,486, plus 2 KB), and again after joining from
# the Devices page over the network (1,524,814, plus 2 KB), and 31 Dec after the unsure list on
# the Study tab (issue #15: the shared strings and kit it uses, 1,527,528, plus 1 KB).
BUDGET = {"next.js": 1_528_600, "dash.js": 1_048_000, "next.css": 278_100, "dash.css": 198_100}


@pytest.mark.parametrize("name", sorted(BUDGET))
def test_a_built_bundle_stays_within_its_size_budget(name):
    size = (BUILT / name).stat().st_size
    assert size <= BUDGET[name], f"{name} is {size} bytes, over its {BUDGET[name]} budget"
