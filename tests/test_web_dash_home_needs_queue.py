# ruff: noqa: E501, F811
"""Home's Needs you never makes the owner wait for a save: an answer takes its question away at once and hands the POST to the same
serial queue the Needs you page uses (web/src/answerQueue.ts). The unit test of the queue is web/scripts/answerQueue.test.mjs."""

import pytest
from _web_dash_helpers import E, U, run, url  # noqa: F401  (a fixture)
from _web_dash_home_tiles_helpers import NEEDS, student
from _web_shell_helpers import click
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_dash_home import app
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

TEXT = "(document.querySelector('.hm-qtext') || {}).textContent"

# each of these two answers is held until the test sets window.__go (a timer would lapse on a slow runner, where a click takes seconds); what each did is in window.__posts, and window.__ended says how many came back
SLOW = """
window.__ended = 0; window.__go = false;
for (const p of ['/api/review/dismiss', '/api/review/still'])
  window.__stub[p] = (u, o) => { const b = JSON.parse(o.body); window.__posts.push([p, b]);
    return new Promise((r) => { const t = setInterval(() => { if (!window.__go) return; clearInterval(t); window.__ended++;
      window.__view = { ...window.__view, count: window.__view.count - 1, today: window.__view.today.filter((c) => c.key !== (b.key || b.id)) }; r(window.__view); }, 20); }); };
1
"""


def test_two_quick_answers_on_home_both_apply_in_order_without_waiting(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            U(
                "ready",
                f"!!document.querySelector('.hm-needs') && {TEXT}.startsWith('Paging exam')",
            ),
            E("slow", SLOW),
            click(".hm-no"),  # the first question: dismissed
            U("second", f"{TEXT} === 'You prefer morning study. Still true?'", 600),
            click(".hm-yes"),  # the second: still true
            U("third", f"{TEXT} === 'You told 3 chats: Use short sentences'", 600),
            E(
                "mid", "[window.__posts.length, window.__ended]"
            ),  # one POST started, none came back: nothing waited
            E("go", "window.__go = true; 1"),
            U("both", "window.__ended === 2", 6000),
            E("posts", "window.__posts"),
            E("calls", "window.__calls.filter((c) => c === 'GET /api/review').length"),
            E("text", TEXT),
        ],
        init=app(student(), NEEDS),
    )
    v = out["by"]
    assert v["mid"] == [1, 0]
    assert v["posts"] == [
        ["/api/review/dismiss", {"key": "p1"}],
        ["/api/review/still", {"id": "g1"}],
    ]
    assert v["text"] == "You told 3 chats: Use short sentences"
    assert out["errors"] == [] and out["csp"] == []
