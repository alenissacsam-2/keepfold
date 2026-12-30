# ruff: noqa: E501, F811
"""Needs you answers can be taken back: an answer waits for its POST while a toast offers Undo, Undo puts the card back where it was and
sends nothing, and the count the sidebar, Home and the Needs you page show is one number. The queue itself is tested in
web/scripts/answerQueue.test.mjs; the shared setup is in _web_needs_helpers.py."""

import pytest
from _web_dash_helpers import E, U, run
from _web_dash_helpers import url as dash_url  # noqa: F401  (a fixture)
from _web_dash_home_tiles_helpers import NEEDS, student
from _web_needs_helpers import (
    POSTS,
    READY_CARDS,
    TOASTS,
    N,
    clean,
    pending,
    play,
    rec,
    stub,
    today,
    view,
)
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    click,
    ev,
    live,
    until,
    url,
)
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_dash_home import app

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

HOLD = "window.__kfUndoMs = 60000; 1"  # the tests' dial: a long wait for Undo
SHOWN = "(document.querySelector('.rcard') || {dataset: {}}).dataset.key"
# the rail draws no badge on the page you are on, but says the count to a screen reader
BADGE = "(document.querySelector('.ks-side a.ks-item[href=\"#review\"] .visually-hidden') || {textContent: ''}).textContent.replace(/\\D/g, '')"
UNDO = ".toast .k-btn"
LIVE_UNDO = ".toast:not([data-ending-style]) .k-btn"  # a toast that is closing still sits in the page for its exit
REFRESHES = "window.__calls.filter((c) => c === 'GET /api/review').length"
TEXT = "(document.querySelector('.hm-qtext') || {}).textContent"


def three():
    return view(pending=[pending(1), pending(2), pending(3)], today=today("p1"), count=1, more=3)


def test_undo_on_the_needs_you_page_puts_the_card_back_and_sends_nothing(tmp_path, url):
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", three()),
            {"op": "reload"},
            READY_CARDS,
            rec("/api/review/approve", "{ok: true}"),
            ev(HOLD),
            N("before", SHOWN),
            click("button[aria-label^='Yes, right: Line 1']"),
            until(f"{SHOWN} !== 'pending:p1'", 3000),
            N("toasts", TOASTS),
            N("waiting", "document.querySelector('.rq-lead').textContent.trim()"),
            click(UNDO),
            until(f"{SHOWN} === 'pending:p1'", 3000),
            N("posts", POSTS),
            N("lead", "document.querySelector('.rq-lead').textContent"),
            N("focus", "(document.activeElement.closest('.rcard') || {dataset: {}}).dataset.key"),
        ],
    )
    n = out["n"]
    assert n["before"] == "pending:p1"
    assert n["toasts"] == ["Approved."]  # the toast that carries Undo
    assert n["waiting"] == "2 can wait."  # the answered card no longer counts
    assert n["posts"] == []  # nothing was sent: Undo leaves no change behind
    assert (
        n["lead"].startswith("1 needs you.") and "2 can wait." in n["lead"]
    )  # the card is back, so the count is
    assert n["focus"] == "pending:p1"
    clean(out)


def test_an_answer_that_is_not_undone_is_posted_when_the_hold_ends(tmp_path, url):
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", three()),
            {"op": "reload"},
            READY_CARDS,
            rec("/api/review/approve", "{ok: true}"),
            ev("window.__kfUndoMs = 300; 1"),
            click("button[aria-label^='Yes, right: Line 1']"),
            until("window.__posts.length === 1", 4000),
            N("posts", POSTS),
        ],
    )
    assert out["n"]["posts"] == [["/api/review/approve", {"key": "p1"}]]
    clean(out)


def test_the_page_lead_the_badge_and_home_agree_on_one_count(tmp_path, url):
    # Today's 5 holds one card, three cards wait in all: the count is 1 everywhere, the other two "can wait"
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", three()),
            {"op": "reload"},
            READY_CARDS,
            N("badge", BADGE),
            N("lead", "document.querySelector('.rq-lead b').textContent"),
        ],
    )
    assert out["n"]["badge"] == out["n"]["lead"] == "1"
    clean(out)


def test_undo_on_home_brings_the_question_back_and_a_later_survives_a_reload(tmp_path, dash_url):
    out = run(
        tmp_path,
        dash_url,
        [
            U(
                "ready",
                f"!!document.querySelector('.hm-needs') && {TEXT}.startsWith('Paging exam')",
            ),
            # boot asks for the view twice: Home's own card and the rail's count (after /api/app/welcome); count both before the baseline
            U("booted", f"{REFRESHES} >= 2", 4000),
            E("badge", "document.querySelector('.ks-side .k-badge').textContent"),
            E("hold", HOLD),
            E("r0", REFRESHES),
            click(".hm-no"),
            U("second", f"{TEXT} === 'You prefer morning study. Still true?'", 1500),
            E(
                "toasts",
                "[...document.querySelectorAll('.toast .toast-msg')].map((t) => t.textContent)",
            ),
            E("sent", "window.__posts.length"),
            click(UNDO),
            U("back", f"{TEXT}.startsWith('Paging exam')", 1500),
            E("posts", "window.__posts"),
            E("r1", REFRESHES),
            E("badge2", "document.querySelector('.ks-side .k-badge').textContent"),
            # Later is kept for the session
            click(".hm-later"),
            U("later", f"{TEXT} === 'You prefer morning study. Still true?'", 1500),
            {"op": "reload"},
            U(
                "after",
                f"!!document.querySelector('.hm-needs') && {TEXT} === 'You prefer morning study. Still true?'",
                6000,
            ),
        ],
        init=app(student(), NEEDS),
    )
    v = out["by"]
    assert v["badge"] == v["badge2"] == "4"
    assert v["toasts"] == ["Dismissed. It will not be suggested again."] and v["sent"] == 0
    assert v["posts"] == []  # no answer went out
    assert v["r1"] == v["r0"]  # Undo did not ask the app for a new view: nothing had changed
    assert out["errors"] == [] and out["csp"] == []


def test_a_hovered_toast_keeps_its_undo_and_the_answer_unsent_past_the_hold(tmp_path, url):
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", three()),
            {"op": "reload"},
            READY_CARDS,
            rec("/api/review/approve", "{ok: true}"),
            ev(
                "window.__kfUndoMs = 2500; 1"
            ),  # the toast length: long enough that a loaded machine still hovers it in time
            click("button[aria-label^='Yes, right: Line 1']"),
            until(f"!!document.querySelector('{UNDO}')", 3000),
            {"op": "move", "sel": ".toast"},
            {
                "op": "wait",
                "ms": 4000,
            },  # past the hold and the 1 s a held toast keeps, pointer on the toast
            N("posts_held", POSTS),
            N("undo_shown", f"!!document.querySelector('{UNDO}')"),
            click(UNDO),
            until(f"{SHOWN} === 'pending:p1'", 3000),
            {"op": "moveaway"},
            {"op": "wait", "ms": 1500},
            N("posts", POSTS),
        ],
    )
    n = out["n"]
    assert n["undo_shown"] is True and n["posts_held"] == []  # the answer waited with its toast
    assert n["posts"] == []  # Undo after the hold: still nothing sent
    clean(out)


def test_an_answer_sent_early_takes_its_undo_away(tmp_path, url):
    hide = "Object.defineProperty(document, 'hidden', { value: true, configurable: true }); document.dispatchEvent(new Event('visibilitychange')); 1"
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", three()),
            {"op": "reload"},
            READY_CARDS,
            rec("/api/review/approve", "{ok: true}"),
            ev(HOLD),
            click("button[aria-label^='Yes, right: Line 1']"),
            until(f"{SHOWN} === 'pending:p2'", 3000),
            click("button[aria-label^='Yes, right: Line 2']"),  # a second answer sends the first
            until("window.__posts.length === 1", 3000),
            N("first", POSTS),
            # the first answer's toast closes with its send: one Undo is left, the second answer's
            until(f"document.querySelectorAll('{LIVE_UNDO}').length === 1", 3000),
            N("undos", f"document.querySelectorAll('{LIVE_UNDO}').length"),
            ev(hide),  # a hidden window sends the second, and its toast goes
            until("window.__posts.length === 2", 3000),
            until(f"!document.querySelector('{LIVE_UNDO}')", 3000),
            N("posts", POSTS),
        ],
    )
    n = out["n"]
    assert n["first"] == [["/api/review/approve", {"key": "p1"}]]
    assert n["undos"] == 1
    assert [p[1]["key"] for p in n["posts"]] == ["p1", "p2"]
    clean(out)
