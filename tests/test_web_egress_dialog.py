# ruff: noqa: E501, F811
"""The egress badge and dialog and the shared parts (bar, chips, sheet, toast) in the real browser.
Part 1 of 2; the shared setup is in _web_egress_helpers.py."""

import json
import re

import pytest
from _web_egress_helpers import (
    ESC,
    LAB,
    OPEN,
    SRC,
    STATUS,
    axe_both,
    clean,
    eg_payload,
    page,
    registry,
    setup,
)
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    ANIMS_DONE,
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
from _web_status_helpers import fnstub, stub
from a11y_harness import AXE, check_a11y
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

from keepfold import egress as egress_mod

pytestmark = pytest.mark.usefixtures("home", "fakes")


BADGE = "(() => { const b = document.querySelector('#local-badge'); return b && [b.tagName, b.dataset.on, b.querySelector('#lb-net').textContent, b.querySelector('#lb-apps').textContent, b.getAttribute('aria-busy'), b.title || null]; })()"


BADGE_LOOK = "(() => { const b = document.querySelector('#local-badge'), s = getComputedStyle(b); return [s.boxShadow, getComputedStyle(b.querySelector('#lb-net')).color, getComputedStyle(document.body).color, b.offsetHeight]; })()"


ROWS = """[...document.querySelectorAll('#egress .kr-row')].map((r) => ({ id: r.id, label: r.querySelector('.kr-label').textContent,
  state: r.closest('.eg-group').querySelector('h3').textContent, detail: r.querySelector('.kr-detail').textContent,
  last: (r.querySelector('.kr-val') || {}).textContent || null, stamp: !!r.querySelector('.date-label[tabindex="0"]:not([title])') }))"""


GETS = "window.__urls.filter((u) => u === 'GET /api/egress').length"


ESC_EGRESS = [
    key("Escape", "Escape", 27),
    until("!document.querySelector('#egress')", 4000),
]  # waits for the fold, so a slow machine cannot click the backdrop


SHEET = [
    {"op": "eval", "js": "document.getElementById('st-sheet').click(); 0", "skip": True}
]  # a DOM click: after a viewport change the pointer lands on whatever the reflow put there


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
        "Local, plus update check and phone bot",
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
        "What can leave this computer",
        "egress-title",
        "21.5px",
        "egress-close",
        "Close",
    ]  # Close takes the first focus
    assert len(rows) == len(egress_mod.REGISTRY)
    upd = next(r for r in rows if r["label"].startswith("api.github.com"))
    assert upd["state"] == "Always"
    assert (
        re.fullmatch(r"Last run: \d+ days ago", upd["last"]) and upd["stamp"]
    )  # the exact time rides in a Tip (focusable, no native title)
    assert upd["detail"].startswith(
        "A request for the newest Keepfold version"
    )  # the registry's own words, first letter up
    assert any(r["state"] == "Off" and r["last"] == "Never run" for r in rows)
    assert any(r["state"] == "Only when you click" and r["last"] is None for r in rows)
    loop = [r for r in rows if r["label"].startswith("localhost")]
    assert loop and all(
        r["state"] == "Stays on this computer" and r["last"] is None for r in loop
    )  # a loopback entry has no last run
    assert {r["state"] for r in rows} == {
        "Always",
        "Off",
        "Only when you click",
        "Stays on this computer",
    }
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
    slow = "(() => window.__slow ? new Promise((r) => setTimeout(() => r({rows: window.__eg.rows, apps: 5}), 2500)) : window.__eg)"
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
            click("#update-check [role=switch]"),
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
        "EGRESS_POSTS = ['/api/app/update-check', '/api/phone/set', '/api/phone/forget']" in t
    )  # the second switch has no screen yet: its list is pinned (the phone bot's two are on it)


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
                "[!!document.querySelector('#egress'), ['.ks-chrome', '.ks-wrap > div:not(.gone-bar)', '#jobline'].map((s) => document.querySelector(s).inert), document.querySelector('#gone').textContent.startsWith('The Keepfold app has stopped.')]"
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
                "[document.getElementById('alert-sheet').textContent, document.querySelector('#egress .toast-ic') !== null]"
            ),
            # closing the dialog hands the toast back to the page, which keeps showing it
            key("Escape", "Escape", 27),
            {
                "op": "until",
                "js": "!document.querySelector('#egress')",
                "ms": 4000,
                "skip": True,
            },  # the fold ends first (an answer-less wait keeps v[N] where it was)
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
            # the chips ease between the two looks: mid-way the two colours cross
            until_skip(ANIMS_DONE),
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
        [
            ["Keepfold Tutor", "true"],
            ["My own life and work", "false"],
            ["My team or company", "false"],
        ],
        "group",
        [["Exams", "false"], ["Coding", "false"], ["Writing", "false"]],
    ]
    assert v[1] == [
        "radiogroup",
        [
            ["Keepfold Tutor", "false"],
            ["My own life and work", "true"],
            ["My team or company", "false"],
        ],
        "group",
        [["Exams", "true"], ["Coding", "false"], ["Writing", "true"]],
    ]
    assert v[2] == ["false", "false", "true"]  # pick-any: each press toggles on its own
    assert v[4] == ["false", "false", "true"]  # arrow keys move and choose in the radio group
    assert (
        float(v[5][0][:-2]) >= 16 and v[5][1] >= 32 and v[5][3]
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
            click(
                "#st-sheet-close"
            ),  # a pointer close folds; an Esc (a key) closes with no movement (base.css)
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
        v[1][0] != "0px" and v[1][1] <= 1
    )  # it scales in from its centre (no longer unfolds from the top edge; the start itself is too short to catch reliably)
    d = v[2]
    assert (
        d["w"] == 640
        and d["h"] <= 600 * 0.85 + 1
        and d["radius"] in ("28px", "56px")  # the sheet radius, doubled where the squircle exists
        and d["shadow"]
        and d["bodyScroll"]
        and d["bodyOverflow"] == "auto"
    )
    # a 28 % ink scrim (day --scrim, raised in 6056cfbf) with no frost (the layer on top does the blurring); the sheet holds reading content, so it is matte: the card, no blur, no tint
    assert (
        d["scrim"] == "rgba(23, 21, 28, 0.28)"
        and d["frost"] == "none"
        and d["glass"] == ["none", "rgb(255, 253, 251)"]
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
def test_no_movement_runs_after_the_bar_the_sheet_the_toast_or_the_confirm_under_reduced_motion(
    tmp_path, url
):
    # reduced motion keeps the fades (opacity and colours, 120 ms) and drops everything that moves: any other animation or transition is a failure
    none = ev(
        "document.getAnimations().filter((a) => !/^edge-[tb]$/.test(a.animationName || '')).filter((a) => !a.effect || !a.effect.getKeyframes().every((k) => Object.keys(k).every((p) => /^(offset|easing|composite|computedOffset|opacity|backgroundColor|color|borderColor|outlineColor|fill|stroke)$/.test(p))))"
        ".map((a) => a.animationName || a.transitionProperty || a.constructor.name)"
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
