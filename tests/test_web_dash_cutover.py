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
from test_web_dash import STUB, E, U, run, type_text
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

from test_web_dash import URL  # noqa: E402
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

import base64  # noqa: E402
from array import array  # noqa: E402
from datetime import date  # noqa: E402

from test_web_dash_brain import B, demo, tab  # noqa: E402,F401  (demo: a fixture)
from test_web_dash_brain import app as brain_app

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


def full(**over) -> dict:
    """Home's rich data plus what Study, Ideas and You draw (the ideas tests' data): every tab has rows."""
    from test_web_dash_ideas import ready
    more, d = ready(), rich(**over)
    have = {p["id"] for p in d["pages"]}
    d["pages"] = [*d["pages"], *[p for p in more["pages"] if p["id"] not in have]]
    for k in ("assessments", "applications", "oa_errors", "mistakes", "history", "confidence", "leeches", "plans", "counts", "unsettled"):
        d.setdefault(k, more[k]) if k in ("unsettled",) else d.update({k: more[k]})
    return d


# ---- G7: the old product words in every tab's text, in both themes ----

from web_data import OLD_PLACES, OLD_WORDS  # noqa: E402

TEXTS = """(() => { const out = [document.body.innerText];
  document.querySelectorAll('[aria-label],[title],[placeholder],[alt]').forEach((e) => ['aria-label', 'title', 'placeholder', 'alt'].forEach((a) => e.getAttribute(a) && out.push(e.getAttribute(a))));
  return out.join('\\n'); })()"""
TABS_ALL = ["home", "brain", "library", "you", "timeline", "ideas", "study", "help"]
QUIET_HELP = {"commands_md": "| Command | What it does |\n|---|---|\n| `/keepfold save` | Save this chat |\n", "glossary_md": ""}  # the stub's own words, not the page's


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_no_old_product_word_in_the_text_of_any_dashboard_tab_in_either_theme(tmp_path, url, scheme):
    """vault, lobe, claim, harvest, leech and X-ray (OLD_WORDS), Tonight and Review (OLD_PLACES) are the old product's words."""
    out = run(tmp_path, url, [
        READY,
        *[step for t in TABS_ALL for step in (click(f"#tab-{t}"), wait_(250), E(t, TEXTS))],
        click("#tab-home"), click("#b-feed .brow-ttl"), until("!!document.querySelector('#reader')"), E("reader", TEXTS),
        {"op": "key", "key": "Escape", "code": "Escape", "vk": 27},
        {"op": "eval", "js": "document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true })); 1"}, until("!!document.querySelector('.palette')"), E("palette", TEXTS),
    ], init=app(full(help=QUIET_HELP)), scheme=scheme)
    by = out["by"]
    assert set(by) == {*TABS_ALL, "reader", "palette"} and all(len(t) > 50 for t in by.values())
    left = sorted({f"{k}: {line.strip()[:80]}" for k, t in by.items() for line in t.splitlines() if OLD_WORDS.search(line) or OLD_PLACES.search(line)})
    assert left == []
    assert out["errors"] == []


# ---- G5: a copied prompt carries ids, never a title, company or kind ----

PROMPT = re.compile(r"/?keepfold [a-z-]+(?: [\w/.:-]+)?|File the chat \[\[[\w/.-]+\]\] under the topic \[\[[\w:.-]+\]\] in Keepfold\.|Let's work on the open loop \[\[[\w/.-]+\]\] from Keepfold\.")
ID_EXPR = re.compile(r"(?:\w+\.)?id|pageId|topicRef\(lobeId\)")
# what is copied is pasted as the person's own message, outside <untrusted_note>: so no note text may be in it


def test_every_prompt_the_source_builds_interpolates_ids_only():
    """Each template literal that is a prompt (it starts with a /keepfold command, links a page as [[id]], or is the loop prompt)
    may hold only an id, in `${}`; a title, company or kind in one would put note text in the person's own words."""
    found = []
    for p in sorted(DASH_SRC.rglob("*.ts*")):
        for lit in re.findall(r"`([^`]*)`", p.read_text(encoding="utf-8")):
            if lit.startswith("/keepfold ") or "[[${" in lit or lit.startswith("Let's work on"):
                found.append((p.name, lit))
                for expr in re.findall(r"\$\{([^}]*)\}", lit):
                    assert ID_EXPR.fullmatch(expr), (p.name, lit)
    assert len(found) >= 10, found  # the scan sees the prompts of Home, Ideas, Exams, You, Study and the reader
    for p in sorted(DASH_SRC.rglob("*.ts*")):  # and nothing else is handed to the clipboard
        for arg in re.findall(r"(?<!function )copyText\(([^)]*)\)", p.read_text(encoding="utf-8")):
            assert arg in ("text", "c.cmd", "'/keepfold reflect'") or arg.startswith(("`/keepfold mock ${a.id}`", "async")) or arg == "{", (p.name, arg)


def _marked(home: dict) -> tuple[dict, list[str]]:
    """The home with a unique marker for every title, company, summary and exam kind: nothing the person's notes call anything survives."""
    seen: list[str] = []

    def walk(x, key=None, parent=None):
        if isinstance(x, dict):
            return {k: walk(v, k, parent if k in ("exams", "assessments") else key) for k, v in x.items()}
        if isinstance(x, list):
            return [walk(v, key, parent) for v in x]
        if isinstance(x, str) and x and (key in ("title", "company", "summary", "name", "why", "detail", "text") or (key == "kind" and parent in ("exams", "assessments"))):
            seen.append(f"ZQ{len(seen)}QZ")
            return seen[-1]
        return x
    return walk(home), seen


COPY_ALL = """(() => { let n = 0;
  for (const b of document.querySelectorAll('button')) { if (b.getClientRects().length && [b.getAttribute('aria-label'), b.title, b.textContent.trim()].some((x) => /^Copy/.test(x || ''))) { b.click(); n++; } }
  return n; })()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_every_copy_control_in_every_tab_the_reader_and_the_palette_copies_an_id_prompt_and_no_title(tmp_path, url):
    project = {"id": "projects/atlas", "title": "Atlas", "kind": "project", "cluster": "c2", "summary": "A map.", "body": "", "tags": [], "props": {}, "links": []}
    home = full(help=QUIET_HELP)
    home["pages"] = [*home["pages"], project]
    home, markers = _marked(home)
    assert len(markers) > 20
    rows = "document.querySelectorAll('#ltable tbody tr').length"
    out = run(tmp_path, url, [
        READY, until("!!document.querySelector('#home .board')"),
        *[step for t in TABS_ALL for step in (click(f"#tab-{t}"), wait_(300), E(f"n_{t}", COPY_ALL), wait_(100))],
        # the reader of every page kind (a concept, a note, a loop, a project, an assessment, a person): Copy prompt and the file-this-chat buttons
        click("#tab-library"), until(f"{rows} > 0"), E("rows", rows),
        *[step for i in range(1, 8) for step in (
            {"op": "eval", "js": f"(() => {{ const b = document.querySelector('#ltable tbody tr:nth-child({i}) .linkbtn'); if (b) b.click(); return !!b; }})()"}, wait_(300),
            E(f"r{i}", "(() => { const r = document.querySelector('#reader'); if (!r) return 0; let n = 0; for (const b of r.querySelectorAll('button')) if ([b.getAttribute('aria-label'), b.title, b.textContent.trim()].some((x) => /^Copy/.test(x || ''))) { b.click(); n++; } return n; })()"),
            {"op": "key", "key": "Escape", "code": "Escape", "vk": 27}, wait_(100))],
        # the palette's commands
        {"op": "eval", "js": "document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true })); 1"}, until("!!document.querySelector('.palette')"), *type_text("save"),
        E("pal", "(() => { const r = [...document.querySelectorAll('[cmdk-item]')].find((x) => /Copy/.test(x.textContent)); if (r) r.click(); return !!r; })()"), wait_(200),
        E("copied", "window.__copied"),
    ], init=app(home))
    by = out["by"]
    clicked = {k: v for k, v in by.items() if k.startswith(("n_", "r"))}
    assert by["rows"] >= 6 and by["pal"] is True and sum(v for k, v in clicked.items() if isinstance(v, int)) >= 12, clicked  # the walk found the controls of every tab
    assert all(by[f"n_{t}"] >= 1 for t in ("home", "help", "ideas", "you", "study")), clicked
    copied = by["copied"]
    assert len(copied) >= 12
    for text in copied:
        assert PROMPT.fullmatch(text), text  # a /keepfold command with an id, or the file-this-chat or loop sentence with ids
        assert not any(m in text for m in markers), text
    assert out["errors"] == []
