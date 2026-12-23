# ruff: noqa: E501, F811
"""Needs you in the real browser: the other boards, card buttons, keys and card motion.
Part 2 of 4; the shared setup is in _web_needs_helpers.py."""

import json

import pytest
from _web_needs_helpers import (
    ALL_KINDS,
    CARDS,
    FOCUSED_KEY,
    NEXT_UP,
    POSITION,
    POSTS,
    READY_CARDS,
    TOASTS,
    N,
    clean,
    goto,
    pending,
    play,
    rec,
    stub,
    today,
    view,
    walk,
)
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    READY,
    click,
    ev,
    key,
    live,
    until,
    url,
    wait,
)
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from web_data import _tonight

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]


BOTH = f"[{FOCUSED_KEY}, {POSITION}]"  # the focused card and where it stands in the queue


def test_the_other_card_boards_make_their_cards_with_today_s_words_and_calls(tmp_path, url):
    """Every card kind (Elements): its kind line, text, buttons; the Approve all button on the rules."""
    pairs = [
        {
            "key": "k1",
            "why": "x",
            "left": {"page": "core", "id": "a", "text": "Left", "section": ""},
            "right": {"page": "preferences", "id": "b", "text": "Right"},
        }
    ]
    v = view(
        pending=[pending(1)],
        expired=[{"page": "goals", "id": "e1", "text": "Old goal", "until": "2026-11-01"}],
        conflicts=pairs,
        contra=[
            {
                "key": "c1",
                "by": "a check",
                "a": {
                    "text": "A",
                    "title": "T1",
                    "date": "2026-01-01",
                    "origin": "chat",
                    "path": "a.md",
                },
                "b": {
                    "text": "B",
                    "title": "T2",
                    "date": "2026-02-02",
                    "origin": "note",
                    "path": "b.md",
                },
            }
        ],
        rules=[
            {"key": "r1", "chats": 3, "text": "Be brief", "page": "preferences"},
            {"key": "r2", "chats": 2, "text": "Use SI", "page": "core"},
        ],
        crowded=[
            {"id": "w1", "text": "Crowded line", "page": "core", "cut": 4, "seen": 5, "window": 10}
        ],
        unhealthy=[
            {
                "id": "h1",
                "title": "Bad playbook",
                "reason": "it hurt more than it helped",
                "path": "pb/bad.md",
                "keepable": True,
            }
        ],
        unused=[
            {
                "id": "u1",
                "title": "Idle playbook",
                "calls": 80,
                "since": "2026-10-01",
                "changed": "2026-09-01",
                "path": "pb/idle.md",
            }
        ],
        promote=[{"id": "m1", "text": "Keeps coming back", "page": "preferences"}],
        decisions=[
            {
                "key": "d1",
                "subject": "Use SQLite",
                "project": "kf",
                "date": "2026-12-01",
                "word": "decided",
                "private": True,
            }
        ],
        forget=[
            {
                "key": "f1",
                "text": "tabs",
                "candidates": [{"page": "preferences", "id": "c-e", "text": "Uses tabs"}],
            }
        ],
        imports=[{"key": "i1", "title": "Imported", "page": "p1", "new": "p1-2", "private": True}],
        outside=[{"key": "o1", "page": "core", "section": "Rules", "text": "Outside line"}],
        more=17,
    )
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", v),
            {"op": "reload"},
            READY_CARDS,
            N("cards", CARDS),
            N(
                "approveAll",
                walk(
                    "[...c.querySelectorAll('.rc-acts ~ *, .rc-title ~ .k-btn, button')].filter((x) => /^Approve all/.test(x.textContent)).map((x) => [x.textContent, x.getAttribute('aria-label')])"
                ),
            ),
        ],
    )
    n = out["n"]
    by = {c[3]: c for c in n["cards"]}
    assert (
        by["Line 1"][1:3] == ["Waiting for your approval", "Preferences, Personal"]
        and by["Line 1"][4] == "Suggested 2026-11-20"
        and by["Line 1"][5] == ["Yes, right", "Not right", "Later"]
    )
    assert by["Old goal"][1:5] == [
        "Past their end date",
        "Goals",
        "Old goal",
        "Ended 2026-11-01 Expiring",
    ] and by["Old goal"][5] == ["Retire", "Later"]
    assert by["Left"][4] == "or: Right (Preferences)" and by["Left"][5] == [
        "Keep both",
        "Keep first",
        "Keep second",
        "Later",
    ]
    assert by["A"][2:5] == [
        "T1, 2026-01-01, chat",
        "A",
        "or: B (T2, 2026-02-02, note), a check",
    ] and by["A"][5] == ["Not a clash", "Both hold", "Open page", "Later"]
    assert (
        by["You told 3 chats: Be brief"][2] == "Preferences"
        and by["You told 2 chats: Use SI"][2] == "Core"
        and by["You told 3 chats: Be brief"][5] == ["Yes, right", "Not right", "Later"]
    )
    assert by["Crowded line"][
        4
    ] == "Cut for space in 4 of the 5 primes that offered it, in the last 10 primes" and by[
        "Crowded line"
    ][5] == ["Keep", "Retire", "Later"]
    assert by["Bad playbook"][1:5] == [
        "Stopped serving this playbook",
        "Playbook",
        "Bad playbook",
        "Not served: it hurt more than it helped",
    ] and by["Bad playbook"][5] == ["Keep", "Retire", "Open", "Later"]
    assert by["Idle playbook"][4].startswith(
        "No AI app was served it in the last 80 calls Keepfold keeps (since 2026-10-01); last changed 2026-09-01"
    )
    assert by["Keeps coming back"][5] == ["Pin to Core", "Dismiss", "Later"]
    assert by["Use SQLite"][2:5] == [
        "kf, 2026-12-01",
        "Use SQLite",
        'Matched "decided", private',
    ] and by["Use SQLite"][5] == ["Approve", "Dismiss", "Later"]
    assert (
        by["//forget: tabs"][2] == "Retire the line you meant"
        and by["//forget: tabs"][5] == ["Dismiss", "Later"]
        and by["Uses tabs"][5] == ["Hold to forget", "Later"]
    )
    assert (
        by["Imported"][2] == "Your edited page p1 is kept; the changed file came in as p1-2"
        and by["Imported"][4] == "private"
        and by["Imported"][5] == ["Dismiss", "Later"]
    )
    assert by["Outside line"][2] == "Changed outside Keepfold: keep? me/core, Rules" and by[
        "Outside line"
    ][5] == ["Keep", "Remove", "Later"]
    assert [a for a in n["approveAll"] if a] == [
        [["Approve all", "Approve all 2 repeated corrections"]]
    ] * 2  # on each repeated-correction card
    clean(out)


def _press(label, path, answer):
    """Bring the card with this button forward, press it, and read the calls and toasts that follow."""
    return [
        rec(path, answer),
        goto(f"button[aria-label^='{label}']"),
        click(f"button[aria-label^='{label}']"),
        until("window.__posts.length > 0", 5000),
        until("document.querySelectorAll('.rcard').length === 0", 5000),
        N("p", POSTS),
        N("t", TOASTS),
    ]


def test_forget_it_is_a_hold_button_a_tap_asks_first_and_a_hold_of_1_2_s_retires_the_line(
    tmp_path, url
):
    """4.3-2: the //forget card's irreversible answer is a HoldBtn; a bare click (assistive tech) opens the confirm dialog and posts nothing."""
    after = view(count=0, more=0)
    sel = "button[aria-label^='Hold to forget: Uses tabs']"
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", view(**ALL_KINDS, more=20)),
            {"op": "reload"},
            READY_CARDS,
            rec("/api/review/retire", after),
            goto(sel),
            N("kind", f"document.querySelector({json.dumps(sel)}).classList.contains('k-hold')"),
            N(
                "bare", f"document.querySelector({json.dumps(sel)}).click()"
            ),  # a bare click, as a screen reader sends it
            until("!!document.querySelector('.dialog')", 3000),
            N(
                "tap",
                "[window.__posts.length, document.querySelector('.dialog-title').textContent]",
            ),
            key("Escape", "Escape", 27),
            until("!document.querySelector('.dialog')", 3000),
            {"op": "down", "sel": sel},
            wait(500),
            {"op": "up"},
            wait(300),
            N("early", "window.__posts.length"),
            {"op": "down", "sel": sel},
            wait(1600),
            {"op": "up"},
            until("window.__posts.length > 0", 5000),
            N("held", "window.__posts"),
        ],
    )["n"]
    assert out["kind"] is True
    assert out["tap"] == [0, "Forget this line?"]
    assert out["early"] == 0
    assert out["held"] == [["/api/review/retire", {"id": "c-e"}]]


@pytest.mark.parametrize(
    ("label", "path", "body", "said"),
    [
        ("Yes, right: Line 1", "/api/review/approve", {"key": "p1"}, "Approved."),
        (
            "Not right: Line 1",
            "/api/review/dismiss",
            {"key": "p1"},
            "Dismissed. It will not be suggested again.",
        ),
        ("Retire: Old goal", "/api/review/retire", {"id": "e1"}, "Retired."),
        ("Still true: Studies", "/api/review/still", {"id": "s1"}, "Kept."),
        ("Keep both:", "/api/review/conflict", {"key": "k1", "keep": "both"}, "Kept both."),
        (
            "Keep second: only Right",
            "/api/review/conflict",
            {"key": "k1", "keep": "right"},
            "Kept one; the other is retired.",
        ),
        (
            "Not a clash:",
            "/api/review/contra",
            {"key": "c1", "answer": "dismiss"},
            "Dismissed. It will not be flagged again.",
        ),
        (
            "Yes, right: Be brief",
            "/api/review/rule/approve",
            {"key": "r1"},
            "Added to your preferences.",
        ),
        (
            "Not right: Be brief",
            "/api/review/rule/dismiss",
            {"key": "r1"},
            "Dismissed. It will not be suggested again.",
        ),
        ("Keep it out:", "/api/review/retire", {"id": "u-id"}, "Kept out: the line moved to Past."),
        ("Keep it:", "/api/review/unsafe/keep", {"key": "u1"}, "Kept. AI apps get the line again."),
        (
            "Keep: Outside",
            "/api/review/outside/keep",
            {"key": "o1"},
            "Kept. AI apps get the line from now on.",
        ),
        (
            "Remove: Outside",
            "/api/review/outside/remove",
            {"key": "o1"},
            "Removed. AI apps do not get it.",
        ),
        (
            "Keep and pin:",
            "/api/review/crowded/keep",
            {"id": "w1"},
            "Kept and pinned: AI apps get it first.",
        ),
        (
            "Keep: Bad",
            "/api/review/lesson/keep",
            {"id": "h1"},
            "Kept. Earlier results no longer count.",
        ),
        (
            "Retire: Bad",
            "/api/review/lesson/retire",
            {"id": "h1"},
            "Retired. The page stays; tag it playbook again to bring it back.",
        ),
        ("Keep: Idle", "/api/review/playbook/keep", {"id": "u1"}, "Kept. Asked again in 60 days."),
        ("Pin to Core:", "/api/review/promote/pin", {"id": "m1"}, "Added to your core lines."),
        (
            "Dismiss: Keeps",
            "/api/review/promote/later",
            {"id": "m1"},
            "Not asked again for 6 months.",
        ),
        (
            "Approve: Use SQLite",
            "/api/review/decision/approve",
            {"key": "d1"},
            "Saved as a decision.",
        ),
        (
            "Dismiss: Use SQLite",
            "/api/review/decision/dismiss",
            {"key": "d1"},
            "Dismissed. It will not be suggested again.",
        ),
        (
            "Dismiss: tabs",
            "/api/review/forget/dismiss",
            {"key": "f1"},
            "Dismissed. Nothing was changed.",
        ),
        (
            "Dismiss: Imported",
            "/api/review/import/dismiss",
            {"key": "i1"},
            "Dismissed. Both pages stay as they are.",
        ),
        (
            "Approve all",
            "/api/review/rule/approve-all",
            {"keys": ["r1", "r2"]},
            "Added to your lines.",
        ),
    ],
)
def test_each_card_button_makes_its_call_says_its_toast_and_the_answer_draws_again(
    tmp_path, url, label, path, body, said
):
    after = view(count=0, more=0)
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", view(**ALL_KINDS, more=20)),
            {"op": "reload"},
            READY_CARDS,
            *_press(label, path, after),
            N("cards", "document.querySelectorAll('.rcard').length"),
        ],
    )
    n = out["n"]
    assert n["p"] == [[path, body]], n
    assert n["t"] == [said]
    assert n["cards"] == 0  # the answer replaced the view: the cards are drawn from it
    clean(out)


# ---- the keys and the focus after an action ----


def test_keys_move_between_cards_act_on_the_focused_one_send_it_later_and_focus_returns_to_the_same_place(
    tmp_path, url
):
    cards = [pending(n) for n in (1, 2, 3, 4)]
    tod = today("p1", "p2", "p3", "p4")
    v = view(pending=cards, today=tod, count=4, more=4)
    left = view(
        pending=[cards[0], cards[1], cards[3]], today=[tod[0], tod[1], tod[3]], count=3, more=3
    )  # p3 approved
    last = view(pending=[cards[0], cards[1]], today=tod[:2], count=2, more=2)  # p4 dismissed
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", v),
            {"op": "reload"},
            READY_CARDS,
            wait(200),
            N("tabs", "document.querySelectorAll('.rcard').length"),
            N("start", FOCUSED_KEY),
            # J with nothing focused lands on the card; K from the first stays on it; J moves on
            key("j", "KeyJ", 74),
            N("j1", FOCUSED_KEY),
            key("j", "KeyJ", 74),
            N("j2", BOTH),
            key("k", "KeyK", 75),
            key("k", "KeyK", 75),
            N("k0", BOTH),
            key("j", "KeyJ", 74),
            key("j", "KeyJ", 74),
            N("j2b", BOTH),
            # R has no button on a waiting line: nothing is sent
            rec("/api/review/approve", left),
            key("r", "KeyR", 82),
            wait(200),
            N("r_posts", POSTS),
            # Y answers the focused card (the third): its answer draws, focus stays at its place (now the fourth line)
            key("y", "KeyY", 89),
            until("!document.querySelector('[data-key=\"pending:p3\"]')", 5000),
            wait(200),
            N("y_posts", POSTS),
            N("y_focus", BOTH),
            N("y_toast", TOASTS),
            # S sends the focused card to the back with no call: the next line takes its place and focus
            key("k", "KeyK", 75),
            key("s", "KeyS", 83),
            until("document.querySelector('.rcard').dataset.key === 'pending:p4'", 5000),
            N("s_posts", POSTS),
            N("s_focus", BOTH),
            N("s_list", NEXT_UP),
            # N dismisses the focused card
            rec("/api/review/dismiss", last),
            key("n", "KeyN", 78),
            until("!document.querySelector('[data-key=\"pending:p4\"]')", 5000),
            N("n_posts", "window.__posts.slice(-1)"),
            N("n_focus", FOCUSED_KEY),
            # a card sent to the back stays there while the page is open, even after another page, and is back in place on a reload
            stub("/api/review", v),
            stub("/api/tonight", _tonight([])),
            stub("/api/night", {"passes": []}),
            stub("/api/night/letter", {"lines": [], "morning": False, "week": None}),
            click(".ks-side a[href='#tonight']"),
            wait(300),
            click(".ks-side a[href='#review']"),
            until("document.querySelectorAll('.rcard').length === 1", 5000),
            wait(200),
            N("again", walk("c.getAttribute('data-key')")),
            {"op": "reload"},
            READY_CARDS,
            wait(300),
            N("reloaded", walk("c.getAttribute('data-key')")),
        ],
    )
    n = out["n"]
    assert n["tabs"] == 1 and n["start"] is None  # one card in the page; nothing has focus until J
    assert n["j1"] == "pending:p1" and n["j2"] == ["pending:p2", "2 of 4"]
    assert n["k0"] == ["pending:p1", "1 of 4"] and n["j2b"] == ["pending:p3", "3 of 4"]
    assert n["r_posts"] == []
    assert (
        n["y_posts"] == [["/api/review/approve", {"key": "p3"}]]
        and n["y_focus"] == ["pending:p4", "3 of 3"]
        and n["y_toast"] == ["Approved."]
    )
    assert n["s_posts"] == n["y_posts"]  # Later sends nothing
    assert n["s_focus"] == ["pending:p4", "2 of 3"] and n["s_list"] == ["Line 2", "Line 1"]
    assert n["n_posts"] == [["/api/review/dismiss", {"key": "p4"}]]
    assert n["n_focus"] == "pending:p2"
    assert (
        n["again"] == ["pending:p1", "pending:p3", "pending:p4", "pending:p2"]
        or n["again"][-1] == "pending:p2"
    )
    assert n["reloaded"] == ["pending:p1", "pending:p2", "pending:p3", "pending:p4"]
    clean(out)


def test_a_key_in_a_text_field_or_with_ctrl_is_not_a_card_key_and_a_busy_action_blocks_the_next_key(
    tmp_path, url
):
    cards = [pending(n) for n in (1, 2)]
    v = view(pending=cards, today=today("p1", "p2"), count=2, more=2)
    slow = f"() => new Promise((r) => setTimeout(() => r({json.dumps(view(pending=[cards[1]], today=today('p2'), count=1, more=1))}), 1500))"
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", v),
            {"op": "reload"},
            READY_CARDS,
            wait(200),
            rec("/api/review/approve", slow),
            rec("/api/review/dismiss", view()),
            key("j", "KeyJ", 74),
            {"op": "keydown", "key": "y", "code": "KeyY", "vk": 89, "mod": 2},
            {"op": "keyup", "key": "y", "code": "KeyY", "vk": 89, "mod": 2},
            wait(200),
            N("ctrl", POSTS),
            key("y", "KeyY", 89),
            until(
                "document.querySelector('.rcard [aria-keyshortcuts=Y]').getAttribute('aria-busy') === 'true'"
            ),
            key("n", "KeyN", 78),
            key("j", "KeyJ", 74),
            wait(200),
            N("blocked", POSTS),
            N(
                "busy",
                "document.querySelector('.rcard [aria-keyshortcuts=Y]').getAttribute('aria-busy')",
            ),
            until("document.querySelector('.rcard').dataset.key === 'pending:p2'", 8000),
            N("done", POSTS),
        ],
    )
    n = out["n"]
    assert n["ctrl"] == []  # Ctrl+Y is the browser's
    assert (
        n["blocked"] == [["/api/review/approve", {"key": "p1"}]] and n["busy"] == "true"
    )  # N while Y runs does nothing
    assert n["done"] == [["/api/review/approve", {"key": "p1"}]]
    clean(out)


def test_no_key_acts_while_a_dialog_is_open_or_when_focus_is_outside_the_card(tmp_path, url):
    """Y N R S are the card's keys only while focus is in it and nothing modal is open: a letter typed on
    the page, or into the search, never answers a question behind it."""
    v = view(pending=[pending(1)], today=today("p1"), count=1, more=1)
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", v),
            {"op": "reload"},
            READY_CARDS,
            wait(200),
            rec("/api/review/approve", view()),
            N("blur", "document.activeElement.blur(); document.activeElement === document.body"),
            key("y", "KeyY", 89),
            wait(200),
            N("none", POSTS),
            key("j", "KeyJ", 74),
            N("focus", FOCUSED_KEY),
            {"op": "keydown", "key": "k", "code": "KeyK", "vk": 75, "mod": 2},
            {"op": "keyup", "key": "k", "code": "KeyK", "vk": 75, "mod": 2},
            until(
                "!!document.querySelector('.dialog[data-open], dialog[open], [aria-modal=true]')",
                4000,
            ),
            key("y", "KeyY", 89),
            wait(300),
            N("dialog", POSTS),
        ],
    )
    n = out["n"]
    assert n["none"] == [] and n["focus"] == "pending:p1" and n["dialog"] == []
    clean(out)


def test_a_failed_action_toasts_the_error_keeps_the_card_and_leaves_the_keys_free(tmp_path, url):
    v = view(pending=[pending(1)], today=today("p1"), count=1, more=1)
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", v),
            {"op": "reload"},
            READY_CARDS,
            stub(
                "/api/review/approve",
                {
                    "status": 500,
                    "json": {
                        "error": "The notes folder is not writable. Pick another folder in Setup."
                    },
                },
            ),
            click("button[aria-label^='Yes, right: Line 1']"),
            wait(600),
            N("toast", TOASTS),
            N("cards", "document.querySelectorAll('.rcard').length"),
            N("busy", "document.querySelector('[aria-keyshortcuts=Y]').getAttribute('aria-busy')"),
            N("focus", "document.activeElement.getAttribute('aria-label')"),
        ],
    )
    n = out["n"]
    assert (
        n["toast"] == ["The notes folder is not writable. Pick another folder in Setup."]
        and n["cards"] == 1
        and n["busy"] is None
    )
    assert n["focus"] == "Yes, right: Line 1"  # focus stays on the button that was pressed
    clean(out)


# ---- the card's motion ----


def test_an_approved_card_fades_a_dismissed_one_drops_and_the_next_one_slides_in(tmp_path, url):
    cards = [pending(n) for n in (1, 2, 3)]
    tod = today("p1", "p2", "p3")
    one = view(pending=cards[1:], today=tod[1:], count=2, more=2)
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", view(pending=cards, today=tod, count=3, more=3)),
            {"op": "reload"},
            READY_CARDS,
            wait(200),
            rec("/api/review/approve", one),
            rec("/api/review/dismiss", one),
            # a frame loop in the page records the card's leaving animation (it is 160 ms: a poll from here could miss it)
            {
                "op": "eval",
                "js": """(() => { const loop = () => { const c = document.querySelector('.rcard');
          if (c && c.getAnimations().length && !window.__leave) window.__leave = [c.getAnimations().map((a) => a.effect.getTiming().duration), c.getAnimations().flatMap((a) => Object.keys(a.effect.getKeyframes()[0])).filter((k) => !['offset', 'easing', 'composite', 'computedOffset'].includes(k))];
          requestAnimationFrame(loop); }; loop(); return 0; })()""",
                "skip": True,
            },
            click("button[aria-label^='Yes, right: Line 1']"),
            until("!!window.__leave", 5000),
            N("leave", "window.__leave"),
            until("document.querySelector('.rcard').dataset.key === 'pending:p2'", 5000),
            wait(100),
            N("after", "document.querySelectorAll('.rcard').length"),
            N(
                "enter",
                "[document.querySelector('.rq-stage').getAnimations().length, getComputedStyle(document.querySelector('.rq-stage')).animationName]",
            ),
            rec("/api/review/dismiss", view(pending=[cards[2]], today=[tod[2]], count=1, more=1)),
            N("drop0", "window.__leave = 0"),
            click("button[aria-label^='Not right: Line 2']"),
            wait(80),
            N(
                "drop",
                "(() => { const c = document.querySelector('.rcard'); const a = c.getAnimations()[0]; return [a && a.effect.getTiming().duration, a && Object.keys(a.effect.getKeyframes()[0]).includes('transform')]; })()",
            ),
            until("document.querySelector('.rcard').dataset.key === 'pending:p3'", 5000),
        ],
    )
    n = out["n"]
    # [durations, animated properties]: a short fade, nothing that moves the layout
    assert n["leave"] == [[160], ["opacity"]], n["leave"]
    assert n["after"] == 1 and n["enter"][1] == "rq-in"  # the next card slides in
    assert n["drop"] == [160, True]  # dismiss: a small drop
    clean(out)


def test_under_reduced_motion_a_card_leaves_at_once_and_nothing_is_left_animating(tmp_path, url):
    cards = [pending(n) for n in (1, 2)]
    tod = today("p1", "p2")
    one = view(pending=cards[1:], today=tod[1:], count=1, more=1)
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", view(pending=cards, today=tod, count=2, more=2)),
            {"op": "reload"},
            READY_CARDS,
            wait(200),
            rec("/api/review/approve", one),
            key("j", "KeyJ", 74),
            key("y", "KeyY", 89),
            wait(300),
            N(
                "a",
                "[document.querySelectorAll('.rcard').length, document.getAnimations().filter((a) => !(a.effect.target && a.effect.target.closest('.mascot, [data-eyes]')) && (!(a instanceof CSSTransition) || !/^(opacity|background-color|color|border-color|outline-color|fill|stroke)$/.test(a.transitionProperty))).length, document.querySelectorAll('.slip').length, document.activeElement.getAttribute('data-key')]",
            ),
        ],
        reduced=True,
    )
    n = out["n"]
    assert n["a"][0] == 1 and n["a"][3] == "pending:p2", n[
        "a"
    ]  # instant removal, focus rule unchanged
    assert n["a"][1] == 0 and n["a"][2] == 0, n["a"]
    clean(out)
