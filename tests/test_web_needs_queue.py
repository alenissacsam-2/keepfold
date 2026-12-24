# ruff: noqa: E501, F811
"""Needs you answers never make the owner wait: a click hands the POST to a serial queue, the card
leaves at once and the next one is ready, each answer ends in a toast (grouped when they finish
together), a failure brings the card back, and the list is asked again once the queue is empty."""

import pytest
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
    READY,
    click,
    ev,
    live,
    until,
    url,
    wait,
)
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

SHOWN = "(document.querySelector('.rcard') || {dataset: {}}).dataset.key"
REFRESHES = "window.__calls.filter((c) => c === 'GET /api/review').length"


def slow(ms: int, answer="{ok: true}") -> str:
    """A POST that takes `ms` (a Create that files dozens of chats)."""
    return f"() => new Promise((r) => setTimeout(() => {{ window.__ended = (window.__ended || 0) + 1; r({answer}); }}, {ms}))"


def test_the_next_card_is_ready_at_once_the_posts_run_in_order_and_the_list_is_asked_once(
    tmp_path, url
):
    three = view(
        pending=[pending(1), pending(2), pending(3)], today=today("p1", "p2", "p3"), count=3, more=3
    )
    left = view(pending=[pending(3)], today=today("p3"), count=1, more=1)
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", three),
            {"op": "reload"},
            READY_CARDS,
            rec("/api/review/approve", slow(2500)),
            N("asked", REFRESHES),
            ev(f"window.__asked = {REFRESHES}; 0"),
            click("button[aria-label^='Yes, right: Line 1']"),
            until(f"{SHOWN} === 'pending:p2'", 1500),
            N(
                "first", "[window.__posts.length, window.__ended || 0]"
            ),  # one POST started, none ended: the card went before its POST did
            click("button[aria-label^='Yes, right: Line 2']"),
            until(f"{SHOWN} === 'pending:p3'", 1500),
            N("second", "window.__posts.length"),  # the second POST waits for the first
            stub("/api/review", left),
            until("window.__posts.length === 2", 3000),
            until(
                f"{REFRESHES} > window.__asked && document.querySelector('.rq-lead b').textContent === '1'",
                4000,
            ),
            wait(300),
            N("posts", POSTS),
            N("refreshed", REFRESHES),
            N("shown", f"[{SHOWN}, document.querySelector('.rq-pos .t-data').textContent]"),
            N("toast", TOASTS),
        ],
    )
    n = out["n"]
    assert n["first"] == [1, 0], n["first"]
    assert n["second"] == 1
    assert n["posts"] == [
        ["/api/review/approve", {"key": "p1"}],
        ["/api/review/approve", {"key": "p2"}],
    ]
    assert (
        n["refreshed"] == n["asked"] + 1
    )  # one fresh GET after the queue emptied, not one per answer
    assert n["shown"] == ["pending:p3", "1 of 1"]
    assert n["toast"] == ["Approved."] or n["toast"] == ["2 answers saved."]
    clean(out)


def test_answers_that_finish_together_share_one_toast_with_the_kinds_own_words(tmp_path, url):
    def pair(n):
        return {
            "key": f"k{n}",
            "why": "x",
            "left": {"page": "core", "id": f"a{n}", "text": f"Left {n}", "section": ""},
            "right": {"page": "preferences", "id": f"b{n}", "text": f"Right {n}"},
        }

    two = view(conflicts=[pair(1), pair(2)], count=0, more=2)
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", two),
            {"op": "reload"},
            READY_CARDS,
            rec("/api/review/conflict", slow(100)),
            ev(
                "document.documentElement.dataset.input = 'key'; 0"
            ),  # a key answers with no fade, as a quick press does
            N(
                "quick",
                """(async () => { for (const n of [1, 2]) { document.querySelector(`button[aria-label^='Keep both: Left ${n}']`).click(); await new Promise((r) => setTimeout(r, 30)); } return window.__posts.length; })()""",
            ),
            stub("/api/review", view(count=0, more=0)),
            until("window.__posts.length === 2", 3000),
            until(f"{TOASTS}.length > 0", 3000),
            N("toast", TOASTS),
            N("posts", POSTS),
        ],
    )
    n = out["n"]
    assert n["toast"] == ["Kept both for 2 pairs."], n
    assert [p[1]["key"] for p in n["posts"]] == ["k1", "k2"]
    clean(out)


def test_a_failed_answer_brings_its_card_back_with_the_error_and_the_next_card_stays_usable(
    tmp_path, url
):
    two = view(pending=[pending(1), pending(2)], today=today("p1", "p2"), count=2, more=2)
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", two),
            {"op": "reload"},
            READY_CARDS,
            rec(
                "/api/review/approve",
                "() => new Promise((r) => setTimeout(() => r({status: 500, json: {error: 'The notes folder is not writable.'}}), 1500))",
            ),
            click("button[aria-label^='Yes, right: Line 1']"),
            until(f"{SHOWN} === 'pending:p2'", 1500),
            N("next", f"[{SHOWN}, document.querySelector('.rq-pos .t-data').textContent]"),
            until(f"{TOASTS}.length > 0", 3000),
            until(f"{SHOWN} === 'pending:p1'", 3000),
            N(
                "back",
                f"[{SHOWN}, document.querySelector('.rq-pos .t-data').textContent, document.activeElement.closest('.rcard') && document.activeElement.closest('.rcard').dataset.key]",
            ),
            N("toast", TOASTS),
        ],
    )
    n = out["n"]
    assert n["next"] == ["pending:p2", "1 of 1"]
    assert n["back"] == ["pending:p1", "1 of 2", "pending:p1"]
    assert n["toast"] == ["The notes folder is not writable."]
    clean(out)


def test_file_all_takes_its_cards_away_at_once_and_the_receipt_toast_follows(tmp_path, url):
    def card(n):
        return {
            "pid": f"c{n}",
            "type": "area",
            "n": 1,
            "chats": [{"id": f"x{n}", "title": f"Chat {n}"}],
            "area": {"id": "a", "title": "Area A"},
            "hub": None,
        }

    v = view(chats=[card(1), card(2)], count=0, more=2)
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", v),
            {"op": "reload"},
            READY_CARDS,
            rec("/api/review/chats/file-all", slow(3000)),
            stub(
                "/api/review", view(count=0, more=0)
            ),  # what the list says once the filing is done
            click(".rq-batch .k-btn"),
            until(
                "!document.querySelector('.rcard')", 1000
            ),  # gone while the 3 s POST is still out
            N(
                "at_once",
                "[window.__posts.length, window.__ended || 0, !!document.querySelector('.rq-clear')]",
            ),
            until("(window.__ended || 0) === 1", 3000),
            N("posts", POSTS),
        ],
    )
    n = out["n"]
    assert n["at_once"] == [
        1,
        0,
        True,
    ]  # the POST went out, has not come back, and the cards are already gone
    assert n["posts"] == [["/api/review/chats/file-all", {}]]
    clean(out)
