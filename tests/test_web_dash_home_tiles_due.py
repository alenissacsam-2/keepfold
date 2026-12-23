# ruff: noqa: E501, F811
"""The dashboard Home in the real browser: the due tile, studying now, AI activity, people and keys.
Part 2 of 2; the shared setup is in _web_dash_home_tiles_helpers.py."""

import os
import re
from pathlib import Path

import pytest
from _web_dash_helpers import (  # noqa: F401  (a fixture)
    PAGES,
    E,
    U,
    run,
    url,
)
from _web_dash_home_tiles_helpers import (
    ASKED,
    HOME,
    NEEDS,
    TOAST,
    _path,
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


def test_start_review_copies_the_command_only_and_a_due_row_carries_no_colour_dot(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(300),
            click(".hm-due .hm-start"),
            U("toast", f"({TOAST}).startsWith('Copied /keepfold review')"),
            E("copied", "window.__copied"),
            E(
                "dots",
                "document.querySelectorAll('.hm-due-rows .hm-dot, .hm-due-rows i').length",
            ),
        ],
        init=app(student(), ""),
    )
    v = out["by"]
    assert v["copied"] == ["/keepfold review"]  # a command, never a note's title or text
    assert v["dots"] == 0  # a colour dot with no word beside it said nothing (premium pass 3.13)
    assert out["errors"] == [] and out["csp"] == []


# ---- the student's bento: Studying now, the start button, no empty box, a long title ----

BOXES = "[...document.querySelectorAll('.hm-bento .k-tile, .hm-tail > *')].map((e) => [e.className.split(' ').find((c) => c.startsWith('hm-')), e.innerText.trim().length > 0])"


def test_studying_now_lists_the_plans_going_at_once_and_a_tile_with_nothing_to_say_is_not_drawn(
    tmp_path, url
):
    more = [
        *student()["paths"],
        *(_path(f"s{i}", f"Path {i}", "Module 1", None, None, {"learning": 1}) for i in range(3)),
    ]
    bare = student(
        subjects=[],
        paths=[],
        resurface=[],
        feed={"today": [], "week": []},
        pages=[p for p in student()["pages"] if p["kind"] != "person"],
    )
    probe = "[...document.querySelectorAll('.hm-studying li')].map((li) => li.innerText.replace(/\\s+/g, ' ').trim())"
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(300),
            E("rows", probe),
            E("more", "(document.querySelector('.hm-studying .hm-more') || {}).textContent"),
            E("boxes", BOXES),
        ],
        init=app(student(paths=more), NEEDS),
    )
    v = out["by"]
    assert v["rows"] == [
        "20% Economics Module 2 · Demand curves",
        "History Not started · Module 1 · Reading: causes",
        "Placement prep Not started · Daily drills · Mock test 3",
    ]
    assert len(v["rows"]) == 3 and v["more"] == "+3 more"
    assert all(filled for _, filled in v["boxes"])
    out = run(tmp_path, url, [until(HOME), wait(300), E("boxes", BOXES)], init=app(bare, NEEDS))
    names = [n for n, _ in out["by"]["boxes"]]
    assert (
        names == ["hm-due", "hm-kept", "hm-grew"] and "hm-studying" not in names
    )  # no plan, no person, no idea, no week: no box for them


def test_start_review_is_the_first_thing_in_the_due_tile_a_44_px_filled_button_in_view_on_a_phone_and_a_desk(
    tmp_path, url
):
    probe = "(() => { const b = document.querySelector('.hm-due .hm-start'), r = b.getBoundingClientRect(), s = getComputedStyle(b); return [Math.round(r.height), s.fontWeight, Math.round(r.bottom), b.previousElementSibling.classList.contains('hm-big'), s.backgroundColor]; })()"
    for w, h in ((390, 844), (1440, 900)):
        out = run(
            tmp_path,
            url + "&sky=day",
            [until(HOME), wait(400), E("b", probe)],
            init=app(student(), NEEDS + ASKED),
            width=w,
            height=h,
        )
        height, weight, bottom, after_count, fill = out["by"]["b"]
        assert (
            height >= 44
            and int(weight) == 600
            and bottom < h
            and after_count is True
            and fill != "rgba(0, 0, 0, 0)"
        ), (w, out["by"]["b"])


def test_a_weekly_title_reads_this_week_with_its_dates_beside_it_and_a_long_title_never_widens_a_phone(
    tmp_path, url
):
    d = student()
    pages = list(d["pages"])
    pages[0] = {
        **pages[0],
        "title": "Week 50 of 2026 (7 Dec to 13 Dec 2026)",
    }  # the week of TODAY (12 Dec)
    pages[1] = {**pages[1], "title": "x" * 90}  # one word with no break, kept lately too
    pages[2] = {**pages[2], "kind": "person", "title": "p" * 90, "updated": TODAY}
    d["pages"] = pages
    d["paths"] = [{**d["paths"][0], "title": "S" * 90}, *d["paths"][1:]]
    d["resurface"] = [
        {"id": pages[3]["id"], "title": "r" * 90, "kind": "note", "summary": "m" * 90}
    ]
    probe = "[document.querySelector('.hm-kept-item[data-main] .hm-open').textContent, document.querySelector('.hm-kept-item[data-main] .hm-dates').textContent, document.documentElement.scrollWidth, [...document.querySelectorAll('#home *')].filter((e) => e.scrollWidth > e.clientWidth + 1 && e.clientWidth > 0).slice(0, 8).map((e) => e.tagName + '.' + e.className + ':' + e.scrollWidth + '>' + e.clientWidth)]"
    out = run(
        tmp_path,
        url + "&sky=day",
        [until(HOME), wait(400), E("p", probe)],
        init=app(d, NEEDS + ASKED),
        width=390,
        height=844,
    )
    title, dates, width, wide = out["by"]["p"]
    assert title == "This week" and dates == "7 Dec to 13 Dec 2026" and width <= 390, wide


# ---- review fixes (W1): one duration, an honest button, AI activity, initials, rings, the Needs keys ----


def test_the_lead_and_the_review_button_show_the_same_minutes_and_the_button_says_it_copies(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E("lead", "document.querySelector('.ks-lead').textContent"),
            E(
                "btn",
                "document.querySelector('.hm-due .hm-start').innerText.replace(/\\s+/g, ' ').trim()",
            ),
            E("icon", "!!document.querySelector('.hm-due .hm-start svg')"),
            E("cap", "document.querySelector('#due-cap').textContent"),
        ],
        init=app(student(), NEEDS),
    )
    v = out["by"]
    mins = re.search(r"About (\d+) minutes", v["lead"]).group(1)
    assert v["btn"] == "Start review"  # the caption sits under the button, never inside it
    assert v["cap"] == f"/keepfold review · paste in Claude ({mins} min)"
    # the first open of the day adds the quiet test line (H13)
    lead = v["lead"].removesuffix(" Your test is in 2 days.")
    assert lead.endswith("in all. 4 items need your approval.") and v["icon"] is True
    assert out["errors"] == [] and out["csp"] == []


def test_ai_activity_names_apps_in_plain_words_with_two_letter_monograms_and_the_last_handoff(
    tmp_path, url
):
    xray = """
    const call = (ts) => ({ ts, tool: 'keepfold_recall', served: [{ block: 'pages', items: [{ id: 'notes/limits', kind: 'page', title: 'Limits and continuity' }] }] });
    window.__stub['/api/xray'] = { clients: [
      { client: 'local-agent-mode-keepfold', calls: [call('2026-12-12T11:20:00')] },
      { client: 'Claude Code', calls: [call('2026-12-12T09:05:00')] },
    ] };
    """
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E("h", "document.querySelector('#asked-h').textContent"),
            E(
                "who",
                "[...document.querySelectorAll('.hm-ask .t-label')].map((e) => e.textContent)",
            ),
            E("mono", "[...document.querySelectorAll('.hm-ai')].map((e) => e.textContent)"),
            E(
                "health",
                "[...document.querySelectorAll('.hm-health li')].map((e) => e.textContent.split(' · ')[0])",
            ),
            E("link", "document.querySelector('.hm-asked a').getAttribute('href')"),
        ],
        init=app(student(), NEEDS + xray),
    )
    v = out["by"]
    assert v["h"] == "AI activity" and v["link"] == "/manage#xray"
    assert v["who"][0].startswith("Keepfold local agent asked") and v["who"][1].startswith(
        "Claude Code asked"
    )
    assert v["mono"] == ["KL", "CC"] and v["health"] == ["Keepfold local agent", "Claude Code"]
    assert out["errors"] == [] and out["csp"] == []


def test_people_wear_two_letter_initials_and_a_path_with_no_progress_says_not_started_with_no_ring(
    tmp_path, url
):
    d = student()
    pages = [dict(p) for p in d["pages"]]
    for p, name in zip(pages[:3], ("Asha Devi", "Anil Nair", "Arun"), strict=True):
        p.update(kind="person", title=name, updated=TODAY)
    # People shows who the pages link to, best first: a page that links all three makes them equal, so the page order holds
    for p in pages[:3]:
        p["links"] = []
    pages[3]["links"] = [p["id"] for p in pages[:3]]
    d["pages"] = pages
    d["paths"][0]["current"]["step"] = (
        "Maths (Unit 1, with a very long aside that never closes the bracket at all"
    )
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E("faces", "[...document.querySelectorAll('.hm-face')].map((e) => e.textContent)"),
            E("rings", "[...document.querySelectorAll('.hm-pct b')].map((e) => e.textContent)"),
            E(
                "rows",
                "[...document.querySelectorAll('.hm-studying li')].map((li) => li.innerText)",
            ),
        ],
        init=app(d, NEEDS),
    )
    v = out["by"]
    assert v["faces"][:3] == ["AD", "AN", "AR"] and len(set(v["faces"])) == len(v["faces"])
    assert all(
        r.endswith("%") and r != "0%" for r in v["rings"]
    )  # a ring only where there is progress
    assert len(v["rings"]) + sum("Not started" in r for r in v["rows"]) == len(v["rows"])
    for row in v["rows"]:
        assert row.count("(") == row.count(")"), row
    assert out["errors"] == [] and out["csp"] == []


def test_y_n_and_s_answer_the_needs_you_card_unless_a_field_has_the_key(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E(
                "keys",
                "[...document.querySelectorAll('.hm-acts .hm-kbd')].map((e) => e.textContent)",
            ),
            E("guess", "document.querySelector('.hm-guess').textContent"),
            key("s", "KeyS", 83),
            wait(500),
            E("after_s", "document.querySelector('.hm-needs-h').textContent"),
            click(".ks-dock-input"),
            key("y", "KeyY", 89),
            wait(300),
            E("typed", "window.__posts.length"),
            {"op": "eval", "js": "document.activeElement.blur(); 1"},
            key("y", "KeyY", 89),
            wait(500),
            E("posted", "window.__posts.map((p) => p[0])"),
        ],
        init=app(student(), NEEDS),
    )
    v = out["by"]
    assert v["keys"] == ["S", "N", "Y"] and "not confirmed by you" in v["guess"]
    assert v["typed"] == 0 and len(v["posted"]) == 1
    assert out["errors"] == [] and out["csp"] == []


# ---- the backup line: one quiet line, only when the app says no backup exists ----


@pytest.mark.parametrize("edition", ["student", "personal"])
def test_home_shows_the_no_backup_line_only_when_the_app_sends_it(tmp_path, url, edition):
    shot = os.environ.get("KEEPFOLD_SHOTS")
    steps = [until(HOME), wait(300)]
    if shot:
        Path(shot).mkdir(parents=True, exist_ok=True)
        steps.append({"op": "shot", "path": str(Path(shot) / f"home-backup-{edition}.png")})
    steps.append(
        E("line", "[...document.querySelectorAll('.hm-backup')].map((p) => p.textContent)")
    )
    make = student if edition == "student" else memory
    out = run(
        tmp_path, url, steps, init=app(make(no_backup="keepfold backup setup"), NEEDS + ASKED)
    )
    assert out["by"]["line"] == ["No backup yet. keepfold backup setup"]
    out = run(tmp_path, url, steps[:2] + [steps[-1]], init=app(make(), NEEDS + ASKED))
    assert out["by"]["line"] == []
