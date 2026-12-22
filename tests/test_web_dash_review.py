# ruff: noqa: E501, F811
"""The Study page's in-app review (web/src/dash/study/Review.tsx), in a real headless Chrome or Edge driven by tests/shell_driver.cjs.
Live (the page at /, with the app's answers stubbed in the page) it opens from "Review n due", shows a card's question, reveals the
answer with Space or the button, takes a rating by the keys 1 to 4 or a click, posts {id, rating} and nothing else, moves on, and ends on
the count reviewed; Escape closes it. As a snapshot there is no button and no request. Skipped without node 22+ or a Chromium browser."""

import json
import os
from pathlib import Path

import pytest
from _web_dash_helpers import STUB, E, _now_iso, _snap, clean, run, url  # noqa: F401  (url is a fixture)
from _web_dash_study_helpers import SKY, STUDY, TODAY, app, study
from _web_shell_helpers import click, until, wait
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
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
OPEN = [
    until("!!document.querySelector('.st4-review')"),
    click(".st4-review"),
    until("!!document.querySelector('.st4-rv .st4-rv-q')"),
]
TXT = lambda sel: f"(document.querySelector({json.dumps(sel)}) || {{ innerText: null }}).innerText"  # noqa: E731
FOCUS = "document.activeElement.innerText.replace(/\\s+/g, ' ').trim()"
GONE = "!document.querySelector('.st4-rv')"
POSTED = "window.__posted"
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
            E("button", "document.querySelector('.st4-review').innerText"),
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
            wait(200),
            E("focus_end", FOCUS),
            click(".st4-rv-end .k-btn"),
            until(GONE),
            until(
                "!document.querySelector('.st4-review')"
            ),  # nothing is due any more: the button goes
            E("calls", "window.__calls.filter((c) => c.includes('/api/study'))"),
        ],
        init=app(study(), STUB_JS),
    )
    v = out["by"]
    assert (
        v["button"] == "Review 2 due with a question"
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
    assert v["end"] == "You reviewed 2 cards." and v["focus_end"] == "Done"
    assert v["calls"] == [
        "GET /api/study/review",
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
                "[document.querySelectorAll('.st4-review').length, " + TXT(".st4-review") + "]",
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
    assert v["open"] == [1, "Review 1 due with a question"]  # one card was rated; one is left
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
            E("n", "document.querySelectorAll('.st4-review, .st4-rv').length"),
            E("calls", "window.__calls"),
        ],
        init=[STUB],
    )
    assert out["by"]["n"] == 0 and out["by"]["calls"] == []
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
