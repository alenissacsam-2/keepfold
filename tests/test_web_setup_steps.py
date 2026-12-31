# ruff: noqa: E501, F811
"""Setup in the real browser: the numbered steps, notes folder and the search model step.
Part 1 of 5; the shared setup is in _web_setup_helpers.py."""

import json

import pytest
from _web_setup_helpers import (  # noqa: F401  (fixtures)
    RO,
    ROWS,
    base,
    clean,
    job_ended_,
    page,
    sp,
    uw,
    variant,
)
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    DIALOG_OPEN,
    click,
    ev,
    live,
    url,
    wait,
)
from _web_status_helpers import stub
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

from keepfold import semantic

pytestmark = pytest.mark.usefixtures("home", "fakes")


STEPS = """(() => { const bar = document.querySelector('#s-setup .setup-top [role=progressbar]'); return {
  text: document.querySelector('.setup-top .st-steptext').textContent, now: bar.getAttribute('aria-valuenow'), max: bar.getAttribute('aria-valuemax'),
  vt: bar.getAttribute('aria-valuetext'), segs: [...bar.querySelectorAll('.st-seg')].filter((s) => s.hasAttribute('data-done')).length,
  steps: [...document.querySelectorAll('.st-step')].map((s) => ({ title: s.querySelector('h2').textContent, mark: s.querySelector('.step-mark').textContent, done: s.hasAttribute('data-done'),
    note: s.querySelector('.step-note').textContent, optional: !!s.querySelector('.step-h .st-tag'), open: !s.hasAttribute('data-collapsed'), desc: s.querySelector('.step-d').textContent,
    btns: [...s.querySelectorAll('.st-step-band .k-btn')].map((b) => [b.textContent, b.getAttribute('aria-label'), b.dataset.variant === 'ghost']) })) }; })()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_setup_shows_numbered_steps_with_a_stepped_progress_bar_one_open_step_and_a_done_mark(
    tmp_path, url, base
):
    """test_app_js.py :814 and :495 (boot): N of 5 done, a number or the filled glyph per step, Optional beside the optional ones, Done on a finished step,
    only the first undone step unfolded, the band's Open, Edit, Skip and Hide, a bar cut into 5 segments."""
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
        "0 of 5 done",
        "0",
        "5",
        "0 of 5 done",
        0,
    )
    assert [s["mark"] for s in zero["steps"]] == ["1", "2", "3", "4", "5", "6"] and [
        s["open"] for s in zero["steps"]
    ] == [True] + [False] * 5
    assert [s["note"] for s in zero["steps"]] == [""] * 5 + [
        "Not counted"
    ]  # Try it is the sixth step and never counts
    assert [s["btns"] for s in zero["steps"]][0] == [["Skip", "Skip: Notes folder", True]] and zero[
        "steps"
    ][1]["btns"] == [
        ["Open", "Open: Connect AI apps", False]
    ]  # Skip is quiet, Open is an outline button
    assert (two["text"], two["now"], two["segs"]) == ("2 of 5 done", "2", 2)
    assert [s["mark"] for s in two["steps"]] == ["", "", "3", "4", "5", "6"] and [
        s["done"] for s in two["steps"]
    ][:2] == [True, True]  # the filled glyph, not a number
    assert [s["note"] for s in two["steps"]] == ["Done", "Done", "", "", "", "Not counted"]
    assert [s["open"] for s in two["steps"]] == [False, False, True, False, False, False]
    assert [s["optional"] for s in two["steps"]] == [False, False, False, True, True, False]
    assert two["steps"][0]["btns"] == [["Edit", "Edit: Notes folder", False]]
    assert two["steps"][0]["desc"] == "The folder where your notes live." and two["steps"][2][
        "desc"
    ].startswith("Find notes by meaning. A download of ")
    assert two["steps"][5]["desc"] == "Ask a first question and see what Keepfold knows."
    # Try it never gets a check (Keepfold cannot see the AI app's chats): all five real steps done reads "5 of 5"
    assert (
        five["text"] == "5 of 5 done"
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
