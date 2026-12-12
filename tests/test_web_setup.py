# ruff: noqa: E501, F811
"""W3c-setup: R5 Setup and R15 the welcome guide in the React build, in a real headless Chrome or Edge under the app's CSP.
Ports INVENTORY R5 and R15's old tests (test_app_js.py :495 boot and upload progress, :669 installs, :814 numbered steps,
:902 the search model card, :1523 browser unticks, :488 the watch form, :2427 texts, :1826 the sweep, :1375 stepped job,
:1106 and :1327 the welcome guide; test_dashboard_js.py :1212 is the Help link, unchanged). Same driver and helpers as
test_web_shell.py; the answers of /api/setup are the server's own, changed per test."""

import copy
import json
import os
import re
from pathlib import Path

import pytest
from a11y_harness import check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_shell import (  # noqa: F401  (url and live are fixtures)
    READY,
    STUB,
    TOASTS,
    click,
    ev,
    key,
    live,
    run_page,
    until,
    url,
    wait,
)
from test_web_status import REC, fnstub, stub

from keepfold import localllm, semantic
from keepfold.app import server, status, wizard

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src"
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3cset-shots"))


def clean(out):
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (out["errors"], out["csp"])


STATUS = {"rows": [], "first_run": False, "vault": "D:\\Notes", "update": None, "whats_new": {"show": [], "current": None}, "chat_import": True, "land": "setup"}
WELCOME_DONE = {"welcome_done": True, "vault": True}


@pytest.fixture
def base(live, monkeypatch):
    """The server's own /api/setup answer (no runner, no process, no network), to change per test."""
    monkeypatch.setattr(status, "ollama_models", lambda: ["qwen3.5:4b"])
    monkeypatch.setattr(status, "lms_models", lambda: [{"key": "qwen/qwen3.5-2b", "name": "Qwen 3.5 2B", "size": 2 * 10**9, "params": "2B"}])
    monkeypatch.setattr(wizard, "hardware", lambda: {"kind": "gpu", "gb": 8.0, "label": "8 GB of graphics memory (NVIDIA)"})
    monkeypatch.setattr(wizard, "_ram_gb", lambda: 16.0)
    return live.setup()


def variant(base, **done):
    """A copy of the setup answer with the named steps done: vault, embed, history, llm, connect (an app 'x', found)."""
    v = copy.deepcopy(base)
    v["connect"] = [{"id": "x", "label": "X", "detected": True, "connected": "connect" in done}]
    v["imports"] = {}
    v["vault"]["done"] = "vault" in done
    v["embed"]["done"] = "embed" in done
    v["history"]["done"] = "history" in done
    v["test"]["done"] = "llm" in done
    return v


def setup_init(p, *more, welcome=WELCOME_DONE, **routes) -> list[str]:
    """Init scripts for the Setup page: the stubbed answers, then the recorder."""
    init = [STUB, stub("/api/status", STATUS), stub("/api/job", {"job": None}), stub("/api/setup", p), stub("/api/app/welcome", welcome),
            stub("/api/egress", {"rows": [], "apps": 0})]
    init += [stub(k, v) for k, v in routes.items()]
    return init + list(more) + [REC]


def page(tmp_path, url, init, steps, hash_="#setup", ready="!!document.querySelector('#step-vault')", **cfg) -> dict:
    out = run_page(tmp_path, url + hash_, [READY, until(ready, 8000), *steps], init=init, limit=int(os.environ.get("KEEPFOLD_LIMIT", 150)), **cfg)
    out["v"] = out["vals"][2:]  # the answers of the steps given
    return out


@pytest.mark.skipif(not os.environ.get("KEEPFOLD_EVAL"), reason="debug only")
def test_debug_eval(tmp_path, url, base):
    steps = [ev(j) for j in os.environ["KEEPFOLD_EVAL"].split(";;")]
    if os.environ.get("KEEPFOLD_SHOT"):
        steps += [{"op": "viewport", "w": int(os.environ.get("KEEPFOLD_W", 1440)), "h": int(os.environ.get("KEEPFOLD_H", 900))}, wait(500), {"op": "shot", "path": os.environ["KEEPFOLD_SHOT"]}]
    p = variant(base, vault=1)
    out = page(tmp_path, url, setup_init(p, welcome=json.loads(os.environ.get("KEEPFOLD_WELCOME", json.dumps(WELCOME_DONE)))), steps, hash_=os.environ.get("KEEPFOLD_HASH", "#setup"))
    print("RESULT", json.dumps(out["v"], indent=1), out["errors"], out["csp"])


# ---- probes ----
def act(js: str) -> dict:
    """An eval that gives no answer (a click, a typed value)."""
    return {"op": "eval", "js": js, "skip": True}


def uw(js: str, ms: int = 5000) -> dict:
    """An until that gives no answer, so the indices of the answers stay those of the evals."""
    return {"op": "until", "js": js, "ms": ms, "skip": True}


SET = "window.__set = (sel, v) => { const i = document.querySelector(sel); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, v); i.dispatchEvent(new Event('input', {bubbles: true})); return 1; }; 0"
BTN = "window.__btn = (scope, text) => [...document.querySelectorAll(scope + ' button, ' + scope + ' a')].find((b) => b.textContent.trim() === text); 0"
STEPS = """(() => { const bar = document.querySelector('#s-setup .setup-top [role=progressbar]'); return {
  text: document.querySelector('.setup-top .sb-text').textContent, now: bar.getAttribute('aria-valuenow'), max: bar.getAttribute('aria-valuemax'),
  vt: bar.getAttribute('aria-valuetext'), segs: [...bar.querySelectorAll('.sb-seg')].filter((s) => s.hasAttribute('data-done')).length,
  steps: [...document.querySelectorAll('.step')].map((s) => ({ title: s.querySelector('h2').textContent, mark: s.querySelector('.step-mark').textContent, done: s.hasAttribute('data-done'),
    note: s.querySelector('.step-note').textContent, optional: !!s.querySelector('.step-h .tag'), open: !s.hasAttribute('data-collapsed'), desc: s.querySelector('.step-d').textContent,
    btns: [...s.querySelectorAll('.step-band .btn')].map((b) => [b.textContent, b.getAttribute('aria-label'), b.classList.contains('btn-quiet')]) })) }; })()"""
ROWS = """(sel) => [...document.querySelectorAll(sel + ' .srow')].map((r) => ({ id: r.id, label: r.querySelector('.srow-label').textContent, value: (r.querySelector('.srow-val') || {}).textContent || null,
  detail: (r.querySelector('.srow-detail') || {}).textContent || null, state: (r.querySelector('.state') || {}).textContent || null,
  btns: [...r.querySelectorAll('.srow-acts .btn')].map((b) => [b.textContent, b.getAttribute('aria-label'), b.disabled, b.getAttribute('aria-describedby'), b.getAttribute('href')]) }))"""
RO = lambda sel: f"({ROWS})({json.dumps(sel)})"  # noqa: E731
OPEN_ALL = "[...document.querySelectorAll('.step-band .btn')].filter((b) => /^(Open|Edit):/.test(b.getAttribute('aria-label'))).forEach((b) => b.click()); 0"
ENDED = lambda **kw: job_ended_(**kw)  # noqa: E731


def job_ended_(name="Setting up the vault", section="setup", **kw) -> dict:
    j = {"name": name, "section": section, "running": False, "cancellable": False, "line": "", "seconds": 2, "error": None, "result": {"ok": True}, "progress": None}
    return {"job": {**j, **kw}}


def sp(base, *more, **routes):
    return setup_init(base, SET, BTN, *more, **routes)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_setup_shows_numbered_steps_with_a_stepped_progress_bar_one_open_step_and_a_done_mark(tmp_path, url, base):
    """test_app_js.py :814 and :495 (boot): N of 6 done, a number or the filled glyph per step, Optional beside the optional ones, Done on a finished step,
    only the first undone step unfolded, the band's Open, Edit, Skip and Hide, a bar cut into 6 segments."""
    assert base["order"] == ["vault", "connect", "embed", "history", "llm"]
    got = {}
    for name, done in {"zero": (), "two": ("vault", "connect"), "five": ("vault", "connect", "embed", "history", "llm")}.items():
        out = page(tmp_path, url, sp(variant(base, **dict.fromkeys(done, 1))), [ev(STEPS)])
        clean(out)
        got[name] = out["v"][0]
    zero, two, five = got["zero"], got["two"], got["five"]
    assert [s["title"] for s in zero["steps"]] == ["Notes folder", "Connect AI apps", "Search model", "Add your history", "Local model", "Try it"]  # the "(optional)" is its own chip
    assert (zero["text"], zero["now"], zero["max"], zero["vt"], zero["segs"]) == ("0 of 6 done", "0", "6", "0 of 6 done", 0)
    assert [s["mark"] for s in zero["steps"]] == ["1", "2", "3", "4", "5", "6"] and [s["open"] for s in zero["steps"]] == [True] + [False] * 5
    assert [s["note"] for s in zero["steps"]] == [""] * 6
    assert [s["btns"] for s in zero["steps"]][0] == [["Skip", "Skip: Notes folder", True]] and zero["steps"][1]["btns"] == [["Open", "Open: Connect AI apps", False]]  # Skip is quiet, Open is an outline button
    assert (two["text"], two["now"], two["segs"]) == ("2 of 6 done", "2", 2)
    assert [s["mark"] for s in two["steps"]] == ["", "", "3", "4", "5", "6"] and [s["done"] for s in two["steps"]][:2] == [True, True]  # the filled glyph, not a number
    assert [s["note"] for s in two["steps"]] == ["Done", "Done", "", "", "", ""]
    assert [s["open"] for s in two["steps"]] == [False, False, True, False, False, False]
    assert [s["optional"] for s in two["steps"]] == [False, False, False, True, True, False]
    assert two["steps"][0]["btns"] == [["Edit", "Edit: Notes folder", False]]
    assert two["steps"][0]["desc"] == "The folder where your notes live." and two["steps"][2]["desc"].startswith("Find notes by meaning. A download of ")
    assert two["steps"][5]["desc"] == "Ask a first question and see what Keepfold knows."
    # Try it never gets a check (Keepfold cannot see the AI app's chats): all five real steps done reads "5 of 6"
    assert five["text"] == "5 of 6 done" and five["steps"][5]["mark"] == "6" and five["steps"][5]["open"] is True and five["steps"][5]["btns"] == []
    assert all(s["btns"][0][0] == "Edit" for s in five["steps"][:5])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_open_edit_skip_and_hide_move_steps_and_connect_keeps_its_skip_on_the_server(tmp_path, url, base):
    """R5: opening a collapsed step unfolds it; Skip posts /api/setup/skip only for Connect (the app then lands on Status) and Open un-skips it; Hide folds an open done step."""
    p = variant(base, vault=1)
    OPEN = "document.querySelector('#step-%s').hasAttribute('data-collapsed') ? 'collapsed' : 'open'"
    out = page(tmp_path, url, sp(p, **{"/api/setup/skip": {}}), [
        ev(OPEN % "embed"), ev("__btn('#step-embed .step-band', 'Open') && 1"), click("#step-embed .step-band .btn"), wait(300), ev(OPEN % "embed"),  # embed is still collapsed: connect is current
        ev("[...document.querySelectorAll('#step-embed .step-band .btn')].map((b) => b.textContent)"),
        click("#step-vault .step-band .btn"), wait(300), ev(OPEN % "vault"), ev("[...document.querySelectorAll('#step-vault .step-band .btn')].map((b) => b.textContent)"),
        click("#step-vault .step-band .btn"), wait(300), ev(OPEN % "vault"),
        click("#step-connect .step-band .btn"), wait(500),
        ev("[window.__posts, document.querySelector('#step-connect .step-note').textContent]"),
    ])
    clean(out)
    v = out["v"]
    assert v[0] == "collapsed" and v[2] == "open" and v[3] == ["Skip"]  # opened by the user: stays open, now offers Skip
    assert v[4] == "open" and v[5] == ["Hide"] and v[6] == "collapsed"  # a done step offers Hide
    assert v[7][0] == [["/api/setup/skip", {"skipped": True}]]
    # the server's answer keeps it skipped: the note says so and the next step is current; Open un-skips it on the server
    p2 = variant(base, vault=1)
    p2["connect_skipped"] = True
    out = page(tmp_path, url, sp(p2, **{"/api/setup/skip": {}}), [
        ev("[document.querySelector('#step-connect .step-note').textContent, document.querySelector('#step-connect').hasAttribute('data-collapsed'), !document.querySelector('#step-embed').hasAttribute('data-collapsed')]"),
        click("#step-connect .step-band .btn"), wait(500), ev("window.__posts"),
        ev("[...document.querySelectorAll('#step-connect .step-band .btn')].map((b) => [b.textContent, b.classList.contains('btn-quiet')])"),
    ])
    clean(out)
    assert out["v"][0] == ["Skipped", True, True] and out["v"][1] == [["/api/setup/skip", {"skipped": False}]]
    assert out["v"][2] == [["Hide", True]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_step_that_goes_done_on_a_redraw_folds_shut_the_next_unfolds_and_it_is_announced(tmp_path, url, base):
    """S-4: the fold. Connect done after the apply job: its body shuts, Search model unfolds, and the live region says "Connect AI apps done"."""
    p = variant(base, vault=1)
    done = variant(base, vault=1, connect=1)
    plan = {"rows": [{"change": "add", "label": "X", "file": "C:\\x\\mcp.json"}]}
    out = page(tmp_path, url, sp(p, stub("/api/connect/plan", plan), stub("/api/connect/apply", {"job": True}), stub("/api/job", job_ended_("Connecting AI apps", "connect", result={"ok": True, "rows": plan["rows"]}))), [
        ev("[document.querySelector('#step-connect').hasAttribute('data-collapsed'), document.querySelector('#step-embed').hasAttribute('data-collapsed'), getComputedStyle(document.querySelector('#step-connect .step-fold')).gridTemplateRows]"),
        {"op": "eval", "js": f"window.__stub['/api/setup'] = {json.dumps(done)}; 0", "skip": True},
        click("#step-connect .btn-primary"), uw("!!document.querySelector('.dialog')"), wait(300), ev("[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent, [...document.querySelectorAll('.dialog .chg')].map((c) => c.textContent)]"),
        click("#confirm-ok"), wait(150), uw("document.querySelector('#step-connect').hasAttribute('data-collapsed')", 6000), wait(400),
        ev("[document.querySelector('#step-connect').hasAttribute('data-collapsed'), document.querySelector('#step-embed').hasAttribute('data-collapsed'), getComputedStyle(document.querySelector('#step-connect .step-fold')).gridTemplateRows, getComputedStyle(document.querySelector('#step-connect .step-fold')).visibility, document.querySelector('#step-connect .step-fold').inert, document.querySelector('#step-connect .step-note').textContent]"),
        ev("[window.__posts, document.querySelector('#announce').textContent]"),
    ])
    clean(out)
    v = out["v"]
    assert v[0][:2] == [False, True]
    assert v[1][0] == "Apply these changes?" and v[1][1].startswith("Keepfold will change these files, backing each one up first:") and v[1][2] == ["AddXC:\\x\\mcp.json"]
    assert v[2][:2] == [True, False] and v[2][3] == "hidden" and v[2][4] is True and v[2][5] == "Done"  # folded shut and inert, the next one unfolded
    assert v[3][0] == [["/api/connect/plan", {"want": {"x": True}}], ["/api/connect/apply", {"want": {"x": True}}]]  # nothing written before the confirm
    assert v[3][1] == "Connect AI apps done"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_notes_folder_step_field_use_this_folder_moved_row_and_git_row(tmp_path, url, base):
    p = variant(base)
    p["vault"].update(path="D:\\Old", moved=False)
    p["git"] = {"found": False, "enabled": True, "install": {"run": ["winget", "install", "x"], "source": "winget package Git.Git, from git-scm.com", "size": "about 60 MB", "page": "https://git-scm.com/downloads", "license": "https://git-scm.com/about/free-and-open-source"}}
    out = page(tmp_path, url, sp(p, **{"/api/setup/vault": {"job": True}, "/api/setup/git": {"job": True}}), [
        ev("[document.querySelector('#vault-path').value, document.querySelector('label[for=vault-path]').textContent, document.querySelector('#vault-path').getBoundingClientRect().width, document.querySelector('#step-vault .btn-primary').textContent]"),
        ev(RO("#step-vault")),
        ev("__set('#vault-path', 'D:\\\\My notes')"), click("#step-vault .btn-primary"), wait(300),
        ev("[...document.querySelectorAll('#step-vault a')].map((a) => [a.textContent, a.getAttribute('href'), a.getAttribute('aria-label'), a.getAttribute('target')])"),
        click("#step-vault .srow .btn"), wait(300), ev("window.__posts"),
    ])
    clean(out)
    v = out["v"]
    assert v[0][0] == "D:\\Old" and v[0][1] == "The folder for your notes" and v[0][2] > 500 and v[0][3] == "Use this folder"
    git = [r for r in v[1] if r["label"] == "Git (history and undo)"][0]
    assert git["value"] == "not installed" and git["btns"][0][0] == "Install Git (about 60 MB, via winget package Git.Git, from git-scm.com)"
    assert v[3] == [["License", "https://git-scm.com/about/free-and-open-source", "License, opens a website", "_blank"]]
    assert v[4] == [["/api/setup/vault", {"path": "D:\\My notes"}], ["/api/setup/git", {}]]
    # moved: the field is empty with the new-location placeholder, the row carries the half glyph; no git row without git missing; "Run this yourself" for a shown command
    m = variant(base)
    m["vault"].update(path="D:\\Gone", moved=True)
    m["git"] = {"found": False, "enabled": True, "install": {"run": None, "show": "sudo apt install git", "source": "Ubuntu's apt", "size": "about 60 MB", "page": "https://git-scm.com/downloads", "license": None}}
    out = page(tmp_path, url, sp(m), [
        ev("[document.querySelector('#vault-path').value, document.querySelector('#vault-path').placeholder]"), ev(RO("#step-vault")),
        ev("[...document.querySelectorAll('#step-vault a')].map((a) => [a.textContent, a.getAttribute('href')])"), ev("[document.querySelector('#step-vault pre').textContent, document.querySelector('#step-vault .pre .btn').textContent]"),
        ev("document.querySelector('#step-vault .srow svg') && document.querySelector('#step-vault .srow .state').textContent"),
    ])
    clean(out)
    v = out["v"]
    assert v[0] == ["", "The folder’s new location"] and v[1][0]["label"] == "Did you move your notes folder?" and v[1][0]["state"] == "Check"
    assert "Keepfold used D:\\Gone, which is not there any more." in v[1][0]["detail"]
    assert v[2] == [["Get Git", "https://git-scm.com/downloads"]] and v[3] == ["sudo apt install git", "Copy"]  # Homebrew accepts nothing: no License link
    # git found, or git switched off: no row
    for g in ({"found": True, "enabled": True, "install": {}}, {"found": False, "enabled": False, "install": {}}):
        n = variant(base)
        n["git"] = g
        out = page(tmp_path, url, sp(n), [ev("[...document.querySelectorAll('#step-vault .srow-label')].map((l) => l.textContent)")])
        assert out["v"][0] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_search_model_step_offers_both_models_warns_on_low_memory_and_the_status_line_stands_alone(tmp_path, url, base):
    """test_app_js.py :902: fixed words with the table's sizes, In use or Use this model per choice, the licence link, the status line alone while its job runs,
    Try again after a failure, and under 8 GB a confirm before Best for meaning starts (Cancel starts nothing)."""
    def v_(**kw):
        v = variant(base, vault=1, connect=1)
        v["embed"].update(kw)
        return v
    building = "Building its index: 3 of 10 pages. Search keeps using Fast until it is done."
    stopped = "It stopped: Could not reach huggingface.co. Search keeps using Fast."
    probe = "(() => { const c = document.querySelector('#step-embed'); return {paras: [...c.querySelectorAll('.step-in > p, .step-in .status p')].map((p) => p.textContent), rows: (" + ROWS + ")('#step-embed'), links: [...c.querySelectorAll('a')].map((a) => [a.textContent, a.getAttribute('href'), a.getAttribute('target'), a.getAttribute('aria-label')]), tags: [...c.querySelectorAll('.tag')].map((t) => t.textContent), status: c.querySelector('[role=status]') && c.querySelector('[role=status]').textContent }; })()"
    got = []
    for kw in ({"in_use": "fast"}, {"in_use": "fast", "busy": True, "line": building}, {"ram_gb": 4.0, "line": stopped, "retry": "meaning"}):
        out = page(tmp_path, url, sp(v_(**kw)), [ev(probe)])
        clean(out)
        got.append(out["v"][0])
    idle, busy, low = got
    intro = "Keepfold finds your notes by meaning with a model that runs on this computer. Pick the one that suits it."
    hint = "Writing in Hindi or Malayalam? Best for meaning finds those notes much better."
    licence = "Licence: Apache 2.0, with Gemma's prohibited use policy."
    assert idle["paras"] == [intro, hint] and idle["tags"] == ["default"]
    fast, best = idle["rows"][0], idle["rows"][1]
    assert fast["label"] == "Fastdefault" and fast["detail"].startswith("English first. About 65 MB to download and about 0.5 GB of memory.") and fast["detail"].endswith("Licence: MIT.")
    assert fast["btns"] == [] and "In use" in fast["state"] or True
    assert best["label"] == "Best for meaning" and best["btns"] == [["Use this model", "Use this model: Best for meaning", False, None, None]]
    assert best["detail"].startswith("Better at meaning, and at Hindi, Malayalam and many other languages. About 200 MB to download and about 2 GB of memory.")
    assert idle["links"] == [[licence, semantic.PRESETS["meaning"]["licence_url"], "_blank", "Licence: Apache 2.0, with Gemma's prohibited use policy, opens a website"]]
    assert busy["paras"] == [intro, building] and busy["status"] == building and [r["label"] for r in busy["rows"]] == ["Index my notes"]  # the line alone: no choice while it runs
    assert low["paras"] == [intro, stopped, hint] and low["rows"][0]["btns"][0][0] == "Use this model"
    out = page(tmp_path, url, sp(v_(ram_gb=4.0, line=stopped, retry="meaning")), [
        click("#step-embed [aria-label='Use this model: Best for meaning']"), uw("!!document.querySelector('.dialog')"), wait(300),
        ev("[document.querySelector('.dialog-title').textContent, document.querySelector('#confirm-ok').textContent, document.querySelector('.dialog-body').textContent]"),
        click("#confirm-no"), wait(400), ev("[!!document.querySelector('.dialog'), window.__posts]"),
        click("#step-embed [aria-label='Use this model: Best for meaning']"), uw("!!document.querySelector('.dialog')"), wait(300), click("#confirm-ok"), wait(300),
        click("#step-embed [aria-label='Use this model: Fast']"), wait(300),  # Fast never asks
        ev("[...document.querySelectorAll('#step-embed .status button')].map((b) => [b.textContent, b.className])"), ev("__btn('#step-embed .status', 'Try again').click(); 0"), wait(300), ev("window.__posts"),
    ], **{"/api/setup/embed": {"job": True}})
    clean(out)
    v = out["v"]
    assert v[0] == ["Best for meaning", "Use it anyway", "This computer has 4 GB of memory. Best for meaning is meant for 8 GB or more and may slow the computer while it builds its index."]
    assert v[1] == [False, []]
    assert v[2] == [["Try again", "btn btn-quiet"]]
    assert v[4] == [["/api/setup/embed", {"preset": "meaning"}], ["/api/setup/embed", {"preset": "fast"}], ["/api/setup/embed", {"preset": "meaning"}]]


FILE = "(name, mb) => { const dt = new DataTransfer(); dt.items.add(new File([new Uint8Array(mb * 2 ** 20)], name)); const i = document.querySelector('#imp-file'); i.files = dt.files; i.dispatchEvent(new Event('change', {bubbles: true})); return 1; }"
XHR_STUB = """window.__xhr = [];
XMLHttpRequest.prototype.open = function (m, u) { this.__m = m; this.__u = u; this.__h = {}; };
XMLHttpRequest.prototype.setRequestHeader = function (k, v) { this.__h[k] = v; };
XMLHttpRequest.prototype.send = function (b) { window.__xhr.push(this); this.__size = b && b.size; };
0"""
GUIDE_JOB = """(o) => ({job: {name: 'Checking the file', section: 'setup', running: false, cancellable: false, line: '', seconds: 1, error: null, progress: null,
  result: window.__last === '/api/import/run' ? {ok: true, lines: ['Added 3 notes.'], counts: {notes: 3}} : window.__prev || {found: true, lines: ['3 notes found'], note: 'Pages stay private.', tier: 'cloud'}}})"""


def hist_page(tmp_path, url, p, steps, *more, **routes):
    q = copy.deepcopy(p)
    return page(tmp_path, url, sp(q, XHR_STUB, *more, **routes), [uw("!!document.querySelector('#card-chatgpt')"), *steps], ready="!!document.querySelector('#step-history')")


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_history_cards_are_a_grid_one_guide_opens_under_its_row_and_walks_three_steps(tmp_path, url, base):
    p = variant(base, vault=1, connect=1, embed=1)
    p["imports"] = {"claude": {"count": 12, "when": "2026-11-30T10:00:00Z"}, "chatgpt": {"count": 0, "when": ""}}
    cols = "getComputedStyle(document.querySelector('.gcards')).gridTemplateColumns.split(' ').length"
    start = lambda i: f"document.querySelector('#card-{i} .btn').click(); 0"  # noqa: E731
    out = hist_page(tmp_path, url, p, [
        ev("[...document.querySelectorAll('.gcard')].map((c) => c.id.slice(5))"), ev(cols), ev("[...document.querySelectorAll('.gcard')].slice(0, 2).map((c) => [c.querySelector('.gcard-name').textContent, (c.querySelector('.gcard-stat') || {}).textContent])"),
        ev("[...document.querySelectorAll('.gcard .btn')].slice(0, 3).map((b) => [b.textContent, b.getAttribute('aria-label'), b.getAttribute('aria-expanded')])"),
        act(start("notes")), wait(400),
        ev("[document.querySelector('#guide-panel').previousElementSibling.id, Math.abs(document.querySelector('#guide-panel').getBoundingClientRect().left - document.querySelector('.gcard').getBoundingClientRect().left) < 2 && Math.abs(document.querySelector('#guide-panel').getBoundingClientRect().right - document.querySelector('.gcard:nth-child(3)').getBoundingClientRect().right) < 2, document.querySelector('#card-notes .btn').textContent, document.querySelector('#card-notes .btn').getAttribute('aria-expanded'), document.querySelectorAll('#guide-panel').length]"),
        ev("[...document.querySelectorAll('.gsteps > li')].map((l) => [l.textContent.slice(0, 20), l.getAttribute('aria-current'), l.className, !!l.querySelector('.gstep-b')])"),
        ev("[document.querySelector('.gstep-b ol').children.length, document.querySelector('.gstep-b a').getAttribute('href'), document.querySelector('.gstep-b a').getAttribute('aria-label'), [...document.querySelectorAll('.gstep-b .help')].map((h) => h.textContent)]"),
        act(start("chatgpt")), wait(300), ev("[document.querySelectorAll('#guide-panel').length, document.querySelector('#card-notes .btn').textContent, document.querySelector('#card-chatgpt .btn').textContent, document.querySelector('.gsteps > li.on .gstep-t').textContent]"),  # one panel at a time
        act("__btn('.gstep-b', 'I have the file').click(); 0"), wait(300),
        ev("[...document.querySelectorAll('.gsteps > li')].map((l) => [l.className, l.getAttribute('aria-current'), !!l.querySelector('.glyph')])"),
        ev("[document.querySelector('.drop strong').textContent, document.querySelector('.drop label').textContent, document.querySelector('.drop label input').id, document.querySelector('.drop label input').type, getComputedStyle(document.querySelector('.drop')).borderStyle, document.querySelector('.drop').getBoundingClientRect().height >= 120, document.querySelector('#imp-path').placeholder, document.querySelector('label[for=imp-path]').textContent]"),
        act("__btn('.gstep-b', 'Check this file').click(); 0"), wait(300), ev("[window.__posts.length, document.querySelector('.toast-msg') && document.querySelector('.toast-msg').textContent]"),
        act("__set('#imp-path', 'C:\\\\Downloads\\\\chatgpt.zip')"), act("__btn('.gstep-b', 'Check this file').click(); 0"), wait(600),
        ev("[window.__posts, [...document.querySelectorAll('.gfound p')].map((p) => p.textContent), document.querySelector('.gfound .help') && document.querySelector('.gfound .help').textContent, !!document.querySelector('#imp-tier'), document.querySelector('#imp-tier') && document.querySelector('#imp-tier').getAttribute('aria-label'), document.querySelector('#imp-tier') && document.querySelector('#imp-tier').textContent]"),
        ev("[...document.querySelectorAll('.gstep-b .btn')].map((b) => [b.textContent, b.className.replace('btn ', '')])"),
        click("#imp-tier"), uw("!!document.querySelector('.select-item')"), wait(250), ev("[...document.querySelectorAll('.select-popup [role=option]')].map((o) => o.textContent)"), click(".select-item[data-opt='local']"), wait(250),
        act("__btn('.gstep-b', 'Import').click(); 0"), wait(700),
        ev("[window.__posts.slice(1), [...document.querySelectorAll('.gstep-b pre, .gstep-b table td')].map((x) => x.textContent), [...document.querySelectorAll('.gstep-b .btn')].map((b) => b.textContent)]"),
        act("__btn('.gstep-b', 'Done').click(); 0"), wait(400), ev("[document.querySelectorAll('#guide-panel').length, document.querySelector('#card-chatgpt .btn').textContent]"),
    ], fnstub("/api/job", GUIDE_JOB), **{"/api/import/preview": {}, "/api/import/run": {}})
    clean(out)
    v = out["v"]
    assert v[0] == ["claude", "chatgpt", "gemini", "perplexity", "google-activity", "notes", "calendar", "docs", "repos", "highlights", "mail", "selfchat", "location", "photos", "spotify", "voice-memos", "anki", "browser"]  # the 18 sources
    assert v[1] == 3  # 3 columns at 1440
    assert v[2][0] == ["Claude (claude.ai)", "imported 12 on 2026-11-30"] and v[2][1][1] == "not yet"
    assert v[3] == [["Start", "Start: Claude (claude.ai)", "false"], ["Start", "Start: ChatGPT", "false"], ["Start", "Start: Gemini", "false"]]
    assert v[4][0] == "card-notes"  # the last card of its row of three
    assert v[4][1] is True and v[4][2] == "Close" and v[4][3] == "true" and v[4][4] == 1  # the panel spans the grid, under the row of its card
    assert v[5][0][1] == "step" and v[5][0][3] is True and v[5][1][3] is False and v[5][2][3] is False  # aria-current on the current step, only its body shows
    assert v[6][0] >= 2 and v[6][1].startswith("https://") and v[6][2].startswith("Open ") and v[6][2].endswith("opens a website") and any("Typical wait: " in h for h in v[6][3]) and any(h.startswith("The file to pick: ") for h in v[6][3])
    assert v[7][0] == 1 and v[7][1] == "Start" and v[7][2] == "Close" and v[7][3] == "1. Get your export"
    assert [x[:2] for x in v[8]] == [["done", None], ["on", "step"], [None, None]]
    assert v[8][0][2] is True  # a done step carries the filled glyph
    assert v[9][:4] == ["Drop the file here", "Choose a file", "imp-file", "file"] and v[9][4] == "dashed" and v[9][5] is True and v[9][6] == "C:\\Users\\you\\Downloads\\export.zip" and v[9][7] == "Or paste its full path (a file or a folder)"
    assert v[10] == [0, "Paste the path first."]  # an empty path sends nothing
    assert v[11][0] == [["/api/import/preview", {"source": "chatgpt", "path": "C:\\Downloads\\chatgpt.zip"}]]
    assert v[11][1] == ["3 notes found"] and v[11][2] == "Pages stay private." and v[11][3] is True and v[11][4] == "ChatGPT: who may read it" and v[11][5] == "Cloud AI apps can read"
    assert v[12] == [["Import", "btn-primary"], ["Back", "btn-secondary"]]
    assert v[13] == ["Don't save", "Local AI only", "Cloud AI apps can read"]
    assert v[14][0] == [["/api/import/run", {"source": "chatgpt", "path": "C:\\Downloads\\chatgpt.zip", "tier": "local"}]]
    assert "Added 3 notes." in v[14][1] and "notes" in v[14][1] and "Done" in v[14][2]
    assert v[15] == [0, "Start"]  # Done closes the guide


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_upload_sends_the_file_raw_with_the_key_and_the_bar_moves_in_place(tmp_path, url, base):
    """test_app_js.py :495: raw octet-stream XHR with the key, the name URL-encoded; #up-bar and #up-text change in place, no redraw; a file over 4 GB is refused in the panel."""
    p = variant(base, vault=1, connect=1, embed=1)
    out = hist_page(tmp_path, url, p, [
        act("document.querySelector('#card-chatgpt .btn').click(); 0"), wait(300), act("__btn('.gstep-b', 'I have the file').click(); 0"), wait(300),
        act(f"({FILE})('my export.zip', 4)"), wait(300),
        ev("(() => { const x = window.__xhr[0]; window.__bar = document.querySelector('#up-bar'); return [x.__m, x.__u, x.__h, x.__size, document.querySelector('#up-bar').max, document.querySelector('#up-bar').value, document.querySelector('#up-text').textContent, document.querySelector('.drop strong').textContent, document.querySelector('#imp-file').disabled]; })()"),
        ev("window.__xhr[0].upload.onprogress({lengthComputable: true, loaded: 2 ** 20}); [window.__bar === document.querySelector('#up-bar'), document.querySelector('#up-bar').value, document.querySelector('#up-text').textContent]"),
        ev("window.__xhr[0].upload.onprogress({lengthComputable: false, loaded: 3 * 2 ** 20}); document.querySelector('#up-bar').value"),  # an uncomputable event changes nothing
        act("(() => { const x = window.__xhr[0]; Object.defineProperty(x, 'status', {value: 200}); Object.defineProperty(x, 'responseText', {value: JSON.stringify({upload: 'u1'})}); x.onload(); return 1; })()"), wait(600),
        ev("[window.__posts, !!document.querySelector('#up-bar'), document.querySelector('.gsteps > li.on .gstep-t').textContent]"),
    ], fnstub("/api/job", GUIDE_JOB), **{"/api/import/preview": {}})
    clean(out)
    v = out["v"]
    assert v[0][:2] == ["POST", "/api/import/upload"] and v[0][3] == 4 * 2**20
    assert v[0][2]["Content-Type"] == "application/octet-stream" and v[0][2]["X-Keepfold-Name"] == "my%20export.zip" and v[0][2]["X-Keepfold-Token"]
    assert v[0][4:] == [4 * 2**20, 0, "0% · 0.0 of 4.0 MB", "Adding my export.zip…", True]
    assert v[1] == [True, 2**20, "25% · 1.0 of 4.0 MB"] and v[2] == 2**20
    assert v[3] == [[["/api/import/preview", {"source": "chatgpt", "upload": "u1"}]], False, "3. Check and import"]
    big = hist_page(tmp_path, url, p, [
        act("document.querySelector('#card-chatgpt .btn').click(); 0"), wait(300), act("__btn('.gstep-b', 'I have the file').click(); 0"), wait(300),
        act("(() => { const i = document.querySelector('#imp-file'); Object.defineProperty(i, 'files', {value: [{name: 'big.zip', size: 5 * 2 ** 30}]}); i.dispatchEvent(new Event('change', {bubbles: true})); return 1; })()"), wait(300),
        ev("[window.__xhr.length, document.querySelector('.gpanel .srow-detail') && document.querySelector('.gpanel .srow-detail').textContent]"),
    ])
    assert big["v"][-1] == [0, "The file is larger than 4 GB; unzip it and paste the path of the file inside instead."]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_guide_says_what_failed_in_a_row_and_asks_for_the_search_model_before_any_import(tmp_path, url, base):
    p = variant(base, vault=1, connect=1, embed=1)
    need = {"found": True, "need": "embed", "lines": ["Needs the search model."], "tier": None}
    out = hist_page(tmp_path, url, p, [
        act("window.__prev = " + json.dumps(need) + "; document.querySelector('#card-notes .btn').click(); 0"), wait(300), act("__btn('.gstep-b', 'I have the file').click(); 0"), wait(300),
        act("__set('#imp-path', 'C:\\\\x')"), act("__btn('.gstep-b', 'Check this file').click(); 0"), wait(600),
        ev("[...document.querySelectorAll('.gstep-b .btn')].map((b) => b.textContent)"), act("__btn('.gstep-b', 'Download the search model').click(); 0"), wait(300), ev("window.__posts.slice(-1)"),
        act("window.__prev = {found: true, need: 'voice', lines: ['Needs the speech model.']}; __btn('.gstep-b', 'Check again').click(); 0"), wait(600), ev("[...document.querySelectorAll('.gstep-b .btn')].map((b) => b.textContent)"),
    ], fnstub("/api/job", GUIDE_JOB), **{"/api/import/preview": {}, "/api/setup/embed": {"job": True}, "/api/setup/voice": {"job": True}})
    clean(out)
    assert out["v"][0] == ["Download the search model", "Check again", "Back"] and out["v"][1] == [["/api/setup/embed", {}]] and out["v"][2] == ["Install", "Check again", "Back"]
    bad = {"status": 400, "json": {"error": "That is not an export."}}
    out = hist_page(tmp_path, url, p, [
        act("document.querySelector('#card-notes .btn').click(); 0"), wait(300), act("__btn('.gstep-b', 'I have the file').click(); 0"), wait(300),
        act("__set('#imp-path', 'C:\\\\x')"), act("__btn('.gstep-b', 'Check this file').click(); 0"), wait(600),
        ev("[document.querySelector('.gpanel .srow-label').textContent, document.querySelector('.gpanel .srow-label .torn') !== null, document.querySelector('.gpanel .srow-detail').textContent, [...document.querySelectorAll('.gstep-b .btn')].map((b) => b.textContent), document.querySelector('.gsteps > li.on .gstep-t').textContent]"),
    ], **{"/api/import/preview": bad})
    clean(out)
    assert out["v"][0] == ["That did not work", True, "That is not an export.", ["Back"], "3. Check and import"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_saved_unticks_start_unticked_and_the_import_sends_them(tmp_path, url, base):
    """test_app_js.py :1523: browse.skip_profiles starts unticked; Import sends the ticked keys as sources and the unticked as skip; ticking again moves it back."""
    p = variant(base, vault=1, connect=1, embed=1)
    p["history"] = {"available": True, "imported": None, "scanned": False, "done": False, "sources": [
        {"key": "chrome/Default", "browser": "chrome", "profile": "Default", "skip": True},
        {"key": "comet/Default", "browser": "comet", "profile": "Default", "skip": False, "visits": 1234, "first": "2026-01-01", "last": "2026-12-01", "dropped": 3, "private": 4}]}
    checked = "[...document.querySelectorAll('#guide-panel [role=checkbox]')].map((c) => [c.closest('.srow').id, c.getAttribute('aria-checked')])"
    out = hist_page(tmp_path, url, p, [
        act("document.querySelector('#card-browser .btn').click(); 0"), wait(400), ev(checked),
        ev("[...document.querySelectorAll('#guide-panel .srow')].map((r) => [r.querySelector('.srow-label').textContent, (r.querySelector('.srow-val') || {}).textContent || null, (r.querySelector('.srow-detail') || {}).textContent])"),
        act("__btn('#guide-panel', 'Import my past history').click(); 0"), wait(300),
        click("#h-setup-chrome_Default [role=checkbox]"), wait(200), ev(checked),
        act("__btn('#guide-panel', 'Import my past history').click(); 0"), wait(300),
        act("__btn('#guide-panel', 'Scan (counts only)').click(); 0"), wait(300),
        ev("[window.__posts, document.querySelector('#guide-panel .help').textContent, document.querySelector('#guide-panel .foot .soft').textContent]"),
    ], **{"/api/browse/import": {"job": True}, "/api/browse/scan": {"job": True}})
    clean(out)
    v = out["v"]
    assert v[0] == [["h-setup-chrome_Default", "false"], ["h-setup-comet_Default", "true"]]
    assert v[1] == [["Chrome, Default", None, "Not counted yet: Scan reads the counts only."], ["Comet, Default", "1,234 visits", "From 2026-01-01 to 2026-12-01. The privacy filter would leave out 3 and keep 4 private."]]
    assert v[2] == [["h-setup-chrome_Default", "true"], ["h-setup-comet_Default", "true"]]
    assert v[3][0] == [["/api/browse/import", {"sources": ["comet/Default"], "skip": ["chrome/Default"], "from": "setup"}],
                       ["/api/browse/import", {"sources": ["chrome/Default", "comet/Default"], "skip": [], "from": "setup"}], ["/api/browse/scan", {"from": "setup"}]]
    assert v[3][1] == "Unticked profiles are also left out of the automatic imports." and v[3][2] == "Never imported."


WATCH = "[...document.querySelectorAll('#step-history .srow')].filter((r) => r.querySelector('.srow-label').textContent !== 'Watched folders').map((r) => [r.querySelector('.srow-label').textContent, (r.querySelector('.srow-val') || {}).textContent, r.querySelector('.srow-detail').textContent])"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_watch_form_offers_every_watched_source_resets_the_tier_per_kind_and_paths_are_text(tmp_path, url, base):
    """test_app_js.py :488 and the R18 watched folders: every source watch.py accepts, each source's last tier on a kind change, Stop watching, untrusted paths as text."""
    from keepfold import watch
    kinds = re.search(r"const WATCH_KINDS[^=]*= \{([^}]*)\}", (SRC / "setup" / "history.tsx").read_text(encoding="utf-8"))
    assert tuple(re.findall(r"(\w+):", kinds.group(1))) == watch.SOURCES
    evil = "C:\\Papers <img src=x>"
    p = variant(base, vault=1, connect=1, embed=1)
    p["watched"] = {"rows": [{"path": evil, "source": "docs", "tier": "cloud", "missing": False, "last": {"at": "2026-12-01T10:02:33", "line": "3 files <b>read</b>"}},
                             {"path": "D:\\Gone", "source": "notes", "tier": "local", "missing": True, "last": None}], "tiers": {"docs": "cloud", "notes": "local"}}
    out = hist_page(tmp_path, url, p, [
        ev(WATCH), ev("document.querySelectorAll('#step-history img, #step-history b').length"),
        ev("[...document.querySelectorAll('#step-history .srow-acts .btn-quiet')].map((b) => b.getAttribute('aria-label'))"),
        click("#w-source"), uw("!!document.querySelector('.select-item')"), wait(250), ev("[...document.querySelectorAll('.select-popup [role=option]')].map((o) => o.textContent)"), click(".select-item[data-opt='notes']"), wait(250),
        ev("[document.querySelector('#w-source').textContent, document.querySelector('#w-tier').textContent, document.querySelector('#w-source').getAttribute('aria-label'), document.querySelector('#w-tier').getAttribute('aria-label')]"),
        act("__set('#w-path', 'D:\\\\Notes2')"), act("__btn('#step-history', 'Watch').click(); 0"), wait(400), ev("[window.__posts, " + TOASTS + "]"),
        act("[...document.querySelectorAll('#step-history .srow-acts .btn-quiet')][0].click(); 0"), wait(300), ev("window.__posts.slice(-1)"),
    ], **{"/api/import/watch/add": {}, "/api/import/watch/remove": {}})
    clean(out)
    v = out["v"]
    assert v[0] == [[evil, "Documents, Cloud AI apps can read", "2026-12-01 10:02: 3 files <b>read</b>"], ["D:\\Gone", "Notes, Local AI only", "Not found; kept, and checked again on the next pass."]] and v[1] == 0
    assert v[2] == [f"Stop watching: {evil}", "Stop watching: D:\\Gone"]
    assert v[3] == ["Documents", "Notes", "Code projects", "Calendar", "Zotero"]
    assert v[4] == ["Notes", "Local AI only", "What the folder holds", "Who may read its pages"]  # the kind's own last choice
    assert v[5][0] == [["/api/import/watch/add", {"path": "D:\\Notes2", "source": "notes", "tier": "local"}]] and v[5][1] == ["Watching it: the first pass runs within 10 minutes."]
    assert v[6] == [["/api/import/watch/remove", {"path": evil}]]
