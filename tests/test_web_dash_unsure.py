# ruff: noqa: E501, F811
"""The Study tab's unsure list (web/src/dash/study/Unsure.tsx) in a real headless Chrome or Edge driven by tests/shell_driver.cjs.
Live, each concept row of a path has a "Not sure / Skip for now" control: it posts {concept, action: add, reason: unsure} and nothing else, says
"Added to your unsure list" with an Undo, and the topic shows in an "Unsure and skipped" tile beside the progress (count and titles, each with
Remove). The progress tiles do not change. Undo and Remove post {action: remove}. A topic marked elsewhere (the AI app's chat) shows too, as plain
text. A snapshot has no control and calls nothing. Skipped without node 22+ or a Chromium browser."""

import json

import pytest
from _web_dash_helpers import (  # noqa: F401  (url is a fixture)
    STUB,
    E,
    _now_iso,
    _snap,
    clean,
    run,
    url,
)
from _web_dash_study_helpers import SKY, STUDY, TODAY, app, at, study
from _web_shell_helpers import click, until, wait
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")

HOSTILE = "<img src=x onerror=alert(1)> [[notes/limits]] <script>alert(2)</script>"
TITLES = {"c/a": "Scheduling", "c/b": "Deadlocks", "c/c": "Paging", "c/d": HOSTILE}
# the app, as the page sees it: GET lists the open marks, POST records the body and answers with the list as the server folds it
STUB_JS = f"""
window.__titles = {json.dumps(TITLES)}; window.__items = window.__seed || []; window.__posted = [];
window.__stub['/api/study/unsure'] = (url, o) => {{
  if (o && o.method) {{
    const b = JSON.parse(o.body); window.__posted.push(b);
    window.__items = window.__items.filter((x) => x.concept !== b.concept);
    if (b.action !== 'remove') window.__items.unshift({{ concept: b.concept, title: window.__titles[b.concept], reason: b.reason, track: null, day: '{TODAY}' }});
  }}
  return {{ items: window.__items }};
}};
"""


def TXT(sel: str) -> str:
    return f"(document.querySelector({json.dumps(sel)}) || {{ innerText: null }}).innerText.replace(/\\s+/g, ' ').trim()"


ROWS = "[...document.querySelectorAll('#view-study .st4-concepts li')].map((e) => e.innerText.replace(/\\s+/g, ' ').trim())"
TILE = "[...document.querySelectorAll('#view-study .st4-unsure li')].map((e) => e.innerText.replace(/\\s+/g, ' ').trim())"
GAUGE = TXT("#st4-g-h")  # "2 of 4 concepts solid" (the dial itself rolls its number)
CONTROL = "#view-study .st4-concepts .st4-unsure-btn"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_control_marks_a_topic_beside_the_progress_and_undo_and_remove_take_it_back(
    tmp_path, url
):
    out = run(
        tmp_path,
        url + SKY,
        [
            *at("placement"),
            E("gauge0", GAUGE),
            E("tile0", "document.querySelectorAll('#view-study .st4-unsure').length"),
            E(
                "controls",
                "document.querySelectorAll('#view-study .st4-concepts .st4-unsure-btn').length",
            ),
            E("label", f"document.querySelector({json.dumps(CONTROL)}).getAttribute('aria-label')"),
            click(CONTROL),  # the first row: Paging, the weakest concept of the open group
            until("document.querySelectorAll('#view-study .st4-unsure').length === 1"),
            E("posted", "window.__posted"),
            E("tile", TILE),
            E("head", TXT("#view-study .st4-unsure h2")),
            E(
                "toast",
                "document.querySelector('.toast') ? document.querySelector('.toast').innerText.replace(/\\s+/g, ' ').trim() : null",
            ),
            E("gauge1", GAUGE),
            E("on", "document.querySelectorAll('#view-study .st4-concepts .st4-unsure-on').length"),
            E(
                "controls1",
                "document.querySelectorAll('#view-study .st4-concepts .st4-unsure-btn').length",
            ),
            click(".toast .k-btn"),  # Undo
            until("document.querySelectorAll('#view-study .st4-unsure').length === 0"),
            E("posted1", "window.__posted"),
            E(
                "controls2",
                "document.querySelectorAll('#view-study .st4-concepts .st4-unsure-btn').length",
            ),
            click(CONTROL),
            until("document.querySelectorAll('#view-study .st4-unsure').length === 1"),
            click("#view-study .st4-unsure li .k-btn"),  # Remove
            until("document.querySelectorAll('#view-study .st4-unsure').length === 0"),
            E("posted2", "window.__posted.map((p) => p.action)"),
            E("gauge2", GAUGE),
        ],
        init=app(study(), STUB_JS),
    )
    v = out["by"]
    assert v["tile0"] == 0 and v["controls"] == 4 and "Not sure / Skip for now" in v["label"]
    assert v["posted"] == [
        {"concept": "c/c", "action": "add", "reason": "unsure"}
    ]  # nothing else is sent
    assert v["tile"] == ["Paging Not sure Remove"] and v["head"].startswith(
        "Unsure and skipped 1 topic"
    )
    assert v["toast"].startswith("Added to your unsure list") and "Undo" in v["toast"]
    assert v["gauge1"] == v["gauge0"] == v["gauge2"]  # marking never moves the progress
    assert v["on"] == 1 and v["controls1"] == 3
    assert v["posted1"][-1] == {"concept": "c/c", "action": "remove"} and v["controls2"] == 4
    assert v["posted2"] == ["add", "remove", "add", "remove"]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_topic_marked_in_the_chat_shows_as_plain_text(tmp_path, url):
    seed = (
        "window.__seed = [{concept: 'c/d', title: "
        + json.dumps(HOSTILE)
        + ", reason: 'skipped', track: null, day: '2026-12-10'}]; 1"
    )
    out = run(
        tmp_path,
        url + SKY,
        [
            *at("placement"),
            until("document.querySelectorAll('#view-study .st4-unsure').length === 1"),
            E("tile", TILE),
            E(
                "markup",
                "document.querySelectorAll('#view-study .st4-unsure img, #view-study .st4-unsure script, #view-study .st4-unsure a').length",
            ),
            E(
                "user",
                "document.querySelectorAll('#view-study .st4-unsure [data-user-content]').length",
            ),
        ],
        init=app(study(), seed + ";" + STUB_JS),
    )
    v = out["by"]
    assert v["tile"] == [f"{HOSTILE} Skipped Remove"] and v["markup"] == 0 and v["user"] == 1
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_has_no_unsure_control_and_calls_nothing(tmp_path):
    f = _snap(tmp_path, study(as_of=_now_iso(), day=TODAY), "unsure.html")
    out = run(
        tmp_path,
        f + "?sky=day",
        [
            until("!!document.querySelector('#view-home h1')"),
            *STUDY,
            *at("placement"),
            wait(300),
            E(
                "n",
                "document.querySelectorAll('#view-study .st4-unsure, #view-study .st4-unsure-btn').length",
            ),
            E("rows", ROWS),
            E("calls", "window.__calls.filter((c) => c.includes('unsure'))"),
        ],
        init=[STUB],
    )
    assert out["by"]["n"] == 0 and out["by"]["calls"] == []
    assert out["by"]["rows"] and all("Not sure" not in r for r in out["by"]["rows"])
    assert out["errors"] == [] and out["csp"] == []
