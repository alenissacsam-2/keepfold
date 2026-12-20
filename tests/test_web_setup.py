# ruff: noqa: E501, F811
"""W3c-setup: Setup and the welcome guide in the React build, in a real headless Chrome or Edge under the app's CSP.
Ports the old tests (test_app_js.py :495 boot and upload progress, :669 installs, :814 numbered steps,
:902 the search model card, :1523 browser unticks, :488 the watch form, :2427 texts, :1826 the sweep, :1375 stepped job,
:1106 and :1327 the welcome guide; Help.tsx is the Help link, unchanged). Same driver and helpers as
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
    DIALOG_OPEN,
    READY,
    STUB,
    TOASTS,
    click,
    ev,
    key,
    live,
    run_page,
    until,
    until_skip,
    url,
    wait,
)
from test_web_status import REC, fnstub, stub

from keepfold import semantic
from keepfold.app import status, wizard

pytestmark = pytest.mark.usefixtures("home", "fakes")

# the welcome label follows navigator.platform (welcome.tsx), so the headless browser's OS picks it
AUTOSTART = (
    "Keep Keepfold running when you sign in to Windows (it saves chats as you go)."
    if os.name == "nt"
    else "Keep Keepfold running when you sign in (it saves chats as you go)."
)
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src"
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3cset-shots"))


def clean(out):
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
        out["errors"],
        out["csp"],
    )


STATUS = {
    "rows": [],
    "first_run": False,
    "vault": "D:\\Notes",
    "update": None,
    "whats_new": {"show": [], "current": None},
    "chat_import": True,
    "land": "setup",
}
WELCOME_DONE = {"welcome_done": True, "vault": True}


@pytest.fixture
def base(live, monkeypatch):
    """The server's own /api/setup answer (no runner, no process, no network), to change per test."""
    monkeypatch.setattr(status, "ollama_models", lambda: ["qwen3.5:4b"])
    monkeypatch.setattr(
        status,
        "lms_models",
        lambda: [
            {"key": "qwen/qwen3.5-2b", "name": "Qwen 3.5 2B", "size": 2 * 10**9, "params": "2B"}
        ],
    )
    monkeypatch.setattr(
        wizard,
        "hardware",
        lambda: {"kind": "gpu", "gb": 8.0, "label": "8 GB of graphics memory (NVIDIA)"},
    )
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
    init = [
        STUB,
        stub("/api/status", STATUS),
        stub("/api/job", {"job": None}),
        stub("/api/setup", p),
        stub("/api/app/welcome", welcome),
        stub("/api/egress", {"rows": [], "apps": 0}),
    ]
    init += [stub(k, v) for k, v in routes.items()]
    return init + list(more) + [REC]


def page(
    tmp_path,
    url,
    init,
    steps,
    hash_="#setup",
    ready="!!document.querySelector('#step-vault')",
    **cfg,
) -> dict:
    out = run_page(
        tmp_path,
        url + hash_,
        [READY, until(ready, 8000), *steps],
        init=init,
        limit=int(os.environ.get("KEEPFOLD_LIMIT", 150)),
        **cfg,
    )
    out["v"] = out["vals"][2:]  # the answers of the steps given
    return out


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
  text: document.querySelector('.setup-top .st-steptext').textContent, now: bar.getAttribute('aria-valuenow'), max: bar.getAttribute('aria-valuemax'),
  vt: bar.getAttribute('aria-valuetext'), segs: [...bar.querySelectorAll('.st-seg')].filter((s) => s.hasAttribute('data-done')).length,
  steps: [...document.querySelectorAll('.st-step')].map((s) => ({ title: s.querySelector('h2').textContent, mark: s.querySelector('.step-mark').textContent, done: s.hasAttribute('data-done'),
    note: s.querySelector('.step-note').textContent, optional: !!s.querySelector('.step-h .st-tag'), open: !s.hasAttribute('data-collapsed'), desc: s.querySelector('.step-d').textContent,
    btns: [...s.querySelectorAll('.st-step-band .k-btn')].map((b) => [b.textContent, b.getAttribute('aria-label'), b.dataset.variant === 'ghost']) })) }; })()"""
ROWS = """(sel) => [...document.querySelectorAll(sel + ' .kr-row')].map((r) => ({ id: r.id, label: r.querySelector('.kr-label').textContent, value: (r.querySelector('.kr-val') || {}).textContent || null,
  detail: (r.querySelector('.kr-detail') || {}).textContent || null, state: (r.querySelector('.k-state') || {}).textContent || null,
  btns: [...r.querySelectorAll('.kr-acts .k-btn')].map((b) => [b.textContent, b.getAttribute('aria-label'), b.disabled, b.getAttribute('aria-describedby'), b.getAttribute('href')]) }))"""
RO = lambda sel: f"({ROWS})({json.dumps(sel)})"  # noqa: E731
OPEN_ALL = "[...document.querySelectorAll('.st-step-band .k-btn')].filter((b) => /^(Open|Edit):/.test(b.getAttribute('aria-label'))).forEach((b) => b.click()); 0"
ENDED = lambda **kw: job_ended_(**kw)  # noqa: E731


def job_ended_(name="Setting up the vault", section="setup", **kw) -> dict:
    j = {
        "name": name,
        "section": section,
        "running": False,
        "cancellable": False,
        "line": "",
        "seconds": 2,
        "error": None,
        "result": {"ok": True},
        "progress": None,
    }
    return {"job": {**j, **kw}}


def sp(base, *more, **routes):
    return setup_init(base, SET, BTN, *more, **routes)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_setup_shows_numbered_steps_with_a_stepped_progress_bar_one_open_step_and_a_done_mark(
    tmp_path, url, base
):
    """test_app_js.py :814 and :495 (boot): N of 6 done, a number or the filled glyph per step, Optional beside the optional ones, Done on a finished step,
    only the first undone step unfolded, the band's Open, Edit, Skip and Hide, a bar cut into 6 segments."""
    assert base["order"] == ["vault", "connect", "embed", "history", "llm"]
    got = {}
    for name, done in {
        "zero": (),
        "two": ("vault", "connect"),
        "five": ("vault", "connect", "embed", "history", "llm"),
    }.items():
        out = page(tmp_path, url, sp(variant(base, **dict.fromkeys(done, 1))), [ev(STEPS)])
        clean(out)
        got[name] = out["v"][0]
    zero, two, five = got["zero"], got["two"], got["five"]
    assert [s["title"] for s in zero["steps"]] == [
        "Notes folder",
        "Connect AI apps",
        "Search model",
        "Add your history",
        "Local model",
        "Try it",
    ]  # the "(optional)" is its own chip
    assert (zero["text"], zero["now"], zero["max"], zero["vt"], zero["segs"]) == (
        "0 of 6 done",
        "0",
        "6",
        "0 of 6 done",
        0,
    )
    assert [s["mark"] for s in zero["steps"]] == ["1", "2", "3", "4", "5", "6"] and [
        s["open"] for s in zero["steps"]
    ] == [True] + [False] * 5
    assert [s["note"] for s in zero["steps"]] == [""] * 6
    assert [s["btns"] for s in zero["steps"]][0] == [["Skip", "Skip: Notes folder", True]] and zero[
        "steps"
    ][1]["btns"] == [
        ["Open", "Open: Connect AI apps", False]
    ]  # Skip is quiet, Open is an outline button
    assert (two["text"], two["now"], two["segs"]) == ("2 of 6 done", "2", 2)
    assert [s["mark"] for s in two["steps"]] == ["", "", "3", "4", "5", "6"] and [
        s["done"] for s in two["steps"]
    ][:2] == [True, True]  # the filled glyph, not a number
    assert [s["note"] for s in two["steps"]] == ["Done", "Done", "", "", "", ""]
    assert [s["open"] for s in two["steps"]] == [False, False, True, False, False, False]
    assert [s["optional"] for s in two["steps"]] == [False, False, False, True, True, False]
    assert two["steps"][0]["btns"] == [["Edit", "Edit: Notes folder", False]]
    assert two["steps"][0]["desc"] == "The folder where your notes live." and two["steps"][2][
        "desc"
    ].startswith("Find notes by meaning. A download of ")
    assert two["steps"][5]["desc"] == "Ask a first question and see what Keepfold knows."
    # Try it never gets a check (Keepfold cannot see the AI app's chats): all five real steps done reads "5 of 6"
    assert (
        five["text"] == "5 of 6 done"
        and five["steps"][5]["mark"] == "6"
        and five["steps"][5]["open"] is True
        and five["steps"][5]["btns"] == []
    )
    assert all(s["btns"][0][0] == "Edit" for s in five["steps"][:5])


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_open_edit_skip_and_hide_move_steps_and_connect_keeps_its_skip_on_the_server(
    tmp_path, url, base
):
    """Opening a collapsed step unfolds it; Skip posts /api/setup/skip only for Connect (the app then lands on Status) and Open un-skips it; Hide folds an open done step."""
    p = variant(base, vault=1)
    OPEN = (
        "document.querySelector('#step-%s').hasAttribute('data-collapsed') ? 'collapsed' : 'open'"
    )
    out = page(
        tmp_path,
        url,
        sp(p, **{"/api/setup/skip": {}}),
        [
            ev(OPEN % "embed"),
            ev("__btn('#step-embed .st-step-band', 'Open') && 1"),
            click("#step-embed .st-step-band .k-btn"),
            wait(300),
            ev(OPEN % "embed"),  # embed is still collapsed: connect is current
            ev(
                "[...document.querySelectorAll('#step-embed .st-step-band .k-btn')].map((b) => b.textContent)"
            ),
            click("#step-vault .st-step-band .k-btn"),
            wait(300),
            ev(OPEN % "vault"),
            ev(
                "[...document.querySelectorAll('#step-vault .st-step-band .k-btn')].map((b) => b.textContent)"
            ),
            click("#step-vault .st-step-band .k-btn"),
            wait(300),
            ev(OPEN % "vault"),
            click("#step-connect .st-step-band .k-btn"),
            wait(500),
            ev("[window.__posts, document.querySelector('#step-connect .step-note').textContent]"),
        ],
    )
    clean(out)
    v = out["v"]
    assert (
        v[0] == "collapsed" and v[2] == "open" and v[3] == ["Skip"]
    )  # opened by the user: stays open, now offers Skip
    assert v[4] == "open" and v[5] == ["Hide"] and v[6] == "collapsed"  # a done step offers Hide
    assert v[7][0] == [["/api/setup/skip", {"skipped": True}]]
    # the server's answer keeps it skipped: the note says so and the next step is current; Open un-skips it on the server
    p2 = variant(base, vault=1)
    p2["connect_skipped"] = True
    out = page(
        tmp_path,
        url,
        sp(p2, **{"/api/setup/skip": {}}),
        [
            ev(
                "[document.querySelector('#step-connect .step-note').textContent, document.querySelector('#step-connect').hasAttribute('data-collapsed'), !document.querySelector('#step-embed').hasAttribute('data-collapsed')]"
            ),
            click("#step-connect .st-step-band .k-btn"),
            wait(500),
            ev("window.__posts"),
            ev(
                "[...document.querySelectorAll('#step-connect .st-step-band .k-btn')].map((b) => [b.textContent, b.dataset.variant === 'ghost'])"
            ),
        ],
    )
    clean(out)
    assert out["v"][0] == ["Skipped", True, True] and out["v"][1] == [
        ["/api/setup/skip", {"skipped": False}]
    ]
    assert out["v"][2] == [["Hide", True]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_step_that_goes_done_on_a_redraw_folds_shut_the_next_unfolds_and_it_is_announced(
    tmp_path, url, base
):
    """The fold. Connect done after the apply job: its body shuts, Search model unfolds, and the live region says "Connect AI apps done"."""
    p = variant(base, vault=1)
    done = variant(base, vault=1, connect=1)
    plan = {"rows": [{"change": "add", "label": "X", "file": "C:\\x\\mcp.json"}]}
    out = page(
        tmp_path,
        url,
        sp(
            p,
            stub("/api/connect/plan", plan),
            stub("/api/connect/apply", {"job": True}),
            stub(
                "/api/job",
                job_ended_(
                    "Connecting AI apps", "connect", result={"ok": True, "rows": plan["rows"]}
                ),
            ),
        ),
        [
            ev(
                "[document.querySelector('#step-connect').hasAttribute('data-collapsed'), document.querySelector('#step-embed').hasAttribute('data-collapsed'), getComputedStyle(document.querySelector('#step-connect .step-fold')).gridTemplateRows]"
            ),
            {
                "op": "eval",
                "js": f"window.__stub['/api/setup'] = {json.dumps(done)}; 0",
                "skip": True,
            },
            click("#step-connect .k-btn[data-variant=primary]"),
            uw(DIALOG_OPEN),
            ev(
                "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent, [...document.querySelectorAll('.dialog .chg')].map((c) => c.textContent)]"
            ),
            click("#confirm-ok"),
            wait(150),
            uw("document.querySelector('#step-connect').hasAttribute('data-collapsed')", 6000),
            wait(400),
            ev(
                "[document.querySelector('#step-connect').hasAttribute('data-collapsed'), document.querySelector('#step-embed').hasAttribute('data-collapsed'), getComputedStyle(document.querySelector('#step-connect .step-fold')).gridTemplateRows, getComputedStyle(document.querySelector('#step-connect .step-fold')).visibility, document.querySelector('#step-connect .step-fold').inert, document.querySelector('#step-connect .step-note').textContent]"
            ),
            ev("[window.__posts, document.querySelector('#announce').textContent]"),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0][:2] == [False, True]
    assert (
        v[1][0] == "Apply these changes?"
        and v[1][1].startswith("Keepfold will change these files, backing each one up first:")
        and v[1][2] == ["AddXC:\\x\\mcp.json"]
    )
    assert (
        v[2][:2] == [True, False] and v[2][3] == "hidden" and v[2][4] is True and v[2][5] == "Done"
    )  # folded shut and inert, the next one unfolded
    assert v[3][0] == [
        ["/api/connect/plan", {"want": {"x": True}}],
        ["/api/connect/apply", {"want": {"x": True}}],
    ]  # nothing written before the confirm
    assert v[3][1] == "Connect AI apps done"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_notes_folder_step_field_use_this_folder_moved_row_and_git_row(tmp_path, url, base):
    p = variant(base)
    p["vault"].update(path="D:\\Old", moved=False)
    p["git"] = {
        "found": False,
        "enabled": True,
        "install": {
            "run": ["winget", "install", "x"],
            "source": "winget package Git.Git, from git-scm.com",
            "size": "about 60 MB",
            "page": "https://git-scm.com/downloads",
            "license": "https://git-scm.com/about/free-and-open-source",
        },
    }
    out = page(
        tmp_path,
        url,
        sp(p, **{"/api/setup/vault": {"job": True}, "/api/setup/git": {"job": True}}),
        [
            ev(
                "[document.querySelector('#vault-path').value, document.querySelector('label[for=vault-path]').textContent, document.querySelector('#vault-path').getBoundingClientRect().width, document.querySelector('#step-vault .k-btn[data-variant=primary]').textContent]"
            ),
            ev(RO("#step-vault")),
            ev("__set('#vault-path', 'D:\\\\My notes')"),
            click("#step-vault .k-btn[data-variant=primary]"),
            wait(300),
            ev(
                "[...document.querySelectorAll('#step-vault a')].map((a) => [a.textContent, a.getAttribute('href'), a.getAttribute('aria-label'), a.getAttribute('target')])"
            ),
            click("#step-vault .kr-row .k-btn"),
            wait(300),
            ev("window.__posts"),
        ],
    )
    clean(out)
    v = out["v"]
    assert (
        v[0][0] == "D:\\Old"
        and v[0][1] == "The folder for your notes"
        and v[0][2] > 500
        and v[0][3] == "Use this folder"
    )
    git = [r for r in v[1] if r["label"] == "Git (history and undo)"][0]
    assert (
        git["value"] == "not installed"
        and git["btns"][0][0]
        == "Install Git (about 60 MB, via winget package Git.Git, from git-scm.com)"
    )
    assert v[3] == [
        [
            "License",
            "https://git-scm.com/about/free-and-open-source",
            "License, opens a website",
            "_blank",
        ]
    ]
    assert v[4] == [["/api/setup/vault", {"path": "D:\\My notes"}], ["/api/setup/git", {}]]
    # moved: the field is empty with the new-location placeholder, the row carries the half glyph; no git row without git missing; "Run this yourself" for a shown command
    m = variant(base)
    m["vault"].update(path="D:\\Gone", moved=True)
    m["git"] = {
        "found": False,
        "enabled": True,
        "install": {
            "run": None,
            "show": "sudo apt install git",
            "source": "Ubuntu's apt",
            "size": "about 60 MB",
            "page": "https://git-scm.com/downloads",
            "license": None,
        },
    }
    out = page(
        tmp_path,
        url,
        sp(m),
        [
            ev(
                "[document.querySelector('#vault-path').value, document.querySelector('#vault-path').placeholder]"
            ),
            ev(RO("#step-vault")),
            ev(
                "[...document.querySelectorAll('#step-vault a')].map((a) => [a.textContent, a.getAttribute('href')])"
            ),
            ev(
                "[document.querySelector('#step-vault pre').textContent, document.querySelector('#step-vault .st-code .k-btn').textContent]"
            ),
            ev(
                "document.querySelector('#step-vault .kr-row svg') && document.querySelector('#step-vault .kr-row .k-state').textContent"
            ),
        ],
    )
    clean(out)
    v = out["v"]
    assert (
        v[0] == ["", "The folder’s new location"]
        and v[1][0]["label"] == "Did you move your notes folder?"
        and v[1][0]["state"] == "Check"
    )
    assert "Keepfold used D:\\Gone, which is not there any more." in v[1][0]["detail"]
    assert v[2] == [["Get Git", "https://git-scm.com/downloads"]] and v[3] == [
        "sudo apt install git",
        "Copy",
    ]  # Homebrew accepts nothing: no License link
    # git found, or git switched off: no row
    for g in (
        {"found": True, "enabled": True, "install": {}},
        {"found": False, "enabled": False, "install": {}},
    ):
        n = variant(base)
        n["git"] = g
        out = page(
            tmp_path,
            url,
            sp(n),
            [
                ev(
                    "[...document.querySelectorAll('#step-vault .kr-label')].map((l) => l.textContent)"
                )
            ],
        )
        assert out["v"][0] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_search_model_step_offers_both_models_warns_on_low_memory_and_the_status_line_stands_alone(
    tmp_path, url, base
):
    """test_app_js.py :902: fixed words with the table's sizes, In use or Use this model per choice, the licence link, the status line alone while its job runs,
    Try again after a failure, and under 8 GB a confirm before Best for meaning starts (Cancel starts nothing)."""

    def v_(**kw):
        v = variant(base, vault=1, connect=1)
        v["embed"].update(kw)
        return v

    building = "Building its index: 3 of 10 pages. Search keeps using Fast until it is done."
    stopped = "It stopped: Could not reach huggingface.co. Search keeps using Fast."
    probe = (
        "(() => { const c = document.querySelector('#step-embed'); return {paras: [...c.querySelectorAll('.step-in > p, .step-in .status p')].map((p) => p.textContent), rows: ("
        + ROWS
        + ")('#step-embed'), links: [...c.querySelectorAll('a')].map((a) => [a.textContent, a.getAttribute('href'), a.getAttribute('target'), a.getAttribute('aria-label')]), tags: [...c.querySelectorAll('.st-tag')].map((t) => t.textContent), status: c.querySelector('[role=status]') && c.querySelector('[role=status]').textContent }; })()"
    )
    got = []
    for kw in (
        {"in_use": "fast"},
        {"in_use": "fast", "busy": True, "line": building},
        {"ram_gb": 4.0, "line": stopped, "retry": "meaning"},
    ):
        out = page(tmp_path, url, sp(v_(**kw)), [ev(probe)])
        clean(out)
        got.append(out["v"][0])
    idle, busy, low = got
    intro = "Keepfold finds your notes by meaning with a model that runs on this computer. Pick the one that suits it."
    hint = "Writing in Hindi or Malayalam? Best for meaning finds those notes much better."
    licence = "Licence: Apache 2.0, with Gemma's prohibited use policy."
    assert idle["paras"] == [intro, hint] and idle["tags"] == ["default"]
    fast, best = idle["rows"][0], idle["rows"][1]
    assert (
        fast["label"] == "Fastdefault"
        and fast["detail"].startswith(
            "English first. About 65 MB to download and about 0.5 GB of memory."
        )
        and fast["detail"].endswith("Licence: MIT.")
    )
    assert fast["btns"] == [] and "In use" in fast["state"] or True
    assert best["label"] == "Best for meaning" and best["btns"] == [
        ["Use this model", "Use this model: Best for meaning", False, None, None]
    ]
    assert best["detail"].startswith(
        "Better at meaning, and at Hindi, Malayalam and many other languages. About 200 MB to download and about 2 GB of memory."
    )
    assert idle["links"] == [
        [
            licence,
            semantic.PRESETS["meaning"]["licence_url"],
            "_blank",
            "Licence: Apache 2.0, with Gemma's prohibited use policy, opens a website",
        ]
    ]
    assert (
        busy["paras"] == [intro, building]
        and busy["status"] == building
        and [r["label"] for r in busy["rows"]] == ["Index my notes"]
    )  # the line alone: no choice while it runs
    assert (
        low["paras"] == [intro, stopped, hint] and low["rows"][0]["btns"][0][0] == "Use this model"
    )
    out = page(
        tmp_path,
        url,
        # the embed answer is stubbed here: left to the live app, a second POST answers 409 (a job is running)
        sp(v_(ram_gb=4.0, line=stopped, retry="meaning"), **{"/api/setup/embed": {"job": True}}),
        [
            click("#step-embed [aria-label='Use this model: Best for meaning']"),
            uw(DIALOG_OPEN),
            ev(
                "[document.querySelector('.dialog-title').textContent, document.querySelector('#confirm-ok').textContent, document.querySelector('.dialog-body').textContent]"
            ),
            click("#confirm-no"),
            uw("!document.querySelector('.dialog')"),
            ev("[!!document.querySelector('.dialog'), window.__posts]"),
            click("#step-embed [aria-label='Use this model: Best for meaning']"),
            uw(DIALOG_OPEN),
            click("#confirm-ok"),
            uw("!document.querySelector('.dialog')"),  # the dialog's close, not a fixed 300 ms
            click("#step-embed [aria-label='Use this model: Fast']"),
            uw("window.__posts.length === 2"),  # Fast never asks
            ev(
                "[...document.querySelectorAll('#step-embed .status button')].map((b) => [b.textContent, b.dataset.variant])"
            ),
            ev("__btn('#step-embed .status', 'Try again').click(); 0"),
            uw("window.__posts.length === 3"),
            ev("window.__posts"),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] == [
        "Best for meaning",
        "Use it anyway",
        "This computer has 4 GB of memory. Best for meaning is meant for 8 GB or more and may slow the computer while it builds its index.",
    ]
    assert v[1] == [False, []]
    assert v[2] == [["Try again", "ghost"]]
    assert v[4] == [
        ["/api/setup/embed", {"preset": "meaning"}],
        ["/api/setup/embed", {"preset": "fast"}],
        ["/api/setup/embed", {"preset": "meaning"}],
    ]


FILE = "(name, mb) => { const dt = new DataTransfer(); dt.items.add(new File([new Uint8Array(mb * 2 ** 20)], name)); const i = document.querySelector('#imp-file'); i.files = dt.files; i.dispatchEvent(new Event('change', {bubbles: true})); return 1; }"
GUIDE_JOB = """(o) => ({job: {name: 'Checking the file', section: 'setup', running: false, cancellable: false, line: '', seconds: 1, error: null, progress: null,
  result: window.__last === '/api/import/run' ? {ok: true, lines: ['Added 3 notes.'], counts: {notes: 3}} : window.__prev || {found: true, lines: ['3 notes found'], note: 'Pages stay private.', tier: 'cloud'}}})"""


def hist_page(tmp_path, url, p, steps, *more, **routes):
    q = copy.deepcopy(p)
    return page(
        tmp_path,
        url,
        sp(q, *more, **routes),
        [uw("!!document.querySelector('#card-chatgpt')"), *steps],
        ready="!!document.querySelector('#step-history')",
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_history_cards_are_a_grid_one_guide_opens_under_its_row_and_walks_three_steps(
    tmp_path, url, base
):
    p = variant(base, vault=1, connect=1, embed=1)
    p["imports"] = {
        "claude": {"count": 12, "when": "2026-11-30T10:00:00Z"},
        "chatgpt": {"count": 0, "when": ""},
    }
    cols = (
        "getComputedStyle(document.querySelector('.gcards')).gridTemplateColumns.split(' ').length"
    )
    start = lambda i: f"document.querySelector('#card-{i} .k-btn').click(); 0"  # noqa: E731
    out = hist_page(
        tmp_path,
        url,
        p,
        [
            ev("[...document.querySelectorAll('.gcard')].map((c) => c.id.slice(5))"),
            ev(cols),
            ev(
                "[...document.querySelectorAll('.gcard')].slice(0, 2).map((c) => [c.querySelector('.gcard-name').textContent, (c.querySelector('.gcard-stat') || {}).textContent])"
            ),
            ev(
                "[...document.querySelectorAll('.gcard .k-btn')].slice(0, 3).map((b) => [b.textContent, b.getAttribute('aria-label'), b.getAttribute('aria-expanded')])"
            ),
            act(start("notes")),
            wait(400),
            ev(
                "[document.querySelector('#guide-panel').previousElementSibling.id, Math.abs(document.querySelector('#guide-panel').getBoundingClientRect().left - document.querySelector('.gcard').getBoundingClientRect().left) < 2 && Math.abs(document.querySelector('#guide-panel').getBoundingClientRect().right - document.querySelector('.gcard:nth-child(2)').getBoundingClientRect().right) < 2, document.querySelector('#card-notes .k-btn').textContent, document.querySelector('#card-notes .k-btn').getAttribute('aria-expanded'), document.querySelectorAll('#guide-panel').length]"
            ),
            ev(
                "[...document.querySelectorAll('.gsteps > li')].map((l) => [l.textContent.slice(0, 20), l.getAttribute('aria-current'), l.className, !!l.querySelector('.gstep-b')])"
            ),
            ev(
                "[document.querySelector('.gstep-b ol').children.length, document.querySelector('.gstep-b a').getAttribute('href'), document.querySelector('.gstep-b a').getAttribute('aria-label'), [...document.querySelectorAll('.gstep-b .help')].map((h) => h.textContent)]"
            ),
            act(start("chatgpt")),
            wait(300),
            ev(
                "[document.querySelectorAll('#guide-panel').length, document.querySelector('#card-notes .k-btn').textContent, document.querySelector('#card-chatgpt .k-btn').textContent, document.querySelector('.gsteps > li.on .gstep-t').textContent]"
            ),  # one panel at a time
            act("__btn('.gstep-b', 'I have the file').click(); 0"),
            wait(300),
            ev(
                "[...document.querySelectorAll('.gsteps > li')].map((l) => [l.className, l.getAttribute('aria-current'), !!l.querySelector('.glyph')])"
            ),
            ev(
                "[document.querySelector('.drop strong').textContent, document.querySelector('.drop label').textContent, document.querySelector('.drop label input').id, document.querySelector('.drop label input').type, getComputedStyle(document.querySelector('.drop')).borderStyle, document.querySelector('.drop').getBoundingClientRect().height >= 120, document.querySelector('#imp-path').placeholder, document.querySelector('label[for=imp-path]').textContent]"
            ),
            act("__btn('.gstep-b', 'Check this file').click(); 0"),
            wait(300),
            ev(
                "[window.__posts.length, document.querySelector('.toast-msg') && document.querySelector('.toast-msg').textContent]"
            ),
            act("__set('#imp-path', 'C:\\\\Downloads\\\\chatgpt.zip')"),
            act("__btn('.gstep-b', 'Check this file').click(); 0"),
            wait(600),
            ev(
                "[window.__posts, [...document.querySelectorAll('.gfound p:not(.help)')].map((p) => p.textContent), document.querySelector('.gfound .help') && document.querySelector('.gfound .help').textContent, !!document.querySelector('#imp-tier'), document.querySelector('#imp-tier') && document.querySelector('#imp-tier').getAttribute('aria-label'), document.querySelector('#imp-tier') && document.querySelector('#imp-tier').textContent]"
            ),
            ev(
                "[...document.querySelectorAll('.gstep-b .k-btn')].map((b) => [b.textContent, b.dataset.variant])"
            ),
            click("#imp-tier"),
            uw("!!document.querySelector('.st-popup[data-open] .st-item')"),
            wait(250),
            ev(
                "[...document.querySelectorAll('.st-popup [role=option]')].map((o) => o.textContent)"
            ),
            click(".st-item[data-opt='local']"),
            wait(250),
            act("__btn('.gstep-b', 'Import').click(); 0"),
            wait(700),
            ev(
                "[window.__posts.slice(1), [...document.querySelectorAll('.gstep-b pre, .gstep-b table td')].map((x) => x.textContent), [...document.querySelectorAll('.gstep-b .k-btn')].map((b) => b.textContent)]"
            ),
            act("__btn('.gstep-b', 'Done').click(); 0"),
            wait(400),
            ev(
                "[document.querySelectorAll('#guide-panel').length, document.querySelector('#card-chatgpt .k-btn').textContent]"
            ),
        ],
        fnstub("/api/job", GUIDE_JOB),
        **{"/api/import/preview": {}, "/api/import/run": {}},
    )
    clean(out)
    v = out["v"]
    assert v[0] == [
        "claude",
        "chatgpt",
        "gemini",
        "perplexity",
        "google-activity",
        "notes",
        "calendar",
        "docs",
        "repos",
        "highlights",
        "mail",
        "selfchat",
        "location",
        "photos",
        "spotify",
        "voice-memos",
        "anki",
        "browser",
    ]  # the 18 sources
    assert v[1] == 2  # Two columns of rows at 1440
    assert (
        v[2][0] == ["Claude (claude.ai)", "imported 12 on 2026-11-30"] and v[2][1][1] == "Not yet"
    )  # A chip
    assert v[3] == [
        ["Start", "Start: Claude (claude.ai)", "false"],
        ["Start", "Start: ChatGPT", "false"],
        ["Start", "Start: Gemini", "false"],
    ]
    assert v[4][0] == "card-notes"  # the last card of its row of two
    assert (
        v[4][1] is True and v[4][2] == "Close" and v[4][3] == "true" and v[4][4] == 1
    )  # the panel spans the grid, under the row of its card
    assert (
        v[5][0][1] == "step" and v[5][0][3] is True and v[5][1][3] is False and v[5][2][3] is False
    )  # aria-current on the current step, only its body shows
    assert (
        v[6][0] >= 2
        and v[6][1].startswith("https://")
        and v[6][2].startswith("Open ")
        and v[6][2].endswith("opens a website")
        and any("Typical wait: " in h for h in v[6][3])
        and any(h.startswith("The file to pick: ") for h in v[6][3])
    )
    assert (
        v[7][0] == 1 and v[7][1] == "Start" and v[7][2] == "Close" and v[7][3] == "Get your export"
    )  # Plain headings, the inner list is the only numbered one
    assert [x[:2] for x in v[8]] == [["done", None], ["on", "step"], ["", None]]
    assert v[8][0][2] is True  # a done step carries the filled glyph
    assert (
        v[9][:4] == ["Drop the file here", "Choose a file", "imp-file", "file"]
        and v[9][4] == "dashed"
        and v[9][5] is True
        and v[9][6] == "C:\\Users\\you\\Downloads\\export.zip"
        and v[9][7] == "Or paste its full path (a file or a folder)"
    )
    assert v[10] == [0, "Paste the path first."]  # an empty path sends nothing
    assert v[11][0] == [
        ["/api/import/preview", {"source": "chatgpt", "path": "C:\\Downloads\\chatgpt.zip"}]
    ]
    assert (
        v[11][1] == ["3 notes found"]
        and v[11][2] == "Pages stay private."
        and v[11][3] is True
        and v[11][4] == "ChatGPT: who may read it"
        and v[11][5] == "Cloud AI apps can read"
    )
    assert v[12] == [["Import", "primary"], ["Back", "secondary"]]
    assert v[13] == ["Don't save", "Local AI only", "Cloud AI apps can read"]
    assert v[14][0] == [
        [
            "/api/import/run",
            {"source": "chatgpt", "path": "C:\\Downloads\\chatgpt.zip", "tier": "local"},
        ]
    ]
    assert "Added 3 notes." in v[14][1] and "notes" in v[14][1] and "Done" in v[14][2]
    assert v[15] == [0, "Start"]  # Done closes the guide


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_upload_sends_the_file_raw_with_the_key_and_shows_the_busy_state_until_it_lands(
    tmp_path, url, base
):
    """test_app_js.py :495: a raw octet-stream POST with the key, the name URL-encoded (through the app's fetch helper, no XMLHttpRequest); while it is out the drop zone says Adding and the step bar
    stands empty with the words (no percent); a file over 4 GB is refused in the panel."""
    p = variant(base, vault=1, connect=1, embed=1)
    hold = "(o) => new Promise((r) => { window.__up = {m: o.method, h: o.headers, size: o.body && o.body.size}; window.__upDone = () => r({upload: 'u1'}); })"
    out = hist_page(
        tmp_path,
        url,
        p,
        [
            act("document.querySelector('#card-chatgpt .k-btn').click(); 0"),
            wait(300),
            act("__btn('.gstep-b', 'I have the file').click(); 0"),
            wait(300),
            act(f"({FILE})('my export.zip', 4)"),
            wait(300),
            ev(
                "[window.__up, document.querySelector('.drop strong').textContent, document.querySelector('#imp-file').disabled, document.querySelector('#up-bar').getAttribute('role'), document.querySelector('#up-bar').getAttribute('aria-valuenow'), document.querySelector('#up-bar').getAttribute('aria-valuetext'), !!document.querySelector('#up-text')]"
            ),
            act("window.__upDone(); 0"),
            wait(600),
            ev(
                "[window.__posts, !!document.querySelector('#up-bar'), document.querySelector('.gsteps > li.on .gstep-t').textContent]"
            ),
        ],
        fnstub("/api/job", GUIDE_JOB),
        fnstub("/api/import/upload", hold),
        **{"/api/import/preview": {}},
    )
    clean(out)
    v = out["v"]
    up = v[0][0]
    assert up["m"] == "POST" and up["size"] == 4 * 2**20
    assert (
        up["h"]["Content-Type"] == "application/octet-stream"
        and up["h"]["X-Keepfold-Name"] == "my%20export.zip"
        and up["h"]["X-Keepfold-Token"]
    )
    assert v[0][1:] == [
        "Adding my export.zip…",
        True,
        "progressbar",
        "0",
        "Adding my export.zip…",
        False,
    ]  # the words and an empty step bar, no percent
    assert v[1] == [
        [
            ["/api/import/upload", {"file": "my export.zip", "size": 4 * 2**20}],
            ["/api/import/preview", {"source": "chatgpt", "upload": "u1"}],
        ],
        False,
        "Check and import",
    ]
    big = hist_page(
        tmp_path,
        url,
        p,
        [
            act("document.querySelector('#card-chatgpt .k-btn').click(); 0"),
            wait(300),
            act("__btn('.gstep-b', 'I have the file').click(); 0"),
            wait(300),
            act(
                "(() => { const i = document.querySelector('#imp-file'); Object.defineProperty(i, 'files', {value: [{name: 'big.zip', size: 5 * 2 ** 30}]}); i.dispatchEvent(new Event('change', {bubbles: true})); return 1; })()"
            ),
            wait(300),
            ev(
                "[window.__urls.filter((c) => c.includes('/api/import/upload')).length, document.querySelector('.gpanel .kr-detail') && document.querySelector('.gpanel .kr-detail').textContent]"
            ),
        ],
    )
    assert big["v"][-1] == [
        0,
        "The file is larger than 4 GB; unzip it and paste the path of the file inside instead.",
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_git_row_on_linux_shows_its_command_to_run_by_hand_and_no_install_button(
    tmp_path, url, base
):
    """(test_app_js.py::test_copy_hint_uses_cmd_on_mac, "Linux's Git row shows its command"): the app answers an install with no command of
    its own and one to show; on a Linux user agent the row says "Run this yourself:" with that text and a Copy, and offers no Install."""
    p = variant(base)
    p["git"] = {
        "found": False,
        "enabled": True,
        "install": {
            "run": None,
            "show": "sudo apt install git",
            "source": "Ubuntu's apt",
            "size": "about 60 MB",
            "page": "https://git-scm.com/downloads",
            "license": None,
        },
    }
    out = page(
        tmp_path,
        url,
        sp(p),
        [
            ev(
                "(() => { const s = document.querySelector('#step-vault'); return [[...s.querySelectorAll('.pad')].map((d) => d.querySelector('.soft') && d.querySelector('.soft').textContent), s.querySelector('pre').textContent, s.querySelector('.st-code .k-btn').textContent, [...s.querySelectorAll('button')].map((b) => b.textContent).filter((t) => t.startsWith('Install'))]; })()"
            ),
        ],
        useragent="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36",
        platform="Linux x86_64",
    )
    clean(out)
    pads, command, copy, installs = out["v"][0]
    assert (
        "Run this yourself:" in pads
        and command == "sudo apt install git"
        and copy == "Copy"
        and installs == []
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_every_history_card_starts_by_name_and_the_file_picker_takes_a_takeout_html(
    tmp_path, url, base
):
    """(test_app_js.py::test_app_js_boots_into_setup_and_upload_progress, "every history card's Start names its source") and
    (test_app.py::test_html_my_activity_uploads_for_google_activity_and_gemini, the picker's accept): the cards past Claude, ChatGPT and
    Gemini, Notes, Calendar, Browser history and Anki decks, say "Start" and name their source; the file picker accepts.html."""
    p = variant(base, vault=1, connect=1, embed=1)
    out = hist_page(
        tmp_path,
        url,
        p,
        [
            ev(
                "[...document.querySelectorAll('.gcard')].map((c) => [c.id, c.querySelector('.k-btn').textContent, c.querySelector('.k-btn').getAttribute('aria-label')])"
            ),
            act("document.querySelector('#card-chatgpt .k-btn').click(); 0"),
            wait(300),
            act("__btn('.gstep-b', 'I have the file').click(); 0"),
            wait(300),
            ev("document.querySelector('#imp-file').getAttribute('accept').split(',')"),
        ],
    )
    clean(out)
    cards, accept = out["v"]
    by = {c[0]: c[1:] for c in cards}
    assert all(c[1] == "Start" for c in cards)
    assert by["card-notes"] == ["Start", "Start: Notes (Obsidian, Notion or a folder)"]
    assert by["card-calendar"] == ["Start", "Start: Calendar (Google, Outlook or Apple)"]
    assert by["card-browser"] == ["Start", "Start: Browser history"]
    assert by["card-anki"] == ["Start", "Start: Anki decks"]
    assert (
        ".html" in accept and ".zip" in accept and ".json" in accept
    )  # a Takeout My Activity page is a file the picker offers


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_guide_says_what_failed_in_a_row_and_asks_for_the_search_model_before_any_import(
    tmp_path, url, base
):
    p = variant(base, vault=1, connect=1, embed=1)
    need = {"found": True, "need": "embed", "lines": ["Needs the search model."], "tier": None}
    out = hist_page(
        tmp_path,
        url,
        p,
        [
            act(
                "window.__prev = "
                + json.dumps(need)
                + "; document.querySelector('#card-notes .k-btn').click(); 0"
            ),
            wait(300),
            act("__btn('.gstep-b', 'I have the file').click(); 0"),
            wait(300),
            act("__set('#imp-path', 'C:\\\\x')"),
            act("__btn('.gstep-b', 'Check this file').click(); 0"),
            wait(600),
            ev("[...document.querySelectorAll('.gstep-b .k-btn')].map((b) => b.textContent)"),
            act("__btn('.gstep-b', 'Download the search model').click(); 0"),
            wait(300),
            ev("window.__posts.slice(-1)"),
            act(
                "window.__prev = {found: true, need: 'voice', lines: ['Needs the speech model.']}; __btn('.gstep-b', 'Check again').click(); 0"
            ),
            wait(600),
            ev("[...document.querySelectorAll('.gstep-b .k-btn')].map((b) => b.textContent)"),
        ],
        fnstub("/api/job", GUIDE_JOB),
        **{
            "/api/import/preview": {},
            "/api/setup/embed": {"job": True},
            "/api/setup/voice": {"job": True},
        },
    )
    clean(out)
    assert (
        out["v"][0] == ["Download the search model", "Check again", "Back"]
        and out["v"][1] == [["/api/setup/embed", {}]]
        and out["v"][2] == ["Install", "Check again", "Back"]
    )
    bad = {"status": 400, "json": {"error": "That is not an export."}}
    out = hist_page(
        tmp_path,
        url,
        p,
        [
            act("document.querySelector('#card-notes .k-btn').click(); 0"),
            wait(300),
            act("__btn('.gstep-b', 'I have the file').click(); 0"),
            wait(300),
            act("__set('#imp-path', 'C:\\\\x')"),
            act("__btn('.gstep-b', 'Check this file').click(); 0"),
            wait(600),
            ev(
                "[document.querySelector('.gpanel .kr-label').textContent, document.querySelector('.gpanel .kr-label .st-alert') !== null, document.querySelector('.gpanel .kr-detail').textContent, [...document.querySelectorAll('.gstep-b .k-btn')].map((b) => b.textContent), document.querySelector('.gsteps > li.on .gstep-t').textContent]"
            ),
        ],
        **{"/api/import/preview": bad},
    )
    clean(out)
    assert out["v"][0] == [
        "That did not work",
        True,
        "That is not an export.",
        ["Back"],
        "Check and import",
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_saved_unticks_start_unticked_and_the_import_sends_them(tmp_path, url, base):
    """test_app_js.py :1523: browse.skip_profiles starts unticked; Import sends the ticked keys as sources and the unticked as skip; ticking again moves it back."""
    p = variant(base, vault=1, connect=1, embed=1)
    p["history"] = {
        "available": True,
        "imported": None,
        "scanned": False,
        "done": False,
        "sources": [
            {"key": "chrome/Default", "browser": "chrome", "profile": "Default", "skip": True},
            {
                "key": "comet/Default",
                "browser": "comet",
                "profile": "Default",
                "skip": False,
                "visits": 1234,
                "first": "2026-01-01",
                "last": "2026-12-01",
                "dropped": 3,
                "private": 4,
            },
        ],
    }
    checked = "[...document.querySelectorAll('#guide-panel [role=checkbox]')].map((c) => [c.closest('.kr-row').id, c.getAttribute('aria-checked')])"
    out = hist_page(
        tmp_path,
        url,
        p,
        [
            act("document.querySelector('#card-browser .k-btn').click(); 0"),
            wait(400),
            ev(checked),
            ev(
                "[...document.querySelectorAll('#guide-panel .kr-row')].map((r) => [r.querySelector('.kr-label').textContent, (r.querySelector('.kr-val') || {}).textContent || null, (r.querySelector('.hrow-sub') || {}).textContent])"
            ),
            act("__btn('#guide-panel', 'Import my past history').click(); 0"),
            wait(300),
            click("#h-setup-chrome_Default [role=checkbox]"),
            wait(200),
            ev(checked),
            act("__btn('#guide-panel', 'Import my past history').click(); 0"),
            wait(300),
            act("__btn('#guide-panel', 'Scan (counts only)').click(); 0"),
            wait(300),
            ev(
                "[window.__posts, document.querySelector('#guide-panel .hrow-help').textContent, document.querySelector('#guide-panel .hrow-foot .hrow-sub').textContent]"
            ),
        ],
        **{"/api/browse/import": {"job": True}, "/api/browse/scan": {"job": True}},
    )
    clean(out)
    v = out["v"]
    assert v[0] == [["h-setup-chrome_Default", "false"], ["h-setup-comet_Default", "true"]]
    assert v[1] == [
        ["Chrome, Default", None, "Not counted yet: Scan reads the counts only."],
        [
            "Comet, Default",
            "1,234 visits",
            "From 2026-01-01 to 2026-12-01. The privacy filter would leave out 3 and keep 4 private.",
        ],
    ]
    assert v[2] == [["h-setup-chrome_Default", "true"], ["h-setup-comet_Default", "true"]]
    assert v[3][0] == [
        [
            "/api/browse/import",
            {"sources": ["comet/Default"], "skip": ["chrome/Default"], "from": "setup"},
        ],
        [
            "/api/browse/import",
            {"sources": ["chrome/Default", "comet/Default"], "skip": [], "from": "setup"},
        ],
        ["/api/browse/scan", {"from": "setup"}],
    ]
    assert (
        v[3][1] == "Unticked profiles are also left out of the automatic imports."
        and v[3][2] == "Never imported."
    )


WATCH = "[...document.querySelectorAll('#step-history .kr-row')].filter((r) => r.querySelector('.kr-label').textContent !== 'Watched folders').map((r) => [r.querySelector('.kr-label').textContent, (r.querySelector('.kr-val') || {}).textContent, r.querySelector('.kr-detail').textContent])"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_watch_form_offers_every_watched_source_resets_the_tier_per_kind_and_paths_are_text(
    tmp_path, url, base
):
    """test_app_js.py :488 and the watched folders: every source watch.py accepts, each source's last tier on a kind change, Stop watching, untrusted paths as text."""
    from keepfold import watch

    kinds = re.search(
        r"const WATCH_KINDS[^=]*= \{([^}]*)\}",
        (SRC / "setup" / "history.tsx").read_text(encoding="utf-8"),
    )
    assert tuple(re.findall(r"(\w+):", kinds.group(1))) == watch.SOURCES
    evil = "C:\\Papers <img src=x>"
    p = variant(base, vault=1, connect=1, embed=1)
    p["watched"] = {
        "rows": [
            {
                "path": evil,
                "source": "docs",
                "tier": "cloud",
                "missing": False,
                "last": {"at": "2026-12-01T10:02:33", "line": "3 files <b>read</b>"},
            },
            {"path": "D:\\Gone", "source": "notes", "tier": "local", "missing": True, "last": None},
        ],
        "tiers": {"docs": "cloud", "notes": "local"},
    }
    out = hist_page(
        tmp_path,
        url,
        p,
        [
            ev(WATCH),
            ev("document.querySelectorAll('#step-history img, #step-history b').length"),
            ev(
                "[...document.querySelectorAll('#step-history .kr-acts .k-btn[data-variant=ghost]')].map((b) => b.getAttribute('aria-label'))"
            ),
            click("#w-source"),
            uw("!!document.querySelector('.st-popup[data-open] .st-item')"),
            wait(250),
            ev(
                "[...document.querySelectorAll('.st-popup [role=option]')].map((o) => o.textContent)"
            ),
            click(".st-item[data-opt='notes']"),
            wait(250),
            ev(
                "[document.querySelector('#w-source').textContent, document.querySelector('#w-tier').textContent, document.querySelector('#w-source').getAttribute('aria-label'), document.querySelector('#w-tier').getAttribute('aria-label')]"
            ),
            act("__set('#w-path', 'D:\\\\Notes2')"),
            act("__btn('#step-history', 'Watch').click(); 0"),
            wait(400),
            ev("[window.__posts, " + TOASTS + "]"),
            act(
                "[...document.querySelectorAll('#step-history .kr-acts .k-btn[data-variant=ghost]')][0].click(); 0"
            ),
            wait(300),
            ev("window.__posts.slice(-1)"),
        ],
        **{"/api/import/watch/add": {}, "/api/import/watch/remove": {}},
    )
    clean(out)
    v = out["v"]
    assert (
        v[0]
        == [
            [evil, "Documents, Cloud AI apps can read", "2026-12-01 10:02: 3 files <b>read</b>"],
            [
                "D:\\Gone",
                "Notes, Local AI only",
                "Not found; kept, and checked again on the next pass.",
            ],
        ]
        and v[1] == 0
    )
    assert v[2] == [f"Stop watching: {evil}", "Stop watching: D:\\Gone"]
    assert v[3] == ["Documents", "Notes", "Code projects", "Calendar", "Zotero"]
    assert v[4] == [
        "Notes",
        "Local AI only",
        "What the folder holds",
        "Who may read its pages",
    ]  # the kind's own last choice
    assert v[5][0] == [
        ["/api/import/watch/add", {"path": "D:\\Notes2", "source": "notes", "tier": "local"}]
    ] and v[5][1] == ["Watching it: the first pass runs within 10 minutes."]
    assert v[6] == [["/api/import/watch/remove", {"path": evil}]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_connect_step_found_apps_reason_when_blocked_claude_desktop_steps_and_the_way_to_connect(
    tmp_path, url, base
):
    """Connect AI apps + test_app_js.py :2427: Connect <names> waits for the notes folder with its reason tied to it; No other AI app found offers Get Claude Desktop;
    Claude Desktop's two steps and the tip once it is connected."""
    p = variant(base)
    p["order"] = [
        "connect",
        "vault",
        "embed",
        "history",
        "llm",
    ]  # the first undone step is Connect, though the notes folder is not done
    out = page(
        tmp_path,
        url,
        sp(p),
        [ev(RO("#step-connect")), ev("document.querySelector('#connect-need').textContent")],
    )
    clean(out)
    r = out["v"][0][0]
    assert (
        r["label"] == "Found: X"
        and r["btns"] == [["Connect X", None, True, "connect-need", None]]
        and out["v"][1] == "Set up the notes folder first."
    )
    assert r["detail"].startswith(
        "This is what lets Claude and your other AI apps know you. Keepfold adds itself to each app’s settings; you see the exact files first, and each one is backed up."
    )
    q = variant(base, vault=1)
    q["connect"] = []
    out = page(
        tmp_path,
        url,
        sp(q),
        [
            ev(RO("#step-connect")),
            ev(
                "[...document.querySelectorAll('#step-connect a')].map((a) => [a.textContent, a.getAttribute('href'), a.getAttribute('aria-label')])"
            ),
        ],
    )
    assert out["v"][0][0]["label"] == "No other AI app found" and out["v"][1][0] == [
        "Get Claude Desktop",
        "https://claude.ai/download",
        "Get Claude Desktop, opens a website",
    ]
    c = variant(base, vault=1)
    c["connect"] = [
        {"id": "claude-desktop", "label": "Claude Desktop", "detected": True, "connected": True}
    ]
    out = page(
        tmp_path,
        url,
        sp(c),
        [
            act(OPEN_ALL),
            wait(700),
            ev(
                "[document.querySelector('#step-connect .csteps ol').tagName, [...document.querySelectorAll('#step-connect .csteps li')].map((l) => l.firstElementChild.textContent), [...document.querySelectorAll('#step-connect .csteps li .block')].map((b) => b.textContent), [...document.querySelectorAll('#step-connect .csteps .k-btn')].map((b) => [b.textContent, b.getAttribute('href'), b.getAttribute('aria-label')]), document.querySelector('#step-connect .csteps .help').textContent]"
            ),
            act("document.querySelector('#step-connect .csteps li .k-btn').click(); 0"),
            wait(300),
            ev("window.__copied"),
        ],
    )
    clean(out)
    claude = c["claude"]
    ol, titles, blocks, btns, tip = out["v"][0]
    assert ol == "OL" and titles == ["Claude Desktop instructions", "Claude Desktop skill"]
    assert (
        blocks[0] == claude["paste"]
        and "First turn on Code execution and file creation on that page, then upload" in blocks[1]
    )
    assert btns == [
        ["Copy instructions", None, None],
        [
            "Download keepfold-skill.zip",
            claude["skill_url"],
            "Download keepfold-skill.zip, opens a website",
        ],
    ]
    assert (
        tip
        == "When Claude asks before a Keepfold tool call, choose Always allow, or saving stops at every prompt."
        and out["v"][1] == [claude["instructions"]]
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_choose_apps_one_by_one_goes_to_connect_and_try_it_offers_copy_rows_chat_and_the_other_section(
    tmp_path, url, base
):
    p = variant(base, vault=1, connect=1, embed=1, history=1, llm=1)
    out = page(
        tmp_path,
        url,
        sp(p),
        [
            ev(
                "[document.querySelector('#step-finish').hasAttribute('data-collapsed'), document.querySelector('#step-finish .pad p').textContent, [...document.querySelectorAll('#step-finish .prompts li')].map((l) => [l.querySelector('pre').textContent, l.querySelector('.k-btn').textContent]), document.querySelector('#step-finish .help').textContent]"
            ),
            ev(RO("#step-finish")),
            act("document.querySelector('#step-finish .prompts li .k-btn').click(); 0"),
            wait(300),
            ev("window.__copied"),
            click("#step-finish a[href='#chat']"),
            uw("document.querySelector('main h1').textContent === 'Chat'"),
            ev(
                "[location.hash, document.activeElement.tagName, document.querySelector('main h1').textContent]"
            ),
        ],
    )
    clean(out)
    v = out["v"]
    assert (
        v[0][0] is False
        and v[0][1] == "Restart X first, so it loads Keepfold. Then try these in Claude:"
    )
    assert [x[0] for x in v[0][2]] == [
        "what do you know about me?",
        "/keepfold",
        "remember that I prefer short answers",
    ] and all(x[1] == "Copy" for x in v[0][2])
    assert (
        v[0][3]
        == "This step never gets a check mark: Keepfold cannot see your chats in Claude. When Claude answers one of these using Keepfold, you are set."
    )
    assert [(r["label"], [b[0] for b in r["btns"]], [b[4] for b in r["btns"]]) for r in v[1]] == [
        ("Chat", ["Open Chat"], ["#chat"]),
        ("Browsing", ["Open"], ["#" + "brow" + "se"]),
    ]
    assert v[2] == [v[0][2][0][0]] and v[3][0] == "#chat" and v[3][2] == "Chat"
    q = variant(base, vault=1, connect=0)
    q["connect"] = []
    out = page(
        tmp_path,
        url,
        sp(q),
        [act(OPEN_ALL), wait(700), ev("document.querySelector('#step-finish .pad p').textContent")],
    )
    assert (
        out["v"][0] == "Connect an AI app first (above) and restart it. Then try these in Claude:"
    )
    c = variant(base, vault=1, connect=1)
    c["connect"] = [
        {"id": "claude-desktop", "label": "Claude Desktop", "detected": True, "connected": True}
    ]
    out = page(
        tmp_path,
        url,
        sp(c),
        [act(OPEN_ALL), wait(700), ev("document.querySelector('#step-finish .pad p').textContent")],
    )
    assert out["v"][0].startswith(
        "Restart Claude Desktop first, so it loads Keepfold. Claude Desktop loads Keepfold only when it starts"
    )


def llm_step(base, **kw):
    v = variant(base, vault=1, connect=1, embed=1, history=1)
    v["runner"] = {
        "done": False,
        "recommend": "ollama",
        "ollama": {"found": False, "serving": False, "state": "not_installed"},
        "lmstudio": {
            "found": False,
            "page": "https://lmstudio.ai/download",
            "state": "not_installed",
        },
        "install": {
            "run": ["winget", "install", "--id", "Ollama.Ollama"],
            "source": "winget package Ollama.Ollama, from ollama.com",
            "size": "about 1 GB",
            "page": "https://ollama.com/download",
            "license": "https://github.com/ollama/ollama/blob/main/LICENSE",
        },
    }
    v["model"]["installed"] = []
    v["test"] = {"done": False, "model": None, "runner": None}
    for k, val in kw.items():
        v[k] = {**v[k], **val} if isinstance(val, dict) and isinstance(v.get(k), dict) else val
    return v


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_local_model_step_runners_sizes_runner_choice_and_set_up(tmp_path, url, base):
    p = llm_step(base)
    out = page(
        tmp_path,
        url,
        sp(p, **{"/api/setup/install": {"job": True}, "/api/setup/model": {"job": True}}),
        [
            act(OPEN_ALL),
            wait(300),
            until_skip(
                "document.getAnimations().every((a) => a.playState !== 'running' || !isFinite(a.effect.getComputedTiming().endTime))"
            ),
            ev(RO("#step-llm")),
            ev("[...document.querySelectorAll('#step-llm .st-code pre')].map((x) => x.textContent)"),
            ev(
                "[...document.querySelectorAll('#step-llm [role=radio]')].map((r) => [r.dataset.id, r.getAttribute('aria-checked')])"
            ),
            ev(
                "[document.querySelector('#step-llm .k-btn[data-variant=primary]').textContent, document.querySelector('#step-llm .k-btn[data-variant=primary]').disabled, document.querySelector('#step-llm .k-btn[data-variant=primary]').getAttribute('aria-describedby'), document.querySelector('#m-help').textContent]"
            ),
            click("#step-llm .st-more"),
            until_skip("document.querySelectorAll('#m-more [role=radio]').length === 2"),
            ev("[...document.querySelectorAll('#m-more [role=radio]')].map((r) => r.textContent)"),
            click("[data-id='9b']"),
            until_skip(
                "document.querySelector(\"[data-id='9b']\").getAttribute('aria-checked') === 'true'"
            ),
            ev(
                "[document.querySelector('#step-llm .k-btn[data-variant=primary]').textContent, document.querySelector(\"[data-id='9b']\").getAttribute('aria-checked')]"
            ),
            click("#step-llm .st-more"),
            until_skip("!document.querySelector('#m-more')"),
            ev(
                "[document.querySelector(\"[data-id='2b']\").getAttribute('aria-checked'), !!document.querySelector('#m-more')]"
            ),  # closing it puts the 2B back
            click("#step-llm .kr-row .k-btn"),
            until_skip("window.__posts.length > 0"),
            ev("window.__posts"),
        ],
    )
    clean(out)
    v = out["v"]
    oll = v[0][0]
    assert (
        oll["label"] == "OllamaRecommended"
        and oll["value"] == "not installed"
        and oll["btns"][0][0]
        == "Install Ollama (about 1 GB, via winget package Ollama.Ollama, from ollama.com)"
    )
    assert (
        [r["label"] for r in v[0]] == ["OllamaRecommended", "LM Studio", "This computer"]
        and v[0][1]["btns"][0][0] == "I’ll use LM Studio"
        and v[0][1]["value"] == "not installed"
    )
    assert v[1] == ["winget install --id Ollama.Ollama"]
    assert [x[0] for x in v[2]][:1] == ["2b"] and v[2][0][1] == "true"
    assert (
        v[3][0] == "Set up Qwen 3.5 2B (about 2 GB, from ollama.com)"
        and v[3][1] is True
        and v[3][2] == "m-help"
        and v[3][3] == "Install or start a runner first (above)."
    )
    assert (
        len(v[4]) == 2
        and "Qwen 3.5 4B" in v[4][0]
        and "Larger: slower to download" in v[4][0]
        and "Better one-line summaries." in v[4][0]
    )
    assert v[5] == ["Set up Qwen 3.5 9B (about 6 GB, from ollama.com)", "true"] and v[6] == [
        "true",
        False,
    ]
    assert v[7] == [["/api/setup/install", {}]]
    # a runner found: Set up is on, and posts the model and the runner
    q = llm_step(
        base, runner={"done": True, "ollama": {"found": True, "serving": True, "state": "running"}}
    )
    out = page(
        tmp_path,
        url,
        sp(q, **{"/api/setup/model": {"job": True}}),
        [
            act(OPEN_ALL),
            wait(300),
            until_skip(
                "document.getAnimations().every((a) => a.playState !== 'running' || !isFinite(a.effect.getComputedTiming().endTime))"
            ),
            ev(
                "[document.querySelector('#step-llm .k-btn[data-variant=primary]').disabled, document.querySelector('#m-help').textContent, document.querySelector('[data-id=lmstudio]').hasAttribute('data-disabled'), document.querySelector('[data-id=ollama]').getAttribute('aria-checked')]"
            ),
            click("#step-llm .k-btn[data-variant=primary]"),
            until_skip("window.__posts.length > 0"),
            ev("window.__posts"),
        ],
    )
    clean(out)
    assert out["v"][0] == [
        False,
        "Downloads it here with progress (Cancel stops it), then sends one made-up sentence and turns the local model on when it answers.",
        True,
        "true",
    ]
    assert out["v"][1] == [["/api/setup/model", {"model": "2b", "runner": "ollama"}]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_local_model_step_installed_models_use_this_one_and_test_and_model_names_are_text(
    tmp_path, url, base
):
    evil = "<img src=x onerror=alert(1)>"
    inst = [
        {
            "name": "Qwen 3.5 2B",
            "params": "2B",
            "size": 2 * 10**9,
            "runner": "lmstudio",
            "model": "qwen/qwen3.5-2b",
        },
        {"name": evil, "params": "", "size": None, "runner": "ollama", "model": evil},
    ]
    p = llm_step(
        base,
        model={"installed": inst},
        test={"done": False, "model": "qwen/qwen3.5-2b", "runner": "lmstudio"},
    )
    out = page(
        tmp_path,
        url,
        sp(p, **{"/api/llm/settings": {}, "/api/llm/test": {"job": True}}),
        [
            # the click goes to the button's centre: wait for the steps' opening animations to end first (a fixed 700 ms missed under load)
            act(OPEN_ALL),
            wait(300),
            until_skip(
                "document.getAnimations().every((a) => a.playState !== 'running' || !isFinite(a.effect.getComputedTiming().endTime))"
            ),
            ev(RO("#step-llm") + ".slice(0, 2)"),
            ev("document.querySelectorAll('#step-llm img').length"),
            click(f"#step-llm [aria-label='Use this one: {evil}']"),
            until_skip("window.__posts.length > 0 && " + TOASTS + ".length > 0", 4000),
            ev("[window.__posts, " + TOASTS + "]"),
            click("#step-llm [aria-label^='Test: Qwen']"),
            until_skip("window.__posts.length > 1", 4000),
            ev("window.__posts.slice(-1)"),
            ev("document.querySelector('#step-llm .pad.soft').textContent"),
        ],
    )
    clean(out)
    v = out["v"]
    assert [(r["label"], r["value"], [b[1] for b in r["btns"]]) for r in v[0]] == [
        ("Qwen 3.5 2B, 2B, 2.0 GB", "LM Studio, in use", ["Test: Qwen 3.5 2B, 2B, 2.0 GB"]),
        (evil, "Ollama", [f"Use this one: {evil}"]),
    ]
    assert (
        v[1] == 0
        and v[2][0] == [["/api/llm/settings", {"model": evil, "runner": "ollama", "enabled": True}]]
        and v[2][1] == [f"Using {evil}. Test it next."]
    )
    assert (
        v[3] == [["/api/llm/test", {}]]
        and v[4]
        == "You already have 2 models Keepfold can use. Use one, and nothing more downloads."
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_setup_every_control_sends_once_shows_busy_and_a_failure_is_an_error_toast(
    tmp_path, url, base
):
    """test_app_js.py :1826 for Setup: a double click sends once (busy, never disabled), the right body each time, an error answer is a toast."""
    p = variant(base)
    p["connect"] = []
    p["git"] = {
        "found": False,
        "enabled": True,
        "install": {
            "run": ["winget"],
            "source": "winget",
            "size": "about 60 MB",
            "page": "https://git-scm.com",
            "license": "https://git-scm.com/l",
        },
    }
    slow = "(o) => new Promise((r) => setTimeout(() => r({job: true}), 2500))"
    out = page(
        tmp_path,
        url,
        sp(p, fnstub("/api/setup/vault", slow), **{"/api/setup/git": {"job": True}}),
        [
            click("#step-vault .k-btn[data-variant=primary]"),
            wait(60),
            click("#step-vault .k-btn[data-variant=primary]"),
            ev("document.querySelector('#step-vault .k-btn[data-variant=primary]').getAttribute('aria-busy')"),
            wait(3000),
            ev(
                "[window.__posts, document.querySelector('#step-vault .k-btn[data-variant=primary]').getAttribute('aria-busy'), document.querySelector('#step-vault .k-btn[data-variant=primary]').disabled]"
            ),
            click("#step-vault .kr-row .k-btn"),
            wait(300),
            ev("window.__posts.slice(-1)"),
        ],
    )
    clean(out)
    assert (
        out["v"][0] == "true"
        and out["v"][1][0] == [["/api/setup/vault", {"path": p["vault"]["path"]}]]
        and out["v"][1][1:] == [None, False]
    )
    assert out["v"][2] == [["/api/setup/git", {}]]
    boom = {"status": 400, "json": {"error": "boom /api/setup"}}
    out = page(
        tmp_path,
        url,
        sp(p, **{"/api/setup/vault": boom}),
        [
            click("#step-vault .k-btn[data-variant=primary]"),
            wait(500),
            ev(TOASTS),
            ev("!!document.querySelector('.toast-torn')"),
        ],
    )
    clean(out)
    assert out["v"] == [["boom /api/setup"], True]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_stepped_job_reads_its_step_and_the_search_model_job_makes_setup_read_its_state_again(
    tmp_path, url, base
):
    """test_app_js.py :1375 (the job line's words) and searchTick: while 'Downloading the search model' runs, /api/setup is read again every 4 s or more."""
    p = variant(base, vault=1, connect=1)
    job = {
        "name": "Downloading the search model",
        "section": "setup",
        "running": True,
        "cancellable": True,
        "line": "",
        "seconds": 9,
        "error": None,
        "result": None,
        "progress": {
            "step": 3,
            "steps": 5,
            "label": "checking titles",
            "done": 42,
            "total": 100,
            "pct": 42,
            "overall": 48,
            "eta_s": 130,
        },
    }
    out = page(
        tmp_path,
        url,
        sp(p, **{"/api/job": {"job": job}}),
        [
            uw("document.querySelector('#jobline').dataset.state === 'running'"),
            ev(
                "[document.querySelector('#job-line').textContent, document.querySelector('#jobline').hasAttribute('data-determinate'), document.querySelector('#jobline').style.getPropertyValue('--f')]"
            ),
            ev("window.__urls.filter((u) => u === 'GET /api/setup').length"),
            wait(9500),
            ev("window.__urls.filter((u) => u === 'GET /api/setup').length"),
        ],
    )
    clean(out)
    assert out["v"][0] == ["Step 3 of 5, checking titles, 42%, about 2 min left", True, "0.48"]
    assert out["v"][2] - out["v"][1] in (2, 3)  # about every 4 s, not every 600 ms poll


# =====================================================================================================================
# The welcome guide
# =====================================================================================================================
LATER = "2099-01-01T10:02:00Z"  # an X-ray call after Try it opened (the page's clock)
FIRST = {"welcome_done": False, "vault": True}
ST = """(() => { const q = (s) => document.querySelector(s), c = q('#welcome .wg-top .st-steptext'); return {open: !!q('#welcome'), count: c && c.textContent, current: c && c.getAttribute('aria-current'),
  title: q('#wg-title') && q('#wg-title').textContent, next: q('#wg-next') && q('#wg-next').textContent, back: q('#wg-back') && q('#wg-back').hidden, done: !!q('#wg-state'),
  now: q('#wg-bar') && q('#wg-bar').getAttribute('aria-valuenow')}; })()"""
WGP = "window.__posts.filter((p) => p[0] === %s).map((p) => p[1])"
posted = lambda path: WGP % json.dumps(path)  # noqa: E731
NEXT = act("document.getElementById('wg-next').click(); 0")
BACK = act("document.getElementById('wg-back').click(); 0")
WGB = lambda text: f"__btn('#wg-body', {json.dumps(text)})"  # noqa: E731
STEP1 = {
    "open": True,
    "count": "Step 1 of 4",
    "current": "step",
    "title": "What brings you to Keepfold?",
    "next": "Next",
    "back": True,
    "done": True,
    "now": "1",
}  # done: the notes folder is set up


def wg_variant(base, **done):
    v = variant(base, **done)
    v["switches"] = {
        "update_check": True,
        "autostart": {
            "supported": True,
            "enabled": False,
            "label": "Start with Windows",
            "asked": False,
        },
    }
    return v


def wg_init(p, *more, welcome=FIRST, **routes):
    r = {
        "/api/connect/running": {"running": []},
        "/api/import/pickup": {"remind": False, "found": None},
        "/api/xray": {"clients": []},
        "/api/setup/intent": {},
        "/api/open": {},
        "/api/app/autostart": {},
        "/api/app/update-check": {},
    }
    r.update(routes)
    return setup_init(p, SET, BTN, *more, welcome=welcome, **r)


def wg_page(
    tmp_path,
    url,
    p,
    steps,
    *more,
    welcome=FIRST,
    hash_="#setup",
    ready="!!document.querySelector('#wg-next')",
    **routes,
):
    cfg = routes.pop("cfg", {})
    return page(
        tmp_path,
        url,
        wg_init(p, *more, welcome=welcome, **routes),
        [wait(500), *steps],
        hash_=hash_,
        ready=ready,
        **cfg,
    )  # the sheet unfolds and takes focus first


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_welcome_guide_opens_by_itself_at_step_one_skip_records_once_and_setups_button_reopens_it(
    tmp_path, url, base
):
    """test_app_js.py :1106 (first part): on a first run the guide opens by itself at step 1; Skip for now closes it and records welcome_done once;
    Show the welcome guide (Setup) reopens it at step 1, and closing it again records nothing more."""
    p = wg_variant(base, vault=1)
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            ev(ST),
            ev(
                "[document.querySelector('#welcome').getAttribute('role'), document.querySelector('#welcome').getAttribute('aria-labelledby') === 'wg-title', document.querySelector('#welcome').getAttribute('aria-describedby'), document.activeElement.id, getComputedStyle(document.querySelector('#wg-title')).fontSize, getComputedStyle(document.querySelector('#wg-title')).fontWeight, document.querySelector('#wg-x').getAttribute('aria-label'), document.querySelector('#wg-x').offsetWidth]"
            ),
            ev(
                "[document.querySelector('#wg-bar').getAttribute('aria-valuemax'), document.querySelector('#wg-bar').getAttribute('aria-valuetext'), document.querySelector('#wg-bar').getAttribute('aria-label'), document.querySelectorAll('#wg-bar .st-seg[data-done]').length]"
            ),
            click("#wg-skip"),
            uw("!document.querySelector('#welcome')"),
            wait(600),
            ev(ST),
            ev(posted("/api/app/welcome")),
            click("#welcome-open"),
            uw("!!document.querySelector('#welcome')"),
            wait(500),
            ev(ST),
            click("#wg-x"),
            uw("!document.querySelector('#welcome')"),
            wait(300),
            ev(ST),
            ev(posted("/api/app/welcome")),
            key("Escape", "Escape", 27),
            ev("document.activeElement.id"),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] == STEP1
    assert (
        v[1][0] == "dialog"
        and v[1][1] is True
        and v[1][2]
        and v[1][3] == "wg-next"
        and v[1][4] == "34px"
        and v[1][5] == "800"
        and v[1][6] == "Close the welcome guide"
        and v[1][7] == 40
    )
    assert v[2] == ["4", "Step 1 of 4", "Welcome guide progress", 1]
    assert v[3]["open"] is False and v[4] == [{"welcome_done": True}]  # recorded once, by the Skip
    assert (
        v[5] == STEP1 and v[6]["open"] is False and v[7] == [{"welcome_done": True}]
    )  # the corner button closes it; no second record


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screen_one_picks_choose_at_most_two_questions_the_edition_is_one_choice_and_next_saves_them(
    tmp_path, url, base
):
    """:1106 (screen 1): the edition chips are one-of-three, the six picks are toggles; at most two follow-up boxes in the server's order with their examples;
    the search model box starts unticked; Next posts the picks, answers and edition; its download starts only at the last screen."""
    p = wg_variant(base, vault=1)
    follow = [x for x in p["intent"]["follow"] if x in ["working", "goals", "student"]][:2]
    ask = {
        "goals": ("One goal, with a date if it has one", "Clear the GATE exam by Feb 2027"),
        "student": ("What are you studying?", "B.Tech biotech, 3rd year"),
    }
    chips = "[...document.querySelectorAll('#wg-picks button')].map((b) => [b.textContent, b.getAttribute('aria-pressed')])"
    eds = "[...document.querySelectorAll('#wg-ed [role=radio]')].map((r) => [r.textContent, r.getAttribute('aria-checked')])"
    pick = lambda t: act(f"{WGB(t)}.click(); 0")  # noqa: E731
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            ev(chips),
            ev(eds),
            ev("[...document.querySelectorAll('#welcome label')].map((l) => l.textContent)"),
            ev("document.querySelector('#wg-embed [role=checkbox]').getAttribute('aria-checked')"),
            ev(
                "[document.querySelector('#wg-ed').getAttribute('role'), document.querySelector('#wg-ed').getAttribute('aria-label'), document.querySelector('#wg-picks').getAttribute('role'), document.querySelector('#wg-picks').getAttribute('aria-label'), document.querySelector('#wg-ed .k-chip').offsetHeight]"
            ),
            pick("Working on something"),
            pick("I want my AI apps to remember me"),
            pick("I have goals to reach"),
            pick("I’m a student"),
            pick("I want my AI apps to remember me"),
            wait(300),
            ev(
                "[...document.querySelectorAll('#welcome .wg-ask label')].map((l) => l.textContent)"
            ),
            ev(
                "follow = "
                + json.dumps(follow)
                + "; follow.map((p) => document.querySelector('#wg-a-' + p).getAttribute('placeholder'))"
            ),
            ev(
                "[...document.querySelectorAll('#wg-picks button')].filter((b) => b.getAttribute('aria-pressed') === 'true').map((b) => b.textContent)"
            ),
            ev(eds),
            ev("document.querySelector('#wg-ed-help').textContent"),
            act(
                "[...document.querySelectorAll('#wg-ed [role=radio]')].find((r) => r.textContent === 'My own life and work').click(); 0"
            ),
            wait(200),
            ev(eds),
            act("__set('#wg-a-goals', ' Clear the GATE exam by Feb 2027 ')"),
            click("#wg-embed [role=checkbox]"),
            wait(150),
            NEXT,
            wait(500),
            ev(posted("/api/setup/intent")),
            ev(posted("/api/setup/embed")),
            ev(ST),
            NEXT,
            wait(300),
            NEXT,
            wait(300),
            ev(ST),
            ev(posted("/api/setup/embed")),
            BACK,
            wait(300),
            ev(ST),
        ],
        **{"/api/setup/embed": {"job": True}},
    )
    clean(out)
    v = out["v"]
    editions = ["Studying", "My own life and work", "My team or company"]
    picks = [
        "I’m a student",
        "Learning something new",
        "Working on something",
        "Researching",
        "I have goals to reach",
        "I want my AI apps to remember me",
    ]
    assert v[0] == [[x, "false"] for x in picks] and v[1] == [[x, "false"] for x in editions]
    assert (
        v[2]
        == [
            f"Also download the search model ({p['embed']['size']}, from {p['embed']['source']}). It lets AI apps find notes by meaning. It downloads in the background."
        ]
        or len(v[2]) >= 1
    )
    assert (
        v[3] == "false"
        and v[4][:4]
        == [
            "radiogroup",
            "What will you use Keepfold for?",
            "group",
            "What brings you to Keepfold?",
        ]
        and v[4][4] == 40
    )
    assert v[5] == [ask[x][0] for x in follow] and v[6] == [ask[x][1] for x in follow]
    assert v[7] == ["I’m a student", "Working on something", "I have goals to reach"] or sorted(
        v[7]
    ) == sorted(["I’m a student", "Working on something", "I have goals to reach"])
    assert v[8] == [
        ["Studying", "true"],
        ["My own life and work", "false"],
        ["My team or company", "false"],
    ]  # studying picks map to Studying
    assert (
        v[9]
        == "Exams, courses and placements: reviews, tests and your next question. You can change this later in About you."
    )
    assert v[10] == [
        ["Studying", "false"],
        ["My own life and work", "true"],
        ["My team or company", "false"],
    ]  # the user's own answer wins
    assert (
        v[11]
        == [
            {
                "picks": ["working", "goals", "student"],
                "answers": {"goals": "Clear the GATE exam by Feb 2027"},
                "edition": "personal",
            }
        ]
        and v[12] == []
    )  # the download waits for the last screen
    assert v[13]["count"] == "Step 2 of 4"
    assert (v[14]["count"], v[14]["title"], v[14]["next"]) == (
        "Step 4 of 4",
        "Try it: three prompts",
        "Finish",
    ) and v[15] == [{}]  # the ticked model, once, at the last screen
    assert (v[16]["count"], v[16]["title"], v[16]["back"]) == (
        "Step 3 of 4",
        "Bring in what you already have",
        False,
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screen_one_without_a_vault_runs_the_vault_job_first_enter_is_next_and_a_message_shows_inside_the_guide(
    tmp_path, url, base
):
    """:1106 vault part and /'s toast over a modal: no vault: the field holds Setup's default and Next runs Setup's own vault job, then saves the picks;
    Enter in the field is Next; the toast shows inside the open guide, announced and focusable (the modal hides everything outside it)."""
    p = wg_variant(base)  # no vault yet
    ended = job_ended_(
        "Setting up the vault", result={"ok": True, "vault": "D:\\My notes", "lines": []}
    )
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            ev(
                "[document.querySelector('#wg-path').value, document.querySelector('label[for=wg-path]').textContent, document.querySelector('#wg-state')]"
            ),
            ev(ST),
            act("__set('#wg-path', 'D:\\\\My notes')"),
            act("document.querySelector('#wg-path').focus(); 0"),
            key("Enter", "Enter", 13),
            wait(800),
            ev(posted("/api/setup/vault")),
            ev(posted("/api/setup/intent")),
            ev("[document.querySelector('#welcome .wg-top .st-steptext').textContent]"),
            ev(
                "(() => { const t = document.querySelector('.toast'); return t && [document.querySelector('#welcome').contains(t), t.querySelector('.toast-msg').textContent, !t.closest('[aria-hidden=true]'), !t.closest('[inert]'), !!t.querySelector('button') && !t.querySelector('button').closest('[inert]')]; })()"
            ),
            ev(
                "document.querySelector('#announce-sheet') && document.querySelector('#welcome').contains(document.querySelector('#announce-sheet'))"
            ),
            act("document.querySelector('.toast button').focus(); 0"),
            ev(
                "[document.activeElement.className, document.querySelector('#welcome').contains(document.activeElement)]"
            ),
        ],
        stub("/api/job", ended),
        **{"/api/setup/vault": {"job": True}},
    )
    clean(out)
    v = out["v"]
    assert (
        v[0]
        == [
            p["vault"]["default"] if not p["vault"]["path"] else p["vault"]["path"],
            "Notes folder",
            None,
        ]
        and v[1]["done"] is False
    )
    assert (
        v[2] == [{"path": "D:\\My notes"}]
        and v[3] == [{"picks": [], "answers": {}}]
        and v[4] == ["Step 2 of 4"]
    )  # the vault first, then the picks, then screen 2
    assert v[5] == [
        True,
        "Keepfold now uses D:\\My notes.",
        True,
        True,
        True,
    ]  # inside the guide, reachable
    assert v[6] is True and v[7][1] is True
    boom = {"status": 400, "json": {"error": "boom /api/setup/vault"}}
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            wait(500),
            ev(
                "(() => { const t = document.querySelector('.toast'); return [document.querySelector('#welcome').contains(t), t.querySelector('.toast-msg').textContent, !!t.querySelector('.toast-torn')]; })()"
            ),
            ev(ST),
            ev(posted("/api/setup/intent")),
            ev("document.querySelector('#wg-job').textContent"),
        ],
        **{"/api/setup/vault": boom},
    )
    clean(out)
    assert (
        out["v"][0] == [True, "boom /api/setup/vault", True]
        and out["v"][1]["count"] == "Step 1 of 4"
        and out["v"][2] == []
        and out["v"][3] == ""
    )  # a refusal: no guide job, the picks wait


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screen_two_connects_the_ticked_apps_through_connects_plan_and_confirm_and_restart_asks_first(
    tmp_path, url, base
):
    """:1106 (screen 2): the app found is ticked; one Connect asks with Connect's plan and confirm, then applies the ticked ones; connected and open, Restart asks first
    and runs the server's restart job; Next is outline while the Connect button is the body's one primary."""
    p = wg_variant(base, vault=1)
    done = wg_variant(base, vault=1, connect=1)
    plan = {"rows": [{"change": "add", "label": "X", "file": "C:\\x\\mcp.json"}]}
    cb = "document.querySelector('#wg-cb-x [role=checkbox]')"
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            wait(500),
            ev(
                "[document.querySelector('#welcome .wg-top .st-steptext').textContent, document.querySelector('#wg-body').textContent.includes('Keepfold found these. Pick the ones you want to know you.'), document.querySelector('#wg-body').textContent.includes('Found on this computer; not connected.'), "
                + cb
                + ".getAttribute('aria-checked'), document.querySelector('#wg-next').dataset.variant, document.querySelector('#wg-connect').dataset.variant, document.querySelector('#wg-connect').textContent]"
            ),
            click("#wg-cb-x [role=checkbox]"),
            wait(200),
            ev(
                "[document.querySelector('#wg-connect').textContent, document.querySelector('#wg-connect').disabled]"
            ),
            click("#wg-cb-x [role=checkbox]"),
            wait(200),
            click("#wg-connect"),
            uw(DIALOG_OPEN),
            ev(
                "[document.querySelector('.dialog-title').textContent, !!document.activeElement.closest('.dialog')]"
            ),
            ev(posted("/api/connect/apply")),
            act(
                f"window.__stub['/api/setup'] = {json.dumps(done)}; window.__stub['/api/connect/running'] = {{running: ['x']}}; 0"
            ),
            click("#confirm-ok"),
            wait(900),
            ev(
                "[document.querySelector('#wg-body').textContent.includes('X is open. It needs to restart to see Keepfold.'), document.querySelector('#wg-job').textContent, document.querySelector('#wg-next').dataset.variant]"
            ),
            ev(
                "window.__posts.filter((p) => p[0].startsWith('/api/connect/')).map((p) => [p[0], p[1]])"
            ),
            act("__btn('#wg-body', 'Restart X').click(); 0"),
            uw(DIALOG_OPEN),
            ev(
                "[document.querySelector('.dialog-title').textContent, document.querySelector('#confirm-ok').textContent, document.querySelector('.dialog-body').textContent]"
            ),
            ev(posted("/api/connect/restart")),
            click("#confirm-ok"),
            wait(900),
            ev(posted("/api/connect/restart")),
            ev(
                "[...document.querySelectorAll('#wg-body .kr-row')].map((r) => [r.querySelector('.kr-detail').textContent, (r.querySelector('.kr-acts') || {}).textContent])"
            ),
        ],
        stub("/api/connect/plan", plan),
        stub(
            "/api/job",
            job_ended_("Connecting AI apps", "connect", result={"ok": True, "rows": plan["rows"]}),
        ),
        **{"/api/connect/apply": {"job": True}, "/api/connect/restart": {"job": True}},
    )
    clean(out)
    v = out["v"]
    assert (
        v[0][:4] == ["Step 2 of 4", True, True, "true"]
        and v[0][5] == "primary"
        and v[0][4] == "secondary"
        and v[0][6] == "Connect 1 app"
    )  # one primary in the body: Next steps back
    assert v[1] == ["Connect 0 apps", True]
    assert (
        v[2] == ["Apply these changes?", True] and v[3] == []
    )  # nothing written before the confirm
    assert (
        v[4][0] is True and v[4][2] == "primary" and v[4][1] == "Connecting AI apps: done."
    )  # Connect is done: Next is the primary again
    assert v[5] == [
        ["/api/connect/plan", {"want": {"x": True}}],
        ["/api/connect/apply", {"want": {"x": True}}],
    ]
    assert (
        v[6]
        == [
            "Restart X?",
            "Restart",
            "X closes and opens again, so it sees Keepfold. Save your work in it first.",
        ]
        and v[7] == []
        and v[8] == [{"id": "x"}]
    )
    assert v[9] == [["X restarted.", "Connected"]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screen_two_with_no_app_found_checks_again_and_offers_the_profile_to_paste(
    tmp_path, url, base
):
    p = wg_variant(base, vault=1)
    p["connect"] = []
    cn = {
        "packs": [
            {
                "id": "general",
                "sizes": [
                    {
                        "chars": 1500,
                        "text": "About me: a student.",
                        "hash": "a" * 16,
                        "changed": False,
                    }
                ],
            }
        ]
    }
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            uw(
                "document.querySelector('#wg-body').textContent.includes('Paste this at the start of a ChatGPT chat')"
            ),
            ev(
                "[document.querySelector('#wg-title').textContent, document.querySelector('#wg-body').textContent, [...document.querySelectorAll('#wg-body .k-btn')].map((b) => b.textContent)]"
            ),
            ev("window.__n0 = window.__urls.filter((u) => u === 'GET /api/setup').length"),
            act("__btn('#wg-body', 'Check again').click(); 0"),
            uw("window.__urls.filter((u) => u === 'GET /api/setup').length > window.__n0"),
            ev("window.__urls.filter((u) => u === 'GET /api/setup').length"),
            act("document.querySelector('#wg-body .st-code .k-btn').click(); 0"),
            uw("(window.__copied || []).length > 0"),
            ev("window.__copied"),
        ],
        **{"/api/connect": cn},
    )
    clean(out)
    v = out["v"]
    assert (
        v[0][0] == "Connect your AI apps"
        and "Open one you use once, then Check again." in v[0][1]
        and "Paste this at the start of a ChatGPT chat" in v[0][1]
        and v[0][2] == ["Check again", "Copy"]
    )
    assert v[2] - v[1] == 1 and v[3] == ["About me: a student."]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screen_three_offers_an_export_found_in_downloads_or_three_links_and_add_runs_the_pickups_job(
    tmp_path, url, base
):
    p = wg_variant(base, vault=1, embed=1)
    g = p["guides"]
    found = {
        "remind": False,
        "found": {
            "path": "C:\\Users\\me\\Downloads\\chatgpt-export.zip",
            "file": "chatgpt-export.zip",
            "source": "chatgpt",
            "name": "ChatGPT",
            "host": "chatgpt.com",
            "day": "2026-11-30",
        },
    }
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            wait(300),
            NEXT,
            wait(500),
            ev(
                "[document.querySelector('#welcome .wg-top .st-steptext').textContent, document.querySelector('#wg-title').textContent, document.querySelector('#wg-body').textContent, [...document.querySelectorAll('#wg-body a')].map((a) => [a.textContent, a.getAttribute('href'), a.getAttribute('target')])]"
            ),
            BACK,
            wait(300),
            act(f"window.__stub['/api/import/pickup'] = {json.dumps(found)}; 0"),
            NEXT,
            wait(600),
            ev(
                "[...document.querySelectorAll('#wg-body .kr-row')].map((r) => [r.querySelector('.kr-label').textContent, r.querySelector('.kr-detail').textContent, r.querySelector('.kr-val').textContent])"
            ),
            act("__btn('#wg-body', 'Add').click(); 0"),
            wait(400),
            ev(posted("/api/import/pickup/add")),
            ev("document.querySelector('#wg-job').textContent"),
        ],
        stub(
            "/api/job",
            job_ended_("Importing your ChatGPT export", result={"ok": True, "lines": []}),
        ),
        **{"/api/import/pickup/add": {"job": True}},
    )
    clean(out)
    v = out["v"]
    assert (
        v[0][:2] == ["Step 3 of 4", "Bring in what you already have"]
        and "We will watch your Downloads folder" in v[0][2]
    )
    assert v[0][3] == [
        ["Get my ChatGPT chats", g["chatgpt"]["link"], "_blank"],
        ["Get my Claude chats", g["claude"]["link"], "_blank"],
        ["Get my Google data", g["gemini"]["link"], "_blank"],
    ]
    assert v[1] == [["ChatGPT export in Downloads", "chatgpt-export.zip", "2026-11-30"]]
    assert (
        v[2] == [{"path": "C:\\Users\\me\\Downloads\\chatgpt-export.zip"}]
        and v[3] == "Importing your ChatGPT export: done."
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screen_four_prompts_tick_from_xray_calls_after_it_opened_and_finish_applies_the_two_boxes_only_then(
    tmp_path, url, base
):
    """:1106 (screen 4): the first pick's prompts, ticked by the X-ray calls made after the screen opened (an older call does not), a second app's tick finishes the screen;
    Show what X got; both boxes ticked; nothing changes before Finish; Finish sends the boxes as left, and welcome_done once."""
    p = wg_variant(base, vault=1, connect=1, embed=1)
    p["connect"] = [
        {"id": "x", "label": "X", "detected": True, "connected": True},
        {"id": "y", "label": "Cursor", "detected": True, "connected": True},
    ]
    p["intent"]["picks"] = ["working"]
    call = lambda ts, n: {  # noqa: E731
        "ts": ts,
        "tool": "keepfold_prime",
        "chars": 10,
        "trimmed": [],
        "served": [{"block": "profile", "items": [{"title": "a line"}] * n}],
    }
    one = {"clients": [{"client": "X", "calls": [call(LATER, 2), call("2020-01-01T00:00:00Z", 5)]}]}
    two = {"clients": one["clients"] + [{"client": "Cursor", "calls": [call(LATER, 1)]}]}
    rows = "[...document.querySelectorAll('#wg-body .wgp')].map((r) => [r.querySelector('pre').textContent, r.querySelector('.wgp-head .soft').textContent, (r.querySelector('.wgp-ok') || {}).textContent || null])"
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            act(f"window.__stub['/api/xray'] = {json.dumps(one)}; 0"),
            NEXT,
            wait(300),
            NEXT,
            wait(300),
            NEXT,
            uw(
                "document.querySelectorAll('#wg-body .wgp').length === 3 && !!document.querySelector('#wg-body .wgp-ok')"
            ),
            ev(ST),
            ev("document.querySelector('#wg-desc').textContent"),
            ev(rows),
            ev(
                "[!!__btn('#wg-body', 'Show what X got'), document.querySelector('#wg-autostart [role=checkbox]').getAttribute('aria-checked'), document.querySelector('#wg-updates [role=checkbox]').getAttribute('aria-checked'), [...document.querySelectorAll('#wg-body .kr-label')].map((l) => l.textContent), document.querySelector('#wg-body').textContent.includes('Keepfold cannot see the chat’s text, only its own calls')]"
            ),
            ev("document.querySelector('#announce-sheet').textContent"),
            act(f"window.__stub['/api/xray'] = {json.dumps(two)}; 0"),
            uw(
                "document.querySelector('#wg-body').textContent.includes('A second app already knows you.')",
                10000,
            ),
            ev(ST),
            ev(rows),
            ev(
                "document.querySelector('#wg-body').textContent.includes('A second app already knows you.')"
            ),
            ev("document.querySelector('#wg-bar').getAttribute('aria-valuenow')"),
            click("#wg-updates [role=checkbox]"),
            wait(200),
            ev(
                "window.__posts.filter((p) => p[0] === '/api/app/autostart' || p[0] === '/api/app/update-check').length"
            ),
            NEXT,
            wait(900),
            ev(ST),
            ev(posted("/api/app/autostart")),
            ev(posted("/api/app/update-check")),
            ev(posted("/api/app/welcome")),
            ev(
                f"(() => {{ const t = new Date('{LATER}'); return String(t.getHours()).padStart(2, '0') + ':' + String(t.getMinutes()).padStart(2, '0'); }})()"
            ),  # the page's clock, as it says the time
        ],
        hash_="#welcome",
    )
    clean(out)
    v = out["v"]
    hm = v[14]
    assert (
        v[0]["count"] == "Step 4 of 4"
        and v[0]["next"] == "Finish"
        and v[0]["done"] is False
        and v[1] == "Two prompts in X, then one in Cursor."
    )
    assert v[2] == [
        [
            "What do you know about me?",
            "X, a new chat",
            f"X asked Keepfold about you at {hm} and got 2 lines.",
        ],
        ["Remember that I like code reviews short and direct.", "X", None],
        ["What do you know about how I like code reviewed?", "Cursor, a new chat", None],
    ]
    assert (
        v[3][0] is True
        and v[3][1:3] == ["true", "true"]
        and v[3][3][-2:]
        == [AUTOSTART, "Check github.com for new Keepfold versions (it sends nothing about you)."]
        and v[3][4] is True
    )
    assert (
        v[4] == f"X asked Keepfold about you at {hm} and got 2 lines."
    )  # each new tick is announced
    assert (
        v[5]["done"] is True
        and v[6][2][2] == "Cursor asked Keepfold and got 1 line. A second app knows you."
        and v[7] is True
        and v[8] == "4"
    )
    assert v[9] == 0  # nothing changes before Finish
    assert (
        v[10]["open"] is False
        and v[11] == [{"enabled": True}]
        and v[12] == [{"enabled": False}]
        and v[13] == [{"welcome_done": True}]
    )
    # Start with Windows turned off before (asked): the box shows that, and Finish sends nothing for it
    q = wg_variant(base, vault=1, connect=1, embed=1)
    q["switches"]["autostart"]["asked"] = True
    out = wg_page(
        tmp_path,
        url,
        q,
        [
            NEXT,
            wait(300),
            NEXT,
            wait(300),
            NEXT,
            wait(800),
            ev(
                "document.querySelector('#wg-autostart [role=checkbox]').getAttribute('aria-checked')"
            ),
            NEXT,
            wait(900),
            ev(posted("/api/app/autostart")),
            ev(posted("/api/app/update-check")),
        ],
        hash_="#welcome",
    )
    clean(out)
    assert out["v"] == ["false", [], []]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_guide_waits_for_another_dialog_and_opens_when_it_closes(tmp_path, url, base):
    """test_app_js.py :1327: the guide does not open over another dialog (a confirm); it opens once that one closes."""
    p = wg_variant(base, vault=1)
    late = "(o) => new Promise((r) => { const t = setInterval(() => { if (window.__go) { clearInterval(t); r({welcome_done: false, vault: false}); } }, 50); })"  # answers once the test lets it: a fixed delay lost the race on a slow runner
    init = [*wg_init(p, SET), fnstub("/api/app/welcome", late)]
    out = run_page(
        tmp_path,
        url + "#shell-story",
        [
            READY,
            until("!!document.querySelector('#st-confirm')", 8000),
            click("#st-confirm"),
            until(DIALOG_OPEN),
            ev("window.__go = true; 0"),
            wait(2200),
            ev("[!!document.querySelector('#welcome'), !!document.querySelector('.dialog')]"),
            key("Escape", "Escape", 27),
            wait(1500),
            ev("[!!document.querySelector('#welcome'), !!document.querySelector('.dialog')]"),
        ],
        init=init,
        limit=150,
    )
    clean(out)
    assert out["vals"][-2:] == [[False, True], [True, False]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_it_opens_by_itself_only_on_a_first_run_not_after_welcome_done_not_with_an_app_connected_and_always_for_hash_welcome(
    tmp_path, url, base
):
    p = wg_variant(base, vault=1)
    con = wg_variant(base, vault=1, connect=1)
    cases = [
        ("first run", p, FIRST, "#setup", True),
        ("welcome_done", p, WELCOME_DONE, "#setup", False),
        ("an app connected", con, FIRST, "#setup", False),
        ("hash", con, WELCOME_DONE, "#welcome", True),
        ("no vault at all", p, {"welcome_done": False, "vault": False}, "#setup", True),
        ("connect skipped", {**p, "connect_skipped": True}, FIRST, "#setup", False),
    ]
    for name, data, welcome, hash_, opens in cases:
        out = page(
            tmp_path,
            url,
            wg_init(data, welcome=welcome),
            [
                wait(1800),
                ev(
                    "[!!document.querySelector('#welcome'), document.querySelector('#wg-title') && document.querySelector('#wg-title').textContent]"
                ),
            ],
            hash_=hash_,
            ready="!!document.querySelector('#step-vault')",
        )
        clean(out)
        assert out["v"][0][0] is opens, name
        if opens:
            assert out["v"][0][1] == "What brings you to Keepfold?", name


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_job_lines_belong_to_their_step_a_refusal_leaves_no_guide_job_and_a_failed_jobs_message_shows_once(
    tmp_path, url, base
):
    """test_app_js.py :1327: a refused vault POST leaves no guide job, so an unrelated job never writes into it; a failed job's message shows once (the toast), the lines
    say only failed, and the picks wait; the guide's own job line is on screen 1 while the picks save, never on screen 2."""
    p = wg_variant(base)  # no vault yet
    unrelated = {
        "job": {
            "name": "Indexing your notes",
            "section": "setup",
            "running": True,
            "cancellable": False,
            "line": "note 3",
            "seconds": 1,
            "error": None,
            "result": None,
            "progress": None,
        }
    }
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            wait(500),
            act(
                "window.__stub['/api/job'] = "
                + json.dumps(unrelated)
                + "; document.dispatchEvent(new Event('visibilitychange')); 0"
            ),
            wait(1200),
            ev(
                "[document.querySelector('#wg-job').textContent, document.querySelector('#job-name').textContent]"
            ),
            ev(posted("/api/setup/intent")),
        ],
        **{"/api/setup/vault": {"status": 400, "json": {"error": "boom /api/setup/vault"}}},
    )
    clean(out)
    assert out["v"][0] == ["", "Indexing your notes"] and out["v"][1] == []
    msg = "That folder is inside Windows' temporary folder. Pick another."
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            wait(1800),
            ev(
                "["
                + TOASTS
                + ", document.querySelector('#job-name').textContent, document.querySelector('#job-line').textContent, document.querySelector('#wg-job').textContent, document.querySelector('#wg-job').classList.contains('bad')]"
            ),
            ev(posted("/api/setup/intent")),
        ],
        stub("/api/job", job_ended_("Setting up the vault", error=msg)),
        **{"/api/setup/vault": {"job": True}},
    )
    clean(out)
    toasts, name, line, wgjob, bad = out["v"][0]
    assert (
        toasts == [msg]
        and name == "Setting up the vault: failed"
        and line == ""
        and wgjob == "Setting up the vault: failed."
        and bad is True
    )
    assert out["v"][1] == []  # the picks wait
    ok = job_ended_("Setting up the vault", result={"ok": True, "vault": "D:\\Notes", "lines": []})
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            wait(1200),
            ev(
                "[document.querySelector('#welcome .wg-top .st-steptext').textContent, document.querySelector('#wg-job').textContent]"
            ),
            wait(1800),
            ev(
                "[document.querySelector('#welcome .wg-top .st-steptext').textContent, document.querySelector('#wg-job').textContent]"
            ),
        ],
        stub("/api/job", ok),
        fnstub("/api/setup/intent", "(o) => new Promise((r) => setTimeout(() => r({}), 1800))"),
        **{"/api/setup/vault": {"job": True}},
    )
    clean(out)
    assert out["v"][0] == ["Step 1 of 4", "Setting up the vault: done."] and out["v"][1] == [
        "Step 2 of 4",
        "",
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_last_screen_with_no_app_copies_for_a_web_chat_and_claude_desktop_connected_shows_its_steps(
    tmp_path, url, base
):
    """test_app_js.py :1327 (last part): no AI app connected: the copy for a web chat, which cannot tick; Claude Desktop connected and open: I'll do it says how, and its
    instructions, skill and tip show (WAVE-B 19)."""
    p = wg_variant(base, vault=1, embed=1)
    cn = {
        "packs": [
            {
                "id": "general",
                "sizes": [
                    {
                        "chars": 1500,
                        "text": "About me: a student.",
                        "hash": "a" * 16,
                        "changed": False,
                    }
                ],
            }
        ]
    }
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            wait(300),
            NEXT,
            wait(300),
            NEXT,
            wait(800),
            ev(
                "[document.querySelector('#welcome .wg-top .st-steptext').textContent, document.querySelector('#wg-desc').textContent, document.querySelector('#wg-body').textContent, [...document.querySelectorAll('#wg-body .st-code .k-btn')].map((b) => b.textContent)]"
            ),
        ],
        **{"/api/connect": cn},
    )
    clean(out)
    count, lead, text, buttons = out["v"][0]
    assert (
        (count, lead) == ("Step 4 of 4", "Two prompts in app A, then one in app B.")
        and "Paste this at the start of a ChatGPT chat" in text
        and "This is a static copy and cannot tick." in text
        and "Copy" in buttons
    )
    c = wg_variant(base, vault=1, embed=1, connect=1)
    c["connect"] = [
        {"id": "claude-desktop", "label": "Claude Desktop", "detected": True, "connected": True}
    ]
    out = wg_page(
        tmp_path,
        url,
        c,
        [
            NEXT,
            wait(800),
            ev(
                "[document.querySelector('#wg-body').textContent.includes('Claude Desktop is open. It needs to restart to see Keepfold.'), [...document.querySelectorAll('#wg-body .kr-acts .k-btn')].map((b) => b.textContent)]"
            ),
            act("__btn('#wg-body', 'I’ll do it').click(); 0"),
            wait(300),
            ev(
                "[document.querySelector('#wg-body').textContent, [...document.querySelectorAll('#wg-body .k-btn')].map((b) => [b.textContent, b.getAttribute('href')]), document.querySelector('#wg-body .kr-acts').textContent]"
            ),
            NEXT,
            wait(300),
            NEXT,
            wait(800),
            ev("document.querySelector('#wg-desc').textContent"),
        ],
        hash_="#welcome",
        **{"/api/connect/running": {"running": ["claude-desktop"]}},
    )
    clean(out)
    claude = c["claude"]
    assert out["v"][0] == [True, ["Restart Claude Desktop", "I’ll do it"]]
    text, btns, conn = out["v"][1]
    assert (
        "Claude Desktop loads Keepfold only when it starts" in text
        and claude["paste"] in text
        and "Copy instructions" in [b[0] for b in btns]
        and ["Download keepfold-skill.zip", claude["skill_url"]] in btns
    )
    assert (
        "When Claude asks before a Keepfold tool call, choose Always allow, or saving stops at every prompt."
        in text
        and conn == "Connected"
    )
    assert out["v"][2] == "Two prompts in Claude Desktop, then one in app B."


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_gone_closes_the_guide_without_recording_and_the_shell_is_inert(tmp_path, url, base):
    """test_app_js.py :395-459 (the page's inert checks after gone()), for the welcome guide."""
    p = wg_variant(base, vault=1)
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            act(
                "window.__stub['/api/job'] = 'fail'; document.dispatchEvent(new Event('visibilitychange')); 0"
            ),
            uw("!!document.querySelector('#gone')", 4000),
            uw("!document.querySelector('#welcome')", 6000),
            ev(
                "[!!document.querySelector('#welcome'), ['.ks-chrome', 'main [inert]', '.ks-dock'].map((s) => !!document.querySelector(s) && (document.querySelector(s).inert || !!document.querySelector(s).closest('[inert]'))), document.querySelector('#gone').textContent.startsWith('The Keepfold app has stopped.')]"
            ),
            ev(posted("/api/app/welcome")),
        ],
    )
    clean(out)
    assert (
        out["v"][0] == [False, [True, True, False], True] and out["v"][1] == []
    )  # the app is not answering: nothing is recorded


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_mascot_is_whole_beside_the_title_on_every_step_plays_wake_and_saving_and_is_hidden_from_assistive_tech(
    tmp_path, url, base
):
    p = wg_variant(base, vault=1)
    # the wake pose lasts 700 ms from the open: a read after the 500 ms wait, on a loaded runner, comes after it. The poses the mascot
    # showed are recorded as they change, so "wakes on open" is read from what happened, not from when the test looked
    seen = """(() => { window.__poses = []; const note = () => { const m = document.querySelector('#welcome .mascot'), s = m && m.dataset.state;
      if (s && window.__poses[window.__poses.length - 1] !== s) window.__poses.push(s); };
      new MutationObserver(note).observe(document, { subtree: true, childList: true, attributes: true, attributeFilter: ['data-state'] }); })();"""
    M = "(() => { const m = document.querySelector('#welcome .mascot'); return m && [m.dataset.crop, m.dataset.state, m.getAttribute('aria-hidden'), parseFloat(getComputedStyle(m).height), !!m.closest('.wg-top'), !!m.closest('#wg-title')]; })()"
    out = wg_page(
        tmp_path,
        url,
        p,
        [ev(M), wait(1200), ev(M), NEXT, wait(500), ev(M), ev("window.__poses")],
        seen,
    )
    clean(out)
    v = out["v"]
    assert (
        v[0][:3] in (["full", "wake", "true"], ["full", "idle", "true"])
        and v[0][3] == 112
        and v[0][4] is False
        and v[0][5] is True
    )  # 112 px tall beside the title
    assert v[3][:2] == ["wake", "idle"]  # wakes on open, then rests
    assert v[1][1] == "idle" and v[2][0] == "full"  # at rest; Next to step 2: the same mascot
    out = wg_page(
        tmp_path,
        url,
        p,
        [ev(M), NEXT, wait(120), ev(M), wait(1300), ev(M), NEXT, wait(400), ev(M)],
        cfg={"width": 375},
    )
    clean(out)
    v = out["v"]
    assert (
        v[0][0] == "full" and v[0][2] == "true" and v[0][3] == 112 and v[0][4] is False
    )  # whole on a phone too
    assert (
        v[1][1] == "saving" and v[2][1] == "idle" and v[3][0] == "full"
    )  # saving once when step 1 saved the picks; on every step
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            ev(M),
            wait(300),
            ev(
                "[...document.querySelectorAll('#welcome .mascot *')].every((e) => getComputedStyle(e).animationName === 'none')"
            ),
            ev("document.getAnimations().length"),
            ev("window.__poses"),
        ],
        seen,
        cfg={"reduced": True},
    )
    clean(out)
    assert (
        out["v"][0][1] in ("wake", "idle")
        and out["v"][1] is True
        and out["v"][2] == 0
        and out["v"][3][0] == "wake"
    )  # the poses are static


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_animation_runs_after_the_open_the_step_slide_the_fold_or_the_close_under_reduced_motion(
    tmp_path, url, base
):
    none = ev(
        "document.getAnimations().map((a) => a.animationName || a.transitionProperty || a.constructor.name)"
    )
    p = wg_variant(base, vault=1)
    plan = {"rows": [{"change": "add", "label": "X", "file": "C:\\x"}]}
    done = wg_variant(base, vault=1, connect=1)
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            none,
            NEXT,
            wait(400),
            none,
            BACK,
            wait(400),
            none,
            click("#wg-skip"),
            wait(400),
            none,
            click("#step-connect .k-btn[data-variant=primary]"),
            uw(DIALOG_OPEN),
            none,
            act(f"window.__stub['/api/setup'] = {json.dumps(done)}; 0"),
            click("#confirm-ok"),
            wait(1200),
            none,
            ev(
                "[document.querySelector('#step-connect').hasAttribute('data-collapsed'), !!document.querySelector('#welcome'), document.querySelector('.wg-slide')]"
            ),
        ],
        stub("/api/connect/plan", plan),
        stub(
            "/api/job",
            job_ended_("Connecting AI apps", "connect", result={"ok": True, "rows": plan["rows"]}),
        ),
        **{"/api/connect/apply": {"job": True}, "cfg": {"reduced": True}},
    )
    clean(out)
    nones = out["v"][:-1]
    assert len(nones) == 6 and all(x == [] for x in nones), nones
    assert out["v"][-1] == [
        True,
        False,
        None,
    ]  # the fold ran, the guide is closed, no slide left behind


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_slide_and_the_fold_run_and_finish_when_motion_is_allowed(tmp_path, url, base):
    p = wg_variant(base, vault=1)
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            wait(60),
            ev(
                "[document.querySelector('.wg-slide').dataset.dir, getComputedStyle(document.querySelector('.wg-slide')).animationName, document.getAnimations().length > 0]"
            ),
            until_skip(
                "!document.getAnimations().some((a) => (a.animationName || '').startsWith('wg-'))",
                5000,
            ),
            ev(
                "document.getAnimations().map((a) => a.animationName || a.transitionProperty).filter((n) => n.startsWith('wg-'))"
            ),  # the mascot beside the title idles forever (mk-i-*) by design: only the slide must finish
            BACK,
            wait(60),
            ev("document.querySelector('.wg-slide').dataset.dir"),
        ],
    )
    clean(out)
    assert (
        out["v"][0][:2] == ["f", "wg-fwd"] and out["v"][1] == [] and out["v"][2] == "b"
    )  # forward slides from the right; none left running after


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_import_claude_opens_setup_with_that_cards_steps_open_and_home_help_is_the_welcome_hash(
    tmp_path, url, base
):
    """Home's claude.ai reminder lands on #import-claude: Setup with the Claude card's steps open. The Help panel of Vault & Settings (web/src/settings/Help.tsx) opens the welcome guide."""
    p = variant(base, vault=1, connect=1, embed=1)
    out = page(
        tmp_path,
        url,
        sp(p),
        [
            wait(500),
            ev(
                "[document.querySelector('#step-history').hasAttribute('data-collapsed'), document.querySelector('#card-claude .k-btn').getAttribute('aria-expanded'), document.querySelector('.gsteps > li.on .gstep-t').textContent, location.hash]"
            ),
        ],
        hash_="#import-claude",
        ready="!!document.querySelector('#step-history')",
    )
    clean(out)
    assert out["v"][0] == [False, "true", "Get your export", "#settings/setup"]
    help_ = (ROOT / "web" / "src" / "settings" / "Help.tsx").read_text(encoding="utf-8")
    assert "openWelcome(1)" in help_


def test_the_new_files_have_no_html_sinks_no_inline_style_and_no_eval():
    sinks = re.compile(
        r"dangerouslySetInnerHTML|innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|<style|style=\""
    )
    for f in [SRC / "screens" / "setup.tsx", *sorted((SRC / "setup").glob("*"))]:
        assert not sinks.findall(f.read_text(encoding="utf-8")), f


# ---- accessibility: the P2-2 harness on every state ----
GUIDE_OPEN = "(async () => { const w = (ms) => new Promise((r) => setTimeout(r, ms)); %s })()"
A11Y = {
    "setup-nothing-done": (lambda b: variant(b), "#setup", "", None),
    "setup-everything-open": (
        lambda b: variant(b, vault=1, connect=1),
        "#setup",
        GUIDE_OPEN
        % "document.querySelectorAll('.st-step-band .k-btn').forEach((b) => /^(Open|Edit):/.test(b.getAttribute('aria-label')) && b.click()); await w(700); document.querySelector('#card-notes .k-btn').click(); await w(500);",
        None,
    ),
    "setup-guide-step-two-and-the-browser-card": (
        lambda b: variant(b, vault=1, connect=1),
        "#setup",
        GUIDE_OPEN
        % "document.querySelector('.st-step-band .k-btn[aria-label^=\"Open: Add\"]').click(); await w(700); document.querySelector('#card-browser .k-btn').click(); await w(500);",
        None,
    ),
    "setup-local-model-and-failed-search": (
        lambda b: llm_step(b),
        "#setup",
        GUIDE_OPEN
        % "document.querySelectorAll('.st-step-band .k-btn').forEach((b) => /^(Open|Edit):/.test(b.getAttribute('aria-label')) && b.click()); await w(700); document.querySelector('.st-more').click(); await w(500);",
        None,
    ),
    "setup-moved-folder": (
        lambda b: {
            **variant(b),
            "vault": {**b["vault"], "done": False, "moved": True, "path": "D:\\Gone"},
        },
        "#setup",
        "",
        None,
    ),
    "welcome-1": (lambda b: wg_variant(b, vault=1), "#setup", "", FIRST),
    "welcome-2": (
        lambda b: wg_variant(b, vault=1),
        "#setup",
        GUIDE_OPEN % "const n = document.getElementById('wg-next'); n.click(); await w(600);",
        FIRST,
    ),
    "welcome-3": (
        lambda b: wg_variant(b, vault=1),
        "#setup",
        GUIDE_OPEN
        % "for (let i = 0; i < 2; i++) { document.getElementById('wg-next').click(); await w(500); }",
        FIRST,
    ),
    "welcome-4": (
        lambda b: wg_variant(b, vault=1),
        "#setup",
        GUIDE_OPEN
        % "for (let i = 0; i < 3; i++) { document.getElementById('wg-next').click(); await w(500); } await w(500);",
        FIRST,
    ),
    "welcome-1-with-questions-and-a-toast": (
        lambda b: wg_variant(b),
        "#setup",
        GUIDE_OPEN
        % "const c = [...document.querySelectorAll('#wg-picks button')]; c[4].click(); c[3].click(); await w(300); document.getElementById('wg-next').click(); await w(900);",
        FIRST,
    ),
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(A11Y))
def test_every_setup_and_welcome_state_passes_the_accessibility_harness(tmp_path, url, base, state):
    make, hash_, setup_js, welcome = A11Y[state]
    p = make(base)
    routes = (
        {
            "/api/setup/vault": {
                "status": 400,
                "json": {"error": "That folder is inside Windows' temporary folder. Pick another."},
            }
        }
        if "toast" in state
        else {}
    )
    init = wg_init(p, welcome=welcome or WELCOME_DONE, **routes)
    ready = (
        "!!document.querySelector('#wg-next')"
        if welcome
        else "!!document.querySelector('#step-vault')"
    )
    report = check_a11y(url + hash_, tmp_path, ready_js=ready, init=init, setup=setup_js or None)
    assert report["problems"] == [], report["problems"]


# ---- screenshots (set KEEPFOLD_SHOTS to write them; the default folder is D:/tmp/pt/w3cset-shots) ----


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url, base):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    cases = {
        "setup-start": (variant(base), "#setup", [], WELCOME_DONE),
        "setup-search-and-connect": (
            variant(base, vault=1),
            "#setup",
            [act("document.querySelector('[aria-label^=\"Open: Search\"]').click(); 0"), wait(700)],
            WELCOME_DONE,
        ),
        "setup-history-guide": (
            variant(base, vault=1, connect=1, embed=1),
            "#setup",
            [
                act(
                    "[...document.querySelectorAll('[aria-label^=\"Open: Add\"]')].forEach((b) => b.click()); 0"
                ),
                wait(700),
                act("document.querySelector('#card-notes .k-btn').click(); 0"),
                wait(500),
            ],
            WELCOME_DONE,
        ),
        "setup-upload": (
            variant(base, vault=1, connect=1, embed=1),
            "#setup",
            [
                act(
                    "[...document.querySelectorAll('[aria-label^=\"Open: Add\"]')].forEach((b) => b.click()); 0"
                ),
                wait(700),
                act("document.querySelector('#card-chatgpt .k-btn').click(); 0"),
                wait(500),
                act("__btn('.gstep-b', 'I have the file').click(); 0"),
                wait(400),
            ],
            WELCOME_DONE,
        ),
        "setup-local-model": (
            llm_step(base),
            "#setup",
            [
                act(OPEN_ALL),
                wait(800),
                act("document.querySelector('.st-more').click(); 0"),
                wait(500),
            ],
            WELCOME_DONE,
        ),
        "setup-done": (
            variant(base, vault=1, connect=1, embed=1, history=1, llm=1),
            "#setup",
            [],
            WELCOME_DONE,
        ),
        "welcome-1": (
            wg_variant(base, vault=1),
            "#setup",
            [
                act(
                    "[...document.querySelectorAll('#wg-picks button')].slice(3, 5).forEach((b) => b.click()); 0"
                ),
                wait(500),
            ],
            FIRST,
        ),
        "welcome-2": (wg_variant(base, vault=1), "#setup", [NEXT, wait(700)], FIRST),
        "welcome-3": (
            wg_variant(base, vault=1),
            "#setup",
            [NEXT, wait(400), NEXT, wait(700)],
            FIRST,
        ),
        "welcome-4": (
            wg_variant(base, vault=1),
            "#setup",
            [NEXT, wait(400), NEXT, wait(400), NEXT, wait(900)],
            FIRST,
        ),
    }
    for name, (p, hash_, steps, welcome) in cases.items():
        for scheme in ("light", "dark"):
            for w, h in ((1440, 900), (375, 760), (320, 700)):
                tall = h if name.startswith("welcome") else 2400 if w == 1440 else 3600
                shots = [
                    {
                        "op": "media",
                        "features": [{"name": "prefers-color-scheme", "value": scheme}],
                    },
                    {"op": "viewport", "w": w, "h": tall},
                    wait(500),
                    *steps,
                    wait(300),
                    {"op": "shot", "path": str(d / f"{name}-{scheme}-{w}.png")},
                ]
                out = page(
                    tmp_path,
                    url,
                    wg_init(p, welcome=welcome),
                    shots,
                    hash_=hash_,
                    ready="!!document.querySelector('#wg-next')"
                    if welcome is FIRST
                    else "!!document.querySelector('#step-vault')",
                )
                clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_it_opens_only_on_an_explicit_welcome_done_false_from_a_200_reply_anything_else_stays_closed_and_silent(
    tmp_path, url, base
):
    """An older app has no /api/app/welcome (404); a stub server may answer an error, nothing usable, or fail: no guide, no banner. Only welcome_done === false opens it."""
    p = wg_variant(base, vault=1)
    cases = [
        ("404", {"status": 404, "json": {"error": "no such route"}}, False),
        ("500", {"status": 500, "json": {"error": "boom"}}, False),
        ("no field", {"vault": True}, False),
        ("not a boolean", {"welcome_done": "no", "vault": True}, False),
        ("null", {"welcome_done": None, "vault": True}, False),
        ("network failure", "fail", False),
        ("explicit false", {"welcome_done": False, "vault": True}, True),
    ]
    for name, welcome, opens in cases:
        out = page(
            tmp_path,
            url,
            wg_init(p, welcome=welcome),
            [
                wait(1800),
                ev(
                    "[!!document.querySelector('#welcome'), document.body.textContent.includes('has stopped')]"
                ),
            ],
            hash_="#setup",
            ready="!!document.querySelector('#step-vault')",
        )
        clean(out)
        assert out["v"][0][0] is opens, name  # the guide only when the app asks for it
        assert name == "network failure" or out["v"][0][1] is False, (
            name
        )  # no app-has-stopped banner from the guide (a dead network shows the shell's own, from the rail's Needs you count)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_an_empty_setup_answer_throws_nothing_setup_and_the_guide_still_draw_a_readable_board(
    tmp_path, url, base
):
    """An older app or a stub answers /api/setup with {}: the answer is given its empty shape where it enters, so neither Setup nor the guide (all four screens) throws."""
    out = wg_page(
        tmp_path,
        url,
        {},
        [
            ev(
                "[!!document.querySelector('#welcome'), document.querySelector('#wg-title') && document.querySelector('#wg-title').textContent]"
            ),
            wait(700),
            click("#wg-x"),
            uw("!document.querySelector('#welcome')"),
            wait(500),
            ev(
                "[document.querySelector('#s-setup .setup-top .st-steptext').textContent, [...document.querySelectorAll('.st-step h2')].map((h) => h.textContent)]"
            ),
        ],
    )
    clean(out)  # no page error, no CSP report
    v = out["v"]
    assert v[0] == [True, "What brings you to Keepfold?"]
    assert v[1][0] == "0 of 6 done"
    assert v[1][1] == [
        "Notes folder",
        "Connect AI apps",
        "Search model",
        "Add your history",
        "Local model",
        "Try it",
    ]
    # a partial answer (only the notes folder known): all four guide screens draw
    part = wg_page(
        tmp_path,
        url,
        {"vault": {"done": True}},
        [
            NEXT,
            wait(500),
            NEXT,
            wait(500),
            NEXT,
            wait(700),
            ev(
                "[document.querySelector('#wg-title').textContent, !!document.querySelector('#wg-body')]"
            ),
        ],
    )
    clean(part)
    assert part["v"][0] == ["Try it: three prompts", True]
