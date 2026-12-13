# ruff: noqa: E501, F811
"""C3 (S-13): what the dashboard cut-over has to keep that no screen test pinned. The real `snapshot()` of
a fixture vault opened in the new page (G1), the URLs and the owner data in the snapshot (G3, G4), every
copy site (G5, G10), the old words in each tab's text (G7), the controls and the focus ring (G8, G9), and the
dates the page trusts (G11, G12, G13). Skipped without node 22+ or a Chromium browser."""

import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_home import _note, _sites
from test_web_dash import STUB, E, U, run
from test_web_shell import click, until

from keepfold import dashboard, flags, intent
from keepfold.app import desktop
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "vault_mini"
DASH_SRC = ROOT / "web" / "src" / "dash"
READY = until("!!document.querySelector('#view-home h1')")
TABS = "[...document.querySelectorAll('[role=tab]')].map((t) => t.textContent)"
BOARDS = "[...document.querySelectorAll('#view-home .board h2')].map((h) => h.textContent)"
STEM_SITE = "stem-marker.example"


@pytest.fixture
def root(tmp_path):
    """The fixture vault (one private concept, `secret-diary`), plus a website in the browsing store."""
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    (r / ".keepfold").mkdir()
    _sites(r, {"site": STEM_SITE, "visits": 30, "days": ["2026-12-01", "2026-12-09"]})
    return r


def blob(page: str) -> dict:
    m = re.search(r'<script type="application/json" id="data">(.*?)</script>', page, re.S)
    return json.loads(m.group(1))


def snapshot_file(tmp_path, root, name) -> str:
    f = tmp_path / name
    f.write_text(dashboard.snapshot(Vault(root), now=datetime.now(UTC)), encoding="utf-8")
    return f.as_uri()


# ---- G1: the real snapshot() in the new page ----

def test_the_real_snapshot_holds_the_public_home_with_its_prefs_and_no_private_page_no_stem_and_no_live_key(root):
    desktop._merge_app(lambda a: {**a, "home_layout": ["research", "build", "study"]})
    intent.save(Vault(root), ["student"])
    page = dashboard.snapshot(Vault(root), now=datetime.now(UTC))
    d = blob(page)
    # what the new shell reads, none of it from build() alone
    for k in ("v", "edition", "pick_order", "home_layout", "first_run_hidden", "studies", "next_up", "feed", "exams", "cold_check", "brain", "help", "pages"):
        assert k in d, k
    assert d["edition"] == "student" and d["studies"] is True and d["pick_order"] == ["study"]
    assert d["home_layout"] == ["research", "build", "study"]
    assert "connected" not in d and "relock" not in d  # the live side has no part in a file
    assert "stem" not in d["brain"]
    for secret in ("secret-diary", "Private concept", STEM_SITE):
        assert secret not in page, secret
    assert "default-src 'none'" in page and not re.search(r"<script[^>]*\bsrc=", page)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("edition, picks, pin", [("personal", [], None), ("student", ["student"], ["build", "research", "study"]), ("student", ["student"], None)])
def test_the_real_snapshot_opens_in_the_new_page_with_its_home_rows_study_by_edition_and_the_pinned_order(tmp_path, root, edition, picks, pin):
    flags.set_edition(edition)
    intent.save(Vault(root), picks)
    _note(root, "loops", "ship-it", {"kind": "loop", "title": "Ship the parser", "loop_type": "commitment", "status": "open"})
    desktop._merge_app(lambda a: {**a, **({"home_layout": pin} if pin else {})})
    out = run(tmp_path, snapshot_file(tmp_path, root, f"{edition}-{bool(pin)}.html"), [
        READY, E("tabs", TABS), E("boards", BOARDS), E("rows", "[...document.querySelectorAll('#view-home .brow-ttl, #view-home .nu-ttl')].map((t) => t.textContent)"),
        E("text", "document.body.innerText"), E("calls", "window.__calls"), E("pin", "document.querySelectorAll('.home-pin').length"),
    ], init=[STUB])
    v = out["by"]
    assert v["tabs"][0] == "Home" and ("Study" in v["tabs"]) is (edition == "student"), v["tabs"]
    assert {"Next up", "Your brain", "Open loops"} <= set(v["boards"]), v["boards"]  # the rows of the vault
    assert "Two Sum II" in v["rows"] and "Ship the parser" in v["text"]
    assert ("Exams and deadlines" in v["boards"] and "Acme OA" in v["rows"]) is (edition == "student")  # a personal Home has no study board
    assert v["calls"] == [] and v["pin"] == 0  # no request, no Pin layout link
    for secret in ("Private concept", STEM_SITE):
        assert secret not in v["text"]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 1  # the one inlined style is the snapshot's own
    if edition == "student":  # the pinned order is the board order; unpinned, the signals put study first
        assert (v["boards"].index("Open loops") < v["boards"].index("Exams and deadlines")) is bool(pin), v["boards"]


# ---- G3: no URL in the snapshot but the six inert ones ----

# each is a string in the bundle that is never fetched: the CSP is default-src 'none', and the snapshot tests count zero requests
INERT = {
    "http://www.w3.org/2000/svg": "the SVG namespace: createElementNS takes it as an identifier",
    "http://www.w3.org/1999/xlink": "the xlink namespace: an attribute's identifier",
    "http://www.w3.org/XML/1998/namespace": "the xml: namespace, an identifier",
    "http://www.w3.org/1998/Math/MathML": "the MathML namespace, an identifier",
    "https://react.dev/errors/": "React's production error text, a message the page never opens",
    "https://base-ui.com/production-error": "Base UI's production error text, a message the page never opens",
}
URL_LIKE = re.compile(r"https?://[\w.-]+(?:/[\w./-]*)?|(?<![:\w/])//[\w.-]+")


def test_the_snapshot_holds_no_url_but_the_six_inert_strings_and_a_note_url_is_escaped(root):
    _note(root, "notes", "links", {"kind": "note", "title": "Links"}, "See https://evil.example/a.png and http://evil.example/b\n")
    page = dashboard.snapshot(Vault(root), now=datetime.now(UTC))
    code = re.sub(r"[A-Za-z0-9+/=]{24,}", "b64", page)  # the fonts and the brain's arrays are base64, which can hold a double slash
    found = {u.rstrip(".") for u in URL_LIKE.findall(code)}
    assert found <= set(INERT), sorted(found - set(INERT))  # a new URL string fails here: name it in INERT, with why it is inert
    assert "evil.example" in page and "https://evil.example" not in page  # a note's URL is in the blob as text that never reads as a URL


# ---- G4: no owner data in the dashboard's code ----

def test_the_dashboard_script_holds_no_note_id_title_or_life_event_of_any_vault():
    owner = ("youtube-and-notebooklm-patterns", "placements in")  # the learner whose notes first shipped in a page script
    vault = Vault(FIXTURE)
    names = {n for note in vault.iter_notes() for n in (note.id, str(note.fields.get("title") or "")) if len(n) >= 8}
    assert {"two-pointers", "acme-oa-2026", "Private concept"} <= names  # the scan is not vacuous
    code = "".join(p.read_text(encoding="utf-8") for p in [server_web("dash.js"), server_web("dash.css"), server_web("dash.html")])
    code += "".join(p.read_text(encoding="utf-8") for p in sorted(DASH_SRC.rglob("*.ts*")))
    for name in (*owner, *names):
        assert name not in code, name


def server_web(name: str) -> Path:
    return ROOT / "src" / "keepfold" / "assets" / "web" / name


# ---- the live page, for the tests below ----

from test_web_dash import URL, home_data  # noqa: E402
from test_web_dash_home import APP, rich  # noqa: E402
from test_web_skeleton import live  # noqa: E402,F401  (a fixture)


@pytest.fixture
def url(live):
    return URL % (live.port, live.token)


def app(home=None, extra: str = "") -> list:
    from test_web_dash import serve
    return [STUB, serve(home if home is not None else rich()) + APP + extra]


# ---- G10: a refused clipboard falls back to execCommand, and when both fail the error is an alert ----

DENY = "navigator.clipboard.writeText = () => Promise.reject(new Error('denied')); window.__exec = []; document.execCommand = (c) => { window.__exec.push(c); return window.__execOk; };"
ALERT = "document.querySelector('#alert').textContent"
TOAST = "(document.querySelector('.toast-msg') || {}).textContent || ''"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("exec_ok", [True, False])
def test_a_copy_the_clipboard_api_refuses_runs_the_exec_fallback_and_when_both_fail_an_alert_says_so(tmp_path, url, exec_ok):
    out = run(tmp_path, url, [
        READY, click("#tab-help"), until("!!document.querySelector('button[aria-label^=\"Copy /keepfold\"]')"),
        E("set", f"window.__execOk = {str(exec_ok).lower()}; 1"),
        click("button[aria-label^='Copy /keepfold']"), U("toast", f"/Cop/.test({TOAST})"),
        E("seen", f"[{TOAST}, {ALERT}, window.__exec, window.__copied.length, !!document.querySelector('textarea')]"),
    ], init=app() + [DENY])
    toast, alert, tried, copied, left = out["by"]["seen"]
    assert tried == ["copy"] and copied == 0 and left is False  # the API was refused; the fallback ran and removed its textarea
    if exec_ok:
        assert toast == "Copied." and alert == ""
    else:  # both failed: the words, and an assertive region says them
        assert toast == "Copy failed. Select the text and copy it." and alert == toast
    assert out["errors"] == []


# ---- G11 and G13: the growth scrubber ----

from array import array  # noqa: E402
import base64  # noqa: E402
from datetime import date  # noqa: E402

from test_web_dash_brain import B, app as brain_app, demo, tab  # noqa: E402,F401  (demo: a fixture)

BARS = "[...document.querySelectorAll('#scrub .sb i')].map((i) => i.offsetHeight)"
RANGE = "(() => { const r = document.querySelector('#scrub-range'); return [+r.max, document.querySelector('#scrub output').textContent]; })()"


def _months(data: dict) -> list[int]:
    day = datetime.fromisoformat(data["day"][:10])
    return [(day.year * 12 + day.month - 1) - k for k in (3, 1, 1, 1, 1, 0, 0)]  # 1, 0, 4 and 2 pages in four months


def _growth(tmp_path, url, data) -> dict:
    return run(tmp_path, url, [READY, tab("brain"), wait_(900), B("Growth"), until("!!document.querySelector('#scrub')"), E("bars", BARS), E("range", RANGE)], init=brain_app(data))["by"]


def wait_(ms):
    return {"op": "wait", "ms": ms}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("born", [False, True])
def test_the_growth_months_start_at_the_birth_day_and_a_bar_is_as_tall_as_its_months_count(tmp_path, url, demo, born):
    """Seven pages in four months, 1, 0, 4 and 2. Born: every page was saved today (`updated`), undated, but stamped as born
    then (`nodes.born`), so the replay starts three months back. Not born: no stamps, the page dates drive the months."""
    data = json.loads(json.dumps(demo))
    months, ids = _months(data), data["brain"]["nodes"]["ids"]
    stamp = array("H", [0] * len(ids))
    for k, p in enumerate(data["pages"]):
        m = months[k] if k < len(months) else None
        p["date"] = None if born or m is None else f"{m // 12}-{m % 12 + 1:02d}-15"
        p["updated"] = data["day"] if born and m is not None else None
        if born and m is not None:
            stamp[ids.index(p["id"])] = (date(m // 12, m % 12 + 1, 15) - date(2000, 1, 1)).days + 1
    data["brain"]["nodes"]["born"] = base64.b64encode(stamp.tobytes()).decode() if born else ""
    v = _growth(tmp_path, url, data)
    h = v["bars"]
    assert len(h) == 4 and h[1] == 0  # the span starts at the first birth day, and an empty month draws no bar
    assert h[2] == 32 and abs(h[0] - 8) <= 1 and abs(h[3] - 16) <= 1  # 1, 4 and 2 of a peak of 4
    assert v["range"][0] == 3


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_page_dated_before_1990_or_after_the_latest_day_does_not_stretch_the_growth_range(tmp_path, url, demo):
    data = json.loads(json.dumps(demo))
    day = datetime.fromisoformat(data["day"][:10])
    for k, p in enumerate(data["pages"]):
        m = (day.year * 12 + day.month - 1) - (k % 30)
        p["date"] = f"{m // 12}-{m % 12 + 1:02d}-15"
    data["brain"]["nodes"]["born"] = ""
    sane = _growth(tmp_path, url, data)["range"]
    wild = json.loads(json.dumps(data))
    wild["pages"][0]["date"], wild["pages"][1]["date"], wild["pages"][2]["date"] = "0001-01-01", "1989-12-31", "9999-12-31"
    wild["pages"][3]["date"] = f"{day.year + 2}-01-01"
    got = _growth(tmp_path, url, wild)["range"]
    assert sane[0] >= 20 and got[0] <= sane[0] and got[0] >= sane[0] - 4  # four pages out of range leave at most their own months out


# ---- G12: the page's today is home.day ----

FAKE_CLOCK = """(() => { const R = Date, off = new R('2026-12-13T00:05:00').getTime() - R.now();
  class F extends R { constructor(...a) { if (a.length) super(...a); else super(R.now() + off); } static now() { return R.now() + off; } }
  window.Date = F; })();"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_pages_today_is_the_keepfold_day_not_the_browsers_date(tmp_path, url):
    """The Keepfold day is still 12 Dec (it rolls over at 3 am) while the browser's clock says five past midnight on the 13th."""
    loops = [{"id": "loops/a", "title": "Due on the Keepfold day", "loop_type": "commitment", "created": "2026-12-01", "due": "2026-12-12", "summary": ""},
             {"id": "loops/b", "title": "Due on the browser day", "loop_type": "commitment", "created": "2026-12-01", "due": "2026-12-13", "summary": ""}]
    home = rich(loops=loops, next_up=[], exams=[], follow_ups=[], today=[], day="2026-12-12", as_of="2026-12-12T23:50:00+05:30")
    out = run(tmp_path, url, [
        READY, until("!!document.querySelector('table.nu')"),
        E("rows", "[...document.querySelectorAll('table.nu tbody tr')].map((r) => r.textContent)"), E("now", "new Date().getDate()"),
    ], init=app(home) + [FAKE_CLOCK], timezone="Asia/Kolkata")
    v = out["by"]
    assert v["now"] == 13  # the fake clock holds
    assert len(v["rows"]) == 1 and "Due on the Keepfold day" in v["rows"][0] and "Today" in v["rows"][0]  # due 12 Dec is today; due 13 Dec is not yet
