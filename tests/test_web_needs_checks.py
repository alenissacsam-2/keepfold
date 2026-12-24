# ruff: noqa: E501, F811
"""Needs you and the wrap-up in the real browser: night cards, a11y, shots and the wrap-up text.
Part 4 of 4; the shared setup is in _web_needs_helpers.py."""

import os
from pathlib import Path

import pytest
from _web_needs_helpers import (
    ALL_KINDS,
    NIGHT_PASSES,
    POSTS,
    QUIET,
    READY_CARDS,
    SCHEMES,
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
    walk,
)
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    READY,
    click,
    ev,
    live,
    until,
    url,
    wait,
)
from a11y_harness import check_a11y
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from web_data import HOSTILE, _review_view, _tonight

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]


# ---- the real server: hostile text, both themes ----


@pytest.mark.parametrize(("theme", "cfg"), SCHEMES)
def test_review_and_tonight_draw_the_night_cards_as_text_in_both_themes(
    tmp_path, monkeypatch, root_committed, theme, cfg
):
    """NUI parts 1 and 2 in the app itself: the From your chats card, This week and the Night shift tile
    draw hostile proposal text and a hostile hub title as text (no img, no link) in both themes."""
    from keepfold.app import server

    night = [
        {
            "pid": "p1",
            "type": "decision",
            "day": "2026-12-05",
            "before": None,
            "after": f"Use SQLite for the cache {HOSTILE}",
            "why": "decided",
            "sources": [f"Cache talk {HOSTILE}", "Storage plans"],
        }
    ]
    week = f"This week in your brain: 612 chats read. {HOSTILE} grew most (+38 chats)."
    t = _tonight(
        [
            {"id": "e1", "kind": "filed", "time": "02:10", "n": 140, "in_effect": 140},
            {"id": "e2", "kind": "linked", "time": "03:12", "n": 12, "in_effect": 9},
        ]
    )
    monkeypatch.setattr(server.App, "review", lambda self: _review_view(night=night, more=1))
    monkeypatch.setattr(server.App, "tonight", lambda self: t)
    monkeypatch.setattr(server.App, "night", lambda self: {"passes": night_passes()})
    monkeypatch.setattr(
        server.App,
        "night_letter",
        lambda self: {"lines": [], "morning": False, "week": {"text": week, "page": "2026-W49"}},
    )
    from test_web_skeleton import _serve

    (root_committed / ".keepfold").mkdir(exist_ok=True)
    srv, live = _serve(
        root_committed
    )  # started after the patches: the routes are bound when the server starts
    base = f"http://127.0.0.1:{live.port}/manage?t={live.token}"
    try:
        out = _live_run(tmp_path, base, cfg)
    finally:
        srv.shutdown()
        srv.server_close()
    n = out["n"]
    assert (
        HOSTILE in n["review"]
        and n["reviewEls"] == 0
        and n["week"] == "This weekSunday" + week
        and n["els"] == 0
    )
    assert n["night"][:2] == ["Filed 140 chats", "Linked 12 chats to pages"]
    # the Night shift tile is a matte kit tile: the card colour of each theme
    assert n["bg"] == ("rgb(30, 28, 35)" if theme == "dark" else "rgb(255, 253, 251)")
    clean(out)


def _live_run(tmp_path, base, cfg):
    return play(
        tmp_path,
        base + "#review",
        [
            until("!!document.querySelector('.rcard')", 8000),
            N("review", "document.querySelector('.rcard').textContent"),
            N("reviewEls", "document.querySelectorAll('.rcard img, .rcard a, .rcard b').length"),
            click(".ks-side a[href='#tonight']"),
            until("!!document.querySelector('#week')", 8000),
            N("week", "document.querySelector('#week').textContent"),
            N(
                "night",
                "[...document.querySelectorAll('#night .wu-row .wu-t')].map((e) => e.textContent)",
            ),
            N("els", "document.querySelectorAll('#s-tonight img, #s-tonight a').length"),
            N("bg", "getComputedStyle(document.querySelector('#night')).backgroundColor"),
        ],
        **cfg,
    )


# ---- accessibility: the harness on every state built (light, dark, forced colours, 320 px, 200 %) ----


def full_view():
    """Every card kind of Needs you at once, a hostile line among them: the busiest state."""
    return view(
        pending=[
            pending(1, guess=True, related=[{"title": "Heap sort", "path": "c/h.md"}]),
            pending(2),
        ],
        **{k: v for k, v in ALL_KINDS.items() if k not in ("pending", "stale")},
        stale=[
            {
                "page": "goals",
                "id": "s1",
                "key": "s1",
                "text": "Land an internship",
                "since": "2026-10-01",
                "ask": "Still your goal?",
            },
            {
                "page": "preferences",
                "id": "s2",
                "text": "Uses Vim",
                "since": "2026-10-20",
                "guess": True,
            },
        ],
        night=[
            {
                "pid": "n1",
                "type": "decision",
                "day": "2026-12-05",
                "before": "Old <b>name</b>",
                "after": HOSTILE,
                "why": "decided",
                "sources": [HOSTILE, "Cache talk"],
            }
        ],
        chats=CHATS,
        today=today("p1", "p2") + today("s1", type="goal"),
        receipt_lines=["Forgotten: tabs", "- 2 pages"],
        guesses=3,
        count=3,
        more=19,
    )


CHATS = [
    {
        "pid": "p1",
        "type": "projects",
        "n": 2,
        "area": None,
        "hub": None,
        "chats": [{"id": "c1", "title": "Graphs"}, {"id": "c2", "title": "Two"}],
    },
    {
        "pid": "p3",
        "type": "choose",
        "n": 2,
        "area": {"id": "x", "title": "Area X"},
        "hub": None,
        "chats": [{"id": "r1", "title": "R1"}, {"id": "r2", "title": "R2"}],
        "rows": [
            {
                "id": "r1",
                "title": "R1",
                "hubs": [{"id": "a", "title": "Algo"}, {"id": "b", "title": "B"}],
            },
            {"id": "r2", "title": "R2", "hubs": [{"id": "a", "title": "Algo"}]},
        ],
    },
]


def _served(monkeypatch, root_committed, **patches):
    """The app with these routes answering what the test says (patched before the server starts)."""
    from test_web_skeleton import _serve

    from keepfold.app import server

    for name, value in patches.items():
        monkeypatch.setattr(server.App, name, (lambda self, *a, _v=value, **k: _v))
    (root_committed / ".keepfold").mkdir(exist_ok=True)
    return _serve(root_committed)


# the job list sits closed behind one line: the first poll opens it, so the harness checks its rows too
NIGHT_OPEN = (
    "(() => { const b = document.querySelector('#night .rc-fold-t'); if (b && b.getAttribute('aria-expanded') !== 'true') b.click();"
    " return document.querySelectorAll('#night .k-status').length >= 2; })()"
)


def _a11y(tmp_path, monkeypatch, root_committed, hash_, ready, **patches):
    srv, app = _served(monkeypatch, root_committed, **patches)
    try:
        report = check_a11y(
            f"http://127.0.0.1:{app.port}/manage?t={app.token}{hash_}", tmp_path, ready_js=ready
        )
    finally:
        srv.shutdown()
        srv.server_close()
    assert report["problems"] == [], report["problems"]


CARD_READY = "!!document.querySelector('.rcard') && !!document.querySelector('.rq-next')"


@pytest.mark.parametrize(
    "first",
    [
        pytest.param(None, id="a-waiting-line-with-its-list-and-receipt"),
        pytest.param("night", id="a-hostile-diff-card"),
        pytest.param("chats", id="an-unsorted-chats-card-with-radios"),
    ],
)
def test_needs_you_passes_the_accessibility_harness_with_each_kind_of_card_first(
    tmp_path, monkeypatch, root_committed, first
):
    v = full_view()
    if first == "night":
        v["today"] = []  # the night proposals lead the queue
    if first == "chats":
        v["today"], v["night"] = [], []
        v["pending"], v["expired"], v["stale"] = [], [], []
    _a11y(tmp_path, monkeypatch, root_committed, "#review", CARD_READY, review=v)


def test_needs_you_clear_with_a_receipt_passes_the_accessibility_harness(
    tmp_path, monkeypatch, root_committed
):
    _a11y(
        tmp_path,
        monkeypatch,
        root_committed,
        "#review",
        "!!document.querySelector('.rq-clear')",
        review=view(count=0, more=0, receipt_lines=["Forgotten: tabs"]),
    )


def test_tonight_full_passes_the_accessibility_harness(tmp_path, monkeypatch, root_committed):
    events = [
        {"id": "e1", "kind": "filed", "time": "02:10", "n": 3, "in_effect": 3},
        {"id": "e2", "kind": "linked", "time": "02:40", "n": 2, "in_effect": 1},
    ]
    learned = [
        {
            "client": "Claude",
            "session": "s1",
            "rows": [
                {"text": "Likes tea", "id": "c-1", "time": "09:12"},
                {"text": "Notes on heaps", "id": "c-2", "time": "13:40"},
            ],
        }
    ]
    receipts = [
        {
            "id": "r1",
            "text": "Claude saved 1 line",
            "time": "09:12",
            "lines": ["Likes tea"],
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
        count=2,
        more=2,
        pending=[pending(1, guess=True), pending(2)],
        today=today("p1", "p2"),
        paused=[{"label": "Lines that may conflict"}],
        guesses=1,
    )
    t = tonight(
        learned=learned,
        review=rv,
        night={
            "title": "Night shift",
            "undo": "Undo last night",
            "day": "2026-12-05",
            "events": events,
        },
    )
    ready = (
        "!!document.querySelector('#saves .wu-row button[aria-label^=\"Undo: \"]') && "
        + NIGHT_OPEN
        + " && !!document.querySelector('.wu-wait .rcard')"
    )
    _a11y(
        tmp_path,
        monkeypatch,
        root_committed,
        "#tonight",
        ready,
        tonight=t,
        night={"passes": night_passes()},
        night_letter={
            "lines": [],
            "morning": False,
            "week": {"text": "This week in your brain: 12 chats read.", "page": "2026-W49"},
        },
        receipts={"receipts": receipts, "undo_for": 3600},
    )


def test_tonight_with_nothing_recorded_passes_the_accessibility_harness(
    tmp_path, monkeypatch, root_committed
):
    ready = "!!document.querySelector('#saves') && document.querySelector('#saves').textContent.includes('Nothing saved') && !!document.querySelector('.wu-clear')"
    _a11y(
        tmp_path,
        monkeypatch,
        root_committed,
        "#tonight",
        ready,
        tonight=tonight(
            pulse=pulse(), sources=[], tomorrow=[], learned=[], review=view(count=0, more=0)
        ),
        night={"passes": []},
        night_letter={"lines": [], "morning": False, "week": None},
        receipts={"receipts": [], "undo_for": 3600},
    )


def test_every_button_name_starts_with_the_text_the_button_shows(tmp_path, url):
    """WCAG 2.5.3: the accessible name begins with the visible label (the keycap is decoration)."""
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", full_view()),
            {"op": "reload"},
            READY_CARDS,
            N(
                "bad",
                walk(
                    """[...c.querySelectorAll('button')].filter((b) => b.getAttribute('aria-label')).map((b) => {
          const shown = [...b.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join('').trim();
          return b.getAttribute('aria-label').startsWith(shown) ? null : [shown, b.getAttribute('aria-label')]; }).filter(Boolean)"""
                ),
            ),
            N("count", walk("c.querySelectorAll('button[aria-label]').length")),
        ],
    )
    assert all(b == [] for b in out["n"]["bad"]) and sum(out["n"]["count"]) > 40
    clean(out)


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url):
    """<state>-<phase>-<width>.png: the queue with items, the empty queue, the wrap-up with a day of items and the empty
    wrap-up, at 1440x900 and 390x844, in the day and night sky."""
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    events = [
        {"id": "e1", "kind": "filed", "time": "02:10", "n": 3, "in_effect": 3},
        {"id": "e2", "kind": "linked", "time": "02:40", "n": 2, "in_effect": 1},
    ]
    receipts = [
        {
            "id": "r1",
            "text": "Claude saved 3 lines",
            "time": "09:12",
            "lines": ["Likes tea", "Plans the week on Sunday"],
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
    queue = view(
        count=3,
        more=5,
        pending=[
            pending(1, text="The paging exam is on 14 January.", guess=True),
            pending(2, text="You prefer to study in the morning."),
            pending(3, text="CV draft v4 is the latest."),
        ],
        today=today("p1", "p2", "p3"),
        expired=[
            {
                "page": "goals",
                "id": "e1",
                "text": "Finish the DBMS lab record",
                "until": "2026-12-01",
            }
        ],
        rules=[{"key": "r1", "chats": 3, "text": "Keep answers short", "page": "preferences"}],
        guesses=1,
    )
    learned = [
        {
            "client": "Claude",
            "session": "s1",
            "rows": [
                {"text": "Likes tea", "id": "c-1", "time": "09:12"},
                {"text": "Plans the week on Sunday", "id": "c-2", "time": "09:14"},
                {"text": "Paging exam is on 14 Jan", "id": "c-4", "time": "13:40"},
            ],
        },
        {
            "client": "Gemini",
            "session": "s2",
            "rows": [{"text": "Prefers morning study", "id": "g-1", "time": "10:05"}],
        },
    ]
    tn = tonight(
        review=view(count=2, more=2, pending=[pending(1), pending(2)], today=today("p1", "p2")),
        learned=learned,
        night={
            "title": "Night shift",
            "undo": "Undo last night",
            "day": "2026-12-05",
            "events": events,
        },
    )
    full = [
        stub("/api/tonight", tn),
        stub("/api/night", {"passes": night_passes()}),
        stub(
            "/api/night/letter",
            {
                "lines": [],
                "morning": False,
                "week": {"text": "This week in your brain: 12 chats read.", "page": "2026-W49"},
            },
        ),
        stub("/api/receipts", {"receipts": receipts, "undo_for": 3600}),
    ]
    empty_tn = tonight(
        pulse=pulse(), sources=[], tomorrow=[], learned=[], review=view(count=0, more=0)
    )
    states = [
        ("queue", "#review", [stub("/api/review", queue)], READY_CARDS),
        (
            "queue-empty",
            "#review",
            [
                stub(
                    "/api/review",
                    view(count=0, more=0, receipt_lines=["Forgotten: tabs", "- 2 pages"]),
                )
            ],
            READY_CARDS,
        ),
        (
            "wrapup",
            "#tonight",
            full,
            until("!!document.querySelector('#saves .wu-row') && " + NIGHT_OPEN, 8000),
        ),
        (
            "wrapup-empty",
            "#tonight",
            [
                stub("/api/tonight", empty_tn),
                stub("/api/night", {"passes": []}),
                stub("/api/night/letter", {"lines": [], "morning": False, "week": None}),
                stub("/api/receipts", {"receipts": [], "undo_for": 3600}),
            ],
            until(
                "!!document.querySelector('#saves') && document.querySelector('#saves').textContent.includes('Nothing saved')",
                8000,
            ),
        ),
    ]
    for name, hash_, pre, ready in states:
        for sky in ("day", "night"):
            for w, h in ((1440, 900), (390, 844)):
                steps = [
                    *pre,
                    {"op": "reload"},
                    ready,
                    {"op": "viewport", "w": w, "h": h},
                    wait(900),
                    {"op": "shot", "path": str(d / f"{name}-{sky}-{w}.png")},
                ]
                out = play(tmp_path, url + f"&sky={sky}{hash_}", steps)
                clean(out)
    for feature, value in (("forced-colors", "active"), ("prefers-reduced-transparency", "reduce")):
        steps = [
            stub("/api/review", queue),
            {"op": "reload"},
            READY_CARDS,
            {"op": "media", "features": [{"name": feature, "value": value}]},
            {"op": "viewport", "w": 1440, "h": 900},
            wait(700),
            {"op": "shot", "path": str(d / f"queue-{feature}-1440.png")},
        ]
        clean(play(tmp_path, url + "&sky=day#review", steps))


def _w4_receipts():
    chat = {"lines": 0, "chats": 1, "pages": 0, "records": 0}
    record = {"lines": 0, "chats": 0, "pages": 0, "records": 1}
    return [
        {"id": "r1", "client": "Claude", "imported": True, "parts": chat, "text": "Claude saved 1 chat.", "time": "09:12", "lines": ["Trip plan <b>x</b>"], "undone": False, "events": ["e1"]},
        {"id": "r2", "client": "imported", "imported": True, "parts": record, "text": "imported saved 1 record.", "time": "09:10", "lines": [], "undone": False, "events": ["e2"]},
        {"id": "r3", "client": "Claude Code", "imported": False, "parts": {**chat, "chats": 0, "lines": 2}, "text": "Claude Code saved 2 lines.", "time": "08:00", "lines": [], "undone": False, "events": ["e3"]},
    ]  # fmt: skip


def _w4_passes():
    ok = {
        "fails": 0,
        "first_fail": None,
        "last_error": None,
        "waiting": None,
        "state": "ok",
        "last_ok": NIGHT_PASSES,
    }
    bad = {
        **ok,
        "fails": 3,
        "first_fail": NIGHT_PASSES,
        "last_error": "PermissionError",
        "last_ok": None,
        "state": "bad",
    }
    return [
        {**ok, "name": "file", "label": "File into topics"},
        {**bad, "name": "extract", "label": "Read chats"},
        {**ok, "name": "live_import", "label": "Live import"},
        {**ok, "name": "forget", "label": "Forgetting"},
        {**ok, "name": "rollups", "label": "Rollup pages"},
    ]


def test_the_wrap_up_counts_imports_says_what_needs_you_and_words_its_saves_in_plain_text(
    tmp_path, url
):
    """W4 4: imports join the headline numbers; a chat import reads "1 chat imported from Claude" with its title;
    with something waiting in About you the card says how many need you (not "Done for today"), with its heading and
    its Open Needs you button inside; the night steps sit under one "n of m jobs ran" line."""
    rv = view(pending=[pending(1), pending(2), pending(3)], today=[], count=0, more=3)
    counts = {"added": 4, "changed": 1, "chat_turns": 7, "recorded": 3, "imported": 2}
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight(counts=counts, review=rv)),
            stub("/api/night", {"passes": _w4_passes()}),
            stub("/api/night/letter", {"lines": [], "morning": False, "week": None}),
            stub("/api/receipts", {"receipts": _w4_receipts(), "undo_for": 3600}),
            {"op": "reload"},
            until("!!document.querySelector('#saves .wu-row') && !!document.querySelector('#night .rc-fold-t') && !document.querySelector('.k-roll-out')", 8000),
            wait(300),
            N("figs", "[...document.querySelectorAll('.wu-figs li')].map((li) => li.textContent)"),
            N("saves", "[...document.querySelectorAll('#saves .wu-row')].map((r) => [r.querySelector('.wu-t').textContent, [...r.querySelectorAll('.wu-line')].map((l) => l.textContent), r.querySelectorAll('.wu-line b').length])"),
            N("five", "(() => { const c = document.querySelector('.wu-wait'); return [c.querySelector('h2').textContent, c.querySelector('.wu-clear').textContent, c.querySelector('.wu-acts .k-btn').textContent, c.querySelector('.wu-acts .k-btn').dataset.variant]; })()"),
            N("fold", "(() => { const t = document.querySelector('#night .rc-shown button'); return [t.textContent, t.getAttribute('aria-expanded')]; })()"),
            N("sizes", "['#wu-five-h', '#kept-today-h', '#saves-h', '#night-h'].map((i) => getComputedStyle(document.querySelector(i)).fontSize)"),
            click("#night .rc-shown button"),
            wait(300),
            N("outside", "[...document.querySelectorAll('#night .wu-row .wu-t')].map((x) => x.textContent)"),
            N("bars", "getComputedStyle(document.querySelector('#today .wu-pulse')).height"),
        ],
    )  # fmt: skip
    n = out["n"]
    assert n["figs"][-1] == "2things imported"
    assert n["saves"] == [
        ["1 chat imported from Claude.", ["Trip plan <b>x</b>"], 0],
        ["1 record imported.", [], 0],
        ["Claude Code saved 2 lines about you.", [], 0],
    ]
    assert n["five"] == [
        "Today’s 5",
        "3 things need you. They are in Needs you.",
        "Open Needs you",
        "primary",
    ]
    # the steps sit under one line that says how many ran and how many need a look; it starts closed, and opens on a click
    assert n["outside"] == [
        "File into topics",
        "Read chats",
        "Live import",
        "Forgetting",
        "Rollup pages",
    ]
    assert n["fold"] == ["4 of 5 jobs ran, 1 needs a look", "false"]
    assert (
        len(set(n["sizes"])) == 1
    )  # U2-11: Today's 5 is a tile title like the others, not a 15 px label
    bars = n["bars"]
    assert float(bars[:-2]) >= 90
    clean(out)


def test_the_wrap_up_says_done_for_today_only_when_nothing_in_about_you_waits(tmp_path, url):
    out = play(
        tmp_path,
        url + "#tonight",
        [
            stub("/api/tonight", tonight(review=view())),
            *QUIET,
            {"op": "reload"},
            until("!!document.querySelector('.wu-wait .wu-clear')", 8000),
            N("five", "document.querySelector('.wu-wait .wu-clear').textContent"),
            N("btn", "document.querySelector('.wu-wait .wu-acts .k-btn').dataset.variant"),
        ],
    )
    assert (
        out["n"]["five"]
        == "Done for today. Nothing else needs you. Keepfold saves and tidies the rest itself."
    )
    assert out["n"]["btn"] == "ghost"
    clean(out)


def _chat(pid, kind, n, **kw):
    return {"pid": pid, "type": kind, "n": n, "area": None, "hub": None, "chats": [{"id": f"{pid}{i}", "title": f"Chat {i}"} for i in range(n)], **kw}  # fmt: skip


def test_needs_you_has_two_queues_a_batch_with_one_call_and_a_keys_line_for_the_card_on_screen(
    tmp_path, url
):
    """W4 1-3: About you and Tidy chats are two queues over one view; File all suggested (N) posts one call and the
    answer draws again; the plural title reads "File 1 chat" and "File 3 chats"; a card says why it is here and what it
    changes; the keys line names only the keys the card answers to (no J K or S for a queue of one)."""
    area = {"id": "x", "title": "Area X"}
    chats = [
        _chat("p1", "area", 3, area=area),
        _chat("p2", "batch", 1, hub={"id": "h", "title": "Hub H"}),
        _chat("p3", "projects", 1),
    ]
    v = view(
        pending=[pending(1), pending(2)], today=today("p1", "p2"), chats=chats, count=2, more=5
    )
    after = view(
        pending=[pending(1), pending(2)], today=today("p1", "p2"), chats=chats[2:], count=2, more=3
    )
    keys = "document.querySelector('.rc-help').textContent"
    out = play(
        tmp_path,
        url + "#review",
        [
            stub("/api/review", v),
            rec("/api/review/chats/file-all", after),
            {"op": "reload"},
            READY_CARDS,
            N("tabs", "[...document.querySelectorAll('.rq-tabs [role=radio]')].map((r) => [r.textContent, r.getAttribute('aria-checked')])"),
            N("keys_about", keys),
            N("why", "[...document.querySelectorAll('.rcard .rc-why')].map((p) => p.textContent)"),
            N("batch_on_about", "!!document.querySelector('.rq-batch')"),
            click("[role=radio][data-id=tidy]"),
            until("!!document.querySelector('.rq-batch')"),
            N("batch", "document.querySelector('.rq-batch .k-btn').textContent"),
            N("titles", walk("c.querySelector('.rc-title').textContent")),
            N("tidy_why", walk("[...c.querySelectorAll('.rc-why')].map((p) => p.textContent)")),
            click(".rq-batch .k-btn"),
            until(POSTS + ".length === 1"),
            until("!document.querySelector('.rq-batch')"),
            N("posted", POSTS),
            N("left", "[document.querySelector('.rq-tabs [role=radio][aria-checked=true]').textContent, document.querySelectorAll('.rcard').length, document.querySelector('.rcard .rc-title').textContent]"),
            N("keys_one", keys),
        ],
    )  # fmt: skip
    n = out["n"]
    assert n["tabs"] == [["About you (2)", "true"], ["Tidy chats (3)", "false"]]
    assert n["keys_about"] == "Keys: J and K move between cards, Y approve, N dismiss, S later."
    assert n["why"][:2] == ["Why it is here: A line about you is waiting for your say-so.", "What it changes: Yes adds it to your page, and AI apps start getting it. Not right keeps it out for good."]  # fmt: skip
    assert n["batch_on_about"] is False
    assert n["batch"] == "File all suggested (4 chats)"
    assert n["titles"] == ["File 3 chats under Area X?", "File 1 chat under Hub H?", "Create a Projects topic for your 1 coding session?"]  # fmt: skip
    assert n["tidy_why"][0][1] == "What it changes: File puts them under Area X."
    assert n["posted"] == [["/api/review/chats/file-all", {}]]
    assert n["left"] == ["Tidy chats (1)", 1, "Create a Projects topic for your 1 coding session?"]
    assert n["keys_one"] == "Keys: Y approve, N dismiss."
    clean(out)
