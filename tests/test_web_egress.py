# ruff: noqa: E501, F811
"""W3c-dialogs: the shared parts of wave 3c (code text, StepBar, choice chips, the dialog sheet, the toast inside a
modal), the Local badge and "What can leave this PC", and Local model, in the React build, in a real headless
Chrome or Edge under the app's CSP. Ports the old tests (test_egress_switches.py's badge and rows,
test_app_js.py :395-459 inert checks, :1826 sweep for llm, :3624 words). Same driver and helpers as test_web_shell.py."""

import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from a11y_harness import AXE, check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_shell import (  # noqa: F401  (url and live are fixtures)
    DIALOG_OPEN,
    IDLE,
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

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src"
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3cdlg-shots"))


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
    "land": "status",
}
RECENT = (datetime.now(UTC) - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")


def egress_rows(**kw) -> list[dict]:
    return [
        {
            "module": "update.py",
            "dest": "github.com",
            "what": "asks for the newest version number",
            "when": "a minute after the app starts and every 6 hours",
            "loopback": False,
            "switch": "app.update_check",
            "on": True,
            "last_run": RECENT,
        },
        {
            "module": "cloudllm.py",
            "dest": "your cloud model's address",
            "what": "sends the text you ask it about",
            "when": "only if you set a cloud model",
            "loopback": False,
            "switch": "cloudllm",
            "on": False,
            "last_run": None,
        },
        {
            "module": "semantic/model_load.py",
            "dest": "huggingface.co",
            "what": "downloads the search model once",
            "when": "when you click Download",
            "loopback": False,
            "switch": "click",
            "on": False,
            "last_run": None,
        },
        {
            "module": "localllm.py",
            "dest": "localhost (Ollama or LM Studio)",
            "what": "talks to the model on this computer",
            "when": "when a model answers",
            "loopback": True,
            "switch": "click",
            "on": None,
            "last_run": None,
        },
    ]


def eg_payload(rows=None, apps=2) -> dict:
    return {"rows": egress_rows() if rows is None else rows, "apps": apps}


def setup(egress=None, *more, **routes) -> list[str]:
    """Init scripts for a page of the new app: the stubbed answers, then the recorder."""
    init = [
        STUB,
        stub("/api/status", STATUS),
        stub("/api/job", {"job": None}),
        stub("/api/egress", egress if egress is not None else eg_payload()),
    ]
    init += [stub(k, v) for k, v in routes.items()]
    return init + list(more) + [REC]


def page(
    tmp_path,
    url,
    init,
    steps,
    hash_="#status",
    ready="!!document.querySelector('#local-badge')",
    **cfg,
) -> dict:
    out = run_page(
        tmp_path, url + hash_, [READY, until(ready, 8000), *steps], init=init, limit=150, **cfg
    )
    out["v"] = out["vals"][2:]  # the answers of the steps given
    return out


from keepfold import egress as egress_mod  # noqa: E402
from keepfold.app import wizard  # noqa: E402

LAB = "#shell-story"
BADGE = "(() => { const b = document.querySelector('#local-badge'); return b && [b.tagName, b.dataset.on, b.querySelector('#lb-net').textContent, b.querySelector('#lb-apps').textContent, b.getAttribute('aria-busy'), b.title || null]; })()"
BADGE_LOOK = "(() => { const b = document.querySelector('#local-badge'), s = getComputedStyle(b); return [s.boxShadow, getComputedStyle(b.querySelector('#lb-net')).color, getComputedStyle(document.body).color, b.offsetHeight]; })()"
ROWS = """[...document.querySelectorAll('#egress .kr-row')].map((r) => ({ id: r.id, label: r.querySelector('.kr-label').textContent,
  state: (r.querySelector('.k-state') || {}).textContent || null, detail: r.querySelector('.kr-detail').textContent,
  stamp: (r.querySelector('.date-label') || {}).title || null }))"""
GETS = "window.__urls.filter((u) => u === 'GET /api/egress').length"
OPEN = [click("#local-badge"), until("!!document.querySelector('#egress')"), wait(400)]
ESC = [key("Escape", "Escape", 27), wait(500)]
ESC_EGRESS = [
    key("Escape", "Escape", 27),
    until("!document.querySelector('#egress')", 4000),
]  # waits for the fold, so a slow machine cannot click the backdrop
SHEET = [
    {"op": "eval", "js": "document.getElementById('st-sheet').click(); 0", "skip": True}
]  # a DOM click: after a viewport change the pointer lands on whatever the reflow put there


def registry(on_update=True, on_cloud=False) -> list[dict]:
    """The real REGISTRY's rows (what /api/egress sends), with the automatic ones set on or off."""
    rows = egress_mod.rows()
    for r in rows:
        if r["loopback"]:
            r["on"] = None
        elif r["switch"] != "click":
            r["on"] = (
                on_update
                if r["module"] == "update.py"
                else on_cloud
                if r["module"] == "cloudllm.py"
                else False
            )
        r["last_run"] = RECENT if r["module"] == "update.py" and on_update else None
    return rows


# ---- the badge: words, glyph, amber border, hidden without the route (test_egress_switches' page test, ported) ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_badge_says_local_only_or_names_what_is_on_counts_the_apps_and_hides_without_the_route(
    tmp_path, url
):
    cases = {
        "off": eg_payload(registry(False), apps=2),
        "update": eg_payload(registry(True), apps=0),
        "both": eg_payload(registry(True, True), apps=1),
    }
    got = {}
    for name, p in cases.items():
        out = page(tmp_path, url, setup(p), [ev(BADGE), ev(BADGE_LOOK)])
        clean(out)
        got[name] = out["v"]
    assert got["off"][0] == [
        "BUTTON",
        "false",
        "Kept on this computer",
        "Connected AI apps: 2",
        None,
        None,
    ]
    # one shared pill: the visible words never change; what is on rides in the title (and to a screen reader), never in colour
    assert got["update"][0] == [
        "BUTTON",
        "true",
        "Kept on this computer",
        "Connected AI apps: 0",
        None,
        "Local, plus update check",
    ]
    assert got["both"][0] == [
        "BUTTON",
        "true",
        "Kept on this computer",
        "Connected AI apps: 1",
        None,
        "Local, plus update check and cloud model",
    ]
    # a 34 px pill with a hairline ring, the same neutral capsule whatever is on (no ember halo), and the words stay ink
    assert got["off"][1][3] >= 34
    assert got["update"][1][0] == got["off"][1][0] and "255, 91, 54" not in got["update"][1][0]
    assert got["update"][1][1] == got["update"][1][2]
    # an entry the badge has no short word for shows its destination
    odd = registry(True)
    next(r for r in odd if r["module"] == "webfetch.py")["on"] = True
    out = page(tmp_path, url, setup(eg_payload(odd)), [ev(BADGE)])
    assert out["v"][0][5] == "Local, plus update check and the site you ask for"
    # no route, an error, or no rows array: no badge
    for answer in ({"status": 404, "json": {"error": "no"}}, {"job": "stub"}, {"rows": "x"}):
        out = page(
            tmp_path,
            url,
            setup(answer),
            [
                wait(1500),
                ev("document.querySelector('#local-badge')"),
            ],  # nothing to wait for: the badge never comes
            ready="document.readyState === 'complete'",
        )
        assert out["v"][-1] is None


# ---- the dialog: rows, words, time, first focus, Esc, scroll reset, the GETs, busy ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_dialog_lists_each_destination_with_its_state_word_and_last_run_closes_with_esc_and_returns_focus(
    tmp_path, url
):
    out = page(
        tmp_path,
        url,
        setup(eg_payload(registry(True))),
        [
            *OPEN,
            ev(
                "[document.querySelector('#egress').getAttribute('role'), document.querySelector('#egress-title').textContent, document.querySelector('#egress').getAttribute('aria-labelledby'), getComputedStyle(document.querySelector('#egress-title')).fontSize, document.activeElement.id, document.querySelector('#egress-close').textContent]"
            ),
            ev(ROWS),
            ev("document.querySelector('#root').hasAttribute('data-base-ui-inert')"),
            *ESC_EGRESS,
            ev("[!!document.querySelector('#egress'), document.activeElement.id]"),
            click("#local-badge"),
            until("!!document.querySelector('#egress')"),
            wait(300),
            click("#egress-close"),
            until("!document.querySelector('#egress')", 4000),
            ev("[!!document.querySelector('#egress'), document.activeElement.id]"),
            ev(GETS),
        ],
    )
    clean(out)
    _, head, rows, inert, _, closed, _, _, again, gets = out["v"]
    assert head == [
        "dialog",
        "What can leave this PC",
        "egress-title",
        "21.5px",
        "egress-close",
        "Close",
    ]  # Close takes the first focus
    assert len(rows) == len(egress_mod.REGISTRY)
    upd = next(r for r in rows if r["label"] == "github.com")
    assert upd["state"] == "On"
    assert (
        re.fullmatch(r"(.+)\. (.+)\. Last run: \d+ days ago\.", upd["detail"]) and upd["stamp"]
    )  # the exact time rides in the title
    assert upd["detail"].startswith(
        "A request for the newest Keepfold version"
    )  # the registry's own words, first letter up
    assert any(r["state"] == "Off" and r["detail"].endswith("Last run: never.") for r in rows)
    assert any(r["state"] == "Only when you click" and "Last run" not in r["detail"] for r in rows)
    loop = [r for r in rows if r["label"].startswith("localhost")]
    assert loop and all(
        r["state"] is None and "Last run" not in r["detail"] for r in loop
    )  # a loopback entry has no state word
    assert {r["state"] for r in rows} == {"On", "Off", "Only when you click", None}
    assert inert is True
    assert closed == [False, "local-badge"] and again == [
        False,
        "local-badge",
    ]  # Esc and Close both hand focus back to the badge
    assert gets == 3  # boot, then once per badge click


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_dialog_reads_the_server_on_every_click_the_badge_is_busy_until_it_answers_and_a_second_click_is_ignored(
    tmp_path, url
):
    slow = "(() => window.__slow ? new Promise((r) => setTimeout(() => r({rows: window.__eg.rows, apps: 5}), 900)) : window.__eg)"
    init = setup(
        None,
        "window.__eg = " + json.dumps(eg_payload(registry(False))) + "; 0",
        fnstub("/api/egress", "() => " + slow + "()"),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev("window.__slow = true; 0"),
            click("#local-badge"),
            wait(150),
            click("#local-badge"),
            ev(
                "[document.querySelector('#local-badge').getAttribute('aria-busy'), !!document.querySelector('#egress'), "
                + GETS
                + "]"
            ),
            until("!!document.querySelector('#egress')", 4000),
            wait(300),
            ev(
                "[document.querySelector('#local-badge').getAttribute('aria-busy'), "
                + GETS
                + ", document.querySelector('#lb-apps').textContent]"
            ),
        ],
    )
    clean(out)
    busy, shown = out["v"][1], out["v"][3]
    assert busy == ["true", False, 2]  # boot and the click; the second click asked nothing
    assert shown == [None, 2, "Connected AI apps: 5"]  # the dialog opened on the answer


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_failed_read_on_click_opens_nothing_and_hides_the_badge(tmp_path, url):
    init = setup(
        None,
        "window.__eg = " + json.dumps(eg_payload(registry(False))) + "; 0",
        fnstub(
            "/api/egress",
            "() => (window.__down ? {status: 500, json: {error: 'boom'}} : window.__eg)",
        ),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev("window.__down = true; 0"),
            click("#local-badge"),
            wait(600),
            ev("[!!document.querySelector('#egress'), document.querySelector('#local-badge')]"),
        ],
    )
    assert out["errors"] == [] and out["csp"] == []
    assert out["v"][-1] == [False, None]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_switch_posts_read_the_badge_again_and_it_changes_its_words(tmp_path, url):
    update = {
        "current": "0.6.4",
        "mode": "installer",
        "ready": None,
        "auto": True,
        "previous": None,
    }
    init = setup(
        None,
        "window.__eg = " + json.dumps(eg_payload(registry(True))) + "; 0",
        fnstub("/api/egress", "() => window.__eg"),
        stub("/api/status", {**STATUS, "update": update}),
        fnstub(
            "/api/app/update-check",
            "() => { window.__eg = "
            + json.dumps(eg_payload(registry(False)))
            + "; return {enabled: false}; }",
        ),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(BADGE),
            click("#update-check [role=checkbox]"),
            until("window.__posts.length > 0"),
            until_skip("!document.querySelector('#local-badge').title", 10000),
            ev(BADGE),
            ev(GETS),
        ],
    )
    clean(out)
    assert out["v"][0][5] == "Local, plus update check" and out["v"][2][5] is None
    assert out["v"][3] == 2  # boot, and once after the POST to the switch
    t = (SRC / "actions.tsx").read_text(encoding="utf-8")
    assert (
        "EGRESS_POSTS = ['/api/app/update-check', '/api/browse/cloud']" in t
    )  # the second switch has no screen yet: its list is pinned


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_dialog_is_at_most_85vh_the_body_scrolls_and_starts_at_the_top_on_every_open(
    tmp_path, url
):
    many = registry(True) + [
        {**registry(True)[1], "module": f"x{i}.py", "dest": f"host{i}.example"} for i in range(12)
    ]
    out = page(
        tmp_path,
        url,
        setup(eg_payload(many)),
        [
            {"op": "viewport", "w": 1000, "h": 420},
            *OPEN,
            ev(
                "(() => { const b = document.querySelector('#egress-body'); b.scrollTop = 9999; return [b.scrollTop > 0, b.scrollHeight > b.clientHeight, document.querySelector('#egress').getBoundingClientRect().height <= 420 * 0.85 + 1]; })()"
            ),
            *ESC_EGRESS,
            *OPEN,
            ev("document.querySelector('#egress-body').scrollTop"),
        ],
    )
    clean(out)
    assert out["v"][1] == [True, True, True] and out["v"][-1] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_gone_closes_the_dialog_and_the_shell_is_inert(tmp_path, url):
    """test_app_js.py :395-459 (the page's inert checks after gone()), for the egress dialog."""
    out = page(
        tmp_path,
        url,
        setup(),
        [
            *OPEN,
            ev(
                "window.__stub['/api/job'] = 'fail'; document.dispatchEvent(new Event('visibilitychange')); 0"
            ),
            until("!!document.querySelector('#gone')", 4000),
            until(
                "!document.querySelector('#egress')", 5000
            ),  # gone() closes the dialog, which then folds away
            ev(
                "[!!document.querySelector('#egress'), ['.ks-chrome', '.ks-wrap > div', '#jobline'].map((s) => document.querySelector(s).inert), document.querySelector('#gone').textContent.startsWith('The Keepfold app has stopped.')]"
            ),
        ],
    )
    clean(out)
    assert out["v"][-1] == [False, [True, True, True], True]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_dialog_against_the_real_server(tmp_path, url, live):
    """No stub: GET /api/egress is the registry's own answer."""
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            until("!!document.querySelector('#local-badge')", 20000),
            ev(BADGE),
            click("#local-badge"),
            until("!!document.querySelector('#egress')"),
            wait(300),
            ev("document.querySelectorAll('#egress .kr-row').length"),
        ],
        init=[STUB, "delete window.__stub['/api/status']; 0"],
        limit=150,
    )
    clean(out)
    assert out["vals"][-1] == len(egress_mod.REGISTRY) and out["vals"][2][0] == "BUTTON"


# ---- the toast inside a modal ("Toast over a modal"): announced, visible, focusable with the dialog open ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_toast_over_an_open_dialog_shows_in_it_is_announced_and_its_close_button_is_reachable(
    tmp_path, url
):
    err = "The notes folder is not writable. Pick another folder in Setup."
    out = page(
        tmp_path,
        url,
        setup(),
        [
            # the page's own live regions are out of reach while a modal is open: say so here, then only the dialog's own can speak
            *OPEN,
            ev(
                "document.getElementById('announce').setAttribute('aria-hidden', 'true'); document.getElementById('alert').setAttribute('aria-hidden', 'true'); 0"
            ),
            ev("document.getElementById('st-toast').click(); 0"),
            wait(500),
            ev(
                "[...document.querySelectorAll('.toasts')].map((t) => t.closest('#egress') ? 'in' : 'page')"
            ),
            ev(
                "[document.querySelector('#egress .toast .toast-msg').textContent, document.getElementById('announce-sheet').textContent, !!document.getElementById('announce-sheet').closest('[aria-hidden=true]')]"
            ),
            {"op": "ax", "contains": "Saved."},
            # a keyboard path: from Close, Shift+Tab reaches the toast's close button; its close button closes the toast and not the dialog
            ev("document.getElementById('egress-close').focus(); 0"),
            {"op": "key", "key": "Tab", "code": "Tab", "vk": 9, "mod": 8},
            ev("document.activeElement.className"),
            ev("document.activeElement.click(); 0"),
            wait(600),
            ev(
                "[document.querySelectorAll('#egress .toast:not([data-ending-style])').length, !!document.querySelector('#egress')]"
            ),
            # an error is said through the assertive region
            ev("document.getElementById('st-error').click(); 0"),
            wait(400),
            ev(
                "[document.getElementById('alert-sheet').textContent, document.querySelector('#egress .toast-torn') !== null]"
            ),
            # closing the dialog hands the toast back to the page, which keeps showing it
            *ESC,
            ev(
                "[!!document.querySelector('#egress'), [...document.querySelectorAll('.toasts')].map((t) => t.closest('#egress') ? 'in' : 'page'), (document.querySelector('.toast .toast-msg') || {}).textContent]"
            ),
        ],
        hash_=LAB,
        ready="!!document.querySelector('#st-toast')",
    )
    clean(out)
    v = out["v"]
    assert v[3] == ["in"]  # one viewport, and it is in the dialog
    assert v[4] == [
        "Saved.",
        "Saved.",
        False,
    ]  # the dialog's own live region said it, and nothing above it is hidden
    heard = [
        n
        for n in v[5]
        if not n["ignored"]
        and any(a["role"] == "status" and not a["ignored"] for a in n["ancestors"])
    ]
    assert heard, v[5]  # the words are in the accessibility tree under a live region
    assert v[7] == "toast-x"  # Shift+Tab from Close lands on the toast's close button
    assert v[9] == [0, True]  # closing the toast leaves the dialog
    assert v[11] == [err, True]  # an error: the torn edge, said assertively
    assert v[12] == [False, ["page"], err]  # back in the page, the same toast


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_toast_up_before_the_dialog_opened_moves_into_it_and_a_confirm_opens_nested_in_the_sheet(
    tmp_path, url
):
    out = page(
        tmp_path,
        url,
        setup(),
        [
            ev("document.getElementById('st-error').click(); 0"),
            wait(300),
            *OPEN,
            ev(
                "[...document.querySelectorAll('.toasts')].map((t) => t.closest('#egress') ? 'in' : 'page')"
            ),
            ev("document.getElementById('st-confirm').click(); 0"),
            until(DIALOG_OPEN),
            ev("[document.activeElement.id, !!document.querySelector('#egress')]"),
            *ESC,
            until_skip("!document.querySelector('.dialog')", 5000),
            ev(
                "[!!document.querySelector('.dialog'), !!document.querySelector('#egress'), !!document.activeElement.closest('#egress')]"
            ),  # (the confirm fades out slower under glass on a software renderer)
            ev("document.getElementById('st-confirm').click(); 0"),
            until(DIALOG_OPEN),
            click("#confirm-ok"),
            until_skip("!document.querySelector('.dialog')", 5000),
            ev(
                "[!!document.querySelector('.dialog'), !!document.querySelector('#egress'), ("
                + TOASTS
                + ").includes('Applied.'), [...document.querySelectorAll('.toasts')].map((t) => t.closest('#egress') ? 'in' : 'page')]"
            ),
        ],
        hash_=LAB,
        ready="!!document.querySelector('#st-toast')",
    )
    clean(out)
    v = out["v"]
    assert v[2] == ["in"]
    assert v[5] == [
        "confirm-ok",
        True,
    ]  # the confirm took focus and the sheet is still there under it (no focus fight)
    assert v[6] == [
        False,
        True,
        True,
    ]  # Esc closes the confirm only; focus is back inside the sheet
    assert v[9] == [False, True, True, ["in"]]  # Apply ran and its toast shows in the sheet


# ---- the shared parts, in the lab page ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_step_bar_segments_fill_in_order_with_the_words_as_value_text_and_the_words_cross_fade(
    tmp_path, url
):
    probe = """(() => { const t = document.querySelector('#st-bar'); return { role: t.getAttribute('role'), name: t.getAttribute('aria-label'), now: t.getAttribute('aria-valuenow'), max: t.getAttribute('aria-valuemax'), text: t.getAttribute('aria-valuetext'),
      segs: t.querySelectorAll('.st-seg').length, done: t.querySelectorAll('.st-seg[data-done]').length, h: t.getBoundingClientRect().height, gap: getComputedStyle(t).columnGap,
      words: document.querySelector('.st-steps .st-steptext').textContent, fills: [...t.querySelectorAll('.st-seg')].map((f) => f.hasAttribute('data-done') ? 1 : 0) }; })()"""
    out = page(
        tmp_path,
        url,
        setup(),
        [
            ev(probe),
            click("#st-step"),
            wait(60),
            ev("getComputedStyle(document.querySelectorAll('#st-bar .st-seg')[1]).backgroundColor"),
            ev("document.querySelector('.st-steps .st-steptext').className"),
            until_skip(IDLE, 10000),
            ev(probe),
        ],
        hash_=LAB,
        ready="!!document.querySelector('#st-bar')",
    )
    clean(out)
    a, mid, cls, b = out["v"]
    assert (
        a["role"] == "progressbar"
        and a["name"] == "Story progress"
        and (a["now"], a["max"], a["text"]) == ("1", "5", "1 of 5 done")
        and a["words"] == "1 of 5 done"
    )
    assert (
        a["segs"] == 5
        and a["done"] == 1
        and a["h"] == 8
        and a["gap"] == "4px"
        and a["fills"] == [1, 0, 0, 0, 0]
    )
    assert (
        mid.startswith("rgb") and "st-in-fade" in cls
    )  # the second segment is on its way; the words fade in
    assert (b["now"], b["text"], b["words"], b["done"], b["fills"]) == (
        "2",
        "2 of 5 done",
        "2 of 5 done",
        2,
        [1, 1, 0, 0, 0],
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_chips_one_is_a_radio_group_many_are_pressed_buttons_and_the_two_never_mix(tmp_path, url):
    probe = "[document.querySelector('#st-ed').getAttribute('role'), [...document.querySelectorAll('#st-ed [role=radio]')].map((r) => [r.textContent, r.getAttribute('aria-checked')]), document.querySelector('#st-picks').getAttribute('role'), [...document.querySelectorAll('#st-picks button')].map((b) => [b.textContent, b.getAttribute('aria-pressed')])]"
    radios = "[...document.querySelectorAll('#st-ed [role=radio]')].map((r) => r.getAttribute('aria-checked'))"
    out = page(
        tmp_path,
        url,
        setup(),
        [
            ev(probe),
            click("#st-ed [role=radio]:nth-of-type(2)"),
            click("#st-picks button:nth-of-type(1)"),
            click("#st-picks button:nth-of-type(3)"),
            wait(100),
            ev(probe),
            click("#st-picks button:nth-of-type(1)"),
            wait(100),
            ev(
                "[...document.querySelectorAll('#st-picks button')].map((b) => b.getAttribute('aria-pressed'))"
            ),
            ev("document.querySelectorAll('#st-ed [role=radio]')[1].focus(); 0"),
            key("ArrowRight", "ArrowRight", 39),
            wait(100),
            ev(radios),
            ev(
                "(() => { const c = document.querySelector('#st-ed [role=radio][aria-checked=true]'), o = document.querySelector('#st-ed [role=radio][aria-checked=false]'); const s = getComputedStyle(c), u = getComputedStyle(o); return [s.borderTopLeftRadius, c.offsetHeight, s.backgroundColor !== u.backgroundColor, s.color !== u.color]; })()"
            ),
        ],
        hash_=LAB,
        ready="!!document.querySelector('#st-ed')",
    )
    clean(out)
    v = out["v"]
    assert v[0] == [
        "radiogroup",
        [["Studying", "true"], ["My own life and work", "false"], ["My team or company", "false"]],
        "group",
        [["Exams", "false"], ["Coding", "false"], ["Writing", "false"]],
    ]
    assert v[1] == [
        "radiogroup",
        [["Studying", "false"], ["My own life and work", "true"], ["My team or company", "false"]],
        "group",
        [["Exams", "true"], ["Coding", "false"], ["Writing", "true"]],
    ]
    assert v[2] == ["false", "false", "true"]  # pick-any: each press toggles on its own
    assert v[4] == ["false", "false", "true"]  # arrow keys move and choose in the radio group
    assert (
        float(v[5][0][:-2]) >= 16 and v[5][1] >= 32 and v[5][2] and v[5][3]
    )  # round, 32 px or more, the chosen chip is filled and reads differently


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_code_text_is_text_in_the_code_font_wraps_at_320_and_copies(tmp_path, url):
    cmd = "uv tool run keepfold mcp --vault C:\\Users\\x\\Notes <img src=x onerror=alert(1)>"
    out = page(
        tmp_path,
        url,
        setup(),
        [
            {"op": "viewport", "w": 320, "h": 700},
            wait(200),
            ev(
                "(() => { const p = document.querySelector('#parts .st-code pre'); const s = getComputedStyle(p); return [p.textContent, s.fontFamily.includes('Cascadia Mono'), s.fontSize, s.whiteSpace, s.overflowWrap, document.querySelectorAll('#parts .st-code img').length, document.documentElement.scrollWidth <= innerWidth]; })()"
            ),
            ev(
                "(() => { const b = document.querySelector('#parts .st-code .k-btn').getBoundingClientRect(), p = document.querySelector('#parts .st-code').getBoundingClientRect(); return [b.right <= p.right + 1, b.top >= p.top]; })()"
            ),
            {"op": "viewport", "w": 1000, "h": 700},
            wait(200),
            ev(
                "(() => { const b = document.querySelector('#parts .st-code .k-btn').getBoundingClientRect(), p = document.querySelector('#parts .st-code pre').getBoundingClientRect(); return [b.left >= p.right - 2, b.top <= p.top + 12]; })()"
            ),
            click("#parts .st-code .k-btn"),
            wait(300),
            ev("[window.__copied, document.querySelector('#parts .st-code .k-btn').textContent]"),
        ],
        hash_=LAB,
        ready="!!document.querySelector('#parts .st-code')",
    )
    clean(out)
    v = out["v"]
    assert v[0] == [
        cmd,
        True,
        "14px",
        "pre-wrap",
        "anywhere",
        0,
        True,
    ]  # text, never HTML; the code font; no sideways scroll at 320 px
    assert v[1] == [True, True] and v[2] == [
        True,
        True,
    ]  # Copy sits at the top right, above the text when narrow
    assert v[3] == [[cmd], "Copied"]


DSHEET = """(() => { const p = document.querySelector('#st-popup'), s = getComputedStyle(p), r = p.getBoundingClientRect(), b = document.querySelector('#st-popup .dsheet-body');
  return { w: r.width, h: r.height, radius: s.borderTopLeftRadius, shadow: s.boxShadow !== 'none', bodyScroll: b.scrollHeight > b.clientHeight, bodyOverflow: getComputedStyle(b).overflowY,
    scrim: getComputedStyle(document.querySelector('.sheet-scrim')).backgroundColor, frost: getComputedStyle(document.querySelector('.sheet-scrim')).backdropFilter, glass: [s.backdropFilter, s.backgroundColor],
    focus: document.activeElement.id, role: p.getAttribute('role'), label: p.getAttribute('aria-labelledby') }; })()"""
POP_D = "(() => { const p = document.querySelector('#st-popup'); return p ? new DOMMatrix(getComputedStyle(p).transform).d : null; })()"
# the sheet has finished unfolding: no starting style, fully opaque
SETTLED = "(() => { const p = document.querySelector('#st-popup'); return !!p && !p.hasAttribute('data-starting-style') && getComputedStyle(p).opacity === '1'; })()"
# Armed before Escape: when the popup gets data-ending-style, the end value of its transform transition (scaleY heading to 0), else "none".
# Sampling frames lost the fold on a loaded runner (frames 100 ms apart, the fold 160 ms long); a mutation observer cannot miss it.
FOLD_ARM = "window.__fold = null; new MutationObserver(() => { const p = document.querySelector('#st-popup'); if (window.__fold !== null || !p || !p.hasAttribute('data-ending-style')) return; const a = p.getAnimations().find((x) => x.transitionProperty === 'transform'); window.__fold = a ? new DOMMatrix(a.effect.getKeyframes().at(-1).transform).d : 'none'; }).observe(document.documentElement, {subtree: true, attributes: true, attributeFilter: ['data-ending-style']}); 0"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_sheet_sizes_scrolls_unfolds_from_the_top_folds_up_and_is_a_full_screen_sheet_when_narrow(
    tmp_path, url
):
    out = page(
        tmp_path,
        url,
        setup(),
        [
            {"op": "viewport", "w": 1000, "h": 600},
            *SHEET,
            until("!!document.querySelector('#st-popup')"),
            ev(
                "[getComputedStyle(document.querySelector('#st-popup')).transformOrigin.split(' ')[1], "
                + POP_D
                + ", +getComputedStyle(document.querySelector('#st-popup')).opacity]"
            ),
            until_skip(SETTLED),
            ev(DSHEET),
            {"op": "eval", "js": FOLD_ARM, "skip": True},
            key("Escape", "Escape", 27),
            until_skip("window.__fold !== null", 4000),
            ev("window.__fold"),
            until_skip("!document.querySelector('#st-popup')", 4000),
            ev("!!document.querySelector('#st-popup')"),
            {"op": "viewport", "w": 400, "h": 700},
            *SHEET,
            until_skip(SETTLED),
            ev(
                "(() => { const r = document.querySelector('#st-popup').getBoundingClientRect(); return [r.left === 0 && r.width >= innerWidth - 20, r.height, getComputedStyle(document.querySelector('#st-popup')).borderTopLeftRadius]; })()"
            ),
            {"op": "viewport", "w": 1000, "h": 600},
            until_skip(
                "document.querySelector('#st-popup').getBoundingClientRect().width === 640", 10000
            ),
            ev("document.querySelector('#st-popup').getBoundingClientRect().width"),
        ],
        hash_=LAB,
        ready="!!document.querySelector('#st-sheet')",
    )
    clean(out)
    v = out["v"]
    assert (
        v[1][0] == "0px" and v[1][1] <= 1
    )  # it unfolds from its top edge (the 160 ms start itself is too short to catch reliably)
    d = v[2]
    assert (
        d["w"] == 640
        and d["h"] <= 600 * 0.85 + 1
        and d["radius"] in ("28px", "56px")  # the sheet radius, doubled where the squircle exists
        and d["shadow"]
        and d["bodyScroll"]
        and d["bodyOverflow"] == "auto"
    )
    # the glass: a 26 % ink scrim with a 3 px frost, the sheet 80 % card under the SVG refraction (Chromium) and blur(12px) saturate(150%)
    assert (
        d["scrim"] == "rgba(23, 21, 28, 0.26)"
        and d["frost"] == "blur(3px)"
        and d["glass"] == ['url("#kf-glass") blur(12px) saturate(1.5)', "rgba(255, 253, 251, 0.8)"]
    )
    assert d["focus"] == "st-sheet-close" and d["role"] == "dialog" and d["label"]
    assert v[3] is not None and v[3] < 1  # folding up (scaleY heading to 0)
    assert v[4] is False  # gone once the fold is done
    assert (
        v[5] == [True, 700, "0px"]
    )  # under 600 px a full-screen sheet: the full width less a classic scrollbar the page lock leaves as a gutter
    assert v[6] == 640  # wide again, 640


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_animation_runs_after_the_bar_the_sheet_the_toast_or_the_confirm_under_reduced_motion(
    tmp_path, url
):
    none = ev(
        "document.getAnimations().map((a) => a.animationName || a.transitionProperty || a.constructor.name)"
    )
    out = page(
        tmp_path,
        url,
        setup(),
        [
            click("#st-step"),
            wait(400),
            none,
            click("#st-sheet"),
            wait(400),
            none,
            ev("document.getElementById('st-toast').click(); 0"),
            wait(400),
            none,
            ev("document.getElementById('st-confirm').click(); 0"),
            until(DIALOG_OPEN),
            none,
            *ESC,
            none,
            *ESC,
            none,
            click("#local-badge"),
            until("!!document.querySelector('#egress')"),
            wait(400),
            none,
            *ESC,
            none,
            ev(
                "({words: document.querySelector('.st-steps .st-steptext').className.split(' ')[0], sheet: !!document.querySelector('#st-popup'), egress: !!document.querySelector('#egress')})"
            ),
        ],
        hash_=LAB,
        ready="!!document.querySelector('#st-sheet')",
        reduced=True,
    )
    clean(out)
    lists = [x for x in out["v"] if isinstance(x, list)]
    assert len(lists) == 8 and all(x == [] for x in lists), lists
    assert (
        out["v"][-1]
        == {
            "words": "st-steptext",
            "sheet": False,
            "egress": False,
        }
    )  # the fade class may stay (its animation is off, the lists above are empty); both sheets closed at once


# ---- accessibility: the P2-2 harness on every state ----

STATES = {
    "badge-local-only": (eg_payload(registry(False)), "#status"),
    "badge-egress-on": (eg_payload(registry(True, True)), "#status"),
    "parts-story": (eg_payload(), LAB),
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(STATES))
def test_every_badge_and_parts_state_passes_the_accessibility_harness(tmp_path, url, state):
    p, hash_ = STATES[state]
    report = check_a11y(
        url + hash_, tmp_path, ready_js="!!document.querySelector('#local-badge')", init=setup(p)
    )
    assert report["problems"] == [], report["problems"]


AXE_RUN = "axe.run(document, {resultTypes: ['violations']}).then((x) => x.violations.filter((v) => ['serious', 'critical'].includes(v.impact)).map((v) => v.id + ' ' + v.nodes.map((n) => n.target.join(' ')).join(';')))"
DARK = {
    "op": "media",
    "features": [
        {"name": "prefers-color-scheme", "value": "dark"},
        {"name": "prefers-reduced-motion", "value": "no-preference"},
    ],
}
LIGHT = {
    "op": "media",
    "features": [
        {"name": "prefers-color-scheme", "value": "light"},
        {"name": "prefers-reduced-motion", "value": "no-preference"},
    ],
}


def axe_both(open_steps, close_steps=()):
    steps = list(open_steps)
    for mode in (LIGHT, DARK):
        steps += [mode, wait(200), ev(AXE_RUN)]
    return steps + [LIGHT, *close_steps]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_dialog_with_a_toast_and_a_confirm_passes_axe_in_light_and_dark_at_both_widths(
    tmp_path, url
):
    steps = [{"op": "eval", "js": AXE.read_text(encoding="utf-8"), "skip": True}]
    steps += axe_both(OPEN)
    steps += axe_both([ev("document.getElementById('st-error').click(); 0"), wait(400)])
    steps += axe_both(
        [
            ev("document.getElementById('st-confirm').click(); 0"),
            until(DIALOG_OPEN),
        ],
        ESC,
    )
    steps += ESC
    steps += [{"op": "viewport", "w": 320, "h": 700}, *OPEN]
    steps += axe_both([ev("document.getElementById('st-error').click(); 0"), wait(400)], ESC)
    steps += [
        {"op": "viewport", "w": 1440, "h": 900},
        *SHEET,
        until_skip(SETTLED),
    ]  # a DOM click and a wait for the unfold: axe must see the open sheet, not the page behind it
    steps += axe_both([], ESC)
    out = page(
        tmp_path, url, setup(), steps, hash_=LAB, ready="!!document.querySelector('#st-sheet')"
    )
    clean(out)
    found = [x for x in out["v"] if isinstance(x, list)]
    assert len(found) == 10 and all(x == [] for x in found), str(found)


# ---- the sources: text only, the plainest kit, props documented at the top ----

PARTS_FILES = [
    "DialogSheet.tsx",
    "DateLabel.tsx",
    "EgressDialog.tsx",
]
NEW_SOURCES = [SRC / f for f in PARTS_FILES] + [
    SRC / "screens" / "llm.tsx",
    SRC / "LocalBadge.tsx",
    SRC / "settings" / "ui.tsx",
]


def test_the_new_sources_have_no_html_sinks_no_middle_dots_no_arrows_no_fetch_and_no_style_strings():
    for f in NEW_SOURCES:
        t = f.read_text(encoding="utf-8")
        for bad in (
            "innerHTML",
            "dangerouslySetInnerHTML",
            "eval(",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "fetch(",
            "<style",
            "N/A",
        ):
            assert bad not in t, (f.name, bad)
        for ch in ("·", "→", "↻", "◐"):
            assert ch not in t, (f.name, repr(ch))
        assert "transition: none" not in t and 'style="' not in t


def test_the_shared_parts_document_their_props_at_the_top_of_their_files():
    docs = {
        "DialogSheet.tsx": [
            "open",
            "onClose",
            "title",
            "id",
            "titleId",
            "wide",
            "head",
            "footer",
            "initialFocus",
            "bodyId",
            "children",
        ],
        "DateLabel.tsx": ["ts", "words"],
    }
    for f, props in docs.items():
        t = (SRC / f).read_text(encoding="utf-8")
        head = t.split("*/")[0]
        assert t.startswith("/*") and "Props" in head, f
        for prop in props:
            assert re.search(rf"^\s+{prop}\s", head, re.MULTILINE), (f, prop)


def test_the_new_words_are_not_old_words():
    """test_app_js.py's :3624 for the new sources: no old product word (vault, lobe, claim...) reaches the learner. The one new line,
    "Choose a model first.", is the reason the disabled buttons name; it is on the allow list on purpose."""
    from web_data import OLD_PLACES, OLD_WORDS

    allow = {"Choose a model first."}
    texts = []
    for f in NEW_SOURCES:
        t = f.read_text(encoding="utf-8")
        t = re.sub(r"/\*.*?\*/", "", t, flags=re.DOTALL)
        t = re.sub(r"^\s*//.*$", "", t, flags=re.MULTILINE)
        texts += re.findall(
            r"'((?:[^'\\\n]|\\.)*)'|\"((?:[^\"\\\n]|\\.)*)\"|`((?:[^`\\]|\\.)*)`|>([^<>{}\n]+)<", t
        )
    flat = {s.strip() for tup in texts for s in tup if s and " " in s.strip()}
    left = sorted(
        s[:100] for s in flat if s not in allow and (OLD_WORDS.search(s) or OLD_PLACES.search(s))
    )
    assert left == []
    assert "Choose a model first." in (SRC / "screens" / "llm.tsx").read_text(encoding="utf-8")


# ---- Local model ----

SIZES = json.loads(json.dumps(wizard.MODELS))
HW = {"kind": "gpu", "gb": 8.0, "label": "8 GB of graphics memory (NVIDIA)"}


def llm_payload(**kw) -> dict:
    p = {
        "available": True,
        "enabled": False,
        "runner": "ollama",
        "model": "qwen3.5:4b",
        "background_model": None,
        "lms": None,
        "ollama": ["qwen3.5:4b", "qwen3.5:2b"],
        "ollama_state": "running",
        "server_port": None,
        "loaded": [],
        "error": None,
        "models": [
            {"key": "qwen/qwen3.5-2b", "name": "Qwen 3.5 2B", "size": 2 * 10**9, "params": "2B"}
        ],
        "hardware": HW,
        "recommend": SIZES[0],
        "sizes": SIZES,
    }
    p.update(kw)
    return p


def llm_page(tmp_path, url, p, steps, *more, reduced=False, **routes) -> dict:
    init = setup(
        None,
        stub("/api/llm", p),
        stub("/api/llm/settings", {}),
        stub("/api/llm/load", {"job": True}),
        stub("/api/llm/test", {"job": True}),
        *more,
        **routes,
    )
    return page(
        tmp_path,
        url,
        init,
        steps,
        hash_="#llm",
        ready="!!document.querySelector('#llm-runner, #s-llm .st-panel')",
        reduced=reduced,
    )


BOARDS = "[...document.querySelectorAll('#s-llm .st-panel')].map((b) => [b.querySelector('h2').textContent, (b.querySelector('.st-note') || {}).textContent || null, b.querySelectorAll('.kr-row').length])"
SROWS = """[...document.querySelectorAll('%s .kr-row')].map((r) => ({ label: (r.querySelector('.kr-label') || {}).textContent, state: (r.querySelector('.k-state') || {}).textContent || null,
  value: (r.querySelector('.kr-val') || {}).textContent || null, detail: (r.querySelector('.kr-detail') || {}).textContent || null,
  buttons: [...r.querySelectorAll('.kr-acts button, .kr-acts a')].map((b) => [b.getAttribute('aria-label') || b.textContent, b.dataset.variant, b.disabled || null]) }))"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_not_available_is_one_board_with_todays_sentence_and_nothing_else(tmp_path, url):
    out = llm_page(
        tmp_path,
        url,
        {"available": False},
        [ev(BOARDS), ev("document.querySelector('#s-llm .body').textContent")],
    )
    clean(out)
    assert (
        out["v"][0] == [["Local model", None, 0]]
        and out["v"][1] == "Local modelNot available in this version yet."
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_shows_the_runner_the_model_and_the_download_boards_with_todays_words(tmp_path, url):
    p = llm_payload(
        model="qwen3.5:4b",
        loaded=["qwen/qwen3.5-2b"],
        server_port=1234,
        lms="C:\\Users\\x\\.lmstudio\\bin\\lms.exe",
        enabled=True,
    )
    out = llm_page(
        tmp_path,
        url,
        p,
        [
            ev(BOARDS),
            ev(SROWS % "#llm-runner"),
            ev("document.querySelector('#llm-model .lm-on .lm-name').textContent"),
            ev(SROWS % "#llm-model-board"),
        ],
    )
    clean(out)
    boards, runner, trigger, model = out["v"]
    assert [b[0] for b in boards] == [
        "Model settings",
        "Runner",
        "Download an Ollama model",
    ] and boards[0][1] == "chosen: qwen3.5:4b"
    assert [(r["label"], r["state"], r["value"]) for r in runner] == [
        ("Ollama", "Ready", "2 models"),
        ("LM Studio", "Ready", "found"),
        ("LM Studio server", "Ready", "on, port 1234"),
        ("Loaded now", "Ready", "qwen/qwen3.5-2b"),
    ]
    assert (
        runner[1]["detail"] == "C:\\Users\\x\\.lmstudio\\bin\\lms.exe"
        and runner[1]["buttons"] == []
    )
    assert trigger == "qwen3.5:4b"
    assert [r["label"] for r in model if r["label"]][-2:] == [
        "Use the local model",
        "Model for background work (optional)",
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_runner_off_states_and_the_get_lm_studio_link_that_says_it_opens_a_website(
    tmp_path, url
):
    p = llm_payload(ollama=None, ollama_state="not_installed", lms=None, loaded=[], model=None)
    out = llm_page(
        tmp_path,
        url,
        p,
        [
            ev(SROWS % "#llm-runner"),
            ev(
                "(() => { const a = document.querySelector('#llm-runner a'); return [a.getAttribute('href'), a.getAttribute('target'), a.getAttribute('rel'), a.getAttribute('aria-label'), a.textContent, a.dataset.variant]; })()"
            ),
        ],
    )
    clean(out)
    rows, link = out["v"]
    assert [(r["label"], r["state"], r["value"]) for r in rows] == [
        ("Ollama", "Off", "not installed"),
        ("LM Studio", "Off", "not found"),
        ("LM Studio server", "Off", "off"),
        ("Loaded now", "Off", "nothing"),
    ]
    assert link == [
        "https://lmstudio.ai/download",
        "_blank",
        "noopener noreferrer",
        "Get LM Studio, opens a website",
        "Get LM Studio",
        "ghost",
    ]  # quiet, with the icon; the name says where it goes
    for state, word in (("stopped", "installed, not running"), ("running", "running")):
        out = llm_page(
            tmp_path, url, llm_payload(ollama=None, ollama_state=state), [ev(SROWS % "#llm-runner")]
        )
        assert out["v"][0][0]["value"] == word


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_models_are_radio_cards_grouped_by_runner_and_nothing_chosen_disables_the_buttons_with_a_reason(
    tmp_path, url
):
    p = llm_payload(model=None, background_model=None)
    btns = "[...document.querySelectorAll('#llm-model-board .kr-row:has(#llm-need) .kr-acts .k-btn')].map((b) => [b.textContent, b.disabled, b.getAttribute('aria-describedby')])"
    chosen = "[...document.querySelectorAll('#llm-model .lm-on .lm-acts .k-btn')].map((b) => [b.textContent, b.disabled, b.getAttribute('aria-describedby')])"
    need = "[(document.querySelector('#llm-need') || {}).textContent, (document.querySelector('#llm-need') || {}).id]"
    out = llm_page(
        tmp_path,
        url,
        p,
        [
            ev(btns),
            ev(need),
            ev("document.querySelector('#llm-model').getAttribute('aria-label')"),
            ev("document.querySelectorAll('#llm-model .lm-on').length"),
            ev(
                "[...document.querySelectorAll('#llm-model [role=radio]')].map((r) => [r.querySelector('.lm-name').textContent, r.closest('.lm-card').dataset.runner, r.getAttribute('aria-checked')])"
            ),
            click("#llm-model [data-opt='1']"),
            wait(300),
            ev(btns),
            ev(chosen),
            ev(need),
            ev("document.querySelector('#llm-model .lm-on .lm-name').textContent"),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] == [
        ["Save choice", True, "llm-need"],
        ["Load", True, "llm-need"],
        ["Test", True, "llm-need"],
    ]  # disabled as today, the reason tied to each
    assert v[1] == ["Choose a model first.", "llm-need"] and v[2] == "Model" and v[3] == 0
    assert v[4] == [
        ["qwen3.5:4b", "ollama", "false"],
        ["qwen3.5:2b", "ollama", "false"],
        ["qwen/qwen3.5-2b", "lmstudio", "false"],
    ]  # one card per installed model, the runner on each
    assert (
        v[5] == []
        and v[6] == [["Save choice", False, None], ["Load", True, None], ["Test", False, None]]
        and v[7] == [None, None]
        and v[8] == "qwen3.5:2b"
    )  # Ollama model: Load stays off; the buttons moved onto the chosen card


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_every_control_sends_once_shows_busy_and_says_what_happened(tmp_path, url):
    """test_app_js.py :1826's llm part: a double click sends once, a failure is an error toast, the right body and toast each time."""
    p = llm_payload(model="qwen/qwen3.5-2b", runner="lmstudio", enabled=False)
    out = llm_page(
        tmp_path,
        url,
        p,
        [
            ev("window.__stub['/api/job'] = {job: null}; 0"),
            click("#llm-model .lm-on .k-btn[data-variant=primary]"),
            wait(60),
            click("#llm-model .lm-on .k-btn[data-variant=primary]"),
            ev(
                "document.querySelector('#llm-model .lm-on .k-btn[data-variant=primary]').getAttribute('aria-busy')"
            ),
            ev("window.__posts.length"),
            ev(
                "window.__hold = false; window.__resolve(); 0"
            ),  # the answer is held until both clicks are in
            wait(600),
            ev(
                "[window.__posts, document.querySelector('#llm-model .lm-on .k-btn[data-variant=primary]').getAttribute('aria-busy'), document.querySelector('#llm-model .lm-on .k-btn[data-variant=primary]').disabled, "
                + TOASTS
                + "]"
            ),
            ev("window.__posts.length = 0; 0"),
            ev(
                "[...document.querySelectorAll('#llm-model .lm-on .lm-acts button')].find((b) => b.textContent === 'Load').click(); 0"
            ),
            wait(400),
            ev(
                "[...document.querySelectorAll('#llm-model .lm-on .lm-acts button')].find((b) => b.textContent === 'Test').click(); 0"
            ),
            wait(400),
            click("#llm-on [role=checkbox]"),
            until("window.__posts.length >= 3"),
            wait(800),
            ev("[window.__posts, " + TOASTS + "]"),
            ev("window.__posts.length = 0; 0"),
            click("[aria-label='Save: Model for background work']"),
            wait(400),
            ev("[window.__posts, " + TOASTS + "]"),
        ],
        "window.__hold = true; 0",
        fnstub(
            "/api/llm/settings",
            "(o) => (window.__hold ? new Promise((r) => { window.__resolve = () => r({}); }) : {})",
        ),
    )
    clean(out)
    v = out["v"]
    assert v[1] == "true"  # busy (aria-busy) while the answer is awaited, never disabled by it
    assert v[2] == 1  # the double click sent once, while the answer was held
    assert v[4] == [
        [["/api/llm/settings", {"model": "qwen/qwen3.5-2b", "runner": "lmstudio"}]],
        None,
        False,
        ["Saved."],
    ]
    assert v[9][0] == [
        ["/api/llm/load", {"model": "qwen/qwen3.5-2b"}],
        ["/api/llm/test", {}],
        ["/api/llm/settings", {"enabled": True}],
    ]
    assert "Local model on." in v[9][1]
    assert (
        v[11][0] == [["/api/llm/settings", {"background_model": ""}]] and v[11][1][-1] == "Saved."
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_a_failing_answer_is_an_error_toast_for_every_control(tmp_path, url):
    boom = {"status": 400, "json": {"error": "boom /api/llm"}}
    out = llm_page(
        tmp_path,
        url,
        llm_payload(model="qwen3.5:4b"),
        [
            click("#llm-model .lm-on .k-btn[data-variant=primary]"),
            wait(400),
            ev(TOASTS),
            ev("!!document.querySelector('.toast-torn')"),
            click("#llm-on [role=checkbox]"),
            wait(400),
            ev(
                "["
                + TOASTS
                + ", document.querySelector('#llm-on [role=checkbox]').getAttribute('aria-checked'), !!document.querySelector('#llm-on .saved')]"
            ),
        ],
        stub("/api/llm/settings", boom),
    )
    clean(out)
    assert out["v"][0] == ["boom /api/llm"] and out["v"][1] is True
    assert out["v"][2] == [
        ["boom /api/llm"],
        "false",
        False,
    ]  # the box goes back and no Saved mark shows


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_background_model_that_is_gone_shows_not_found_now_in_ink_soft(tmp_path, url):
    out = llm_page(
        tmp_path,
        url,
        llm_payload(background_model="gone-model:1b"),
        [
            ev("document.querySelector('#llm-bg').textContent"),
            click("#llm-bg"),
            until("!!document.querySelector('.st-popup[data-open] .st-item')"),
            wait(250),
            ev(
                "[...document.querySelectorAll('.st-popup [role=option]')].map((o) => o.textContent)"
            ),
        ],
    )
    clean(out)
    assert (
        out["v"][0] == "gone-model:1b (not found now)"
        and out["v"][2][-1] == "gone-model:1b (not found now)"
        and out["v"][2][0] == "Same as the model above"
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_error_note_is_a_row_with_the_torn_edge_and_model_names_are_text_only(tmp_path, url):
    evil = "<img src=x onerror=alert(1)>"
    p = llm_payload(
        error="a cloud model is set", ollama=[evil, "qwen3.5:2b"], loaded=[evil], model=evil
    )
    out = llm_page(
        tmp_path,
        url,
        p,
        [
            ev(SROWS % "#llm-model-board"),
            ev("!!document.querySelector('#llm-model-board .kr-row .st-alert')"),
            ev("document.querySelectorAll('#s-llm img').length"),
            ev("document.querySelector('#llm-model .lm-on .lm-name').textContent"),
            ev("document.querySelector('#llm-runner').textContent.includes('" + evil + "')"),
        ],
    )
    clean(out)
    assert out["v"][0][0]["label"] == "Not used: a cloud model is set" and out["v"][1] is True
    assert out["v"][2] == 0 and out["v"][3] == evil and out["v"][4] is True


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_no_models_yet_says_so_and_draws_no_card(tmp_path, url):
    out = llm_page(
        tmp_path,
        url,
        llm_payload(ollama=[], models=[], model=None),
        [
            ev("document.querySelector('#llm-model-board .kr-label').textContent"),
            ev("document.querySelectorAll('#llm-model, .lm-card').length"),
        ],
    )
    clean(out)
    assert out["v"] == [
        "No models installed yet. Download an Ollama model below, or set one up under Setup, Local model.",
        0,
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_download_board_fills_the_name_confirms_with_size_and_source_and_pulls(tmp_path, url):
    sized = "(o) => ({name: JSON.parse(o.body).name, bytes: 6e9, size: 'about 6 GB', source: 'ollama.com'})"
    out = llm_page(
        tmp_path,
        url,
        llm_payload(),
        [
            ev(SROWS % "#llm-download"),
            click("#llm-download .k-btn[data-variant=primary]"),
            until_skip(  # filled, and 24 characters wide (the width settles after a layout pass)
                "document.querySelector('#llm-pull').value !== '' && document.querySelector('#llm-pull').getBoundingClientRect().width >= 200"
            ),
            ev(
                "[document.querySelector('#llm-pull').value, document.activeElement.id, document.querySelector('#llm-pull').getAttribute('placeholder'), document.querySelector('#llm-pull').getBoundingClientRect().width]"
            ),
            ev(
                "[document.querySelector('#llm-more') && document.querySelector('#llm-more').hidden, document.querySelector('.st-more').getAttribute('aria-expanded')]"
            ),
            click(".st-more"),
            until_skip(  # open, and the chevron has turned
                "document.querySelector('.st-more').getAttribute('aria-expanded') === 'true' && !['none', 'matrix(1, 0, 0, 1, 0, 0)'].includes(getComputedStyle(document.querySelector('.st-more .st-chev')).transform)"
            ),
            ev(
                "[document.querySelector('.st-more').getAttribute('aria-expanded'), getComputedStyle(document.querySelector('.st-more .st-chev')).transform, "
                + SROWS.replace("%s", "#llm-more")
                + "]"
            ),
            click("#llm-more .kr-row:nth-of-type(2) button"),
            wait(200),
            ev("[document.querySelector('#llm-pull').value, document.activeElement.id]"),
            {
                "op": "eval",
                "js": "(() => { const i = document.querySelector('#llm-pull'); const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; set.call(i, ''); i.dispatchEvent(new Event('input', {bubbles: true})); i.focus(); return 1; })()",
            },
            key("Enter", "Enter", 13),
            wait(200),
            ev("[window.__posts.length, " + TOASTS + "]"),
            click("#llm-pull-row .kr-acts button"),
            wait(300),
            ev("[window.__posts, " + TOASTS + "]"),
        ],
        fnstub("/api/llm/size", sized),
        stub("/api/llm/pull", {"job": True}),
    )
    clean(out)
    v = out["v"]
    rows = v[0]
    assert (
        rows[0]["label"] == "This computer"
        and rows[0]["value"] == "8 GB of graphics memory (NVIDIA): Qwen 3.5 2B suits it"
    )
    assert rows[0]["buttons"] == [["Use qwen3.5:2b (about 2 GB)", "primary", None]]
    assert (
        v[1][0] == "qwen3.5:2b"
        and v[1][1] == "llm-pull"
        and v[1][2] == "qwen3.5:4b"
        and v[1][3] >= 200
    )  # "Use" fills the name and moves focus to it; 24 characters wide
    assert v[2][1] == "false"
    assert v[3][0] == "true" and v[3][1] not in (
        "none",
        "matrix(1, 0, 0, 1, 0, 0)",
    )  # the chevron turned
    more = v[3][2]
    assert [r["label"] for r in more] == ["Qwen 3.5 4B", "Qwen 3.5 9B"] and more[0][
        "value"
    ] == "about 3 GB"
    assert more[0]["detail"].startswith(
        "Better one-line summaries. Larger: slower to download and needs a strong laptop"
    )
    assert more[1]["buttons"] == [["Use qwen3.5:9b (about 6 GB)", "secondary", None]]
    assert v[4] == ["qwen3.5:9b", "llm-pull"]
    assert v[6] == [0, []]  # Enter does nothing
    assert v[7] == [[], ["Type a model name first."]]  # an empty name: a toast and nothing sent


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_llm_pull_confirm_names_the_model_size_and_source_and_download_starts_the_job(
    tmp_path, url
):
    sized = "(o) => ({name: JSON.parse(o.body).name, bytes: 6e9, size: 'about 6 GB', source: 'ollama.com'})"
    setname = "(() => { const i = document.querySelector('#llm-pull'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, ' qwen3.5:9b '); i.dispatchEvent(new Event('input', {bubbles: true})); return 1; })()"
    out = llm_page(
        tmp_path,
        url,
        llm_payload(),
        [
            {"op": "eval", "js": setname},
            click("#llm-pull-row .kr-acts button"),
            until(DIALOG_OPEN),
            ev(
                "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent, [...document.querySelectorAll('.dialog-actions button')].map((b) => b.textContent), window.__posts]"
            ),
            click("#confirm-ok"),
            wait(400),
            ev("window.__posts"),
        ],
        fnstub("/api/llm/size", sized),
        stub("/api/llm/pull", {"job": True}),
    )
    clean(out)
    assert out["v"][2] == [
        "Download qwen3.5:9b?",
        "about 6 GB, from ollama.com.",
        ["Cancel", "Download"],
        [["/api/llm/size", {"name": "qwen3.5:9b"}]],
    ]
    assert out["v"][3] == [
        ["/api/llm/size", {"name": "qwen3.5:9b"}],
        ["/api/llm/pull", {"name": "qwen3.5:9b"}],
    ]


# ---- accessibility, motion, screenshots for ----

LLM_STATES = {
    "full": llm_payload(
        model="qwen/qwen3.5-2b",
        runner="lmstudio",
        lms="C:\\lms.exe",
        server_port=1234,
        loaded=["qwen/qwen3.5-2b"],
        enabled=True,
        background_model="qwen3.5:2b",
    ),
    "nothing-chosen": llm_payload(model=None),
    "nothing-installed": llm_payload(
        ollama=None,
        ollama_state="not_installed",
        models=[],
        model=None,
        hardware=None,
        recommend=None,
        sizes=[],
    ),
    "error-and-missing-background": llm_payload(
        error="a cloud model is set", background_model="gone-model:1b"
    ),
    "not-available": {"available": False},
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(LLM_STATES))
def test_every_llm_state_passes_the_accessibility_harness(tmp_path, url, state):
    init = setup(None, stub("/api/llm", LLM_STATES[state]))
    report = check_a11y(
        url + "#llm", tmp_path, ready_js="!!document.querySelector('#s-llm .st-panel')", init=init
    )
    assert report["problems"] == [], report["problems"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_llm_overlays_and_open_states_pass_axe_in_light_and_dark(tmp_path, url):
    steps = [{"op": "eval", "js": AXE.read_text(encoding="utf-8"), "skip": True}]
    sized = "(o) => ({name: 'qwen3.5:9b', bytes: 6e9, size: 'about 6 GB', source: 'ollama.com'})"
    setname = "(() => { const i = document.querySelector('#llm-pull'); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(i, 'qwen3.5:9b'); i.dispatchEvent(new Event('input', {bubbles: true})); return 1; })()"
    steps += axe_both(
        [click("#llm-model .lm-card:nth-child(2) [role=radio]"), wait(300)],
        [click("#llm-model .lm-card:nth-child(1) [role=radio]"), wait(300)],
    )
    steps += axe_both([click(".st-more"), wait(400)])
    steps += axe_both(
        [
            {"op": "eval", "js": setname},
            click("#llm-pull-row .kr-acts button"),
            until(DIALOG_OPEN),
        ],
        [key("Escape", "Escape", 27), wait(400)],
    )
    steps += axe_both(
        [click("#llm-on [role=checkbox]"), until("!!document.querySelector('.saved')")]
    )
    steps += axe_both(
        [{"op": "viewport", "w": 320, "h": 800}, wait(300)],
        [{"op": "viewport", "w": 1440, "h": 900}],
    )
    out = llm_page(
        tmp_path,
        url,
        llm_payload(background_model="gone-model:1b"),
        steps,
        fnstub("/api/llm/size", sized),
    )
    clean(out)
    found = [x for x in out["v"] if isinstance(x, list)]
    assert len(found) == 10 and all(x == [] for x in found), str(found)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_animation_runs_after_any_llm_action_under_reduced_motion(tmp_path, url):
    none = ev(
        "document.getAnimations().map((a) => a.animationName || a.transitionProperty || a.constructor.name)"
    )
    sized = "(o) => ({name: 'qwen3.5:9b', bytes: 6e9, size: 'about 6 GB', source: 'ollama.com'})"
    out = llm_page(
        tmp_path,
        url,
        llm_payload(),
        [
            click("#llm-model .lm-card:nth-child(2) [role=radio]"),
            wait(400),
            none,
            click("#llm-model .lm-card:nth-child(1) [role=radio]"),
            wait(400),
            none,
            click(".st-more"),
            wait(500),
            none,
            click(".st-more"),
            wait(500),
            none,
            click("#llm-model .lm-on .k-btn[data-variant=primary]"),
            wait(500),
            none,
            click("#llm-on [role=checkbox]"),
            wait(500),
            none,
            click("#llm-download .k-btn[data-variant=primary]"),
            wait(300),
            click("#llm-pull-row .kr-acts button"),
            until(DIALOG_OPEN),
            none,
            key("Escape", "Escape", 27),
            wait(500),
            none,
        ],
        fnstub("/api/llm/size", sized),
        reduced=True,
    )
    clean(out)
    lists = [x for x in out["v"] if isinstance(x, list)]
    assert len(lists) == 8 and all(x == [] for x in lists), lists


# ---- the llm source: one fetch path (post and job), the plainest kit ----


def test_the_llm_screen_uses_the_settings_row_post_and_job_only():
    t = (SRC / "screens" / "llm.tsx").read_text(encoding="utf-8")
    assert (
        "<Row " not in t and "fetch(" not in t and "api(" not in t
    )  # no second way to ask the app
    for route in (
        "/api/llm/settings",
        "/api/llm/load",
        "/api/llm/test",
        "/api/llm/size",
        "/api/llm/pull",
    ):
        assert route in t


# ---- screenshots: KEEPFOLD_SHOTS=<folder> (default D:/tmp/pt/w3cdlg-shots), light and dark at 1440 and 320 px ----


def shots(name: str, prefix_steps=()):
    steps = []
    for scheme in ("light", "dark"):
        for w, h in ((1440, 1000), (320, 800)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(400),
                {"op": "shot", "path": str(SHOTS / f"{name}-{scheme}-{w}.png")},
            ]
    return list(prefix_steps) + steps


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(LLM_STATES))
def test_screenshots_of_the_llm_states(tmp_path, url, state):
    SHOTS.mkdir(parents=True, exist_ok=True)
    full = {"op": "viewport", "w": 1440, "h": 2400}
    steps = []
    for scheme in ("light", "dark"):
        for w, h in ((1440, 2200), (320, 4200)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(400),
                {"op": "shot", "path": str(SHOTS / f"llm-{state}-{scheme}-{w}.png")},
            ]
    out = llm_page(tmp_path, url, LLM_STATES[state], [full, *steps])
    clean(out)


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", ["local-only", "egress-on"])
def test_screenshots_of_the_egress_dialog(tmp_path, url, state):
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = eg_payload(registry(state == "egress-on", state == "egress-on"))
    steps = []
    for scheme in ("light", "dark"):
        for w, h in ((1440, 900), (320, 700)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(300),
                {"op": "shot", "path": str(SHOTS / f"egress-badge-{state}-{scheme}-{w}.png")},
            ]
    for scheme in ("light", "dark"):
        for w, h in ((1440, 900), (320, 700)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                *OPEN,
                {"op": "shot", "path": str(SHOTS / f"egress-dialog-{state}-{scheme}-{w}.png")},
                *ESC,
            ]
    out = page(tmp_path, url, setup(p), steps)
    clean(out)


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screenshots_of_the_shared_parts_and_the_toast_in_a_dialog(tmp_path, url):
    SHOTS.mkdir(parents=True, exist_ok=True)
    steps = []
    for scheme in ("light", "dark"):
        for w, h in ((1440, 1100), (320, 1400)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(300),
                {"op": "shot", "path": str(SHOTS / f"parts-{scheme}-{w}.png")},
            ]
    for scheme in ("light", "dark"):
        for w, h in ((1440, 900), (320, 700)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                *OPEN,
                ev("document.getElementById('st-error').click(); 0"),
                wait(500),
                {"op": "shot", "path": str(SHOTS / f"toast-in-dialog-{scheme}-{w}.png")},
                *ESC,
            ]
    out = page(
        tmp_path, url, setup(), steps, hash_=LAB, ready="!!document.querySelector('#st-sheet')"
    )
    clean(out)
