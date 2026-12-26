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
    assert said["text"] == "Due today Nothing due. Copy prep prompt"  # the prep button trails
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


RING = """(() => [...document.querySelectorAll('.hm-studying .hm-subj li')].map((li) => { const p = li.querySelector('.hm-pct').getBoundingClientRect(), d = li.querySelector('.hm-open').getBoundingClientRect(); return [Math.round(p.width), Math.round(d.left - li.getBoundingClientRect().left)]; }))()"""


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
  label: document.querySelector('.k-bars').getAttribute('aria-label').split(':')[0], sunday: document.querySelectorAll('.hm-wk li:last-child .hm-pip').length, kept7: document.querySelectorAll('.hm-wk .hm-pip').length,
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
        and v["kept"] == "Kept this week"
    )
    assert (
        v["today"].endswith("Sat") and v["sunday"] == 0 and v["kept7"] > 0
    )  # the calendar week: the day after today is empty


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


def chat(pid, title, updated):
    return {
        "id": pid,
        "title": title,
        "kind": "chat",
        "cluster": None,
        "summary": None,
        "date": updated[:10],
        "updated": updated,
        "body": "",
        "tags": [],
        "props": {},
        "links": [],
    }


PICK = "(document.querySelector('.hm-pickup') || { innerText: '' }).innerText.replace(/\\s+/g, ' ')"


def test_pick_up_is_the_last_chat_by_updated_and_continue_opens_it(tmp_path, url):
    d = memory()
    d["pages"] = [
        *d["pages"],
        chat("chats/old", "Planning the move", "2026-12-08T10:00:00Z"),
        chat("chats/new", "Rust ownership chat", "2026-12-11T09:00:00Z"),
    ]
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("t", PICK),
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
        init=app(d, ""),
    )
    v = out["by"]
    assert v["t"].startswith("Pick up Rust ownership chat") and v["t"].endswith("Continue")
    assert v["first"] is True and v["ember"] == 0 and v["reader"] == "chats/new"


def test_pick_up_hides_with_no_chat_and_never_repeats_a_page_another_tile_shows(tmp_path, url):
    none = run(tmp_path, url, [until(HOME), E("t", PICK)], init=app(memory(), ""))["by"]["t"]
    assert none == ""  # notes are not picked up: only a chat
    d = memory()
    d["pages"] = [
        *d["pages"],
        chat("chats/old", "Planning the move", "2026-12-08T10:00:00Z"),
        chat("notes/old-idea", "An old idea", "2026-12-11T09:00:00Z"),
    ]
    d["pages"][-1]["kind"] = "chat"  # the page Back on your mind shows is the newest chat
    again = run(tmp_path, url, [until(HOME), E("t", PICK)], init=app(d, ""))["by"]["t"]
    assert again.startswith("Pick up Planning the move")  # the next chat, never the same page twice


STACK = """(() => { const r = (s) => { const e = document.querySelector(s), b = e && e.getBoundingClientRect(); return b && [Math.round(b.left), Math.round(b.top), Math.round(b.width), Math.round(b.height)]; };
  return { people: r('.hm-people'), back: r('.hm-back'), kept: r('.hm-kept'), pair: r('.hm-pair') }; })()"""


def test_one_person_makes_a_short_people_tile_with_the_ideas_right_under_it(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [until(HOME), E("b", STACK)],
        init=app(memory(), NEEDS),
        width=1280,
        height=900,
    )
    p, b, k, w = (out["by"]["b"][x] for x in ("people", "back", "kept", "pair"))
    assert (
        p[3] < 160 and p[3] < k[3] / 2
    )  # as tall as one person (it was as tall as the tile beside it)
    # top and height are each rounded to a pixel by STACK, so their sum can sit 1 px off the true
    # edge (fractional tile heights): compare within 1 px, not exactly
    assert (
        b[0] == p[0] and abs(b[1] - (p[1] + p[3] + 16)) <= 1
    )  # the ideas sit under it, one gap away
    assert (
        w[1] >= k[1] + k[3] - 1 and w[2] > 800
    )  # the week and the day take the row under all three


def test_studying_with_one_path_keeps_its_own_height_and_the_tiles_above_take_the_rest(
    tmp_path, url
):
    d = student()
    d["paths"] = d["paths"][:1]
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E(
                "b",
                "(() => { const r = (s) => { const b = document.querySelector(s).getBoundingClientRect(); return [Math.round(b.top), Math.round(b.height)]; }; return { study: r('.hm-studying'), kept: r('.hm-kept'), due: r('.hm-due') }; })()",
            ),
        ],
        init=app(d, NEEDS),
        width=1280,
        height=900,
    )
    v = out["by"]["b"]
    assert v["study"][1] < 150  # one row, not stretched to the Due tile's height
    # the right block still ends with Due (top and height are rounded apart, so the sums may differ by one px)
    assert abs((v["study"][0] + v["study"][1]) - (v["due"][0] + v["due"][1])) <= 1


FIRST = "(() => { const n = document.querySelector('.hm-needs'), b = document.querySelector('.hm-bento'); return [!!n, n && b ? Math.round(b.getBoundingClientRect().top - n.getBoundingClientRect().bottom) : null]; })()"


def test_the_first_draw_waits_for_the_needs_card_so_the_tiles_never_draw_above_it(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [until("!!document.querySelector('#home .hm-bento')"), E("f", FIRST)],
        init=app(student(), NEEDS),
    )
    card, gap = out["by"]["f"]
    assert (
        card is True and gap >= 0
    )  # the card is there when the first tile is: nothing moves under it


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


# the brain tile stretches beside Just kept (no hole under it), so its constellation takes the free height instead of leaving empty charcoal
GREW_FILL = """(() => { const t = document.querySelector('.hm-grew'), k = [...t.children].map((e) => e.getBoundingClientRect()), s = document.querySelector('.hm-sky').getBoundingClientRect();
  return { tile: Math.round(t.getBoundingClientRect().height), sky: Math.round(s.height), dust: document.querySelectorAll('.hm-dust').length,
    gaps: k.slice(1).map((b, i) => Math.round(b.top - k[i].bottom)) }; })()"""


def test_a_stretched_brain_tile_fills_with_its_constellation_not_empty_space(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            until("!!document.querySelector('.hm-sky')", 8000),
            wait(600),
            E("g", GREW_FILL),
        ],
        init=app(student(), NEEDS),
        width=1440,
        height=900,
    )
    v = out["by"]["g"]
    assert v["tile"] > 300, v  # the grid really stretched it
    assert max(v["gaps"]) <= 48, (
        v
    )  # no empty band between the label, the picture, the count and the sentence
    assert v["sky"] >= 0.4 * v["tile"] and v["dust"] == 24, v
    assert out["errors"] == [] and out["csp"] == []


@pytest.mark.parametrize("make", [student, memory])
def test_on_a_phone_the_brain_tile_keeps_its_natural_height(tmp_path, url, make):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            until("!!document.querySelector('.hm-sky')", 8000),
            wait(600),
            E("g", GREW_FILL),
        ],
        init=app(make(), NEEDS),
        width=430,
        height=932,
    )
    v = out["by"]["g"]
    assert v["tile"] <= 260 and v["sky"] >= 56, v
    assert out["errors"] == [] and out["csp"] == []
