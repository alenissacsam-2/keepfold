# ruff: noqa: E501, F811
"""Home's grid, first run, lead, Needs card keys and targets, in the real browser (23 Dec pass, items 3, 4, 5, 7, 8).
Each test measures boxes, roles or text, so it fails on the flex layout and the old copy that it replaced."""

import pytest
from _web_dash_helpers import (  # noqa: F401  (a fixture)
    STUB,
    E,
    U,
    home_data,
    run,
    url,
)
from _web_dash_home_tiles_helpers import (
    ASKED,
    HOME,
    NEEDS,
    memory,
    student,
)
from _web_shell_helpers import click, key, until, wait
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_dash_home import TODAY, app
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

# every tile's box by its hm- class: [left, top, width, height], rounded
BOXES = """(() => { const o = {}; for (const e of document.querySelectorAll('.hm-bento > *, .hm-tail > *, .hm-stack > *')) { const c = [...e.classList].find((x) => x.startsWith('hm-')), b = e.getBoundingClientRect(); o[c] = [Math.round(b.left), Math.round(b.top), Math.round(b.width), Math.round(b.height)]; } return o; })()"""


def _near(a, b, tol=2):
    return abs(a - b) <= tol


def _no_grew(d):
    """A student home whose brain grew nothing this week: the brain tile is not drawn."""
    d["brain"] = {**d["brain"], "nodes": {**d["brain"]["nodes"], "added": {}}}
    return d


# ---- item 3: the two-row bento ----


def test_the_student_bento_is_a_grid_with_due_tall_at_the_left_just_kept_beside_it_and_the_brain_tile_over_the_plans(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E("grid", "getComputedStyle(document.querySelector('.hm-bento')).display"),
            E("b", BOXES),
        ],
        init=app(student(), ASKED),
        width=1280,
        height=800,
    )
    v = out["by"]
    b = v["b"]
    due, kept, grew, study = b["hm-due"], b["hm-kept"], b["hm-grew"], b["hm-studying"]
    assert v["grid"] == "grid"
    assert (
        due[0] < kept[0] < grew[0] and _near(kept[1], grew[1]) and _near(due[1], grew[1])
    )  # Due | Just kept | the brain tile, one row
    assert _near(study[0], grew[0]) and _near(
        study[2], grew[2]
    )  # the plans under the brain tile, one column
    assert _near(study[1], grew[1] + grew[3] + 16)  # directly under it, one gap
    assert _near(
        due[1] + due[3], kept[1] + kept[3]
    )  # Due and Just kept run to the same bottom: no hole under Due
    assert grew[1] + grew[3] <= 800  # the brain tile is whole on the first screen
    assert due[2] >= 320 and _near(due[1], kept[1])
    assert out["errors"] == [] and out["csp"] == []


@pytest.mark.parametrize(
    "name,make,missing",
    [
        ("no brain tile", lambda: _no_grew(student()), "hm-grew"),
        ("no plans", lambda: student(paths=[]), "hm-studying"),
        ("neither", lambda: _no_grew(student(paths=[])), "hm-grew hm-studying"),
    ],
)
def test_each_way_a_tile_can_be_missing_leaves_no_hole_beside_due(
    tmp_path, url, name, make, missing
):
    out = run(
        tmp_path,
        url,
        [until(HOME), wait(500), E("b", BOXES)],
        init=app(make(), ASKED),
        width=1280,
        height=800,
    )
    b = out["by"]["b"]
    assert not any(m in b for m in missing.split()), name
    due, kept = b["hm-due"], b["hm-kept"]
    right = [b[c] for c in ("hm-kept", "hm-grew", "hm-studying") if c in b]
    right_edge = max(r[0] + r[2] for r in right)
    bottom = max(r[1] + r[3] for r in right)
    page_edge = max(v[0] + v[2] for v in b.values())
    assert _near(right_edge, page_edge), (name, "the right tiles reach the page edge", right)
    assert _near(due[1] + due[3], bottom), (name, "Due ends with the last tile beside it")
    if "hm-grew" not in b:
        assert kept[2] > 400, (name, "Just kept takes the two columns")


def test_the_tail_rows_are_twelve_columns_and_stretch(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [until(HOME), wait(500), E("b", BOXES)],
        init=app(student(), NEEDS + ASKED),
        width=1280,
        height=800,
    )
    b = out["by"]["b"]
    people, asked, pair, back = b["hm-people"], b["hm-asked"], b["hm-pair"], b["hm-back"]
    assert _near(people[1], asked[1]), "one row, one top"
    assert (
        people[3] <= asked[3]
    )  # a short People tile (one person) is as tall as it is, not as the tile beside it
    assert _near(pair[1], back[1]) and _near(pair[3], back[3])
    assert 0.45 < people[2] / asked[2] < 0.55  # 4 and 8 of 12
    assert 1.2 < pair[2] / back[2] < 1.6  # 7 and 5 of 12
    assert _near(asked[0] + asked[2], back[0] + back[2])  # both rows end on the same edge


def test_the_memory_edition_stacks_a_few_people_with_the_ideas_in_a_third_column(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E("few", "document.querySelector('.hm-people').dataset.few || ''"),
            E("b", BOXES),
        ],
        init=app(memory(), NEEDS),
        width=1280,
        height=800,
    )
    b = out["by"]["b"]
    kept, grew, people, pair, back = (
        b["hm-kept"],
        b["hm-grew"],
        b["hm-people"],
        b["hm-pair"],
        b["hm-back"],
    )
    assert out["by"]["few"] == "true"  # the demo has one person
    assert _near(kept[1], grew[1]) and _near(grew[1], people[1]) and kept[0] < grew[0] < people[0]
    assert _near(people[0], back[0]) and back[1] > people[1]  # People over the ideas, one column
    assert _near(back[1], people[1] + people[3] + 16)  # the ideas right under the short tile
    assert (
        pair[1] >= kept[1] + kept[3] and pair[2] > kept[2]
    )  # the week and the day take the row under all three


def test_many_people_put_the_memory_edition_in_two_rows_of_three_tiles(tmp_path, url):
    d = memory()
    d["pages"] = [
        *d["pages"],
        *[
            {
                **d["pages"][0],
                "id": f"people/p{i}",
                "title": f"Person {i}",
                "kind": "person",
                "links": [],
            }
            for i in range(4)
        ],
    ]
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E("few", "document.querySelector('.hm-people').dataset.few || ''"),
            E("b", BOXES),
        ],
        init=app(d, NEEDS),
        width=1280,
        height=800,
    )
    b = out["by"]["b"]
    assert out["by"]["few"] == ""
    kept, grew, people, pair, back = (
        b["hm-kept"],
        b["hm-grew"],
        b["hm-people"],
        b["hm-pair"],
        b["hm-back"],
    )
    assert _near(kept[1], grew[1]) and kept[2] > grew[2]  # 7 and 5 of 12
    assert _near(people[1], pair[1]) and _near(pair[1], back[1]) and people[1] > kept[1] + kept[3]


def test_a_phone_keeps_one_column_and_does_not_overflow(tmp_path, url):
    for make in (student, memory):
        out = run(
            tmp_path,
            url,
            [
                until(HOME),
                wait(500),
                E("b", BOXES),
                E("w", "document.documentElement.scrollWidth <= innerWidth"),
            ],
            init=app(make(), ASKED),
            width=375,
            height=812,
        )
        b = out["by"]["b"]
        lefts = {v[0] for k, v in b.items() if k != "hm-back" or make is student}
        assert out["by"]["w"] is True and len(lefts) == 1, make.__name__


# ---- item 4: first run and an empty Home that act ----


def _first_run(edition):
    if edition == "student":
        return home_data(
            edition="student", studies=True, first_run=True, imported=False, connected=False
        )
    return home_data(
        edition="personal", studies=False, first_run=True, imported=False, connected=False
    )


@pytest.mark.parametrize("edition", ["student", "memory"])
def test_the_start_steps_are_rows_with_a_button_and_the_first_is_the_one_ember(
    tmp_path, url, edition
):
    out = run(
        tmp_path,
        url,
        [
            until("!!document.querySelector('.hm-start')"),
            wait(300),
            E(
                "rows",
                "[...document.querySelectorAll('.hm-start li')].map((li) => [li.querySelector('.hm-step').textContent, (li.querySelector('.hm-go') || {}).textContent, (li.querySelector('.hm-go') || {}).dataset && li.querySelector('.hm-go').dataset.variant, (li.querySelector('.hm-go') || {}).getAttribute && li.querySelector('.hm-go').getAttribute('href')])",
            ),
            E("ember", "document.querySelectorAll('#home .k-btn[data-variant=primary]').length"),
            E("text", "document.querySelector('.hm-start').innerText"),
            E(
                "cli",
                "(() => { const d = document.querySelector('.hm-cli'); return [d.open, d.querySelector('summary').textContent, d.querySelector('summary').getBoundingClientRect().height >= 40]; })()",
            ),
            E(
                "small",
                "[...document.querySelectorAll('.hm-go')].map((b) => Math.round(b.getBoundingClientRect().height))",
            ),
        ],
        init=app(_first_run(edition), ASKED),
        width=1280,
        height=800,
    )
    v = out["by"]
    titles = [r[0] for r in v["rows"]]
    if edition == "student":
        assert titles == ["Add your next test", "Connect an AI app", "Add your history"]
        assert [r[1] for r in v["rows"]] == ["Add a test", "Connect", "Add history"]
    else:
        assert [r[1] for r in v["rows"]] == ["Add history", "Connect", "Ask Chat"]
    assert [r[2] for r in v["rows"]] == ["primary", "secondary", "secondary"]
    assert [r[3] for r in v["rows"][1:]] == [
        "#connect",
        "#setup" if edition == "student" else "#chat",
    ]
    assert (
        v["ember"] == 1
    )  # Due's button is hidden at zero: the first step carries the page's one ember
    for gone in ("Setup →", "assessments/", "keepfold import", "In the Keepfold app"):
        assert gone not in v["text"].split("Use the command line")[0], gone
    assert v["cli"] == [
        False,
        "Use the command line",
        True,
    ]  # the terminal way is a closed disclosure
    assert all(h >= 32 for h in v["small"])
    assert out["errors"] == [] and out["csp"] == []


def test_add_a_test_points_the_dock_at_an_example_and_puts_the_cursor_in_it(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until("!!document.querySelector('.hm-start')"),
            click(".hm-start .hm-go"),
            wait(300),
            E("focus", "[document.activeElement.className, document.activeElement.placeholder]"),
            E("blur", "document.activeElement.blur(); 1"),
            wait(200),
            E("after", "document.querySelector('.ks-dock-input').placeholder"),
        ],
        init=app(_first_run("student"), ASKED),
        width=1280,
        height=800,
    )
    assert out["by"]["focus"] == ["ks-dock-input", "Tell Keepfold: DSA exam on 14 Dec"]
    assert out["by"]["after"] == "Ask or keep anything"  # the example goes when the box loses focus


def test_a_new_memory_vault_draws_the_steps_and_one_quiet_line_and_no_empty_tile(tmp_path, url):
    d = _first_run("memory")
    d["pages"] = []
    d["brain"] = {"nodes": {"ids": []}}
    out = run(
        tmp_path,
        url,
        [
            until("!!document.querySelector('.hm-start')"),
            wait(400),
            E(
                "tiles",
                "[...document.querySelectorAll('#home .k-tile')].map((e) => e.className.split(' ').find((c) => c.startsWith('hm-')))",
            ),
            E(
                "quiet",
                "(() => { const q = document.querySelector('.hm-quiet'); return [q.textContent, getComputedStyle(q).display]; })()",
            ),
            E(
                "zeros",
                "[...document.querySelectorAll('#home *')].filter((e) => !e.children.length && /^\\+?0$/.test(e.textContent.trim())).length",
            ),
            E("nothing", "/Nothing/.test(document.getElementById('home').innerText)"),
        ],
        init=app(d, ASKED),
        width=1280,
        height=800,
    )
    v = out["by"]
    assert (
        v["tiles"] == ["hm-start"]
        and v["quiet"][0] == "What you keep will show up here."
        and v["quiet"][1] != "none"
    )
    assert v["zeros"] == 0 and v["nothing"] is False


def test_the_quiet_line_goes_when_a_tile_is_drawn_and_no_bare_zero_shows_outside_due(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E("q", "getComputedStyle(document.querySelector('.hm-quiet')).display"),
        ],
        init=app(memory(), NEEDS),
        width=1280,
        height=800,
    )
    assert out["by"]["q"] == "none"
    # a student who grew nothing this week: no "+0" tile, and no zero outside the Due tile
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E(
                "zeros",
                "[...document.querySelectorAll('#home *:not(.hm-due *)')].filter((e) => !e.children.length && /^\\+?0$/.test(e.textContent.trim())).length",
            ),
            E("grew", "!!document.querySelector('.hm-grew')"),
        ],
        init=app(_no_grew(student()), ASKED),
        width=1280,
        height=800,
    )
    assert out["by"]["zeros"] == 0 and out["by"]["grew"] is False


def test_a_snapshot_shows_the_steps_without_buttons_that_go_nowhere(tmp_path):
    from _web_dash_helpers import _now_iso
    from test_web_dash_home import snap

    d = _first_run("student")
    d["as_of"], d["day"] = _now_iso(), _now_iso()[:10]
    out = run(
        tmp_path,
        snap(tmp_path, d, "first.html"),
        [
            until("!!document.querySelector('.hm-start')"),
            wait(300),
            E("go", "document.querySelectorAll('.hm-go').length"),
        ],
        init=[STUB],
        width=1280,
        height=800,
    )
    assert out["by"]["go"] == 0 and out["errors"] == []


# ---- item 5: one lead sentence ----


def test_the_student_lead_is_one_sentence_balanced_and_has_no_approvals_or_test_sentence(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E("lead", "document.querySelector('.ks-lead').textContent"),
            E("bold", "[...document.querySelectorAll('.ks-lead b')].map((b) => b.textContent)"),
            E("wrap", "getComputedStyle(document.querySelector('.ks-lead')).textWrap"),
        ],
        init=app(student(), NEEDS + ASKED),
        width=1280,
        height=800,
    )
    v = out["by"]
    assert v["lead"] == "5 reviews due today, about 10 min." and v["bold"] == ["5 reviews", "10"]
    assert v["wrap"] in ("balance", "balance balance")


def test_the_test_line_does_not_depend_on_the_first_open_of_the_day(tmp_path, url):
    for _ in range(2):
        out = run(
            tmp_path,
            url,
            [until(HOME), wait(400), E("lead", "document.querySelector('.ks-lead').textContent")],
            init=app(student(), NEEDS),
            width=1280,
            height=800,
        )
        assert "test" not in out["by"]["lead"] and "approval" not in out["by"]["lead"]


def test_the_memory_lead_says_things_and_not_lines(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            U("lead", "document.querySelector('.ks-lead').textContent.includes('to confirm')"),
            E("lead", "document.querySelector('.ks-lead').textContent"),
        ],
        init=app(memory(), NEEDS),
        width=1280,
        height=800,
    )
    assert out["by"]["lead"] == "You kept 7 things this week. 4 things about you to confirm."


def test_the_needs_card_has_one_meta_line(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until("!!document.querySelector('.hm-needs')"),
            E(
                "first",
                "[...document.querySelectorAll('.hm-needs .hm-qkind')].map((e) => e.textContent)",
            ),
            click(".hm-later"),
            U("next", "document.querySelector('.hm-qtext').textContent.startsWith('You prefer')"),
            E(
                "second",
                "[...document.querySelectorAll('.hm-needs .hm-qkind')].map((e) => e.textContent)",
            ),
        ],
        init=app(student(), NEEDS),
        width=1280,
        height=800,
    )
    assert out["by"]["first"] == ["Keepfold’s guess. You have not confirmed it."]
    assert len(out["by"]["second"]) == 1 and "guess" not in out["by"]["second"][0]


# ---- item 7: Y, N and S only while focus is in the card; targets ----


def test_y_n_and_s_act_only_while_focus_is_inside_the_needs_card(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until("!!document.querySelector('.hm-needs')"),
            wait(300),
            E(
                "shortcuts",
                "[...document.querySelectorAll('.hm-acts .k-btn')].map((b) => b.getAttribute('aria-keyshortcuts'))",
            ),
            key("y", "KeyY", 89),
            key("s", "KeyS", 83),
            wait(400),
            E(
                "outside",
                "[window.__posts.length, document.querySelector('.hm-needs-h').textContent]",
            ),
            E(
                "into",
                "document.querySelector('.hm-later').focus(); document.activeElement.className",
            ),
            key("s", "KeyS", 83),
            wait(500),
            E(
                "snoozed",
                "document.querySelector('.hm-qtext').textContent.startsWith('You prefer')",
            ),
            click(".ks-dock-input"),
            key("y", "KeyY", 89),
            wait(300),
            E("typed", "window.__posts.length"),
            E("focus", "document.querySelector('.hm-q').focus(); 1"),
            key("y", "KeyY", 89),
            wait(500),
            E("posted", "window.__posts.map((p) => p[0])"),
        ],
        init=app(student(), NEEDS),
        width=1280,
        height=800,
    )
    v = out["by"]
    assert v["outside"][0] == 0 and v["outside"][1] == "Needs you · 1 of 3"
    assert "hm-later" in v["into"] and v["snoozed"] is True
    assert v["typed"] == 0 and v["posted"] == ["/api/review/still"]
    assert v["shortcuts"] == ["S", "N", "Y"]
    assert out["errors"] == [] and out["csp"] == []


def test_on_a_phone_the_needs_buttons_are_two_up_at_44_px_and_later_sits_on_the_text_edge(
    tmp_path, url
):
    probe = """(() => { const r = (s) => document.querySelector(s).getBoundingClientRect(), q = document.querySelector('.hm-qtext').getBoundingClientRect(), l = document.querySelector('.hm-later'); const lr = l.getBoundingClientRect(); const range = document.createRange(); range.selectNodeContents(l.firstChild); const tx = range.getBoundingClientRect();
      return { yes: [Math.round(r('.hm-yes').height), Math.round(r('.hm-yes').top)], no: [Math.round(r('.hm-no').height), Math.round(r('.hm-no').top)], later: [Math.round(lr.top), Math.round(tx.left), Math.round(q.left)], yesLeft: Math.round(r('.hm-yes').left), noLeft: Math.round(r('.hm-no').left) }; })()"""
    out = run(
        tmp_path,
        url,
        [until("!!document.querySelector('.hm-needs')"), wait(400), E("p", probe)],
        init=app(student(), NEEDS),
        width=375,
        height=812,
    )
    p = out["by"]["p"]
    assert p["yes"][0] >= 44 and p["no"][0] >= 44 and p["yes"][1] == p["no"][1]  # two up, one row
    assert (
        p["noLeft"] < p["yesLeft"] and p["later"][0] > p["yes"][1] + 40
    )  # Later on its own line under them
    assert abs(p["later"][1] - p["later"][2]) <= 1  # its text starts on the question's edge


def test_the_hide_button_has_a_40_px_hit_area_and_the_ai_link_a_40_px_target(tmp_path, url):
    probe = """(() => { const h = document.querySelector('.hm-hide'); h.scrollIntoView({ block: 'center' }); const b = h.getBoundingClientRect(), cx = b.left + b.width / 2, cy = b.top + b.height / 2;
      const hit = (dx, dy) => { const e = document.elementFromPoint(cx + dx, cy + dy); return !!e && !!e.closest('.hm-hide'); };
      const a = document.querySelector('.hm-asked .hm-kept-head a').getBoundingClientRect();
      return { hide: [hit(19, 0), hit(-19, 0), hit(0, 19), hit(0, -19), hit(23, 0)], ai: Math.round(a.height), headMoved: Math.round(document.querySelector('.hm-asked .hm-kept-head').getBoundingClientRect().height) }; })()"""
    out = run(
        tmp_path,
        url,
        [until(HOME), wait(500), E("p", probe)],
        init=app(student(), ASKED),
        width=1280,
        height=800,
    )
    p = out["by"]["p"]
    assert p["hide"] == [
        True,
        True,
        True,
        True,
        False,
    ]  # 20 px each way from the centre is inside, 23 is out
    assert p["ai"] >= 40 and p["headMoved"] <= 24  # a taller target, the header no taller


# ---- item 8: the copy ----


def test_the_studying_and_ideas_lines_read_as_sentences(tmp_path, url):
    d = student()
    idea = d["pages"][0]
    d["pages"] = [
        *d["pages"],
        {**idea, "id": "notes/old-idea", "title": "An old idea", "date": TODAY, "links": []},
        {**idea, "id": "notes/n1", "title": "n1", "date": TODAY, "links": ["notes/old-idea"]},
        {**idea, "id": "notes/n2", "title": "n2", "date": TODAY, "links": ["notes/old-idea"]},
    ]
    d["resurface"] = [
        {
            "id": "notes/old-idea",
            "title": "An old idea",
            "kind": "note",
            "summary": "Worth another look.",
        }
    ]
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E(
                "rows",
                "[...document.querySelectorAll('.hm-studying li')].map((li) => li.innerText.replace(/\\s+/g, ' ').trim())",
            ),
            E(
                "back",
                "[document.querySelector('.hm-back h2').textContent, document.querySelector('.hm-back .hm-when').textContent]",
            ),
        ],
        init=app(d, ASKED),
        width=1280,
        height=800,
    )
    v = out["by"]
    assert "History Not started. Next: Reading: causes." in v["rows"]
    assert any(r.endswith("Economics Module 2, Demand curves") for r in v["rows"])
    assert v["back"] == ["Back on your mind", "Linked from 2 notes this week"]


@pytest.mark.parametrize("width,height", [(900, 800), (430, 932)])
def test_the_brain_tile_is_in_the_first_row_of_a_narrower_home(tmp_path, url, width, height):
    out = run(
        tmp_path,
        url,
        [until(HOME), wait(500), E("b", BOXES)],
        init=app(student(), ASKED + NEEDS),
        width=width,
        height=height,
    )
    b = out["by"]["b"]
    due, grew = b["hm-due"], b["hm-grew"]
    assert grew[1] + grew[3] <= height  # whole on the first screen
    if width >= 768:
        assert (
            _near(due[1], grew[1]) and due[0] < grew[0]
        )  # two columns: Due, then the brain tile beside it
    else:
        assert grew[1] < due[1]  # one column: the brain tile above Due today
