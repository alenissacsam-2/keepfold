# ruff: noqa: E501, F811
"""The dashboard Home in the real browser: the question card, greeting, tiles, dock, motion and a11y.
Part 1 of 2; the shared setup is in _web_dash_home_tiles_helpers.py."""

import json
import os
import re
from pathlib import Path

import pytest
from _web_dash_helpers import (  # noqa: F401  (a fixture)
    PAGES,
    STUB,
    E,
    U,
    _now_iso,
    clock_at,
    run,
    url,
)
from _web_dash_home_tiles_helpers import (
    ASKED,
    HOME,
    NEEDS,
    SET,
    TOAST,
    _ago,
    memory,
    student,
)
from _web_shell_helpers import MOD, click, key, until, wait
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_dash_home import app, snap
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]


CARD = "document.querySelector('.hm-needs')"


TEXT = "(document.querySelector('.hm-qtext') || {}).textContent"


# ---- the screenshots (KEEPFOLD_SHOTS=<folder>) ----

SHOTS = [  # name, home, live, sky, width, height
    *[
        (f"desk-home-{sky}", student, True, sky, 1440, 900)
        for sky in ("dawn", "day", "dusk", "night")
    ],
    *[
        (f"desk-mhome-{sky}", memory, True, sky, 1440, 900)
        for sky in ("dawn", "day", "dusk", "night")
    ],
    ("phone-home-day", student, True, "day", 390, 844),
    ("phone-home-night", student, True, "night", 390, 844),
    ("phone-mhome-day", memory, True, "day", 390, 844),
    ("phone-mhome-night", memory, True, "night", 390, 844),
    ("snap-home-day", student, False, "day", 1440, 900),
    ("snap-mhome-day", memory, False, "day", 1440, 900),
]


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.parametrize("name,make,is_live,sky,w,h", SHOTS, ids=[s[0] for s in SHOTS])
def test_screenshots(tmp_path, url, name, make, is_live, sky, w, h):
    from _web_shell_helpers import run_page

    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    if is_live:
        target, init = url + f"&sky={sky}", app(make(), NEEDS + ASKED)
    else:
        target, init = (
            snap(tmp_path, make(as_of=_now_iso(), day=_now_iso()[:10]), name + ".html")
            + f"?sky={sky}",
            [STUB],
        )
    steps = [until(HOME), wait(900), {"op": "shot", "path": str(d / f"{name}-built.png")}]
    out = run_page(tmp_path, target, steps, width=w, height=h, dpr=1, init=init)
    assert out["errors"] == [] and out["csp"] == []


# ---- Needs you: one question at a time ----


def test_needs_you_asks_one_question_at_a_time_and_answers_through_the_review_calls(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(f"!!{CARD}"),
            E("head", "document.querySelector('#needs-h').textContent"),
            E(
                "first",
                f"[{TEXT}, document.querySelector('.hm-qkind').textContent, document.querySelectorAll('.hm-needs a, .hm-needs img').length]",
            ),
            E(
                "btns",
                "[...document.querySelectorAll('.hm-acts .k-btn')].map((b) => [b.textContent, b.dataset.sound, b.dataset.variant, b.getBoundingClientRect().height >= 32])",
            ),
            E("badge", "document.querySelector('.ks-side .k-badge').textContent"),
            E(
                "change",
                "[...document.querySelectorAll('.hm-qchange, .hm-qmore')].map((p) => p.textContent)",
            ),
            click(".hm-later"),
            U("second", f"{TEXT} === 'You prefer morning study. Still true?'"),
            E(
                "goal_btns",
                "[...document.querySelectorAll('.hm-acts .k-btn')].map((b) => b.textContent)",
            ),
            E("goal_change", "document.querySelector('.hm-qchange').textContent"),
            E("head2", "document.querySelector('#needs-h').textContent"),
            E("slid", "document.querySelector('.hm-need').dataset.slid"),
            E("focus2", "document.activeElement.className"),
            click(".hm-no"),
            U("third", f"{TEXT} === 'You told 3 chats: Use short sentences'"),
            # the toast follows the answer's POST, which can land after the next card on a slow runner
            U("toasted", f"({TOAST}) !== ''"),
            E("toast", TOAST),
            click(".hm-yes"),
            U("back", f"{TEXT}.startsWith('Paging exam is on 14 Jan.')"),
            E("later", "document.querySelector('.hm-later')"),
            click(".hm-yes"),
            U("gone", f"!{CARD}"),
            E("focus", "document.activeElement.id"),
            E("posts", "window.__posts"),
        ],
        init=app(student(), NEEDS),
    )
    v = out["by"]
    assert v["head"] == "Needs you · 1 of 3"  # the conflict is answered in Needs you itself
    assert v["first"] == [
        "Paging exam is on 14 Jan. Still right?  <img src=x onerror=alert(1)>",
        "Keepfold’s guess. You have not confirmed it.",
        0,
    ]  # the link keeps its words, the image is gone, the markup stays text
    assert v["btns"] == [
        ["Yes, right Y", "keep", "secondary", True],  # the Needs you page's order: yes, no, later
        ["Not right N", "skip", "ghost", True],
        ["Later S", None, "ghost", True],  # no sound: only a keep, a skip and an error play one
    ]
    # a goal says what the buttons do: "Not right" would read as wrong, and quietly retire it
    assert v["goal_btns"] == ["Still true Y", "Retire goal N", "Later S"]
    assert v["goal_change"] == "Still true confirms it again. Retire moves it to Past."
    # the consequence line of the page is on Home too, and the line that counts the question Home does not ask
    assert v["change"] == [
        "Yes adds it to your page, and AI apps start getting it. Not right keeps it out for good.",
        "1 more in Needs you.",
    ]
    assert v["badge"] == "4"  # the sidebar counts every line, the card asks three
    assert v["head2"] == "Needs you · 1 of 3" and v["toast"] == "Retired."
    assert (
        v["slid"] == "true" and "hm-q" in v["focus2"]
    )  # the next one slides in and holds the focus
    assert v["later"] is None  # the last question has no Later
    assert v["focus"] == "h-home"  # none left: the page title
    assert v["posts"] == [
        ["/api/review/retire", {"id": "g1"}],
        ["/api/review/rule/approve", {"key": "r1"}],
        ["/api/review/approve", {"key": "p1"}],
    ]
    assert out["errors"] == [] and out["csp"] == []


def test_a_failed_answer_keeps_the_question_and_says_why(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(f"!!{CARD}"),
            E(
                "fail",
                "window.__stub['/api/review/approve'] = () => ({ status: 400, json: { error: 'No such line.' } }); 1",
            ),
            click(".hm-yes"),
            U("toast", f"({TOAST}) === 'No such line.'"),
            E("still", f"{TEXT}.startsWith('Paging exam')"),
        ],
        init=app(student(), NEEDS),
    )
    assert out["by"]["still"] is True and out["errors"] == []


def test_a_review_with_nothing_to_answer_has_no_card_and_the_line_says_so(tmp_path, url):
    quiet = "window.__stub['/api/review'] = { count: 0, today: [], pending: [], stale: [], rules: [], conflicts: [], contra: [], unsafe: [], outside: [] };"
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E("card", f"!!{CARD}"),
            E("lead", "document.querySelector('.ks-lead').textContent"),
        ],
        init=app(student(), quiet),
    )
    assert out["by"]["card"] is False and "to confirm" not in out["by"]["lead"]


# ---- the snapshot: no Needs, no dock, no call ----


def test_the_snapshot_has_no_needs_card_no_dock_no_ai_tile_and_makes_no_call(tmp_path):
    for make in (student, memory):
        out = run(
            tmp_path,
            snap(tmp_path, make(as_of=_now_iso(), day=_now_iso()[:10]), f"{make.__name__}.html"),
            [
                until(HOME),
                wait(400),
                E(
                    "gone",
                    "['.hm-needs', '.ks-dock', '[data-dock]', '.hm-asked', '.hm-answer'].map((s) => document.querySelectorAll(s).length)",
                ),
                E("tiles", "document.querySelectorAll('.hm-bento .k-tile').length"),
                E("calls", "window.__calls"),
            ],
            init=[STUB],
        )
        v = out["by"]
        assert v["gone"] == [0, 0, 0, 0, 0] and v["tiles"] >= 3 and v["calls"] == []
        assert out["errors"] == [] and out["csp"] == []


# ---- the greeting follows the clock, never the sky ----


def test_the_greeting_follows_the_local_clock_not_the_sky_phase(tmp_path, url):
    cases = [
        (4, 59, "day", "Good evening"),
        (5, 0, "night", "Good morning"),
        (11, 21, "dusk", "Good morning"),
        (11, 26, "night", "Good morning"),
        (12, 0, "dawn", "Good afternoon"),
        (16, 59, "dusk", "Good afternoon"),
        (17, 0, "dawn", "Good evening"),
        (22, 30, "day", "Good evening"),
    ]
    for h, m, sky, word in cases:
        out = run(
            tmp_path,
            url + f"&sky={sky}",
            [until(HOME), E("g", "document.querySelector('#view-home h1').textContent")],
            init=app(student(), clock_at(h, m)),
        )
        assert out["by"]["g"] == f"{word}, Asha", (h, m, sky)
        assert out["errors"] == []


# ---- the line under the greeting, the editions ----


def test_the_student_home_names_what_is_due_and_what_waits_and_the_memory_home_what_was_kept(
    tmp_path, url
):
    s = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E("lead", "[...document.querySelectorAll('.ks-lead b')].map((b) => b.textContent)"),
            E("h2", "[...document.querySelectorAll('#home h2')].map((h) => h.textContent)"),
            E("due", "document.querySelector('.hm-due .hm-big').textContent"),
        ],
        init=app(student(), NEEDS + ASKED),
    )
    v = s["by"]
    assert (
        v["lead"] == ["5 reviews", "10"] and v["due"] == "5"
    )  # 3 in the plan, a loop due today, a decision already late
    assert v["h2"] == [
        "Needs you · 1 of 3",
        "Due today",
        "Just kept",
        "Your brain grew",
        "Studying now",
        "People",
        "AI activity",
        "Kept this week",
        "Tasks",  # xb2's Tasks tile (the open loops) sits before Back on your mind
        "Back on your mind",
    ]  # the tail follows the bento; a tile with nothing to say is not drawn
    m = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            U(
                "waiting", "document.querySelectorAll('.ks-lead b').length === 2"
            ),  # the count of what waits comes with the card's own load
            E("lead", "[...document.querySelectorAll('.ks-lead b')].map((b) => b.textContent)"),
            E("h2", "[...document.querySelectorAll('#home h2')].map((h) => h.textContent)"),
            E("ph", "document.querySelector('.ks-dock-input').placeholder"),
            E(
                "nav",
                "[...document.querySelectorAll('.ks-side .ks-item')].map((a) => a.textContent.trim())",
            ),
        ],
        init=app(memory(), NEEDS),
    )
    v = m["by"]
    assert v["lead"] == ["7 things", "4 things"]
    assert v["h2"] == [
        "Needs you · 1 of 3",
        "Just kept",
        "Your brain grew",
        "People",
        "Back on your mind",  # one person: the ideas stack under it
        "Kept this week",
        "On this day, a year ago",
    ]
    assert v["ph"] == "Keep a thought, or ask about anything" and "Study" not in v["nav"]
    assert s["errors"] == [] and m["errors"] == []


def test_just_kept_has_no_today_label_and_the_tiles_read_the_pages(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E(
                "kept",
                "[document.querySelector('.hm-kept-head').textContent, document.querySelectorAll('.hm-kept .hm-dot, .hm-kept [class*=dot]').length, document.querySelector('.hm-kept-item[data-main]').textContent]",
            ),
            E(
                "grew",
                "[document.querySelector('.hm-grew-n').textContent, document.querySelector('.hm-grew-s').textContent, document.querySelectorAll('.hm-star').length, document.querySelectorAll('.hm-star[data-fresh]').length]",
            ),
            E("stone", "getComputedStyle(document.querySelector('.hm-grew')).backgroundColor"),
            E(
                "bars",
                "[...document.querySelectorAll('.hm-due .k-bars-row b')].length + ':' + document.querySelectorAll('.hm-due .k-bars-row b[data-lit]').length",
            ),
        ],
        init=app(student(), ""),
    )
    v = out["by"]
    assert (
        v["kept"][0] == "Just kept"
        and v["kept"][1] == 0
        and v["kept"][2].startswith("Limits and continuityConcept, ")
    )
    assert (
        v["grew"][0] == "+4"
        and v["grew"][1] == "new memories kept this week, most in Maths"
        and v["grew"][2] == 4
        and v["grew"][3] == 1
    )
    assert (
        v["stone"] == "rgb(28, 25, 23)" and v["bars"] == "7:1"
    )  # the brain tile is charcoal #1C1917 by day too: today is the one lit bar


def test_the_brain_tile_is_charcoal_by_day_and_the_lifted_stone_at_night(tmp_path, url):
    out = run(
        tmp_path,
        url + "&sky=night",
        [
            until(HOME),
            wait(300),
            E("stone", "getComputedStyle(document.querySelector('.hm-grew')).backgroundColor"),
        ],
        init=app(student(), ""),
    )
    assert (
        out["by"]["stone"] == "rgb(43, 39, 36)"
    )  # --stone-tile at night, #2B2724: lifted off the near-black cards (hcrit 9); by day it is #1C1917, above


# ---- untrusted text stays text ----


def test_page_titles_and_ai_names_are_text_on_every_tile(tmp_path, url):
    bad = "<img src=x onerror=window.__x=1>"
    d = student()
    d["pages"] = [{**d["pages"][0], "title": bad}, *d["pages"][1:]]
    d["people"] = []
    ids = [p["id"] for p in d["pages"]]
    d["brain"]["nodes"]["added"] = {ids[0]: _ago(0.01)}
    asked = ASKED.replace("'Claude'", "'<b>Claude</b>'")
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E(
                "x",
                "[document.querySelectorAll('#home img, #home .hm-asked b').length, window.__x || null, document.querySelector('.hm-kept-item[data-main]').textContent.includes('<img')]",
            ),
        ],
        init=app(d, asked),
    )
    assert out["by"]["x"] == [0, None, True] and out["errors"] == [] and out["csp"] == []


def test_hostile_loops_follow_ups_and_ideas_are_text_on_the_due_and_back_tiles(tmp_path, url):
    """Ported from the old Ideas tab: a loop's title, a follow-up's title and a returned idea's title and summary are text, never
    an element, an href or a handler, on the tiles that now show them (Due today, and Ideas you came back to)."""
    bad = "<img src=x onerror=window.__x=1> [[notes/limits]] <script>alert(2)</script>"
    d = student()
    day = d["day"]
    d["today"] = []
    d["loops"] = [
        {
            "id": "loops/x",
            "title": bad,
            "loop_type": "idea",
            "created": "2026-12-01",
            "due": day,
            "summary": bad,
        }
    ]
    d["follow_ups"] = [{"id": "fu/x", "title": bad, "review_on": day}]
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E(
                "x",
                "[document.querySelectorAll('.hm-due img, .hm-due script, .hm-due a').length, window.__x || null, [...document.querySelectorAll('.hm-due-rows .hm-dr-t')].map((e) => e.textContent)]",
            ),
        ],
        init=app(d, ""),
    )
    n, fired, due = out["by"]["x"]
    assert n == 0 and fired is None and due == [bad, bad]
    assert out["errors"] == [] and out["csp"] == []
    m = memory()
    m["resurface"] = [{"id": "ideas/x", "title": bad, "summary": bad}]
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(400),
            E(
                "x",
                "[document.querySelectorAll('.hm-back img, .hm-back script, .hm-back a').length, window.__x || null, [...document.querySelectorAll('.hm-ideas .hm-open, .hm-ideas .hm-when')].map((e) => e.textContent)]",
            ),
        ],
        init=app(m, ""),
    )
    n, fired, ideas = out["by"]["x"]
    assert n == 0 and fired is None and ideas == [bad, bad]
    assert out["errors"] == [] and out["csp"] == []


def test_study_is_absent_for_a_personal_edition_its_hash_falls_back_to_home_and_its_digit_key_does_nothing(
    tmp_path, url
):
    """Ported from the old Study-absence test: no Study place, no panel, #study lands on Home and the key for a third place is skipped."""
    out = run(
        tmp_path,
        url + "#study",
        [
            until(HOME),
            E(
                "tabs",
                "[...document.querySelectorAll('.ks-nav .ks-item-label')].map((t) => t.textContent)",
            ),
            E("panel", "!!document.querySelector('#view-study')"),
            E("hash", "location.hash"),
            key("3", "Digit3", 51),
            wait(300),
            E(
                "after",
                "[location.hash, document.querySelector('.ks-item[aria-current=page]').textContent]",
            ),
        ],
        init=app(memory(), ""),
    )
    v = out["by"]
    assert "Study" not in v["tabs"] and v["tabs"][:2] == ["Home", "Brain"]
    assert v["panel"] is False and v["hash"] == "#home" and v["after"][0] == "#home"
    assert out["errors"] == []


CHAT = (
    "window.__chat = () => new Response(new ReadableStream({ start(c) { const e = new TextEncoder(); "
    "for (const l of [{ id: 'c1' }, { t: 'tok', s: 'A limit says where **f(x)** heads, see [[notes/series]]. ' }, { t: 'src', sources: [{ n: 1, title: 'Limits and continuity', path: 'notes/limits.md' }, { n: 2, title: 'Gone', path: 'x.md' }] }]) c.enqueue(e.encode(JSON.stringify(l) + '\\n')); c.close(); } }), { status: 200 });"
)


def test_the_dock_asks_with_enter_keeps_with_ctrl_enter_and_closes_with_escape(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            E("setv", SET),
            E(
                "dock",
                "[!!document.querySelector('.ks-dock[data-dock]'), document.querySelector('.ks-hint').textContent, document.querySelector('.ks-dock-input').placeholder]",
            ),
            E("typed", "window.__setv('Buy milk')"),
            E(
                "ctrl",
                "document.querySelector('.ks-dock-input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, bubbles: true, cancelable: true })); 1",
            ),
            U("kept", f"({TOAST}) === 'Added to today’s journal.'"),
            E("cleared", "document.querySelector('.ks-dock-input').value"),
            E("typed2", "window.__setv('What is a limit?')"),
            E(
                "enter",
                "document.querySelector('.ks-dock-input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })); 1",
            ),
            U("answer", "!!document.querySelector('.hm-answer .md')"),
            E(
                "src",
                "[...document.querySelectorAll('.hm-answer .hm-chips li')].map((l) => [l.textContent, !!l.querySelector('button')])",
            ),
            E("sent", "window.__chatBodies"),
            E(
                "esc",
                "document.querySelector('.ks-dock-input').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); 1",
            ),
            U("closed", "!document.querySelector('.hm-answer')"),
            E("posts", "window.__posts"),
            E("cleared2", "document.querySelector('.ks-dock-input').value"),
        ],
        init=app(student(), NEEDS + CHAT),
    )
    v = out["by"]
    assert v["dock"] == [True, f"Enter asks, {MOD}+Enter keeps", "Ask or keep anything"]
    assert (
        v["cleared"] == ""
        and v["cleared2"] == ""
        and v["posts"] == [["/api/capture", {"text": "Buy milk"}]]
    )
    assert v["src"] == [
        ["1 Limits and continuity", True],
        ["2 Gone", False],
    ]  # a source the vault does not have is a label, not a button
    assert v["sent"] == [{"id": None, "text": "What is a limit?"}]
    assert out["errors"] == [] and out["csp"] == []


# ---- a phone: the first card is above the fold ----


def test_on_a_phone_the_first_card_starts_above_the_fold_and_the_dock_is_gone(tmp_path, url):
    probe = "(() => { const top = (s) => { const e = document.querySelector(s); return e ? Math.round(e.getBoundingClientRect().top) : null; }; return [top('.hm-needs'), top('.hm-bento > *'), (document.querySelector('.ks-dock') ? getComputedStyle(document.querySelector('.ks-dock')).display : 'none'), document.documentElement.scrollWidth <= 390]; })()"
    out = run(
        tmp_path,
        url + "&sky=day",
        [
            until(HOME),
            until(
                f"!!{CARD}"
            ),  # the card comes after the first answer (its skeleton shows only past 300 ms)
            wait(400),
            E("fold", probe),
            E(
                "cols",
                "getComputedStyle(document.querySelector('.hm-bento')).gridTemplateColumns.split(' ').length",
            ),
            E(
                "mascot",
                "Math.round(document.querySelector('.ks-mascot').getBoundingClientRect().width)",
            ),
        ],
        init=app(student(), NEEDS + ASKED),
        width=390,
        height=844,
    )
    v = out["by"]
    assert (
        v["fold"][0] < 844
        and v["fold"][1] < 844
        and v["fold"][2] == "none"
        and v["fold"][3] is True
    )
    assert v["cols"] == 1 and v["mascot"] <= 56  # the student's tiles are one column
    snapshot = run(
        tmp_path,
        snap(tmp_path, student(as_of=_now_iso(), day=_now_iso()[:10]), "ph.html"),
        [until(HOME), wait(300), E("fold", probe)],
        init=[STUB],
        width=390,
        height=844,
    )
    assert snapshot["by"]["fold"][1] < 844 and snapshot["by"]["fold"][3] is True


# ---- untrusted text, on every tile ----

EVIL = "<img src=x onerror=window.__x=1> [[notes/limits]] <script>window.__x=2</script> [x](javascript:alert(1)) ![y](http://evil.example/p.png)"


def test_hostile_titles_summaries_and_names_stay_text_on_every_tile(tmp_path, url):
    d = memory()
    evil = [{**p, "title": EVIL + str(i), "summary": EVIL} for i, p in enumerate(d["pages"])]
    evil[-1] = {**evil[-1], "kind": "person", "updated": "2026-12-12"}
    d["pages"] = evil
    ids = [p["id"] for p in evil]
    d["brain"] = {"nodes": {"ids": ids, "added": {i: _ago(1 + n) for n, i in enumerate(ids)}}}
    d["resurface"] = [{"id": ids[0], "title": EVIL, "kind": "note", "summary": EVIL}]
    d["clusters"] = [{"id": "c1", "title": EVIL}, {"id": "c2", "title": "Rust"}]
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(500),
            E(
                "n",
                "[document.querySelectorAll('#home img, #home script, #home a[href^=javascript], #home .hm-bento a').length, window.__x || null]",
            ),
            E(
                "text",
                "[...document.querySelectorAll('.hm-kept .hm-open, .hm-people .hm-open, .hm-back .hm-open')].map((e) => e.textContent.startsWith('<img'))",
            ),
        ],
        init=app(d, NEEDS + ASKED.replace("'Claude'", "'<i>Claude</i>'")),
    )
    v = out["by"]
    assert v["n"][0] == 0 and v["n"][1] is None and all(v["text"]) and len(v["text"]) >= 3
    assert out["errors"] == [] and out["csp"] == []


def test_the_home_sources_have_no_html_sink_no_fetch_and_one_markdown_path():
    src = Path(__file__).resolve().parents[1] / "web" / "src" / "dash" / "home"
    sinks = re.compile(
        r"dangerouslySetInnerHTML|innerHTML|outerHTML|insertAdjacentHTML|document\.write|createContextualFragment|eval\s*\(|new Function"
    )
    files = sorted(src.glob("*.ts*"))
    assert len(files) >= 15
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert not sinks.search(text), p.name
        assert (
            "<style" not in text
            and 'style="' not in text
            and not re.search(r"\bfetch\(|XMLHttpRequest|sendBeacon|WebSocket", text)
        ), p.name
    assert [p.name for p in files if "from '../md'" in p.read_text(encoding="utf-8")] == [
        "HomeDock.tsx"
    ]  # the one Markdown path
    # every call to the app goes through the dashboard's one api file
    assert sorted(p.name for p in files if "from '../api'" in p.read_text(encoding="utf-8")) == [
        "Asked.tsx",
        "Due.tsx",  # the Copy prep prompt button
        "ExportOffer.tsx",  # the export offer's pickup calls (XA1)
        "Home.tsx",  # the taken quick capture key's status read (HotkeyTaken, desktop app only)
        "HomeDock.tsx",
        "Needs.tsx",
        "Tasks.tsx",  # the Tasks tile's tick (xb2)
    ]


# ---- the same data again redraws nothing; a new page lands in place ----


def test_a_new_page_lands_in_place_and_keeps_the_text_in_the_dock_and_its_focus(tmp_path, url):
    d = student()
    ids = [p["id"] for p in d["pages"]]
    added = {**d["brain"]["nodes"]["added"], ids[4]: _ago(0.001)}
    delta = {
        "v": "v2",
        "full": False,
        "sections": {"brain": {"nodes": {"ids": ids, "added": added}}},
    }
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            wait(300),
            click(".ks-dock-input"),
            *[key(c, "Key" + c.upper(), ord(c.upper())) for c in "abc"],
            E(
                "mark",
                "window.__q = document.querySelector('.ks-dock-input'); window.__tile = document.querySelector('.hm-due'); [window.__q.value, document.querySelector('.hm-grew-n').textContent]",
            ),
            E(
                "flip",
                f"window.__stub['/api/home/version'] = {{ v: 'v2', private: false, update: null }}; window.__stub['/api/home/delta'] = {json.dumps(delta)}; 1",
            ),
            U("grew", "document.querySelector('.hm-grew-n').textContent === '+5'", 8000),
            E(
                "same",
                "[document.activeElement === window.__q, window.__q.value, window.__tile.isConnected]",
            ),
        ],
        init=app(d, NEEDS),
    )
    v = out["by"]
    assert v["mark"] == ["abc", "+4"] and v["same"] == [True, "abc", True]
    assert out["errors"] == []


# ---- motion, speed ----


def test_under_reduced_motion_the_next_question_only_fades_and_the_answer_is_quick(tmp_path, url):
    observe = "window.__inp = 0; window.__ev = []; new PerformanceObserver((l) => l.getEntries().forEach((e) => { window.__ev.push([e.name, Math.round(e.duration), Math.round(e.processingStart - e.startTime), Math.round(e.processingEnd - e.processingStart)]); if (/^(pointerdown|pointerup|mouseup|click|keydown|keyup)$/.test(e.name)) window.__inp = Math.max(window.__inp, e.duration); })).observe({ type: 'event', durationThreshold: 16, buffered: true }); 1"
    out = run(
        tmp_path,
        url,
        [
            until(f"!!{CARD}"),
            E("observe", observe),
            click(
                ".hm-later"
            ),  # the first sound of a page makes its audio context: a one-time cost that is not Home's
            U("warm", f"{TEXT}.startsWith('You prefer morning study')"),
            wait(800),
            E("reset", "window.__inp = 0; window.__ev.length = 0; 1"),
            click(".hm-no"),
            U("next", f"{TEXT}.startsWith('You told 3 chats')"),
            E(
                "anim",
                "(() => { const s = getComputedStyle(document.querySelector('.hm-need')); return [s.animationName, s.animationDuration, s.transform]; })()",
            ),
            wait(300),
            E("inp", "window.__inp"),
            E("ev", "window.__ev.sort((a, b) => b[1] - a[1]).slice(0, 4)"),
        ],
        init=app(student(), NEEDS),
        reduced=True,
    )
    v = out["by"]
    assert (
        v["anim"][0] == "hm-fade"
        and v["anim"][1] == "0.12s"
        and v["anim"][2] in ("none", "matrix(1, 0, 0, 1, 0, 0)")
    )  # opacity only, the token's 120 ms
    assert v["inp"] < 200, v["ev"]  # the answer paints within 200 ms (INP)


def test_the_next_question_slides_in_by_16_px_in_220_ms(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            until(f"!!{CARD}"),
            E("first", "getComputedStyle(document.querySelector('.hm-need')).animationName"),
            click(".hm-no"),
            U("next", f"{TEXT}.startsWith('You prefer morning study')"),
            E(
                "anim",
                "(() => { const s = getComputedStyle(document.querySelector('.hm-need')); return [s.animationName, s.animationDuration, s.animationTimingFunction]; })()",
            ),
        ],
        init=app(student(), NEEDS),
    )
    assert out["by"]["first"] == "none"  # the first question is simply there
    assert out["by"]["anim"] == ["hm-in", "0.22s", "cubic-bezier(0.22, 1, 0.36, 1)"]


# ---- the accessibility harness (axe, forced colours, 320 px, 200 % zoom, text spacing) ----


@pytest.mark.parametrize("name, make", [("student", student), ("memory", memory)])
def test_the_live_home_passes_the_accessibility_harness(tmp_path, url, name, make):
    from a11y_harness import check_a11y

    report = check_a11y(url, tmp_path, ready_js=HOME, init=app(make(), NEEDS + ASKED))
    assert report["problems"] == [], (name, report["problems"])


def test_an_empty_home_and_the_snapshots_pass_the_accessibility_harness(tmp_path, url):
    from a11y_harness import check_a11y

    empty = {
        "pages": [],
        "exams": [],
        "next_up": [],
        "today": [],
        "loops": [],
        "follow_ups": [],
        "resurface": [],
        "feed": {"today": [], "week": []},
        "brain": {"nodes": {"ids": [], "added": {}}},
        "first_run": True,
    }
    report = check_a11y(
        url,
        tmp_path,
        ready_js=HOME,
        init=app(
            student(**empty),
            "window.__stub['/api/review'] = { count: 0, today: [] }; window.__stub['/api/xray'] = { clients: [] };",
        ),
    )
    assert report["problems"] == [], ("empty", report["problems"])
    for name, make in (("student", student), ("memory", memory)):
        report = check_a11y(
            snap(tmp_path, make(as_of=_now_iso(), day=_now_iso()[:10]), f"a11y-{name}.html"),
            tmp_path,
            ready_js=HOME,
        )
        assert report["problems"] == [], (name, report["problems"])


MODES = {
    "forced": [{"name": "forced-colors", "value": "active"}],
    "reduced-transparency": [{"name": "prefers-reduced-transparency", "value": "reduce"}],
}


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.parametrize("mode", list(MODES))
def test_screenshots_of_the_system_modes(tmp_path, url, mode):
    from _web_shell_helpers import run_page

    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    steps = [
        until(HOME),
        {"op": "media", "features": MODES[mode]},
        wait(900),
        {"op": "shot", "path": str(d / f"desk-home-day-{mode}-built.png")},
    ]
    out = run_page(
        tmp_path,
        url + "&sky=day",
        steps,
        width=1440,
        height=900,
        dpr=1,
        init=app(student(), NEEDS + ASKED),
    )
    assert out["errors"] == [] and out["csp"] == []


# the brain tile's count and its constellation never overlap (owner's 0.17.0 screenshot: "+145" under the dots in a narrow tile):
# a wide count is written in, then the two boxes are measured
GREW_APART = """new Promise((r) => { const n = document.querySelector('.hm-grew-n'); n.textContent = '+1450';
  requestAnimationFrame(() => requestAnimationFrame(() => { const a = n.getBoundingClientRect(), s = document.querySelector('.hm-sky');
    const b = s.getBoundingClientRect(), t = n.closest('.hm-grew').getBoundingClientRect();
    const w = Math.min(a.right, b.right) - Math.max(a.left, b.left), h = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
    r([w > 0 && h > 0 ? Math.round(w * h) : 0, Math.round(b.width), b.right <= t.right + 0.5]); })); })"""


@pytest.mark.parametrize("make", [student, memory])
@pytest.mark.parametrize("width", [1280, 1024, 375])
def test_the_brain_tiles_count_and_constellation_never_overlap(tmp_path, url, make, width):
    out = run(
        tmp_path,
        url,
        [
            until(HOME),
            until("!!document.querySelector('.hm-sky')", 8000),
            wait(400),
            E("apart", GREW_APART),
        ],
        init=app(make(), ""),
        width=width,
        height=900,
    )
    overlap, sky_w, inside = out["by"]["apart"]
    assert overlap == 0 and sky_w >= 96 and inside, out["by"]["apart"]
