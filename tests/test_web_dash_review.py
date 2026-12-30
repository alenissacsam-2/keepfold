# ruff: noqa: E501, F811
"""The Study page's in-app review (web/src/dash/study/Review.tsx), in a real headless Chrome or Edge driven by tests/shell_driver.cjs.
Live (the page at /, with the app's answers stubbed in the page) it opens from "Review n due", shows a card's question, reveals the
answer with Space or the button, takes a rating by the keys 1 to 4 or a click, posts {id, rating} and nothing else, moves on, and ends on
the count reviewed; Escape closes it. As a snapshot there is no button and no request. Skipped without node 22+ or a Chromium browser."""

import json
import os
from pathlib import Path

import pytest
from _web_dash_helpers import (  # noqa: F401  (url is a fixture)
    STUB,
    URL,
    E,
    _now_iso,
    _snap,
    clean,
    run,
    url,
)
from _web_dash_home_tiles_helpers import HOME, NEEDS, student
from _web_dash_study_helpers import SKY, STUDY, TODAY, app, study
from _web_shell_helpers import ANIMS_DONE, click, until, wait
from a11y_harness import check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_dash_home import app as home_app
from test_web_dash_home import snap as home_snap
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")

HOSTILE = "<img src=x onerror=alert(1)> [[notes/limits]] <script>alert(2)</script>"
CARDS = [
    {
        "id": "c/b",
        "title": "Deadlocks",
        "question": "What are the four Coffman conditions?",
        "answer": "Mutual exclusion, hold and wait, no preemption, circular wait.",
    },
    {"id": "c/c", "title": "Paging", "question": HOSTILE, "answer": ""},
]
# the app, as the page sees it: GET lists the cards not rated yet; POST records the body and answers with how many are left
STUB_JS = f"""
window.__cards = {json.dumps(CARDS)}; window.__posted = []; window.__fail = 0;
const left = () => window.__cards.filter((c) => !window.__posted.some((p) => p.id === c.id));
window.__stub['/api/study/review'] = (url, o) => {{
  if (!o || !o.method) return {{ cards: left(), due: left().length }};
  if (window.__fail > 0) {{ window.__fail--; return {{ status: 500, json: {{ error: 'no' }} }}; }}
  window.__posted.push(JSON.parse(o.body));
  return {{ recorded: true, due: left().length }};
}};
"""
KEYS = {
    "space": {"op": "key", "key": " ", "code": "Space", "vk": 32},
    "esc": {"op": "key", "key": "Escape", "code": "Escape", "vk": 27},
    **{
        str(n): {"op": "key", "key": str(n), "code": f"Digit{n}", "vk": 48 + n} for n in range(1, 5)
    },
}
CAP_TEXT = "(document.querySelector('.st4-review .k-cap') || { innerText: '' }).innerText"
OPEN = [
    until(f"/about/.test({CAP_TEXT})"),  # the button opens the review once the cards are in
    click(".st4-review button"),
    until("!!document.querySelector('.st4-rv .st4-rv-q')"),
]
TXT = lambda sel: f"(document.querySelector({json.dumps(sel)}) || {{ innerText: null }}).innerText"  # noqa: E731
FOCUS = "document.activeElement.innerText.replace(/\\s+/g, ' ').trim()"
GONE = "!document.querySelector('.st4-rv')"
POSTED = "window.__posted"
X_LEFT = "Math.round(document.querySelector('.st4-rv-x').getBoundingClientRect().left)"
SECTION = "document.querySelector('#view-study').hidden"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_card_shows_its_question_then_the_answer_and_the_keys_rate_it_and_move_on(tmp_path, url):
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            *OPEN,
            E("button", "document.querySelector('.st4-review button').innerText"),
            E("cap", TXT(".st4-review .k-cap")),
            # the dialog scales in for 200 ms (longer on a slow runner); measure the X once it has settled
            until(ANIMS_DONE),
            E("x0", X_LEFT),
            E("n", TXT(".st4-rv-n")),
            E("title", TXT(".st4-rv-c")),
            E("q", TXT(".st4-rv-q")),
            E("focus0", FOCUS),
            E("a0", "document.querySelectorAll('.st4-rv-a p').length"),
            KEYS["1"],  # a rating before the answer is shown is ignored
            E("posted0", POSTED),
            KEYS[
                "space"
            ],  # Space shows the answer; its release must not press the button focus moves to
            until("!!document.querySelector('.st4-rv-a p')"),
            wait(150),
            E("a1", TXT(".st4-rv-a p")),
            E("focus1", FOCUS),
            E("posted1", POSTED),
            KEYS["3"],  # Good; the digit does not switch sections
            until("document.querySelector('.st4-rv-n').innerText === 'Card 2 of 2'"),
            wait(200),
            E("focus2", FOCUS),
            E("posted2", POSTED),
            E("still", SECTION),
            E("q2", TXT(".st4-rv-q")),
            E("imgs", "document.querySelectorAll('.st4-rv img, .st4-rv script, .st4-rv a').length"),
            E("hidden_answer", "document.querySelectorAll('.st4-rv-a p').length"),
            click(".st4-rv .st4-rv-show"),
            E("a2", TXT(".st4-rv-a p")),
            click(".st4-rate:nth-child(4)"),  # Easy
            until("!!document.querySelector('.st4-rv-end')"),
            E("end", TXT(".st4-rv-end .st4-rv-q")),
            E("posted3", POSTED),
            E("x_end", X_LEFT),
            wait(200),
            E("focus_end", FOCUS),
            click(".st4-rv-end .k-btn"),
            until(GONE),
            until(
                "document.querySelector('.st4-review .k-cap').innerText === 'Copies /keepfold review'"
            ),  # nothing is due any more: the button copies the command instead
            E("calls", "window.__calls.filter((c) => c.includes('/api/study'))"),
        ],
        init=app(study(), STUB_JS),
    )
    v = out["by"]
    assert (
        v["button"] == "Start review"
        and v["cap"] == "2 cards, about 4 min"
        and v["n"] == "Card 1 of 2"
        and v["title"] == "Deadlocks"
    )
    assert v["q"] == "What are the four Coffman conditions?"
    assert v["focus0"] == "Show answer" and v["a0"] == 0 and v["posted0"] == []
    assert v["a1"].startswith("Mutual exclusion") and v["focus1"].startswith("Good")
    assert v["posted1"] == []
    assert v["focus2"] == "Show answer"  # focus follows to the next card's one action
    assert v["posted2"] == [{"id": "c/b", "rating": 3}] and v["still"] is False
    assert v["q2"] == HOSTILE and v["imgs"] == 0 and v["hidden_answer"] == 0  # text, not markup
    assert v["a2"] == "No saved answer for this one. Think it through, then rate it."
    assert v["posted3"] == [{"id": "c/b", "rating": 3}, {"id": "c/c", "rating": 4}]
    assert v["x_end"] == v["x0"]  # the close button does not move between a card and the end screen
    assert v["end"] == "You reviewed 2 cards." and v["focus_end"] == "Done"
    assert v["calls"] == [
        "GET /api/study/review",
        "GET /api/study/spotcheck",  # the spot-check card, asked once as the Study page opens
        "POST /api/study/review",
        "POST /api/study/review",
        "GET /api/study/review",
    ]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_escape_closes_the_review_and_a_failed_save_stays_on_the_card_until_it_works(tmp_path, url):
    out = run(
        tmp_path,
        url + SKY,
        [
            *STUDY,
            {"op": "eval", "js": "window.__fail = 1; 1"},
            *OPEN,
            click(".st4-rv .st4-rv-show"),
            click(".st4-rate:nth-child(2)"),
            until("!!document.querySelector('.st4-rv-err')"),
            E("err", TXT(".st4-rv-err")),
            E("n", TXT(".st4-rv-n")),
            E("posted", POSTED),
            KEYS["2"],  # the same card again, now the app answers
            until("document.querySelector('.st4-rv-n').innerText === 'Card 2 of 2'"),
            E("posted2", POSTED),
            E("err2", "document.querySelectorAll('.st4-rv-err').length"),
            KEYS["esc"],
            until(GONE),
            E(
                "open",
                "[document.querySelectorAll('.st4-review button').length, "
                + TXT(".st4-review .k-cap")
                + "]",
            ),
        ],
        init=app(study(), STUB_JS),
    )
    v = out["by"]
    assert (
        v["err"] == "That did not save. Try again."
        and v["n"] == "Card 1 of 2"
        and v["posted"] == []
    )
    assert v["posted2"] == [{"id": "c/b", "rating": 2}] and v["err2"] == 0
    assert v["open"] == [1, "1 card, about 2 min"]  # one card was rated; one is left
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_has_no_review_button_and_calls_nothing(tmp_path):
    f = _snap(tmp_path, study(as_of=_now_iso(), day=TODAY), "review.html")
    out = run(
        tmp_path,
        f + "?sky=day",
        [
            until("!!document.querySelector('#view-home h1')"),
            *STUDY,
            wait(500),
            E("n", "document.querySelectorAll('.st4-rv').length"),
            E("cap", TXT(".st4-review .k-cap")),
            E("calls", "window.__calls"),
        ],
        init=[STUB],
    )
    assert out["by"]["n"] == 0 and out["by"]["calls"] == []
    assert (
        out["by"]["cap"] == "Copies /keepfold review"
    )  # a snapshot has no app to ask: the button copies
    assert out["errors"] == [] and out["csp"] == []  # (a snapshot carries its own style block)


SHOTS = [
    ("1280", 1280, 900),
    ("390", 390, 844),
]


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    for name, w, h in SHOTS:
        steps = [
            {"op": "viewport", "w": w, "h": h},
            *STUDY,
            *OPEN,
            wait(500),
            {"op": "shot", "path": str(d / f"review-question-{name}.png")},
            KEYS["space"],
            until("!!document.querySelector('.st4-rv-a p')"),
            wait(400),
            {"op": "shot", "path": str(d / f"review-answer-{name}.png")},
        ]
        out = run(tmp_path, url + SKY, steps, init=app(study(), STUB_JS))
        assert out["errors"] == [], (name, out["errors"])


# ---- Home's Start review runs the same review in a dialog (premium home pass 2, items 1 and 6) ----

PLAN = json.dumps(student()["today"])
# the app's other half: a rated card leaves today's plan and counts as reviewed today, and the 3-second poll brings both to Home
POLL = f"""
const rate = window.__stub['/api/study/review'];
window.__ver = 1; window.__sec = {{}};
window.__stub['/api/study/review'] = (url, o) => {{
  const r = rate(url, o);
  if (o && o.method) {{ window.__ver++; window.__sec = {{ reviewed_today: window.__posted.length, today: {PLAN}.slice(window.__posted.length) }}; }}
  return r;
}};
window.__stub['/api/home/version'] = () => ({{ v: 'v' + window.__ver, private: false, update: null }});
window.__stub['/api/home/delta'] = () => ({{ v: 'v' + window.__ver, full: false, sections: window.__sec }});
"""
DUE = "document.querySelector('.hm-due')"
COUNT = f"({DUE}.querySelector('.hm-big') || {{ dataset: {{}} }}).dataset.count"
CAP = "document.querySelector('#due-cap').textContent"
OPEN_HOME = [
    until(HOME),
    wait(400),
    click(".hm-due .hm-start"),
    until("!!document.querySelector('.st4-rv .st4-rv-q')"),
]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_home_start_review_opens_the_dialog_keeps_the_digits_and_y_n_s_to_itself_and_a_cancel_is_not_done(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E("cap", CAP),
            E("count0", COUNT),
            E("copy", "(document.querySelector('.hm-due .hm-copy') || {}).textContent"),
            *OPEN_HOME[2:],
            E("copied", "window.__copied"),
            E("q", TXT(".st4-rv-q")),
            E("focus0", FOCUS),
            {
                "op": "key",
                "key": "y",
                "code": "KeyY",
                "vk": 89,
            },  # not a Needs answer while the review is open
            wait(200),
            E("needs", "window.__posts"),
            KEYS["space"],
            until("!!document.querySelector('.st4-rv-a p')"),
            KEYS["3"],
            until("document.querySelector('.st4-rv-n').innerText === 'Card 2 of 2'"),
            E(
                "home", "!!document.querySelector('#home')"
            ),  # the digit rated; it did not switch the section
            KEYS["esc"],
            until(GONE),
            wait(200),
            E("focus1", "document.activeElement.classList.contains('hm-start')"),
            until(f"{COUNT} === '4'"),  # 5 due, one rated
            wait(300),
            E("state", f"{DUE}.dataset.state"),
            E("text", f"{DUE}.innerText.replace(/\\s+/g, ' ')"),
            E("cap1", CAP),
            E("posted", POSTED),
        ],
        init=home_app(student(), NEEDS + STUB_JS + POLL),
    )
    v = out["by"]
    assert v["cap"] == "2 cards, about 4 min. 3 other things are due." and v["count0"] == "5"
    assert (
        v["copy"] == "Copy for Claude" and v["copied"] == []
    )  # the button starts the review; it copies nothing
    assert v["q"] == "What are the four Coffman conditions?" and v["focus0"] == "Show answer"
    assert v["needs"] == [] and v["home"] is True
    assert v["focus1"] is True  # focus goes back to the button that opened it
    assert v["state"] == "due" and "Done for today" not in v["text"]  # half a review is not done
    assert v["cap1"] == "1 card, about 2 min. 3 other things are due."
    assert v["posted"] == [{"id": "c/b", "rating": 3}]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_home_review_to_the_end_rolls_the_count_down_and_says_done_for_today(tmp_path, url):
    two = student(today=student()["today"][:2], loops=[], follow_ups=[])
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E("count0", COUNT),
            *OPEN_HOME[2:],
            KEYS["space"],  # one press after a card swap: one listener reads the current card
            until("!!document.querySelector('.st4-rv-a p')"),
            KEYS["3"],
            until("document.querySelector('.st4-rv-n').innerText === 'Card 2 of 2'"),
            KEYS["space"],  # one press after a card swap: one listener reads the current card
            until("!!document.querySelector('.st4-rv-a p')"),
            KEYS["4"],
            until("!!document.querySelector('.st4-rv-end')"),
            click(".st4-rv-end .k-btn"),
            until(GONE),
            until(f"{DUE}.dataset.state === 'done'"),
            wait(400),
            E("text", f"{DUE}.innerText.replace(/\\s+/g, ' ').trim()"),
            E("focus", "document.activeElement.textContent"),
            E("gone", f"{DUE}.querySelectorAll('.hm-start, .hm-big').length"),
        ],
        init=home_app(two, NEEDS + STUB_JS + POLL.replace(PLAN, json.dumps(two["today"]))),
    )
    v = out["by"]
    assert v["count0"] == "2"
    assert v["text"].startswith("Due today Done for today You reviewed 2 cards.")
    assert (
        v["focus"] == "Done for today" and v["gone"] == 0
    )  # the button went with the last card; focus did not get lost
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_home_is_not_done_while_a_card_is_still_waiting_even_with_an_empty_plan(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E("state", f"{DUE}.dataset.state"),
            E("text", f"{DUE}.innerText.replace(/\\s+/g, ' ')"),
        ],
        init=home_app(
            student(today=[], loops=[], follow_ups=[], reviewed_today=1), NEEDS + STUB_JS
        ),
    )
    assert out["by"]["state"] == "idle" and "Done for today" not in out["by"]["text"]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_home_keeps_copying_the_command_and_says_so(tmp_path):
    f = home_snap(tmp_path, student(as_of=_now_iso(), day=_now_iso()[:10]), "review-home.html")
    out = run(
        tmp_path,
        f,
        [
            until(HOME),
            wait(400),
            E("cap", CAP),
            E("copy", "document.querySelectorAll('.hm-due .hm-copy').length"),
            click(".hm-due .hm-start"),
            wait(300),
            E("copied", "window.__copied"),
            E("n", "document.querySelectorAll('.st4-rv').length"),
            E("calls", "window.__calls"),
        ],
        init=[STUB],
    )
    v = out["by"]
    assert v["cap"] == "Copies /keepfold review" and v["copy"] == 0
    assert v["copied"] == ["/keepfold review"] and v["n"] == 0 and v["calls"] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("sky", ["day", "night"])
@pytest.mark.parametrize("review", [False, True])
def test_home_has_no_axe_problem_with_the_new_rows_and_with_the_review_dialog_open(
    live, tmp_path, sky, review
):
    opened = (
        "document.querySelector('.hm-due .hm-start').click(); new Promise((ok) => { const t = setInterval(() => { if (document.querySelector('.st4-rv .st4-rv-q')) { clearInterval(t); ok(1); } }, 50); })"
        if review
        else None
    )
    r = check_a11y(
        URL % (live.port, live.token) + f"&sky={sky}#home",
        tmp_path,
        ready_js=HOME,
        init=home_app(student(), NEEDS + STUB_JS),
        setup=opened,
    )
    assert r["problems"] == [], r["problems"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_poll_that_shrinks_the_queue_mid_review_does_not_move_the_card(tmp_path, url):
    two = student(today=student()["today"][:2], loops=[], follow_ups=[])
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            *OPEN_HOME[2:],
            KEYS["space"],
            until("!!document.querySelector('.st4-rv-a p')"),
            KEYS["3"],
            until("document.querySelector('.st4-rv-n').innerText === 'Card 2 of 2'"),
            # the 3 s poll brings the rated card's count to Home, which reloads the queue (now one card): this run keeps its own two
            until(f"{COUNT} === '1'", 9000),
            wait(500),
            E("n", "(document.querySelector('.st4-rv-n') || {}).innerText"),
            KEYS["space"],
            until("!!document.querySelector('.st4-rv-a p')"),
            E("a", "document.querySelector('.st4-rv-a p').innerText"),
        ],
        init=home_app(two, NEEDS + STUB_JS + POLL.replace(PLAN, json.dumps(two["today"]))),
    )
    v = out["by"]
    assert v["n"] == "Card 2 of 2" and v["a"]
    clean(out)
