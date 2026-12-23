# ruff: noqa: E501, F811
"""The dashboard Home, third premium pass, in the real browser: a done or idle Due tile that shrinks to its lines, the plans' ring slot, Monday-first charts, the memory edition's
Pick up row and quiet command line, the night brain tile and the first-open arrival. The shared setup is in _web_dash_home_tiles_helpers.py."""

import pytest
from _web_dash_helpers import E, run, url  # noqa: F401  (a fixture)
from _web_dash_home_tiles_helpers import ASKED, HOME, NEEDS, memory, student
from _web_shell_helpers import click, until, wait
from test_app import fakes  # noqa: F401  (a fixture)
from test_web_dash_home import app
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

RUST = {"id": "notes/rust", "title": "Rust ownership", "kind": "concept", "next_due": "2026-12-18"}
EMPTY = {"today": [], "loops": [], "follow_ups": [], "graph": {"nodes": [RUST], "links": []}}

BOXES = """(() => {
  const box = (s) => { const e = document.querySelector(s); if (!e) return null; const b = e.getBoundingClientRect(); return { l: Math.round(b.left), t: Math.round(b.top), r: Math.round(b.right), b: Math.round(b.bottom), h: Math.round(b.height) }; };
  return { due: box('.hm-due'), kept: box('.hm-kept'), grew: box('.hm-grew'), study: box('.hm-studying'), self: getComputedStyle(document.querySelector('.hm-due')).alignSelf,
    rows: document.querySelectorAll('.hm-kept-item').length, text: document.querySelector('.hm-due').innerText.replace(/\\s+/g, ' ').trim() };
})()"""


@pytest.mark.parametrize("reviewed", [7, 0])
def test_a_done_or_idle_due_tile_shrinks_to_its_lines_and_the_plans_move_up_under_it(
    tmp_path, url, reviewed
):
    out = run(
        tmp_path,
        url,
        [until(HOME), wait(600), E("b", BOXES)],
        init=app(student(**EMPTY, reviewed_today=reviewed), NEEDS),
        width=1280,
        height=900,
    )
    v = out["by"]["b"]
    assert v["self"] == "start" and v["due"]["h"] < 300  # 445 px before
    assert (
        v["study"]["l"] == v["due"]["l"] and v["study"]["t"] >= v["due"]["b"]
    )  # the plans sit under it, in its column
    assert (
        v["kept"]["l"] > v["due"]["r"] and v["grew"]["l"] > v["kept"]["r"]
    )  # Just kept and the brain tile run beside both
    assert (
        v["kept"]["b"] == v["study"]["b"] == v["grew"]["b"]
    )  # one bottom edge: no tile ends in a hole
    assert out["errors"] == [] and out["csp"] == []


def test_a_due_tile_with_nothing_after_today_says_so_once_and_one_with_a_next_review_does_not(
    tmp_path, url
):
    quiet = {**EMPTY, "graph": {"nodes": [], "links": []}, "exams": [], "assessments": []}
    said = run(
        tmp_path,
        url,
        [until(HOME), wait(400), E("b", BOXES)],
        init=app(student(**quiet, reviewed_today=0), NEEDS),
    )["by"]["b"]
    assert said["text"] == "Due today Nothing due."
    next_ = run(
        tmp_path,
        url,
        [until(HOME), wait(400), E("b", BOXES)],
        init=app(student(**EMPTY, reviewed_today=0), NEEDS),
    )["by"]["b"]
    assert (
        next_["text"].startswith("Due today Next review on Fri.")
        and "Nothing due." not in next_["text"]
    )


def test_a_taught_row_reads_what_is_missing_then_when_in_one_short_line(tmp_path, url):
    rows = "[...document.querySelectorAll('.hm-due .hm-dr-s')].map((e) => e.textContent)"
    out = run(tmp_path, url, [until(HOME), wait(400), E("s", rows)], init=app(student(), NEEDS))
    assert out["by"]["s"] == [
        "Needs refresh, Due for review",
        "Not checked yet.",
        "Not started, Ready to learn",
    ]
    day = student()
    day["today"][1]["why"] = "Taught yesterday, not yet checked"
    out = run(tmp_path, url, [until(HOME), wait(400), E("s", rows)], init=app(day, NEEDS))
    assert out["by"]["s"][1] == "Not checked yet. Taught yesterday."


RING = """(() => [...document.querySelectorAll('.hm-subj li')].map((li) => { const p = li.querySelector('.hm-pct').getBoundingClientRect(), d = li.querySelector('.hm-open').getBoundingClientRect(); return [Math.round(p.width), Math.round(d.left - li.getBoundingClientRect().left)]; }))()"""


def test_every_plan_row_holds_a_36_px_ring_slot_so_the_titles_start_on_one_edge(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E("r", RING),
            E("off", "document.querySelectorAll('.hm-pct[data-off]').length"),
        ],
        init=app(student(), NEEDS),
    )
    slots = out["by"]["r"]
    assert len(slots) == 3 and {w for w, _ in slots} == {36} and len({x for _, x in slots}) == 1
    assert out["by"]["off"] == 2  # the two paths not started draw an empty dotted ring


WEEK = """(() => ({
  due: document.querySelector('.hm-wkh').textContent, bars: [...document.querySelectorAll('.k-bars-days span')].map((s) => s.textContent),
  kept: document.querySelector('#week-h').textContent, dots: [...document.querySelectorAll('.hm-wk-d')].map((s) => s.textContent),
  label: document.querySelector('.k-bars').getAttribute('aria-label').split(':')[0], earlier: document.querySelectorAll('.hm-wk li[data-earlier]').length,
  today: document.querySelector('.hm-wk li[aria-current]').textContent,
}))()"""


def test_the_two_week_charts_are_named_for_what_they_hold_and_share_one_monday_first_axis(
    tmp_path, url
):
    out = run(
        tmp_path, url, [until(HOME), wait(400), E("w", WEEK)], init=app(student(), NEEDS + ASKED)
    )
    v = out["by"]["w"]
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    assert v["bars"] == days and v["dots"] == days  # short names, never a lone T or S
    assert (
        v["due"] == "Due this week"
        and v["label"] == "Due this week"
        and v["kept"] == "Kept, last 7 days"
    )
    assert (
        v["today"].endswith("Sat") and v["earlier"] == 1
    )  # Sunday 6 Dec is last week's: the window reaches back to it


def test_a_memory_home_with_three_things_kept_drops_the_steps_for_one_quiet_command_line_row(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E(
                "b",
                "[document.querySelectorAll('.hm-start').length, !!document.querySelector('.hm-cli[data-quiet]')]",
            ),
        ],
        init=app(memory(imported=False), ""),
    )
    assert out["by"]["b"] == [0, True]
    new = memory(
        imported=False,
        pages=[],
        feed={"today": [], "week": []},
        brain={"nodes": {"ids": [], "added": {}}},
    )
    out = run(
        tmp_path,
        url,
        [
            until("!!document.querySelector('.hm-start')"),
            E(
                "b",
                "[document.querySelectorAll('.hm-start').length, !!document.querySelector('.hm-cli[data-quiet]')]",
            ),
        ],
        init=app(new, ""),
    )
    assert out["by"]["b"] == [1, False]  # a new vault keeps its first steps


def test_pick_up_leads_the_memory_home_with_the_last_chat_or_note_and_continue_opens_it(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E("t", "document.querySelector('.hm-pickup').innerText.replace(/\\s+/g, ' ')"),
            E(
                "first",
                "document.querySelector('.hm-bento').firstElementChild.className.includes('hm-pickup')",
            ),
            E(
                "ember",
                "document.querySelectorAll('.hm-pickup .k-btn[data-variant=primary]').length",
            ),
            click(".hm-pickup .k-btn"),
            wait(400),
            E("reader", "document.body.dataset.reader"),
        ],
        init=app(memory(), ""),
    )
    v = out["by"]
    assert (
        v["t"].startswith("Pick up An old idea")
        and v["t"].endswith("Continue")
        and v["first"] is True
        and v["ember"] == 0
    )
    assert v["reader"]  # the page is open in the reader


NIGHT = "(() => [getComputedStyle(document.querySelector('.hm-due')).backgroundColor, getComputedStyle(document.querySelector('.hm-grew')).backgroundColor])()"


def test_the_night_brain_tile_is_the_lifted_stone_token_and_stands_apart_from_the_cards(
    tmp_path, url
):
    out = run(
        tmp_path,
        url + "&sky=night",
        [until(HOME), wait(600), E("bg", NIGHT)],
        init=app(student(), NEEDS),
        scheme="dark",
    )
    card, tile = out["by"]["bg"]
    assert (
        tile == "rgb(43, 39, 36)" and card != tile
    )  # --stone-tile at night (it was the day charcoal, the cards' own weight)


ARRIVE = "(() => [document.querySelectorAll('.hm-bento > *, .hm-tail > *').length, [...document.querySelectorAll('.hm-bento > *, .hm-tail > *')].map((e) => e.style.getPropertyValue('--hm-i')).join(',')])()"


def test_the_first_open_of_a_launch_staggers_its_tiles_and_counts_up_to_its_own_value(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("a", ARRIVE),
            E("flag", "document.getElementById('home').hasAttribute('data-arrive')"),
            E("n", "document.querySelector('.hm-due .k-roll').getAttribute('aria-label')"),
            E("old", "document.querySelectorAll('.k-roll-out').length"),
        ],
        init=app(student(), NEEDS + ASKED),
    )
    n, steps = out["by"]["a"]
    assert (
        steps.split(",")[:5] == ["0", "1", "2", "3", "4"] and "6" not in steps
    )  # 40 ms apart, six at most (the AI tile arrives later, off the page's first draw)
    assert (
        out["by"]["flag"] is False and out["by"]["n"] == "5" and out["by"]["old"] == 0
    )  # over in under a second; the count landed on its own value


def test_a_test_named_by_its_company_does_not_say_its_kind_twice(tmp_path, url):
    foot = "document.querySelector('.hm-due-foot .hm-dr-t').textContent"

    def exam(company, kind):
        return {
            "id": "assess/x",
            "company": company,
            "kind": kind,
            "date": "2026-12-14",
            "days_left": 2,
        }

    seen = {}
    for name, e in {
        "twice": exam("Practice OA", "oa"),
        "code": exam("Acme", "oa"),
        "word": exam("Acme", "interview"),
    }.items():
        seen[name] = run(
            tmp_path,
            url,
            [until(HOME), wait(300), E("t", foot)],
            init=app(student(exams=[e]), NEEDS),
        )["by"]["t"]
    assert seen == {
        "twice": "Practice OA, in 2 days",
        "code": "Acme, OA, in 2 days",
        "word": "Acme, interview, in 2 days",
    }
