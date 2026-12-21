# ruff: noqa: E501, F811
"""W3b-told: "What AI apps were told" in the React build (web/src/screens/xray.tsx), in a real headless
Chrome or Edge under the app's CSP. Ports the old tests (test_xray.py test_the_xray_page,
test_xray_trace.py test_the_trace_compare_and_warning_page and test_compare_columns_stack_on_a_narrow_window,
test_app_js.py's /api/xray welcome tick stays the welcome guide's) and adds the kept state, the folding calls,
the chips' tooltips, the sources and the accessibility harness over each state. Same driver and helpers as
test_web_shell.py; skipped without node 22+ or a Chromium browser."""

import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from a11y_harness import AXE, check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_shell import (  # noqa: F401  (url and live are fixtures)
    READY,
    STUB,
    TIMEZONES,
    TOASTS,
    click,
    days_init,
    ev,
    key,
    live,
    run_page,
    until,
    until_skip,
    url,
    wait,
)
from test_web_status import REC, fnstub, stub

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src"
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3btold-shots"))
TS = "%Y-%m-%dT%H:%M:%SZ"
NOW = datetime.now(UTC)
HOURS3 = (NOW - timedelta(hours=3)).strftime(TS)
DAYS2 = (NOW - timedelta(days=2)).strftime(TS)

ENGINES = {
    "id": "engines",
    "kind": "page",
    "title": "<b>Engines</b>",
    "pinned": False,
    "muted": False,
}
PRIVATE = {"kind": "page", "title": "a private page", "token": "t1", "pinned": False, "muted": True}
PROFILE = {"id": "me/profile", "kind": "me", "title": "Profile"}
LINE = {
    "id": "^c-abcde",
    "kind": "claim",
    "title": "Uses Pipenv for every project.",
    "where": "preferences · Coding",
    "pinned": False,
    "muted": False,
}
RACING = {**LINE, "id": "^c-fghij", "title": "Weekend motor racing fan."}
CALL = {
    "ts": HOURS3,
    "tool": "keepfold_prime",
    "chars": 900,
    "served": [{"block": "related", "items": [ENGINES]}],
    "trimmed": [{"block": "profile", "items": [PROFILE]}],
}
EMPTY_CALL = {"ts": HOURS3, "tool": "keepfold_context", "chars": 0, "served": [], "trimmed": []}
PROFILES = {"profiles": [{"match": "claude", "scopes": ["all"]}], "unknown": ["core"]}
WIDE = {"n": 64, "day": DAYS2[:10], "end": DAYS2}
CLAUDE = {
    "client": "Claude Code",
    "name": "claude-code",
    "total": 4,
    "scopes": ["all"],
    "rule": "claude",
    "shared": ["Claude Desktop"],
    "often": [{**ENGINES, "count": 3}],
    "wide": WIDE,
    "calls": [CALL, EMPTY_CALL],
}
MYSTERY = {
    "client": "mystery-app",
    "name": "mystery-app",
    "total": 1,
    "scopes": ["core"],
    "rule": None,
    "shared": [],
    "often": [],
    "wide": None,
    "calls": [],
}
UNNAMED = {
    "client": "unknown",
    "name": "",
    "total": 2,
    "scopes": ["core"],
    "rule": None,
    "shared": [],
    "often": [],
    "wide": None,
    "calls": [],
}
VIEW = {
    "pinned": [],
    "muted": [PRIVATE],
    "profiles": PROFILES,
    "profiles_max": 30,
    "all_scopes": ["all", "core", "coding", "personal"],
    "clients": [CLAUDE, MYSTERY],
}
PINNED_VIEW = {**VIEW, "pinned": [{**ENGINES, "pinned": True}]}
DRY = {"served": [{"block": "related", "items": [ENGINES]}], "trimmed": [], "chars": 420}
TRACED = {
    "calls": 3,
    "hits": [
        {**LINE, "tool": "keepfold_prime", "ts": HOURS3, "words": ["pipenv"]},
        {**ENGINES, "tool": "keepfold_find", "ts": HOURS3, "words": ["python", "setup"]},
        {"title": "a private page", "kind": "page", "tool": "keepfold_read", "ts": HOURS3},
        {**PROFILE, "tool": "keepfold_prime", "ts": HOURS3, "words": ["python"]},
    ],
}
COMPARED = {
    "a": {
        "served": [
            {"block": "preferences", "items": [RACING]},
            {"block": "related", "items": [ENGINES]},
        ],
        "trimmed": [],
        "chars": 640,
        "withheld": [],
    },
    "b": {
        "served": [{"block": "related", "items": [ENGINES]}],
        "trimmed": [{"block": "profile", "items": [PROFILE]}],
        "chars": 210,
        "withheld": ["coding", "personal"],
    },
}
ACKED = {**VIEW, "clients": [{**CLAUDE, "wide": None}, MYSTERY]}
EMPTY_VIEW = {**VIEW, "muted": [], "clients": []}
ONE = {**VIEW, "muted": [], "clients": [{**CLAUDE, "wide": None}]}
FULL = {**VIEW, "pinned": [{**LINE, "pinned": True}], "clients": [CLAUDE, MYSTERY, UNNAMED]}
READY_X = "!!document.querySelector('#xray-pinned')"


@pytest.fixture(autouse=True)
def _three_hours_ago_at_the_test():
    """The app counts a call's age against the clock at the test, not at import: in a suite that runs for over an hour, an import-time
    stamp would read "4 hours ago". Restamp the three-hour-old calls and hits in place, so every dict that holds them sees it."""
    ts = (datetime.now(UTC) - timedelta(hours=3)).strftime(TS)
    for d in (CALL, EMPTY_CALL, *TRACED["hits"]):
        d["ts"] = ts


def setup(view=None, *more, **routes) -> list[str]:
    """Init scripts for the What AI apps were told page: the stubbed answers, then the recorder."""
    init = [
        STUB,
        stub("/api/xray", view if view is not None else VIEW),
        stub("/api/job", {"job": None}),
    ]
    init += [stub(k, v) for k, v in routes.items()]
    return init + list(more) + [REC]


def page(tmp_path, url, init, steps, **cfg) -> dict:
    out = run_page(
        tmp_path, url + "#xray", [READY, until(READY_X, 8000), *steps], init=init, limit=150, **cfg
    )
    out["v"] = out["vals"][2:]  # the answers of the steps given
    return out


def clean(out):
    assert out["errors"] == [] and out["csp"] == [] and out["styles"] == 0, (
        out["errors"],
        out["csp"],
    )


def typ(sel: str, text: str) -> dict:
    """Type into a React field: the native setter, then an input event (a controlled field only listens to it)."""
    return ev(
        f"(() => {{ const e = document.querySelector({json.dumps(sel)}); e.focus(); Object.getOwnPropertyDescriptor(Object.getPrototypeOf(e), 'value').set.call(e, {json.dumps(text)}); e.dispatchEvent(new Event('input', {{bubbles: true}})); return true; }})()"
    )


def enter(ctrl=False) -> dict:
    return {"op": "key", "key": "Enter", "code": "Enter", "vk": 13, "mod": 2 if ctrl else 0}


def press(scope: str, text: str) -> dict:
    """Click the button with this exact text inside the scope (by its own click, so the busy mark runs)."""
    return ev(
        f"(() => {{ const b = [...document.querySelector({json.dumps(scope)}).querySelectorAll('button')].find((x) => x.textContent === {json.dumps(text)}); b.click(); return !!b; }})()"
    )


POSTS = "window.__posts"
BOARDS = "[...document.querySelectorAll('#s-xray h2')].map((h) => h.textContent)"
BOARD = "[...document.querySelectorAll('#s-xray section.st-panel')].find((b) => b.querySelector('h2').textContent === %s)"
BTNS = "(e) => [...e.querySelectorAll('button')].map((b) => b.textContent)"
ROWS = """(() => [...document.querySelectorAll('#s-xray .kr-row')].map((r) => [r.querySelector('.kr-label').textContent,
  [...r.querySelectorAll('.kr-acts button')].map((b) => b.textContent)]))()"""
CHIPS = """(() => [...document.querySelectorAll('#s-xray #xray-app-%d .k-chip')].map((c) => [c.textContent, c.getAttribute('aria-pressed'), c.getAttribute('aria-disabled'),
  c.getAttribute('title'), c.getAttribute('aria-description')]))()"""


# ---- the page: boards, rows, chips, help, labels, the scope save, the dry run (test_xray.py's page test) ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_xray_page(tmp_path, url):
    """Pinned and muted first, then Compare, then a board per app. Titles are text, never markup. The scope chips are toggle
    buttons with the locked ones aria-disabled and described (aria-description); a click on a locked one does nothing, on a free one saves the
    profile and says what the app reads. The dry run keeps its Show off until there is a prompt, shows its rows with Pin and Mute
    that follow a click at once, and posts only the routes it should."""
    pinned_after_mute = {**VIEW, "muted": [PRIVATE, {**ENGINES, "muted": True}]}
    init = setup(
        VIEW,
        stub("/api/xray/mute", pinned_after_mute),
        stub("/api/xray/pin", PINNED_VIEW),
        stub("/api/xray/dryrun", DRY),
        stub("/api/profiles", {"profiles": PROFILES}),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(BOARDS),
            ev(ROWS),
            ev(CHIPS % 0),
            ev(CHIPS % 1),
            ev(
                "[...document.querySelectorAll('#xray-app-0 .help, #xray-app-1 .help')].map((p) => p.textContent)"
            ),
            ev("[...document.querySelectorAll('#s-xray label')].map((l) => l.textContent)"),
            ev("document.querySelectorAll('#s-xray b').length"),  # <b> in a title stays text
            # Mute on the first served-most-often row: the view answers, no second GET
            ev(
                "document.querySelector('#xray-app-0 [aria-label=\"Mute: <b>Engines</b>\"]').click(); 0"
            ),
            until("(" + TOASTS + ").includes('Muted. Keepfold will not serve it again.')"),
            ev(
                "[...document.querySelectorAll('#xray-pinned .kr-row')].map((r) => r.querySelector('.kr-label').textContent)"
            ),
            # a locked chip does nothing; a free one saves
            click("#xray-app-0 .k-chip[aria-disabled=true]"),
            wait(200),
            ev(POSTS),
            click("#xray-app-1 .k-chip[aria-pressed=false]"),
            until("(" + TOASTS + ").some((t) => t.startsWith('Saved.'))"),
            ev(TOASTS),
            # the dry run
            ev(
                "(() => { const b = document.querySelector('#xray-dry-1').closest('.xfield').querySelector('button'); return [b.disabled, b.textContent]; })()"
            ),
            typ("#xray-dry-1", "car motor"),
            ev(
                "document.querySelector('#xray-dry-1').closest('.xfield').querySelector('button').disabled"
            ),
            click("#xray-dry-1 + .k-btn"),
            until("!!document.querySelector('#xray-app-1 .xout')"),
            ev(
                "(() => { const o = document.querySelector('#xray-app-1 .xout'); return [[...o.querySelectorAll('p')].map((p) => p.textContent), [...o.querySelectorAll('.kr-row')].map((r) => [r.querySelector('.kr-label').textContent, [...r.querySelectorAll('button')].map((b) => b.textContent)])]; })()"
            ),
            ev(
                "document.querySelector('#xray-app-1 .xout [aria-label=\"Pin: <b>Engines</b>\"]').click(); 0"
            ),
            until(
                "(" + TOASTS + ").includes('Pinned. Keepfold now serves it in every first call.')"
            ),
            ev(
                "[...document.querySelectorAll('#xray-app-1 .xout .kr-row button')].map((b) => [b.textContent, b.getAttribute('aria-pressed')])"
            ),
            ev(POSTS),
            ev("window.__urls.filter((u) => u.startsWith('GET /api/xray'))"),
        ],
    )
    clean(out)
    (
        boards,
        rows,
        chips0,
        chips1,
        helps,
        labels,
        bold,
        _,
        _,
        muted_rows,
        posts_locked,
        _,
        toasts,
        show_off,
        _,
        typed_on,
        _,
        dry,
        _,
        _,
        after_pin,
        posts,
        gets,
    ) = out["v"]
    assert boards == ["Pinned and muted", "Compare two apps", "Claude Code", "mystery-app"]
    assert rows[0] == ["a private page", ["Unmute"]]  # pinned and muted come first
    assert [r[1] for r in rows] == [["Unmute"], ["Got it"], ["Pin", "Mute"]] and rows[2][
        0
    ] == "<b>Engines</b>"  # the warning is a row of the app's board with Got it
    locked = "Turn off Everything first"
    assert chips0 == [
        ["Everything except private", "true", None, None, None],
        ["core", "true", "true", None, locked],
        ["coding", "true", "true", None, locked],
        ["personal", "true", "true", None, locked],
    ]
    assert chips1 == [
        ["Everything except private", "false", None, None, None],
        ["core", "true", None, None, None],
        ["coding", "false", None, None, None],
        ["personal", "false", None, None, None],
    ]
    assert helps == [
        "Set by the rule for apps named “claude”, shared with Claude Desktop.",
        "No rule names this app, so it gets what “Any other app” gets. Changing a chip adds a rule for “mystery-app”.",
    ]
    assert labels[0] == "Prompt"
    assert (
        "What would Claude Code get for this prompt?" in labels
        and "Paste a reply from mystery-app that surprised you" in labels
    )
    assert bold == 0
    assert "<b>Engines</b>" in muted_rows  # the Mute answer redrew the board from the POST's view
    assert posts_locked == [["/api/xray/mute", {"id": "engines", "on": True}]]
    assert (
        toasts[-1] == "Saved. mystery-app reads: everything except private."
    )  # the first free chip: a new rule from "Any other app" plus Everything
    assert (show_off, typed_on) == ([True, "Show"], False)
    assert dry == [
        ["Dry run: 420 characters. Nothing was sent or logged."],
        [["<b>Engines</b>", ["Pin", "Mute"]]],
    ]
    assert after_pin == [["Unpin", None], ["Mute", None]]
    assert posts == [
        ["/api/xray/mute", {"id": "engines", "on": True}],
        # the unmatched app gets its own rule at the end; "Any other app" stays as it was
        [
            "/api/profiles",
            {
                "profiles": [
                    {"match": "claude", "scopes": ["all"]},
                    {"match": "mystery-app", "scopes": ["core", "all"]},
                ],
                "unknown": ["core"],
            },
        ],
        ["/api/xray/dryrun", {"client": "mystery-app", "prompt": "car motor"}],
        ["/api/xray/pin", {"id": "engines", "on": True}],
    ]
    # the Pin and Mute answers redraw the page: no second GET of the section (one on open, one after the scope save)
    assert len(gets) == 2, gets


# ---- the warning, Trace a reply, Compare two apps (test_xray_trace.py's page test) ----

WARN = "Claude Code read 64 pages in 15 minutes 2 days ago. Chats rarely need that many. If you didn't ask for it, narrow what it reads below, or remove the app under Connect."
SLOW = "() => new Promise((r) => setTimeout(() => r(%s), 500))"
SLOWER = "() => new Promise((r) => setTimeout(() => r(%s), 2500))"  # long enough for a busy check on a loaded machine
APP0 = "#xray-app-0"
TRACE_HITS = """(() => [...document.querySelectorAll('#xray-app-0 .xout .kr-row')].map((r) => [r.querySelector('.kr-label').textContent,
  [...r.querySelectorAll('.kr-detail .block')].map((s) => s.textContent), [...r.querySelectorAll('button')].map((b) => b.textContent),
  [...r.querySelectorAll('button')].map((b) => b.getAttribute('aria-label'))]))()"""


def notes_of(sel: str) -> str:
    return f"[...document.querySelectorAll('{sel} .xout > p')].map((p) => p.textContent)"


COLS = """(() => [...document.querySelectorAll('#xray-compare .xcol')].map((c) => [c.querySelector('h3').textContent, c.querySelector('.help').textContent,
  [...c.querySelectorAll('.kr-row')].map((r) => [r.querySelector('.kr-label').textContent.replace(/only .*$/, ''), [...r.querySelectorAll('.xtag')].map((t) => t.textContent)])]))()"""
SELECTS = "[...document.querySelectorAll('#xray-compare .st-select')].map((s) => [s.id, s.getAttribute('aria-label'), s.textContent])"
SHOW = "document.querySelector('#xray-compare .xline > .k-btn').disabled"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_trace_compare_and_warning_page(tmp_path, url):
    """The wide-read warning leads its app's board with Got it. Trace: its field, its keys (a plain Enter is a new line, Ctrl or Cmd
    + Enter runs and marks the button busy so a second run posts nothing), its hits with Mute and Retire. Compare: Show stays off
    until there is a prompt and two different apps, Enter runs it, the columns tell what each got, what only one got and what its
    rule withholds. Got it hides the warning and leaves the trace and the compare results where they are."""
    init = setup(
        VIEW,
        fnstub("/api/xray/trace", SLOWER % json.dumps(TRACED)),
        fnstub("/api/xray/compare", SLOWER % json.dumps(COMPARED)),
        stub("/api/xray/ack", ACKED),
        stub("/api/review/retire", {"count": 0}),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(
                "(() => { const r = document.querySelector('#xray-app-0 .kr-row'); return [r.querySelector('.kr-label').textContent, [...r.querySelectorAll('button')].map((b) => b.textContent), r.querySelector('button').getAttribute('aria-label'), !!r.querySelector('.k-state svg')]; })()"
            ),
            ev(
                "[...document.querySelectorAll('#xray-app-1 .kr-row')].length"
            ),  # no warning on the other app
            ev(
                "(() => { const a = document.querySelector('#xray-trace-0'); return [a.tagName, a.rows, a.maxLength, document.querySelector('label[for=xray-trace-0]').textContent, document.querySelector('label[for=xray-dry-0]').textContent]; })()"
            ),
            ev(
                "document.querySelector('#xray-trace-0').closest('.xfield').querySelector('button').disabled"
            ),
            typ("#xray-trace-0", "   "),
            ev(
                "document.querySelector('#xray-trace-0').closest('.xfield').querySelector('button').disabled"
            ),
            typ("#xray-trace-0", "You use Pipenv."),
            ev(
                "document.querySelector('#xray-trace-0').closest('.xfield').querySelector('button').disabled"
            ),
            enter(),
            wait(150),
            ev("window.__posts.length"),  # a plain Enter is a new line
            enter(True),
            wait(100),
            ev(
                "(() => { const f = document.querySelector('#xray-trace-0').closest('.xfield'); return [f.querySelector('button').getAttribute('aria-busy'), getComputedStyle(f, '::after').content]; })()"
            ),
            enter(True),
            click("#xray-trace-0 + .k-btn"),
            until("!!document.querySelector('#xray-app-0 .xout')"),
            ev(
                "(() => { const f = document.querySelector('#xray-trace-0').closest('.xfield'); return [f.querySelector('button').getAttribute('aria-busy'), getComputedStyle(f, '::after').content, window.__posts.length]; })()"
            ),
            ev(notes_of("#xray-app-0")),
            ev(TRACE_HITS),
            press("#xray-app-0 .xout", "Retire"),
            until("(" + TOASTS + ").includes('Retired. AI apps no longer get this line.')"),
            ev("[document.querySelector('#xray-trace-0').value, " + notes_of("#xray-app-0") + "]"),
            # no match, on the other app's own trace
            ev("window.__stub['/api/xray/trace'] = {calls: 1, hits: []}; 0"),
            typ("#xray-trace-1", "Something new."),
            click("#xray-trace-1 + .k-btn"),
            until("!!document.querySelector('#xray-app-1 .xout')"),
            ev("[...document.querySelectorAll('#xray-app-1 .xout p')].map((p) => p.textContent)"),
            # Compare two apps
            ev(SELECTS),
            ev(
                "[...document.querySelectorAll('#xray-compare label')].map((l) => [l.textContent, l.htmlFor])"
            ),
            ev("[...document.querySelectorAll('#xray-compare > p')].map((p) => p.textContent)"),
            ev(SHOW),
            typ("#xray-cmp-prompt", "car motor"),
            ev(SHOW),
            click("#xray-cmp-b"),
            until("!!document.querySelector('.st-popup[data-open] .st-item')"),
            click(".st-item:nth-child(1)"),
            wait(250),
            ev(SHOW),
            ev(SELECTS),  # the same app twice
            click("#xray-cmp-b"),
            until("!!document.querySelector('.st-popup[data-open] .st-item')"),
            click(".st-item:nth-child(2)"),
            wait(250),
            ev(SHOW),
            click("#xray-cmp-prompt"),
            enter(),
            wait(100),
            ev("document.querySelector('#xray-compare .xline > .k-btn').getAttribute('aria-busy')"),
            enter(),
            click("#xray-compare .xline > .k-btn"),
            until("!!document.querySelector('#xray-compare .xcol')"),
            ev("document.querySelector('#xray-compare .xline > .k-btn').getAttribute('aria-busy')"),
            ev(COLS),
            ev("document.querySelectorAll('#xray-compare h3').length"),
            # Got it: the warning goes, the results stay
            click("#xray-app-0 .kr-row .k-btn"),
            until("(" + TOASTS + ").includes('Hidden until it reads that widely again.')"),
            wait(200),
            ev(
                "[document.querySelector('#xray-app-0 .kr-row .kr-label').textContent, document.querySelectorAll('#xray-compare .xcol').length, document.querySelectorAll('#xray-app-0 .xout .kr-row').length]"
            ),
            ev(POSTS),
        ],
    )
    clean(out)
    (
        warn,
        other_rows,
        area,
        trace_off,
        _,
        blank_off,
        _,
        typed_off,
        plain_enter,
        busy,
        _,
        done,
        notes,
        hits,
        _,
        _,
        retired,
        _,
        _,
        _,
        none,
        selects,
        labels,
        cmp_note,
        show0,
        _,
        show1,
        _,
        show_same,
        same_sel,
        _,
        show_ok,
        busy_enter,
        _,
        busy_done,
        cols,
        h3s,
        _,
        acked,
        posts,
    ) = out["v"]
    assert warn == [WARN, ["Got it"], "Got it: Claude Code read 64 pages", True]
    assert other_rows == 0
    assert area == [
        "TEXTAREA",
        4,
        4000,
        "Paste a reply from Claude Code that surprised you",
        "What would Claude Code get for this prompt?",
    ]
    assert (trace_off, blank_off, typed_off) == (True, True, False) and plain_enter == 0
    assert busy == ["true", '""'] and done == [
        None,
        "none",
        1,
    ]  # the busy mark and the sweeping line, once; one POST for two runs
    matched = "Matched against what Keepfold gave Claude Code in its last 3 calls. The reply was not saved."
    when = "served by {}, 3 hours ago"
    assert notes == [matched]
    assert hits == [
        [
            "Uses Pipenv for every project.",
            [when.format("keepfold_prime"), "Shared words: pipenv"],
            ["Mute", "Retire"],
            ["Mute: Uses Pipenv for every project.", "Retire: Uses Pipenv for every project."],
        ],
        [
            "<b>Engines</b>",
            [when.format("keepfold_find"), "Shared words: python, setup"],
            ["Mute"],
            ["Mute: <b>Engines</b>"],
        ],
        ["a private page", [when.format("keepfold_read")], [], []],
        ["Profile", [when.format("keepfold_prime"), "Shared words: python"], [], []],
    ]
    assert retired == ["You use Pipenv.", [matched]]
    assert none == [
        "Matched against what Keepfold gave mystery-app in its last 1 call. The reply was not saved.",
        "None of what Keepfold gave mystery-app recently matches this reply. The reply may come from the app's own memory or the model itself.",
    ]
    assert selects == [
        ["xray-cmp-a", "First app", "Claude Code"],
        ["xray-cmp-b", "Second app", "mystery-app"],
    ]
    assert labels == [["Prompt", "xray-cmp-prompt"]] and cmp_note == [
        "Dry run: nothing was sent or logged."
    ]
    assert (show0, show1, show_same, show_ok) == (True, False, True, False)
    assert same_sel[1][2] == "Claude Code"
    assert busy_enter == "true" and busy_done is None
    assert cols == [
        [
            "Claude Code",
            "640 characters",
            [["Weekend motor racing fan.", ["only Claude Code"]], ["<b>Engines</b>", []]],
        ],
        [
            "mystery-app",
            "210 characters",
            [
                ["<b>Engines</b>", []],
                ["Profile", []],
                ["Not given: coding", []],
                ["Not given: personal", []],
            ],
        ],
    ]
    assert h3s == 2
    assert (
        acked == ["<b>Engines</b>", 2, 3]
    )  # the first row is now the served-most-often one; both compare columns and the trace hits stay
    assert posts == [
        ["/api/xray/trace", {"client": "claude-code", "text": "You use Pipenv."}],
        ["/api/review/retire", {"id": "c-abcde"}],
        ["/api/xray/trace", {"client": "mystery-app", "text": "Something new."}],
        ["/api/xray/compare", {"prompt": "car motor", "a": "claude-code", "b": "mystery-app"}],
        ["/api/xray/ack", {"client": "claude-code", "end": DAYS2}],
    ]


# ---- each call is a folding row; what a redraw, a visit elsewhere and a reload keep ----

CALLS = """(() => [...document.querySelectorAll('#xray-app-0 .xcall')].map((c) => { const t = c.querySelector('.xcall-trigger');
  return [t.textContent, t.getAttribute('aria-expanded'), t.hasAttribute('data-panel-open'), getComputedStyle(t.querySelector('.xcall-chev')).transform,
    [...c.querySelectorAll('.kr-row')].map((r) => [r.querySelector('.kr-label').textContent, r.querySelector('.kr-val').textContent, (r.querySelector('.kr-detail') || {}).textContent || null,
      [...r.querySelectorAll('button')].map((b) => [b.textContent, b.getAttribute('aria-label'), b.getAttribute('aria-pressed')])]),
    [...c.querySelectorAll('.pad')].map((p) => p.textContent)]; }))()"""
TRIG = "#xray-app-0 .xcall:nth-of-type(%d) .xcall-trigger"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_call_is_a_folding_row_whose_open_state_is_kept(tmp_path, url):
    """The summary line gives the tool, when, how many characters, how many served and cut for space; the chevron turns when it opens;
    its rows carry Pin and Mute buttons whose word says the state (no aria-pressed: the label already flips). The open call stays open through a Pin (the page redraws), a reload and a visit to
    another section; a dry run, a trace and the compare form keep their text and their results the same way."""
    init = setup(
        VIEW,
        stub("/api/xray/pin", PINNED_VIEW),
        stub("/api/xray/dryrun", DRY),
        stub("/api/xray/trace", TRACED),
        stub("/api/xray/compare", COMPARED),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(CALLS),
            click(".xcall-trigger"),
            until("!!document.querySelector('#xray-app-0 .xcall .kr-row')"),
            wait(400),
            ev(CALLS),
            # a dry run, a trace and a compare, then a Pin redraws the page
            typ("#xray-dry-0", "car motor"),
            click("#xray-dry-0 + .k-btn"),
            until("!!document.querySelector('#xray-app-0 .xfield + .xout')"),
            typ("#xray-trace-0", "You use Pipenv."),
            click("#xray-trace-0 + .k-btn"),
            until("document.querySelectorAll('#xray-app-0 .xout').length === 2"),
            typ("#xray-cmp-prompt", "motors"),
            click("#xray-compare .xline > .k-btn"),
            until("!!document.querySelector('#xray-compare .xcol')"),
            ev("document.querySelector('#xray-app-0 .xcall .kr-row button').click(); 0"),
            until("(" + TOASTS + ").some((t) => t.startsWith('Pinned.'))"),
            wait(150),
            ev(CALLS + "[0].slice(0, 3)"),
            ev(
                "[document.querySelector('#xray-dry-0').value, document.querySelector('#xray-trace-0').value, document.querySelector('#xray-cmp-prompt').value, document.querySelectorAll('#s-xray .xout').length, document.querySelectorAll('#xray-compare .xcol').length]"
            ),
            # another section and back: the rail's link, a real visit
            ev("location.hash = '#status'; 0"),
            until(
                "!!document.querySelector('#s-status') && !document.querySelector('#xray-pinned')"
            ),
            wait(200),
            ev("location.hash = '#xray'; 0"),
            until(READY_X, 6000),
            wait(200),
            ev(CALLS + "[0].slice(0, 3)"),
            ev(
                "[document.querySelector('#xray-dry-0').value, document.querySelector('#xray-trace-0').value, document.querySelector('#xray-cmp-prompt').value, document.querySelectorAll('#s-xray .xout').length, document.querySelectorAll('#xray-compare .xcol').length]"
            ),
            # close it again with the keyboard
            ev("document.querySelector('#xray-app-0 .xcall-trigger').focus(); 0"),
            key("Enter", "Enter", 13),
            wait(150),
            ev(
                "document.querySelector('#xray-app-0 .xcall-trigger').getAttribute('aria-expanded')"
            ),
            key(" ", "Space", 32),
            wait(150),
            ev(
                "document.querySelector('#xray-app-0 .xcall-trigger').getAttribute('aria-expanded')"
            ),
        ],
    )
    clean(out)
    shut, _, opened, *_, redrawn, fields, _, _, _, _, back, fields2, _, k_first, k_space = out["v"]
    summary = "keepfold_prime, 3 hours ago, 900 characters, 1 served, 1 cut for space"
    assert [c[0] for c in shut] == [
        summary,
        "keepfold_context, 3 hours ago, 0 characters, 0 served",
    ]
    assert [c[1:4] for c in shut] == [["false", False, "none"]] * 2 and [c[4] for c in shut] == [
        [],
        [],
    ]  # closed: no rows drawn
    first = opened[0]
    assert first[1:4] == [
        "true",
        True,
        "matrix(0, 1, -1, 0, 0, 0)",
    ]  # the chevron turned a quarter turn
    assert first[4] == [
        [
            "<b>Engines</b>",
            "Related pages",
            None,
            [["Pin", "Pin: <b>Engines</b>", None], ["Mute", "Mute: <b>Engines</b>", None]],
        ],
        ["Profile", "Profile", "cut for space", []],
    ]  # a me/ page has no Pin or Mute; a cut item says so
    assert redrawn == [summary, "true", True]  # a Pin redrew the page and the call stayed open
    assert fields == [
        "car motor",
        "You use Pipenv.",
        "motors",
        2,
        2,
    ]  # dry run, trace, compare: text and results
    assert back == redrawn and fields2 == fields  # and again after a visit to Status
    assert (
        k_first == "true" and k_space == "false"
    )  # Enter does not reach a button in this driver; Space (a real button's key) closes it


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(("tz", "hour"), TIMEZONES)
def test_the_wide_read_warning_names_the_local_day_far_from_utc_and_yesterday_by_local_time(
    tmp_path, url, tz, hour
):
    """(test_app_js.py::test_an_old_date_is_the_local_day_far_from_utc): the warning's day is the local one under America/Los_Angeles and
    Pacific/Auckland, not the UTC one; a read from local yesterday says "yesterday"."""
    patch = (
        "window.__stub['/api/xray'].clients[0].wide.end = window.__days.old; "
        "window.__stub['/api/xray'].clients[1].wide = {n: 5, day: 'x', end: window.__days.yday}; 0"
    )
    out = page(
        tmp_path,
        url,
        setup(VIEW) + [days_init(tz, hour), patch],
        [
            ev("window.__days"),
            ev(
                "[...document.querySelectorAll('#s-xray .k-state')].map((s) => s.textContent).filter((t) => t.includes('pages in 15 minutes'))"
            ),
        ],
        timezone=tz,
    )
    clean(out)
    d, warns = out["v"]
    old = datetime.strptime(d["localOld"], "%Y-%m-%d")  # past a week: "10 Dec"
    said = f"{old.day} {old:%b}" + ("" if old.year == datetime.now().year else f" {old.year}")
    assert d["zone"] == tz and d["localOld"] != d["utcOld"]
    assert [w[: w.index(" Chats rarely")] for w in warns] == [
        f"Claude Code read 64 pages in 15 minutes on {said}.",
        "mystery-app read 5 pages in 15 minutes yesterday.",
    ]


# ---- empty states and the plainest cases ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_empty_states_keep_todays_sentences(tmp_path, url):
    """No calls yet; Nothing pinned or muted; an empty dry run and trace say so; a call that served nothing says so; the Compare
    board shows only with two apps."""
    out = page(
        tmp_path,
        url,
        setup(EMPTY_VIEW),
        [
            ev(BOARDS),
            ev("[...document.querySelectorAll('#s-xray .st-panel p')].map((p) => p.textContent)"),
            ev("document.querySelector('#xray-pinned .st-note').textContent"),
        ],
    )
    clean(out)
    assert out["v"] == [
        ["Pinned and muted", "No calls yet"],
        [
            "Nothing pinned or muted. Pin or mute a page or line from a call below.",
            "When an AI app asks Keepfold about you, each call shows here. Connect one to see the first.",
        ],
        "0",
    ]
    empty = {"served": [], "trimmed": [], "chars": 0}
    init = setup(
        ONE, stub("/api/xray/dryrun", empty), stub("/api/xray/trace", {"calls": 1, "hits": []})
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(BOARDS),
            typ("#xray-dry-0", "x"),
            click("#xray-dry-0 + .k-btn"),
            until("!!document.querySelector('#xray-app-0 .xout')"),
            typ("#xray-trace-0", "y"),
            click("#xray-trace-0 + .k-btn"),
            until("document.querySelectorAll('#xray-app-0 .xout').length === 2"),
            ev(
                "[...document.querySelectorAll('#xray-app-0 .xout')].map((o) => [...o.querySelectorAll('p')].map((p) => p.textContent))"
            ),
            ev("document.querySelectorAll('#xray-app-0 .xcall-trigger')[1].click(); 0"),
            wait(100),
            ev(
                "document.querySelectorAll('#xray-app-0 .xcall')[1].querySelector('.pad').textContent"
            ),
        ],
    )
    clean(out)
    assert out["v"][0] == ["Pinned and muted", "Claude Code"]  # one app: no Compare
    assert out["v"][-3] == [
        ["Dry run: 0 characters. Nothing was sent or logged.", "Nothing would be served."],
        [
            "Matched against what Keepfold gave Claude Code in its last 1 call. The reply was not saved.",
            "None of what Keepfold gave Claude Code recently matches this reply. The reply may come from the app's own memory or the model itself.",
        ],
    ]
    assert out["v"][-1] == "Nothing was served."


# ---- an app with no name, the chips' tooltips, the rule limit ----

TIP = "[...document.querySelectorAll('.tip')].map((t) => t.textContent)"
LONG = "Keepfold keeps at most 1 rules. Remove one under Connect, Agent profiles, then try again."


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_an_app_with_no_name_the_chip_tooltips_and_the_rule_limit(tmp_path, url):
    """An app that sends no name gets the "Any other app" rules: all its chips are aria-disabled, described and reachable by keyboard
    with a tooltip on focus (and on hover); it can still be picked in Compare, and posts its empty name. Everything's chip saves the
    rule; a new rule past the limit says so and posts nothing."""
    init = setup(
        FULL, stub("/api/profiles", {"profiles": PROFILES}), stub("/api/xray/compare", COMPARED)
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(CHIPS % 2),
            ev(
                "(() => { const c = document.querySelector('#xray-app-2 .k-chip'); c.focus(); return [document.activeElement === c, c.tabIndex]; })()"
            ),
            until("!!document.querySelector('.tip')"),
            ev(TIP),
            key("Escape", "Escape", 27),
            until_skip("!document.querySelector('.tip')", 3000),
            ev(TIP),  # dismissable with Escape (WCAG 1.4.13)
            # focus() on the chip that already has focus opens nothing: leave it first
            ev(
                "document.activeElement.blur(); document.querySelector('#xray-app-2 .k-chip').focus(); 0"
            ),
            until("!!document.querySelector('.tip')"),
            key("Tab", "Tab", 9),
            wait(300),
            ev(
                "[document.activeElement.textContent, " + TIP + "]"
            ),  # moving on hands it to the next chip
            {"op": "move", "sel": "#xray-app-0 .k-chip[aria-disabled=true]"},
            until("!!document.querySelector('.tip')", 3000),
            ev(TIP),
            {"op": "moveaway"},
            wait(300),
            # Compare: the unnamed app is a choice like any other
            click("#xray-cmp-b"),
            until("!!document.querySelector('.st-popup[data-open] .st-item')"),
            ev("[...document.querySelectorAll('.st-item')].map((i) => i.textContent)"),
            click(".st-item:nth-child(3)"),
            wait(250),
            typ("#xray-cmp-prompt", "motors"),
            click("#xray-compare .xline > .k-btn"),
            until("!!document.querySelector('#xray-compare .xcol')"),
            ev("document.querySelectorAll('#xray-compare h3')[1].textContent"),
            # Everything's chip (the rule the app matched) saves that rule
            ev(
                "document.querySelector('#xray-app-0 .k-chip[aria-disabled=false], #xray-app-0 .k-chip:not([aria-disabled])').click(); 0"
            ),
            until("(" + TOASTS + ").some((t) => t.startsWith('Saved.'))"),
            ev(TOASTS),
            ev(POSTS),
        ],
    )
    clean(out)
    (
        chips,
        focus,
        _,
        tip,
        after_esc,
        _,
        _,
        after_tab,
        _,
        hover,
        _,
        items,
        _,
        _,
        name_b,
        _,
        _,
        toasts,
        posts,
    ) = out["v"]
    why = "Change “Any other app” under Connect, Agent profiles"
    assert chips == [
        ["Everything except private", "false", "true", None, why],
        ["core", "true", "true", None, why],
        ["coding", "false", "true", None, why],
        ["personal", "false", "true", None, why],
    ]
    assert (
        focus == [True, 0]
        and tip == [why]
        and after_esc == []
        and after_tab == ["core", [why]]
        and hover == ["Turn off Everything first"]
    )
    assert items == ["Claude Code", "mystery-app", "unknown"]
    assert name_b == "unknown"
    assert toasts[-1] == "Saved. Claude Code reads: nothing."
    assert posts[0] == ["/api/xray/compare", {"prompt": "motors", "a": "claude-code", "b": ""}]
    assert posts[1] == [
        "/api/profiles",
        {"profiles": [{"match": "claude", "scopes": []}], "unknown": ["core"]},
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_new_rule_past_the_limit_is_refused_with_a_toast_and_nothing_is_posted(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup({**FULL, "profiles_max": 1}, stub("/api/profiles", {"profiles": PROFILES})),
        [
            ev("document.querySelector('#xray-app-1 .k-chip[aria-pressed=false]').click(); 0"),
            until("(" + TOASTS + ").length > 0"),
            ev(TOASTS),
            ev(POSTS),
            ev(
                "document.querySelector('#xray-app-1 .k-chip[aria-pressed=false]').getAttribute('aria-pressed')"
            ),
        ],
    )
    clean(out)
    assert out["v"][-3:] == [[LONG], [], "false"]


# ---- layout: the chips, the field and its button, the two compare columns ----

GEOM = """(() => { const r = (s) => { const e = document.querySelector(s); const b = e.getBoundingClientRect(); return [Math.round(b.left), Math.round(b.top), Math.round(b.width), Math.round(b.height)]; };
  const dry = document.querySelector('#xray-dry-0'); const btn = dry.parentElement.querySelector('.k-btn');
  const cols = [...document.querySelectorAll('#xray-compare .xcol')].map((c) => { const b = c.getBoundingClientRect(); return [Math.round(b.left), Math.round(b.top), Math.round(b.width)]; });
  const chip = document.querySelector('#xray-app-1 .k-chip[aria-pressed=true]'), off = document.querySelector('#xray-app-1 .k-chip[aria-pressed=false]'), lock = document.querySelector('#xray-app-0 .k-chip[aria-disabled=true]');
  const cs = (e) => getComputedStyle(e);
  return { cols, hscroll: document.documentElement.scrollWidth > document.documentElement.clientWidth, field: [Math.round(dry.getBoundingClientRect().top), Math.round(btn.getBoundingClientRect().top), Math.round(dry.getBoundingClientRect().bottom)],
    chip: [Math.round(chip.getBoundingClientRect().height), cs(chip).borderRadius, cs(chip).backgroundColor, cs(chip).color, cs(off).backgroundColor, cs(lock).borderStyle, cs(lock).color, cs(chip).borderStyle],
    ink: cs(document.documentElement).getPropertyValue('--color-ink').trim(), soft: cs(document.documentElement).getPropertyValue('--color-ink-soft').trim() }; })()"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_chips_fields_and_compare_columns_lay_out_as_the_spec_says(tmp_path, url):
    """Chips are fully round and 32 px tall; pressed is an ink fill, a locked one a dashed edge in the soft ink. A field and its
    button share a line from 600 px and stack below it. The compare columns sit side by side from 720 px and stack below, at the same
    width, with no sideways scroll at 320."""
    init = setup(VIEW, stub("/api/xray/compare", COMPARED))
    steps = [
        typ("#xray-cmp-prompt", "motors"),
        click("#xray-compare .xline > .k-btn"),
        until("!!document.querySelector('#xray-compare .xcol')"),
        wait(400),
    ]
    for w in (1440, 720, 719, 599, 320):
        steps += [{"op": "viewport", "w": w, "h": 900}, wait(300), ev(GEOM)]
    out = page(tmp_path, url, init, steps)
    clean(out)
    g1440, g720, g719, g599, g320 = out["v"][-5:]
    assert (
        len(g1440["cols"]) == 2
        and g1440["cols"][0][1] == g1440["cols"][1][1]
        and g1440["cols"][0][2] == g1440["cols"][1][2]
    )
    assert g720["cols"][0][1] == g720["cols"][1][1]  # two columns from 720
    for g in (g719, g599, g320):
        assert (
            g["cols"][1][1] > g["cols"][0][1] and g["cols"][0][2] == g["cols"][1][2]
        )  # stacked, one width
    assert (
        g1440["field"][0] == g1440["field"][1] or abs(g1440["field"][0] - g1440["field"][1]) < 8
    )  # one line
    assert (
        g720["field"][1] <= g720["field"][2]
        and g599["field"][1] > g599["field"][2] - 4
        and g320["field"][1] > g320["field"][2] - 4
    )  # stacked under 600
    assert g320["hscroll"] is False and g599["hscroll"] is False
    chip = g1440["chip"]
    assert (
        chip[0] == 40 and float(chip[1][:-2]) >= 16
    )  # 40 px tall (the hit-area minimum), fully round
    assert chip[2] != chip[4]  # pressed and not pressed differ by fill
    assert chip[5] == "dashed" and chip[7] == "none"


# ---- motion: the result unfolds; under reduced motion nothing animates ----

ANIMS = "document.getAnimations().map((a) => a.animationName || a.transitionProperty || a.constructor.name)"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_result_unfolds_and_under_reduced_motion_no_animation_runs_after_any_action(
    tmp_path, url
):
    init = setup(
        VIEW,
        fnstub("/api/xray/dryrun", SLOW % json.dumps(DRY)),
        stub("/api/xray/pin", PINNED_VIEW),
        stub("/api/xray/trace", TRACED),
        stub("/api/xray/compare", COMPARED),
    )
    steps = [
        typ("#xray-dry-0", "car motor"),
        click("#xray-dry-0 + .k-btn"),
        wait(80),
        ev(ANIMS),
        until("!!document.querySelector('#xray-app-0 .xout')"),
        ev("getComputedStyle(document.querySelector('#xray-app-0 .xout')).animationName"),
        ev("getComputedStyle(document.querySelector('#xray-app-0 .xout')).transformOrigin"),
    ]
    out = page(tmp_path, url, init, steps)
    clean(out)
    busy, name, origin = out["v"][-4], out["v"][-2], out["v"][-1]
    assert "xsweep" in busy  # the line sweeps under the field while it is busy
    assert (
        name == "unfold" and origin.split()[1] == "0px"
    )  # the sheet unfolds from its top edge (the live animation is a 220 ms blink: read the style)
    none = ev(ANIMS)
    steps = [
        typ("#xray-dry-0", "car motor"),
        click("#xray-dry-0 + .k-btn"),
        until("!!document.querySelector('#xray-app-0 .xout')"),
        wait(400),
        none,  # the result
        typ("#xray-trace-0", "pipenv"),
        click("#xray-trace-0 + .k-btn"),
        wait(800),
        none,
        typ("#xray-cmp-prompt", "motors"),
        click("#xray-compare .xline > .k-btn"),
        wait(800),
        none,
        click(".xcall-trigger"),
        wait(400),
        none,
        click("#xray-cmp-b"),
        until("!!document.querySelector('.st-popup[data-open] .st-item')"),
        wait(300),
        none,
        key("Escape", "Escape", 27),
        wait(300),
        none,
        ev("document.querySelector('#xray-app-0 .xcall .kr-row button').click(); 0"),
        wait(500),
        none,
        {"op": "move", "sel": "#xray-app-0 .k-chip[aria-disabled=true]"},
        wait(900),
        none,
        {"op": "moveaway"},
        wait(300),
        none,
    ]
    out = page(tmp_path, url, init, steps, reduced=True)
    clean(out)
    lists = [v for v in out["v"] if isinstance(v, list)]
    assert lists and all(v == [] for v in lists), lists


# ---- accessibility: every state through the harness, then each open thing through axe in light and dark ----

LONGTEXT = "x" * 90 + "/" + "y" * 60
BIG = {
    **CLAUDE,
    "often": [
        {**ENGINES, "title": LONGTEXT, "count": 1},
        {**LINE, "title": "A very long line about you " * 8, "count": 2},
    ],
    "calls": [
        {**CALL, "served": [{"block": "related", "items": [{**ENGINES, "title": LONGTEXT}]}]}
    ],
}
STATES = {
    "everything": (FULL, {}),
    "no-calls": (EMPTY_VIEW, {}),
    "nothing-pinned": ({**VIEW, "muted": []}, {}),
    "one-app": (ONE, {}),
    "long-text": ({**VIEW, "clients": [BIG, MYSTERY]}, {}),
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(STATES))
def test_every_xray_state_passes_the_accessibility_harness(tmp_path, url, state):
    p, extra = STATES[state]
    report = check_a11y(url + "#xray", tmp_path, ready_js=READY_X, init=setup(p, **extra))
    assert report["problems"] == [], report["problems"]


AXE_RUN = "axe.run(document, {resultTypes: ['violations']}).then((x) => x.violations.filter((v) => ['serious', 'critical'].includes(v.impact)).map((v) => v.id + ' ' + v.nodes.map((n) => n.target.join(' ')).join(';')))"
DARK = {
    "op": "media",
    "features": [
        {"name": "prefers-color-scheme", "value": "dark"},
        {"name": "prefers-reduced-motion", "value": "no-preference"},
    ],
}
LIGHT = {
    "op": "media",
    "features": [
        {"name": "prefers-color-scheme", "value": "light"},
        {"name": "prefers-reduced-motion", "value": "no-preference"},
    ],
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_open_states_pass_axe_in_light_and_dark(tmp_path, url):
    """Each thing that opens or appears on the page: an open call, a busy field, the dry run's, the trace's and the compare's results,
    a chip's tooltip, the compare select's list."""
    init = setup(
        FULL,
        fnstub("/api/xray/dryrun", SLOW % json.dumps(DRY)),
        stub("/api/xray/trace", TRACED),
        stub("/api/xray/compare", COMPARED),
    )
    steps = [ev(AXE.read_text(encoding="utf-8")) | {"skip": True}]
    for _name, open_steps, close_steps in [
        ("open call", [click("#xray-app-0 .xcall-trigger"), wait(300)], []),
        (
            "busy field",
            [typ("#xray-dry-0", "car motor"), click("#xray-dry-0 + .k-btn"), wait(120)],
            [wait(700)],
        ),
        ("dry run result", [], []),
        (
            "trace result",
            [
                typ("#xray-trace-0", "pipenv"),
                click("#xray-trace-0 + .k-btn"),
                until("document.querySelectorAll('#xray-app-0 .xout').length === 2"),
                wait(300),
            ],
            [],
        ),
        (
            "compare result",
            [
                typ("#xray-cmp-prompt", "motors"),
                click("#xray-compare .xline > .k-btn"),
                until("!!document.querySelector('#xray-compare .xcol')"),
                wait(300),
            ],
            [],
        ),
        (
            "chip tooltip",
            [
                # hover: after earlier clicks a script focus() is not focus-visible, and a tooltip opens on that only
                {"op": "move", "sel": "#xray-app-0 .k-chip[aria-disabled=true]"},
                until("!!document.querySelector('.tip')"),
            ],
            [{"op": "moveaway"}, until_skip("!document.querySelector('.tip')"), wait(200)],
        ),
        (
            "select list",
            [
                click("#xray-cmp-a"),
                until("!!document.querySelector('.st-popup[data-open] .st-item')"),
                wait(300),
            ],
            [key("Escape", "Escape", 27), wait(300)],
        ),
    ]:
        for scheme, mode in (("light", LIGHT), ("dark", DARK)):
            if scheme == "light":
                steps += open_steps
            steps += [mode, wait(150), ev(AXE_RUN)]
        steps += [LIGHT] + close_steps
    out = page(tmp_path, url, init, steps)
    clean(out)
    found = [v for v in out["v"] if isinstance(v, list)]
    assert len(found) == 14 and all(v == [] for v in found), found


# ---- the source: text only, one fetch path, the plainest kit ----


def test_the_xray_sources_have_no_html_sinks_no_second_fetch_and_no_middle_dots():
    for f in (SRC / "screens" / "xray.tsx", SRC / "xray.css", SRC / "ago.ts"):
        t = f.read_text(encoding="utf-8")
        for bad in (
            "innerHTML",
            "dangerouslySetInnerHTML",
            "eval(",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "fetch(",
            "<style",
            "N/A",
            'style="',
            "transition: none",
        ):
            assert bad not in t, (f.name, bad)
        for ch in ("·", "→", "↻", "◐", "•"):
            assert ch not in t, (f.name, repr(ch))
    t = (SRC / "screens" / "xray.tsx").read_text(encoding="utf-8")
    assert (
        "api(" not in t and "post(" in t and "loadSection('xray')" in t
    )  # the one lifecycle and the shared post
    assert "toast(" not in t.replace("toast.ok(", "").replace(
        "toast.error(", ""
    )  # the shell's toast only
    assert (
        "import { Row as KRow, State } from '../kit'" in t and "<SettingsRow" not in t
    )  # the kit's Row through one small adapter, not a second row component
    assert (
        re.search(r"^import .* from '../kit';$", t, re.MULTILINE)
        and "Collapsible" in t
        and "Select" in t
        and "Tooltip" in t
    )  # Base UI parts
    css = (SRC / "xray.css").read_text(encoding="utf-8")
    assert "#" not in re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL).replace(
        '[id^="xray-"]', ""
    )  # tokens only, no hex
    assert "!important" not in css and "prefers-reduced-motion" in css


# ---- screenshots: KEEPFOLD_SHOTS=<folder> (default D:/tmp/pt/w3btold-shots), light and dark at 1440 and 320 px ----

SHOT_STATES = {
    "everything": (FULL, [wait(300)]),
    "results": (
        FULL,
        [
            click("#xray-app-0 .xcall-trigger"),
            typ("#xray-dry-0", "car motor"),
            click("#xray-dry-0 + .k-btn"),
            until("!!document.querySelector('#xray-app-0 .xout')"),
            typ("#xray-trace-0", "You use Pipenv."),
            click("#xray-trace-0 + .k-btn"),
            until("document.querySelectorAll('#xray-app-0 .xout').length === 2"),
            typ("#xray-cmp-prompt", "car motor"),
            click("#xray-compare .xline > .k-btn"),
            until("!!document.querySelector('#xray-compare .xcol')"),
            wait(500),
        ],
    ),
    "empty": (EMPTY_VIEW, [wait(300)]),
    "one-app": (ONE, [wait(300)]),
}


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(SHOT_STATES))
def test_screenshots_of_the_xray_states(tmp_path, url, state):
    SHOTS.mkdir(parents=True, exist_ok=True)
    p, pre = SHOT_STATES[state]
    init = setup(
        p,
        stub("/api/xray/dryrun", DRY),
        stub("/api/xray/trace", TRACED),
        stub("/api/xray/compare", COMPARED),
    )
    steps = list(pre)
    for scheme in ("light", "dark"):
        for w, h in ((1440, 2400), (320, 5200)):
            steps += [
                {"op": "media", "features": [{"name": "prefers-color-scheme", "value": scheme}]},
                {"op": "viewport", "w": w, "h": h},
                wait(400),
                {"op": "shot", "path": str(SHOTS / f"xray-{state}-{scheme}-{w}.png")},
            ]
    out = page(tmp_path, url, init, steps)
    clean(out)
