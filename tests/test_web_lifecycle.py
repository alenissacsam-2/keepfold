# ruff: noqa: E501, F811
"""P2-3 return round 1: the one section lifecycle (line 47: placeholder sheets, a dimmed refresh,
the Not available board with Try again, a stale reply dropped, focus kept across a redraw), Board and
Row, a screen for every section, the 1 s a held toast keeps, every toast said
through a live region (read from the accessibility tree), the bare activation of a hold-to-confirm
button, and the job line's pause while the page is not shown. Same driver and helpers as
test_web_shell.py; skipped without node 22+ or a Chromium browser."""

import json
import os
import re
from pathlib import Path

import pytest
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_shell import (  # noqa: F401  (url and live are fixtures)
    FIRST_POLL,
    FOCUSED,
    GOT,
    LAB,
    READY,
    STUB,
    TOASTS,
    _job,
    _web_sections,
    click,
    ev,
    key,
    live,
    run_page,
    until,
    until_skip,
    url,
    wait,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")

SLOW = "() => new Promise((r) => setTimeout(() => r({marker: '%s'}), %d))"
MARKER = "((document.querySelector('#st-marker') || {}).textContent || null)"
BODY = "(() => { const b = document.querySelector('.body'); return b && [b.getAttribute('aria-busy'), b.dataset.state, getComputedStyle(b).opacity, b.querySelectorAll('.ph').length]; })()"
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/p2shell-shots"))


def _sections_with_a_screen() -> set[str]:
    """The keys of SCREENS in web/src/screens.ts: those sections are drawn by their own screen."""
    m = re.search(
        r"SCREENS: Record<[^=]*= \{(.*?)\};",
        (Path(__file__).resolve().parents[1] / "web" / "src" / "screens.ts").read_text(
            encoding="utf-8"
        ),
        re.DOTALL,
    )
    return set(re.findall(r"^\s*(\w+):", m[1], re.MULTILINE))


def stub_route(path: str, js: str) -> dict:
    return {"op": "eval", "js": f"window.__stub['{path}'] = {js}; 0", "skip": True}


# ---- the one section lifecycle ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_section_loads_with_two_sheets_refreshes_dimmed_fails_to_a_board_and_drops_a_stale_reply(
    tmp_path, url
):
    shot = os.environ.get("KEEPFOLD_SHOTS")
    steps = [
        # first load: two placeholder sheets, aria-busy, no content yet
        until("!!document.querySelector('.body')"),
        ev(BODY),
        until("!!document.querySelector('#st-marker')", 8000),
        ev(BODY),
        ev(MARKER),
        # a refresh keeps the old content, dimmed and aria-busy; the button is busy too
        stub_route("/api/status", SLOW % ("two", 1500)),
        click("#st-refresh"),
        wait(300),
        ev(
            "["
            + MARKER
            + ", "
            + BODY
            + ", document.querySelector('#st-refresh').getAttribute('aria-busy')]"
        ),
        until("(" + MARKER + ") === 'two'", 6000),
        wait(200),
        ev(BODY),
        # the body was redrawn (keyed by the answer): focus came back to the same control
        ev("document.activeElement.id"),
        # a failure replaces the body with the board and Try again
        stub_route("/api/status", "{status: 500, json: {error: 'Boom'}}"),
        click("#st-refresh"),
        until(
            "!!document.querySelector('.st-panel .k-btn') && document.querySelector('.st-panel h2').textContent === 'Not available'",
            4000,
        ),
        ev(
            "[document.querySelector('.st-panel h2').textContent, document.querySelector('.st-panel .pad').textContent, document.querySelector('.st-panel .k-btn').textContent, document.querySelector('#st-marker')]"
        ),
    ]
    if shot:
        steps.append({"op": "shot", "path": str(SHOTS / "shell-not-available-light-1440.png")})
    steps += [
        stub_route("/api/status", "{marker: 'three'}"),
        click(".st-panel .k-btn"),
        until("(" + MARKER + ") === 'three'", 6000),
        ev(MARKER),
        # a reply that comes after the user moved on is dropped: Chat's slow answer arrives while Status shows
        stub_route("/api/chat", SLOW % ("late", 1500)),
        click(".rail a[href='#chat']"),
        wait(200),
        ev(BODY),
        click(".rail a[href='#status']"),
        wait(2200),
        ev("[document.querySelector('main h1').textContent, " + MARKER + "]"),
        stub_route("/api/chat", "() => new Promise(() => {})"),
        click(".rail a[href='#chat']"),
        wait(400),
        ev(
            "[document.querySelector('main h1').textContent, "
            + MARKER
            + ", document.querySelectorAll('.ph').length]"
        ),
    ]
    if shot:
        steps.append({"op": "shot", "path": str(SHOTS / "shell-loading-light-1440.png")})
    out = run_page(
        tmp_path,
        url + LAB,
        steps,
        init=[STUB, "window.__stub['/api/status'] = " + SLOW % ("one", 1200) + ";"],
        limit=150,
    )
    v = out["vals"]
    assert v[1] == ["true", "loading", "1", 2]  # two placeholder sheets
    assert v[3] == ["false", "ready", "1", 0] and v[4] == "one"
    assert (
        v[5][0] == "one"
        and v[5][1][:2] == ["true", "ready"]
        and float(v[5][1][2]) == 0.6
        and v[5][2] == "true"
    )
    assert v[7] == ["false", "ready", "1", 0] and v[8] == "st-refresh"
    assert v[10] == ["Not available", "Boom", "Try again", None]
    assert v[12] == "three"
    assert v[13][0] == "true" and v[13][1] == "loading"  # Chat, the first time: the sheets
    assert v[14] == ["Status", "three"]  # the late Chat answer drew nothing
    assert v[15] == ["Chat", None, 2]  # and was not kept: Chat starts from the sheets again
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


def test_every_section_has_its_own_screen():
    """SCREENS is a full record over the section ids (a section without a screen is a type error); the
    keys here are the rail's twelve sections."""
    assert _sections_with_a_screen() == set(_web_sections()) and len(_web_sections()) == 12


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_every_rail_section_opens_its_own_screen(tmp_path, url):
    """Walk the rail: each section's frame holds its own heading and a body (a board, a sheet of
    placeholders or the Not available board), never a link to another app."""
    script = """(async () => { const out = [];
      for (const s of __SECTIONS__) { location.hash = '#' + s; await new Promise((r) => setTimeout(r, 300));
        const f = document.querySelector('main #s-' + s);
        out.push([s, !!f, f && f.querySelector('h1').textContent.length > 0, f && f.querySelector('.body') !== null,
                  document.body.textContent.includes('not in the new design') || document.body.textContent.includes('current app')]); }
      return out; })()""".replace("__SECTIONS__", json.dumps(_web_sections()))
    out = run_page(tmp_path, url + "#status", [READY, ev(script)], init=[STUB])
    assert out["vals"][1] == [[s, True, True, True, False] for s in _web_sections()]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- toast: the 1 s a held toast keeps, and every toast said through a live region ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_toast_held_near_its_end_keeps_at_least_one_second_after_it_is_let_go(tmp_path, url):
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-toast')"),
            FIRST_POLL,
            ev("window.__t0 = 0; 0"),
            click("#st-toast"),
            # the age is counted from the first frame the toast is seen, not from the click (which waits for the button to settle: 0.6 s on a loaded box)
            until_skip(
                "(window.__t0 = window.__t0 || performance.now(), !!document.querySelector('.toast'))"
            ),
            until_skip("performance.now() - window.__t0 >= 1900"),
            {"op": "move", "sel": ".toast"},
            ev(
                "performance.now() - window.__t0"
            ),  # "Saved." lasts 2.65 s: under a second is left here
            wait(1500),
            ev(TOASTS),  # held: still there
            ev("window.__t1 = performance.now(); 0"),
            {"op": "moveaway"},
            until("!document.querySelector('.toast')", 5000),
            ev("performance.now() - window.__t1"),
            # focus holds the same way (F6 jumps into the toast region)
            click("#st-toast"),
            wait(2000),
            key("F6", "F6", 117),
            wait(1300),
            ev(TOASTS),
            ev("window.__t2 = performance.now(); document.activeElement.blur(); 0"),
            until("!document.querySelector('.toast')", 5000),
            ev("performance.now() - window.__t2"),
        ],
        init=[STUB],
        limit=150,
    )
    v = out["vals"]
    assert 1650 < v[2] < 2600, v[2]  # the premise: the hold came when under a second was left
    assert v[3] == ["Saved."]
    assert v[6] >= 1000, v[6]  # let go: at least 1 s more (Math.max(1000, left), app.js)
    assert v[7] == ["Saved."] and v[10] >= 1000, v[10]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_second_hold_keeps_the_time_the_toast_really_has_left(tmp_path, url):
    # "Saved." lasts 2.65 s of un-held time. Held 3 s from the start, let go, held again a moment later: what is left at the second
    # hold is 2.65 s minus the two un-held stretches, so the second release must keep that (not cut the toast to 1 s from a stale end
    # time). The un-held stretches are measured in the page (a loaded box eats the gaps between the ops), not assumed.
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-toast')"),
            FIRST_POLL,
            ev("window.__t0 = 0; 0"),
            click("#st-toast"),
            # the toast's age counts from the first frame it is seen, not from the click
            until_skip(
                "(window.__t0 = window.__t0 || performance.now(), !!document.querySelector('.toast'))"
            ),
            {"op": "move", "sel": ".toast"},
            ev("window.__h1 = performance.now(); 0"),
            wait(3000),
            {"op": "moveaway"},
            ev("window.__r1 = performance.now(); 0"),
            {"op": "move", "sel": ".toast"},
            ev("window.__h2 = performance.now(); 0"),
            wait(500),
            ev("window.__t = performance.now(); 0"),
            {"op": "moveaway"},
            until("!document.querySelector('.toast')", 6000),
            ev(
                "[performance.now() - window.__t, 2650 - (window.__h1 - window.__t0) - (window.__h2 - window.__r1)]"
            ),
        ],
        init=[STUB],
        limit=150,
    )
    after, left = out["vals"][-1]
    assert left > 1400, (
        left
    )  # the premise: a box so slow that most of the toast ran out before the second hold proves nothing
    assert after >= left - 250, (
        after,
        left,
    )  # the time really left (a cut to 1.05 s fails); 250 ms for the polls
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_an_error_toast_reaches_an_assertive_live_region_and_an_ordinary_one_a_polite_one(
    tmp_path, url
):
    err = "The notes folder is not writable"
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-error')"),
            click("#st-error"),
            wait(500),
            {"op": "ax", "contains": err},
            ev(
                "[document.querySelector('#alert').getAttribute('role'), document.querySelector('#alert').textContent, "
                "document.querySelector('.toast').getAttribute('aria-hidden'), document.querySelector('.toasts').getAttribute('aria-live')]"
            ),
            until(
                "document.querySelector('#alert').textContent === ''", 4000
            ),  # the region clears; the toast stays
            ev(TOASTS),
            click("#st-toast"),
            wait(500),
            {"op": "ax", "contains": "Saved."},
            ev(
                "[document.querySelector('#announce').getAttribute('role'), document.querySelector('#announce').textContent]"
            ),
        ],
        init=[STUB],
        limit=100,
    )
    v = out["vals"]
    # the tree a screen reader reads: the error's text sits under a live alert that is not ignored
    tree = v[1]
    assert [
        n
        for n in tree
        if not n["ignored"]
        and any(a["role"] == "alert" and not a["ignored"] for a in n["ancestors"])
    ], tree
    assert v[2] == [
        "alert",
        "The notes folder is not writable. Pick another folder in Setup.",
        None,
        "off",
    ]
    assert len(v[4]) == 1  # the toast itself stayed
    polite = [
        n
        for n in v[5]
        if not n["ignored"]
        and any(a["role"] == "status" and not a["ignored"] for a in n["ancestors"])
    ]
    assert polite, v[5]
    assert v[6] == ["status", "Saved."]
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- hold to confirm: a bare activation acts at once ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_hold_to_confirm_runs_a_bare_activation_at_once_and_keeps_the_hold_for_pointer_and_keys(
    tmp_path, url
):
    def open_hold():
        return [
            click("#st-hold"),
            {"op": "until", "js": "!!document.querySelector('.dialog')", "ms": 5000, "skip": True},
            FOCUSED,
        ]

    space = {"key": " ", "code": "Space", "vk": 32}
    out = run_page(
        tmp_path,
        url + LAB,
        [
            until("!!document.querySelector('#st-hold')"),
            FIRST_POLL,
            # a screen reader or a switch: a click with no pointer or key before it (detail 0)
            *open_hold(),
            ev("document.querySelector('#confirm-ok').click(); 1"),
            wait(700),
            ev("[document.querySelector('.dialog') === null, " + GOT + "]"),
            click(".toast-x"),
            wait(600),
            # Space, tapped: no hold, no action (its click on release is stopped)
            *open_hold(),
            key("Tab", "Tab", 9),
            {"op": "keydown", **space},
            wait(100),
            {"op": "keyup", **space},
            wait(700),
            ev("[!!document.querySelector('.dialog'), " + GOT + "]"),
            # a pointer click is not bare either
            click("#confirm-ok"),
            wait(500),
            ev("[!!document.querySelector('.dialog'), " + GOT + "]"),
            # Space, held 600 ms: it acts
            {"op": "keydown", **space},
            wait(900),
            {"op": "keyup", **space},
            wait(600),
            ev("[document.querySelector('.dialog') === null, " + GOT + "]"),
        ],
        init=[STUB],
        limit=150,
    )
    v = out["vals"]
    assert v[2] == [True, True]  # the bare click acted: the dialog closed, the action ran
    assert v[3] == [True, False]  # Space tapped
    assert v[4] == [True, False]  # a pointer click
    assert v[5] == [True, True]  # Space held
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- the job line stops polling while the page is not shown ----

NOT_SHOWN = """window.__hidden = false;
Object.defineProperty(document, 'hidden', { configurable: true, get: () => window.__hidden });
Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => window.__hidden ? 'hidden' : 'visible' });"""
POLLS = "window.__calls.filter((c) => c === 'GET /api/job').length"
SET_SHOWN = "window.__hidden = %s; document.dispatchEvent(new Event('visibilitychange')); 0"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_page_that_is_not_shown_stops_polling_the_job_and_polling_resumes_when_it_shows(
    tmp_path, url
):
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            until("document.querySelector('#jobline').dataset.state === 'running'", 8000),
            wait(1500),
            ev(POLLS),
            {"op": "eval", "js": SET_SHOWN % "true", "skip": True},
            wait(1000),
            ev(POLLS),  # at most the look in flight
            wait(2500),
            ev(POLLS),  # not shown: no fetch at all
            {"op": "eval", "js": SET_SHOWN % "false", "skip": True},
            wait(2000),
            ev(POLLS),  # shown: it goes on
        ],
        init=[STUB, NOT_SHOWN, "window.__stub['/api/job'] = " + _job() + ";"],
        limit=100,
    )
    v = out["vals"]
    assert v[2] >= 2  # it polls every 600 ms while a job runs and the page shows
    assert v[3] == v[4], v  # not shown: nothing more was asked
    assert v[5] >= v[4] + 2, v  # shown again: polling resumed
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0


# ---- the rail mascot: 16 px from the top, its left edge on the headings' 24 px line ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_rail_mascot_sits_16_px_down_and_on_the_headings_24_px_line(tmp_path, url):
    geo = """(() => { const s = document.querySelector('.rail-eyes svg').getBoundingClientRect();
      const i = document.querySelector('.rail-head, .rail-item').getBoundingClientRect();
      return [Math.round(s.left), Math.round(s.top), Math.round(s.width), Math.round(s.height), Math.round(i.left)]; })()"""
    out = run_page(
        tmp_path,
        url + "#status",
        [
            READY,
            ev(geo),
            click(".rail-btn[aria-label='Fold the rail']"),
            wait(300),
            ev(geo),
        ],
        init=[STUB],
    )
    v = out["vals"]
    assert (
        v[1][:4] == [24, 16, 40, 46] and v[1][4] == 24
    )  # the mascot's box and the group headings share the 24 px line
    assert (
        v[2][:4] == [12, 16, 40, 46] and v[2][4] == 12
    )  # folded: centred in the 64 px rail, on the item plates' left edge
