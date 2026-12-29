# ruff: noqa: E501, F811
"""Today's wrap-up in the real browser: the pulse, tonight, the night shift and saves.
Part 3 of 4; the shared setup is in _web_needs_helpers.py."""

import pytest
from _web_needs_helpers import (
    NIGHT_PASSES,
    POSTS,
    QUIET,
    READY_CARDS,
    TOASTS,
    N,
    clean,
    night_passes,
    pending,
    play,
    pulse,
    rec,
    stub,
    today,
    tonight,
    view,
)
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    DIALOG_OPEN,
    READY,
    click,
    ev,
    live,
    until,
    url,
    wait,
)
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from web_data import HOSTILE

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]


def test_today_draws_24_bars_the_current_hour_lit_four_figures_and_round_source_chips(
    tmp_path, url
):
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight()),
            *QUIET,
            {"op": "reload"},
            until(
                "!!document.querySelector('.wu-pulse') && !document.querySelector('.k-roll-out')",
                8000,
            ),  # the figures have finished rolling up
            N(
                "cells",
                "[...document.querySelectorAll('.wu-pulse b')].map((c) => [c.getAttribute('role'), c.getAttribute('aria-label'), c.dataset.l])",
            ),
            N(
                "now",
                "[...document.querySelectorAll('.wu-pulse b')].map((c, i) => c.getAttribute('aria-current') === 'time' ? i : null).filter((x) => x !== null)",
            ),
            N(
                "lit",
                "[...document.querySelectorAll('.wu-pulse b[data-lit]')].map((c) => [...c.parentNode.children].indexOf(c))",
            ),
            N(
                "heights",
                "(() => { const b = [...document.querySelectorAll('.wu-pulse b')].map((c) => c.getBoundingClientRect().height); return [b[0] < b[1], b[1] < b[10], b[10] < b[9]]; })()",
            ),
            N(
                "geo",
                "(() => { const c = [...document.querySelectorAll('.wu-pulse b')].map((x) => x.getBoundingClientRect()); return [c.length, new Set(c.map((r) => Math.round(r.bottom))).size]; })()",
            ),
            N(
                "ticks",
                "[...document.querySelectorAll('.wu-ticks span')].map((s) => s.textContent)",
            ),
            N(
                "figs",
                "[...document.querySelectorAll('.wu-figs li')].map((li) => [li.querySelector('.wu-n').textContent, li.querySelector('.wu-l').textContent])",
            ),
            N(
                "chips",
                "[...document.querySelectorAll('.wu-chips .k-pill')].map((c) => [c.textContent, getComputedStyle(c).borderRadius])",
            ),
            N("note", "document.querySelector('#today .wu-note').textContent"),
        ],
    )
    n = out["n"]
    assert (
        len(n["cells"]) == 12
        and all(  # the strip runs from the first busy hour to the last, with room, at least 8 hours
            c[0] == "img" for c in n["cells"]
        )
    )
    assert (
        n["cells"][9] == ["img", "09:00–10:00: 40 events", "4"]
        and n["cells"][1][1] == "01:00–02:00: 3 events"
        and n["cells"][0][1] == "00:00–01:00: 0 events"
    )
    assert n["now"] == [9] and n["lit"] == [9]
    assert n["heights"] == [
        True,
        True,
        True,
    ]  # the level is the bar's height, so it reads without hue
    assert n["geo"] == [12, 1]  # one baseline
    assert n["ticks"] == ["00", "03", "06", "09"]
    assert n["figs"] == [
        ["26", "pages added"],
        ["1", "page changed"],
        ["7", "chat turns"],
        ["3", "things recorded by AI apps"],
    ]
    assert (
        n["chips"] == [["Claude: 5", "0px"], ["ChatGPT: 2", "0px"]]
        and n["note"] == "Sun 6 Dec"  # status text, not a bordered pill (T6)
    )
    clean(out)


def test_today_with_nothing_recorded_says_so_in_place_of_the_strip(tmp_path, url):
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight(pulse=pulse(), sources=[])),
            *QUIET,
            {"op": "reload"},
            until("!!document.querySelector('#today')", 8000),
            N(
                "today",
                "(() => { const b = document.querySelector('#today'); return [b.querySelector('h2').textContent, b.querySelector('.wu-quiet').textContent, b.querySelectorAll('.wu-pulse, .wu-figs, .wu-chips').length, b.querySelector('button').textContent]; })()",
            ),
        ],
    )
    assert out["n"]["today"] == [
        "Today",
        "Nothing recorded today yet. What an AI app saves shows here.",
        0,
        "Connect an AI app",
    ]
    clean(out)


NIGHT_READ = """(() => { const boards = [...document.querySelectorAll('#s-tonight .wu-panel')]; const of = (t) => boards.find((b) => b.querySelector('h2').textContent === t);
  const n = of('Night shift'), w = of('This week');
  if (!n) return null;
  return { note: n.querySelector('.wu-note').textContent,
    rows: [...n.querySelectorAll('.wu-row')].map((r) => [r.querySelector('.wu-t').textContent, (r.querySelector('.wu-v:not(:has(.k-status))') || {}).textContent || null,
      (r.querySelector('.k-status') || {}).textContent || null, (r.querySelector('.wu-s') || {}).textContent || null]),
    empty: [...n.querySelectorAll('.wu-quiet')].map((p) => p.textContent),
    buttons: [...n.querySelectorAll("button:not(.rc-fold-t)")].map((b) => [b.childNodes[0].textContent, b.getAttribute('aria-disabled')]),
    week: w ? w.querySelector('.wu-quiet').textContent : null, weekEls: w ? [...w.querySelectorAll('*')].map((e) => e.tagName.toLowerCase()).filter((t) => !['section', 'div', 'h2', 'span', 'p'].includes(t)) : [] }; })()"""


def test_tonight_shows_the_night_shift_with_undo_its_steps_and_the_sunday_card(tmp_path, url):
    """NUI part 2: last night's events with their counts, each step's health (done, failing with
    its error's type name, waiting, not run) and no Run now or Retry; Undo last night asks first, posts {}
    to /api/night/undo, says what it did and the rows draw again from the fresh view. On a Sunday the
    week's line shows as text even with a hostile hub title in it."""
    week = f"This week in your brain: 12 chats read. {HOSTILE} grew most (+4 chats)."
    events = [
        {"id": "e1", "kind": "filed", "time": "02:10", "n": 3, "in_effect": 3},
        {"id": "e2", "kind": "linked", "time": "02:40", "n": 2, "in_effect": 1},
    ]
    gone = [{**e, "in_effect": 0} for e in events]
    night = {"title": "Night shift", "undo": "Undo last night", "day": "2026-12-05"}
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight(night={**night, "events": events})),
            stub("/api/night", {"passes": night_passes()}),
            stub(
                "/api/night/letter",
                {"lines": [], "morning": False, "week": {"text": week, "page": "2026-W49"}},
            ),
            rec("/api/night/undo", {"ok": True, "undone": 3, "kept": 1}),
            {"op": "reload"},
            until("!!document.querySelector('#night .rc-fold-t')", 8000),
            N(
                "fold",
                "[document.querySelector('#night .rc-fold-t').textContent, document.querySelector('#night .rc-fold-t').getAttribute('aria-expanded')]",
            ),  # the job list is closed, even with a step failing, and says how many need a look
            click("#night .rc-fold-t"),
            until(
                "document.querySelectorAll('#night .k-status').length >= 4",
                8000,
            ),
            N("before", NIGHT_READ),
            N(
                "hm",
                f"(() => {{ const t = new Date({NIGHT_PASSES} * 1000); return String(t.getHours()).padStart(2, '0') + ':' + String(t.getMinutes()).padStart(2, '0'); }})()",
            ),
            click("button[aria-label^='Undo last night']", DIALOG_OPEN),
            until(DIALOG_OPEN),
            N(
                "confirm",
                "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent, [...document.querySelectorAll('.dialog-actions button')].map((b) => b.textContent)]",
            ),
            stub("/api/tonight", tonight(night={**night, "events": gone})),
            click("#confirm-ok"),
            wait(900),
            N("posted", POSTS),
            N("toast", TOASTS),
            N("after", NIGHT_READ),
        ],
    )
    n = out["n"]
    assert n["fold"] == ["1 of 4 jobs ran, 2 need a look", "false"]
    b = n["before"]
    assert (
        b["note"] == "Sat 5 Dec" and b["week"] == week and b["weekEls"] == []
    )  # one text line: no img, no a
    hm = n["hm"]  # the time as the page's own zone writes it
    assert [r[:2] + r[3:] for r in b["rows"][:2]] == [
        ["Filed 3 chats", "02:10", None],
        ["Linked 2 chats to pages", "02:40", "1 of 2 still in place"],
    ]
    assert [r[0] for r in b["rows"][2:]] == [
        "File into topics",
        "Read chats",
        "Live import",
        "Update check",
    ]
    assert [r[2] for r in b["rows"][2:]] == ["Done", "Failed", "Waiting", "Not run yet"]
    assert (
        b["rows"][2][3].endswith(hm)
        and "(PermissionError)" in b["rows"][3][3]
        and b["rows"][4][3] == "Waiting for the PC to be idle and plugged in."
    )
    assert b["buttons"] == [["Undo last night", "false"]]  # no Run now, no Retry
    assert (
        n["confirm"][0] == "Undo last night?"
        and n["confirm"][2] == ["Cancel", "Undo"]
        and "on Sat 5 Dec" in n["confirm"][1]
    )
    assert n["posted"] == [["/api/night/undo", {}]]
    assert n["toast"] == ["Undone: 3 changes. 1 you changed since stayed as you made them."]
    a = n["after"]
    assert [r[3] for r in a["rows"][:2]] == ["Undone or changed since"] * 2
    assert a["buttons"] == [
        ["Undo last night", "true"]
    ]  # nothing in effect: the button says so and keeps focus
    clean(out)


def test_tonight_night_shift_groups_a_run_of_the_same_kind_into_one_row(tmp_path, url):
    """30 'found a page' events in a row are one row with the count, the time span (oldest to newest)
    and a link to Needs you; the other kinds keep their own rows, and one filed event stays as it was."""
    found = [
        {"id": f"p{i}", "kind": "proposed", "time": f"02:{39 - i}", "n": 1, "in_effect": 1}
        for i in range(30)
    ]  # newest first, like the server's list
    events = [*found, {"id": "f1", "kind": "filed", "time": "01:05", "n": 2, "in_effect": 2}]
    night = {"title": "Night shift", "undo": "Undo last night", "day": "2026-12-05"}
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight(night={**night, "events": events})),
            stub("/api/night", {"passes": night_passes()}),
            stub("/api/night/letter", {"lines": [], "morning": False, "week": None}),
            {"op": "reload"},
            until("!!document.querySelector('#night .wu-row')", 8000),
            N("rows", NIGHT_READ),
            N(
                "link",
                "[...document.querySelectorAll('#night .wu-row button')].map((b) => b.textContent)",
            ),
            click("#night .wu-row button"),
            until("location.hash === '#review'", 4000),
        ],
    )
    n = out["n"]
    assert [r[:2] + r[3:] for r in n["rows"]["rows"][:2]] == [
        ["Found 30 pages that need you", "02:10–02:39", None],
        ["Filed 2 chats", "01:05", None],
    ]
    assert n["link"] == ["Open Needs you"]
    clean(out)


def test_tonight_night_shift_empty_says_what_shows_and_when(tmp_path, url):
    """NUI part 2: no night events, no Sunday line: the tile says what will show and when, offers no Undo,
    and no This week tile is drawn; steps that cannot be read say so."""
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight()),
            *QUIET,
            {"op": "reload"},
            until("!!document.querySelector('#night .wu-quiet')", 8000),
            wait(200),
            N("b", NIGHT_READ),
        ],
    )
    b = out["n"]["b"]
    assert b["week"] is None and b["buttons"] == [] and b["rows"] == []
    assert b["empty"] == [
        "Nothing from last night. When the Night shift files or reads your chats, it shows here the next morning."
    ]  # passes: [] reads as "no steps"
    clean(out)


def test_tonight_kept_today_is_one_log_in_time_order_grouped_by_the_hour(tmp_path, url):
    """What AI apps kept today, from two apps whose rows the server lists newest first: one log, every item
    in the hour it was kept, in time order; each app's session can still be undone."""
    learned = [
        {
            "client": "Claude",
            "session": "s2",
            "rows": [
                {"text": "Late note <b>x</b>", "id": "c-3", "time": "16:40"},
                {"text": "Second at nine", "id": "c-2", "time": "09:14"},
                {"text": "First at nine", "id": "c-1", "time": "09:12"},
            ],
        },
        {
            "client": "Gemini",
            "session": "s1",
            "rows": [
                {"text": "Noon fact", "id": "g-2", "time": "12:10"},
                {"text": "Early fact", "id": "g-1", "time": "09:55"},
            ],
        },
    ]
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight(learned=learned)),
            *QUIET,
            {"op": "reload"},
            until("!!document.querySelector('#kept-today .wu-hour')", 8000),
            N(
                "hours",
                "[...document.querySelectorAll('#kept-today .wu-hour')].map((h) => [h.querySelector('h3').textContent, [...h.querySelectorAll('li')].map((li) => [li.querySelector('.wu-time').textContent, li.querySelector('.wu-what').textContent, li.querySelector('.wu-by').textContent])])",
            ),
            N("note", "document.querySelector('#kept-today .wu-note').textContent"),
            N(
                "els",
                "document.querySelectorAll('#kept-today b, #kept-today img, #kept-today a').length",
            ),
            N(
                "groups",
                "[...document.querySelectorAll('#kept-today [role=group]')].map((g) => [g.getAttribute('aria-label'), g.querySelector('button').getAttribute('aria-label')])",
            ),
        ],
    )
    n = out["n"]
    assert n["hours"] == [
        [
            "09:00",
            [
                ["09:12", "First at nine", "Claude"],
                ["09:14", "Second at nine", "Claude"],
                ["09:55", "Early fact", "Gemini"],
            ],
        ],
        ["12:00", [["12:10", "Noon fact", "Gemini"]]],
        ["16:00", [["16:40", "Late note <b>x</b>", "Claude"]]],
    ]
    assert n["note"] == "5" and n["els"] == 0  # the markup in a kept line stays text
    assert n["groups"] == [
        ["Claude: 3 changes", "Undo everything Claude saved in session s2"],
        ["Gemini: 2 changes", "Undo everything Gemini saved in session s1"],
    ]
    clean(out)


def test_tonight_boards_learned_saves_tomorrow_and_the_way_into_needs_you(tmp_path, url):
    learned = [
        {
            "client": "Claude",
            "session": "s1",
            "rows": [
                {"text": "Likes tea", "id": "c-1", "time": "09:12"},
                {"text": "Uses Vim", "id": "c-2", "time": "09:14"},
            ],
        }
    ]
    receipts = [
        {
            "id": "r1",
            "text": "Claude saved 2 lines",
            "time": "09:12",
            "lines": ["Likes tea", "Uses Vim"],
            "undone": False,
            "events": ["e1"],
        },
        {
            "id": "r2",
            "text": "Night shift filed 3 chats",
            "time": "02:10",
            "lines": [],
            "undone": True,
            "events": ["e2"],
        },
    ]
    rv = view(
        count=1,
        more=1,
        pending=[pending(1)],
        today=today("p1"),
        paused=[{"label": "Waiting for your approval"}, {"label": "Lines that may conflict"}],
    )
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight(learned=learned, review=rv)),
            *QUIET,
            stub("/api/receipts", {"receipts": receipts, "undo_for": 3600}),
            rec("/api/tonight/undo", {"ok": True}),
            rec("/api/receipts/undo", {"ok": True, "kept": 0}),
            {"op": "reload"},
            until(
                "!!document.querySelector('#saves .wu-row') && !!document.querySelector('#s-tonight .rcard')",
                8000,
            ),
            wait(300),
            N(
                "h2s",
                "[...document.querySelectorAll('#s-tonight .wu-panel h2')].map((h) => h.textContent)",
            ),
            N(
                "saves",
                "[...document.querySelectorAll('#saves .wu-row')].map((r) => [r.querySelector('.wu-t').textContent, r.querySelector('.wu-v').textContent, [...r.querySelectorAll('.wu-line')].map((l) => l.textContent), [...r.querySelectorAll('button')].map((b) => b.getAttribute('aria-label'))])",
            ),
            N(
                "tomorrow",
                "(() => { const b = document.querySelector('#tomorrow'); return [b.querySelector('.wu-note').textContent, [...b.querySelectorAll('.wu-row')].map((r) => r.textContent), b.textContent.includes('A 2-minute cold check tomorrow: ask any AI app /keepfold review.'), !!b.querySelector('code')]; })()",
            ),
            N(
                "five",
                "[document.querySelector('.wu-wait .rq-pos').textContent, document.querySelectorAll('.wu-wait .rcard').length, document.querySelectorAll('.wu-wait .rq-next, .wu-wait .rc-help').length]",
            ),
            N("paused", "document.querySelector('.wu-wait .wu-acts').textContent"),
            click("button[aria-label^='Undo everything Claude']"),
            until(DIALOG_OPEN),
            N(
                "confirm",
                "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent]",
            ),
            click("#confirm-ok"),
            wait(500),
            N("job", POSTS),
            click("button[aria-label='Undo: Claude saved 2 lines']"),
            wait(600),
            N("receipt", "window.__posts.slice(-1)"),
            click(".wu-wait .wu-acts .k-btn"),
            wait(300),
            N(
                "nav",
                "[location.hash, document.querySelector('main h1').textContent, document.activeElement.tagName]",
            ),
        ],
    )
    n = out["n"]
    assert n["h2s"] == ["Last 12 weeks", "Today", "Kept today", "Saves", "Night shift", "Tomorrow"]
    assert n["saves"] == [
        [
            "Claude saved 2 lines",
            "09:12",
            ["Likes tea", "Uses Vim"],
            ["Undo: Claude saved 2 lines"],
        ],
        ["Night shift filed 3 chats", "02:10, undone", [], []],
    ]
    assert (
        n["tomorrow"][0] == "Mon 7 Dec"
        and n["tomorrow"][1] == ["HeapsDSA"]
        and n["tomorrow"][2:] == [True, True]
    )
    assert n["five"] == [
        "Waiting for you1 of 1",
        1,
        0,
    ]  # the question is answerable here; the list and the keys line are Needs you's
    assert (
        n["paused"]
        == "Open Needs youNeeds you stopped offering Waiting for your approval, Lines that may conflict; Status has Resume."
    )
    assert (
        n["confirm"][0] == "Undo Claude’s session?"
        and "session s1 is reverted, including the 2 changes listed here. This cannot be redone from the app."
        in n["confirm"][1]
    )
    assert n["job"] == [["/api/tonight/undo", {"session": "s1"}]]
    assert n["receipt"] == [["/api/receipts/undo", {"events": ["e1"]}]]
    assert n["nav"] == ["#review", "Needs you", "H1"]
    clean(out)


def test_tonight_undo_refused_for_disk_space_asks_once_and_continue_anyway_posts_the_same_body_with_override_exactly_once(
    tmp_path, url
):
    """Tonight: Undo everything Claude saved confirms, then the app answers {disk}: one more confirm with the app's words; Cancel posts
    nothing more; Continue anyway re-posts {session} plus override: true, once."""
    learned = [
        {
            "client": "Claude",
            "session": "s1",
            "rows": [{"text": "Likes tea", "id": "c-1", "time": "09:12"}],
        }
    ]
    disk = (
        "window.__stub['/api/tonight/undo'] = (o) => { const b = JSON.parse(o.body); window.__posts.push(['/api/tonight/undo', b]); "
        "return b.override ? {ok: true} : {disk: 'Only 1.1 GB is free on C:. This needs about 4 GB.'}; }; 0"
    )
    title = "(document.querySelector('.dialog-title') || {}).textContent"
    undo = [
        click("button[aria-label^='Undo everything Claude']"),
        until(f"{title} === 'Undo Claude’s session?'"),
        until(DIALOG_OPEN),  # opened and still: a click while it fades in lands on nothing
        click("#confirm-ok"),
        until(f"{title} === 'Not enough free space'"),
        until(DIALOG_OPEN),  # opened and still: a click while it fades in lands on nothing
    ]
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight(learned=learned)),
            *QUIET,
            {"op": "eval", "js": disk, "skip": True},
            {"op": "reload"},
            until(
                "!!document.querySelector('button[aria-label^=\"Undo everything Claude\"]')", 8000
            ),
            *undo,
            N(
                "dialog",
                "[document.querySelectorAll('.dialog').length, document.querySelector('.dialog-body').textContent, [...document.querySelectorAll('.dialog button')].map((b) => b.textContent)]",
            ),
            N("first", POSTS),
            click("#confirm-no"),
            until("!document.querySelector('.dialog')"),
            wait(300),
            N("cancelled", POSTS),
            *undo,
            click("#confirm-ok"),
            until("window.__posts.length === 3"),
            until("!document.querySelector('.dialog')"),
            wait(300),
            N("last", POSTS),
        ],
    )
    n = out["n"]
    assert n["dialog"] == [
        1,
        "Only 1.1 GB is free on C:. This needs about 4 GB.",
        ["Cancel", "Continue anyway"],
    ]
    assert n["first"] == [["/api/tonight/undo", {"session": "s1"}]] and n["cancelled"] == n["first"]
    assert n["last"] == [["/api/tonight/undo", {"session": "s1"}]] * 2 + [
        ["/api/tonight/undo", {"session": "s1", "override": True}]
    ]
    clean(out)


def test_tonight_hides_tomorrow_without_studies_and_says_so_when_a_tile_is_empty_or_fails(
    tmp_path, url
):
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight(studies=False, tomorrow=[], learned=[])),
            *QUIET,
            stub("/api/receipts", {"status": 500, "json": {"error": "Receipts are not readable."}}),
            {"op": "reload"},
            until(  # both tiles have said their line: the empty one and the failed one
                "!!document.querySelector('#saves') && document.querySelector('#s-tonight').textContent.includes('No AI app saved anything today.') && document.querySelector('#s-tonight').textContent.includes('Receipts are not readable.')",
                8000,
            ),
            wait(300),
            N(
                "h2s",
                "[...document.querySelectorAll('#s-tonight .wu-panel h2')].map((h) => h.textContent)",
            ),
            N(
                "texts",
                "[...document.querySelectorAll('#s-tonight .wu-panel')].map((b) => [b.querySelector('h2').textContent, [...b.querySelectorAll('.wu-quiet, .k-status')].map((p) => p.textContent)]).filter((x) => x[1].length)",
            ),
        ],
    )
    n = out["n"]
    assert "Tomorrow" not in n["h2s"] and "Saves" in n["h2s"]
    assert ["Kept today", ["No AI app saved anything today."]] in n["texts"] and [
        "Saves",
        ["Receipts are not readable."],
    ] in n["texts"]
    clean(out)


HANG = {"op": "eval", "js": "window.__stub['%s'] = () => new Promise(() => {}); 0", "skip": True}


STATES = "[...document.querySelectorAll('#s-tonight .wu-panel')].map((b) => [b.querySelector('h2').textContent, [...b.querySelectorAll('.k-status')].map((x) => x.textContent)]).filter((x) => x[1].length)"


def test_night_shift_and_saves_show_loading_and_failure_with_the_same_state_pill(tmp_path, url):
    """No design in the spec: one quiet pill with a word, never colour alone."""
    hang = lambda p: {**HANG, "js": HANG["js"] % p}  # noqa: E731
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight()),
            hang("/api/night"),
            hang("/api/night/letter"),
            hang("/api/receipts"),
            {"op": "reload"},
            until("!!document.querySelector('#saves')", 8000),
            wait(300),
            N("loading", STATES),
        ],
    )
    assert out["n"]["loading"] == [
        ["Saves", ["Loading…"]],
        ["Night shift", ["Loading…"]],
    ]
    clean(out)
    bad = {"status": 500, "json": {"error": "x"}}
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight()),
            stub("/api/night", bad),
            stub("/api/night/letter", bad),
            stub("/api/receipts", bad),
            {"op": "reload"},
            until(
                "[...document.querySelectorAll('#s-tonight .k-status')].length >= 2 && ![...document.querySelectorAll('#s-tonight .k-status')].some((x) => x.textContent.startsWith('Loading'))",
                8000,
            ),
            N(
                "failed", STATES
            ),  # the loading states count too: wait until they have turned into the failures
        ],
    )
    assert out["n"]["failed"] == [
        ["Saves", ["x"]],
        ["Night shift", ["Step health is not available right now."]],
    ]
    clean(out)


def test_saves_with_no_receipt_says_nothing_saved_today(tmp_path, url):
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight()),
            *QUIET,
            {"op": "reload"},
            until(
                "document.querySelector('#saves') && document.querySelector('#saves').textContent.includes('Nothing saved today.')",
                8000,
            ),
            N("t", "document.querySelector('#saves').textContent"),
        ],
    )
    assert out["n"]["t"] == "SavesNothing saved today."
    clean(out)


def test_tonight_with_nothing_due_says_so(tmp_path, url):
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight(tomorrow=[])),
            *QUIET,
            {"op": "reload"},
            until("!!document.querySelector('#tomorrow')", 8000),
            N("t", "document.querySelector('#tomorrow').textContent"),
        ],
    )
    assert out["n"]["t"].endswith("Nothing due tomorrow.") and "cold check" not in out["n"]["t"]
    clean(out)


def test_the_sidebar_badge_follows_the_count_the_screen_draws(tmp_path, url):
    v = view(pending=[pending(1), pending(2)], today=today("p1", "p2"), count=2, more=2)
    badge = "document.querySelector('.ks-side a[href=\"#review\"]').textContent.trim()"  # on its own page the row says the count in words, not as a badge
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", v),
            {"op": "reload"},
            READY_CARDS,
            wait(300),
            N("badge", badge),
            rec(
                "/api/review/approve",
                view(pending=[pending(2)], today=today("p2"), count=1, more=1),
            ),
            click("button[aria-label^='Yes, right: Line 1']"),
            until(
                "document.querySelector('.ks-side a[href=\"#review\"]').textContent.trim() === 'Needs you, 1 waiting'",
                6000,
            ),  # the answer redraws the screen, then the badge
            N("after", badge),
        ],
    )
    assert (
        out["n"]["badge"] == "Needs you, 2 waiting" and out["n"]["after"] == "Needs you, 1 waiting"
    )
    clean(out)


def test_today_hides_a_count_of_zero_and_says_so_once_and_kept_today_shows_no_zero(tmp_path, url):
    """Wrap-up W2 and W5: only the counts above zero are drawn; with none, one sentence says so; an empty Kept today has no 0 note."""
    quiet = {"added": 0, "changed": 2, "chat_turns": 0, "recorded": 0}
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight(counts=quiet, sources=[])),
            *QUIET,
            {"op": "reload"},
            until(
                "!!document.querySelector('.wu-figs') && !document.querySelector('.k-roll-out')",
                8000,
            ),
            N("some", "[...document.querySelectorAll('.wu-figs li')].map((li) => li.textContent)"),
            N("note", "!!document.querySelector('#kept-today .wu-note')"),
        ],
    )
    n = out["n"]
    assert n["some"] == ["2pages changed"] and n["note"] is False
    clean(out)
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight(counts={**quiet, "changed": 0}, sources=[])),
            *QUIET,
            {"op": "reload"},
            until("!!document.querySelector('#today .wu-quiet')", 8000),
            N(
                "none",
                "[!!document.querySelector('.wu-figs'), document.querySelector('#today .wu-quiet').textContent]",
            ),
        ],
    )
    assert out["n"]["none"] == [False, "Nothing from AI apps today."]
    clean(out)


def test_tonight_the_job_line_shows_only_when_a_step_needs_a_look_and_a_step_that_waits_for_the_model_has_a_way_to_Setup(
    tmp_path, url
):
    """U2-11: with every step fine the Night shift is just its empty sentence (no "17 of 19 jobs ran" line that reads as a warning); a step
    that needs a look brings the line back, and the one that waits for the search model carries an Open Setup button."""
    ok = {
        "name": "file",
        "label": "File into topics",
        "last_ok": NIGHT_PASSES,
        "fails": 0,
        "first_fail": None,
        "last_error": None,
        "waiting": None,
        "state": "ok",
    }
    wait_model = {
        **ok,
        "name": "extract",
        "label": "Read chats",
        "last_ok": None,
        "waiting": "wait_model",
        "state": "warn",
    }
    letter = stub("/api/night/letter", {"lines": [], "morning": False, "week": None})
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight()),
            stub("/api/night", {"passes": [ok]}),
            letter,
            {"op": "reload"},
            until("!!document.querySelector('#night .wu-quiet')", 8000),
            wait(300),
            N("fine", "document.querySelectorAll('#night .rc-shown').length"),
        ],
    )
    assert out["n"]["fine"] == 0
    clean(out)
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight()),
            stub("/api/night", {"passes": [ok, wait_model]}),
            letter,
            {"op": "reload"},
            until("!!document.querySelector('#night .rc-fold-t')", 8000),
            click("#night .rc-fold-t"),
            wait(300),
            N(
                "look",
                "[document.querySelector('#night .rc-fold-t').textContent, [...document.querySelectorAll('#night .wu-row button')].map((b) => b.textContent)]",
            ),
            click("#night .wu-row button"),
            wait(300),
            N("hash", "location.hash"),
        ],
    )
    n = out["n"]
    assert n["look"] == ["1 of 2 jobs ran, 1 needs a look", ["Open Setup"]]
    assert n["hash"] == "#settings/setup"
    clean(out)
