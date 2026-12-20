# ruff: noqa: E501, F811
"""The dashboard's You and Timeline tabs in the React build (web/src/dash/you,
web/src/dash/timeline, scale.ts): the Mind Mirror (timeline lanes and a list), the guess chip, the knows
bars, About you beside Profile, Patterns, the heat grid (an HTML role=grid), the day list and the Months,
live (the page at /, under the app's CSP) and as a snapshot (a file under the hash-only CSP), in
a real headless Chrome or Edge driven by tests/shell_driver.cjs. They port the old dashboard's tests
(test_dashboard_js.py :547 :587 :750 :887). Skipped without node 22+ or a Chromium browser. The app's
answers are stubbed in the page (window.__stub), so nothing real runs."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from a11y_harness import check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_dash import STUB, E, _now_iso, _snap, clean, home_data, run, serve, url  # noqa: F401  (url is a fixture)
from test_web_shell import click, key, until, wait
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src" / "dash"
WEB = ROOT / "src" / "keepfold" / "assets" / "web"
TODAY = "2026-12-12"
HOSTILE = "<img src=x onerror=alert(1)> [[notes/limits]] <script>alert(2)</script>"


# ---- a home with a you and a timeline in it ----


def pg(id, title, kind="note", **kw):
    return {
        "id": id,
        "title": title,
        "kind": kind,
        "cluster": kw.pop("cluster", "c1"),
        "summary": kw.pop("summary", None),
        "body": kw.pop("body", ""),
        "tags": kw.pop("tags", []),
        "props": {},
        "links": [],
        **kw,
    }


def chain(i, page="profile", status="live"):
    """A line replaced on 4 Nov 2026 by a current one (the last one retired when status is retired)."""
    return {
        "kind": "line",
        "page": page,
        "versions": [
            {
                "id": f"a{i}",
                "page": page,
                "text": f"Old line {i}",
                "from": "2026-06-01",
                "until": "2026-11-04",
                "open_start": False,
                "status": "past",
            },
            {
                "id": f"b{i}",
                "page": page,
                "text": f"New line {i}",
                "from": "2026-11-04",
                "until": None if status == "live" else "2026-12-01",
                "open_start": False,
                "status": status,
            },
        ],
    }


DATED = (
    [
        pg(
            f"chats/d{i}",
            f"Chat {i}",
            "note",
            source="Claude",
            date="2026-12-11",
            summary=f"Summary {i}",
        )
        for i in range(9)
    ]
    + [
        pg(
            f"chats/e{i}",
            f"Plan {i}",
            "note",
            source="Claude" if i < 2 else "Gemini" if i == 2 else None,
            date="2026-12-09",
        )
        for i in range(4)
    ]
    + [pg("chats/f", "One chat", "note", source="Perplexity", date="2026-12-10")]
    + [
        pg(f"chats/n{i}", f"Nov {i}", "journal" if i == 0 else "note", date="2026-11-03")
        for i in range(3)
    ]
    + [
        pg("2026-11-journal", "November journal", "journal", date="2026-11-30"),
        pg("youtube-2026-11", "YouTube November", "note", date="2026-11-30", source="YouTube"),
    ]
)
ME = [
    pg(
        "profile",
        "Profile page",
        "me",
        summary="Who I am",
        body="My name is **Asha**. See [[notes/limits]].",
    ),
    pg("me/habits", "Habits", "me", summary="How I work", body="I study at night."),
]
PAGES = [
    pg(
        "notes/limits",
        "Limits and continuity",
        "concept",
        summary="How a function behaves near a point.",
    ),
    pg("patterns/night", "Night owl", "note", tags=["patterns"], summary="You work late."),
    *ME,
    *DATED,
]
YOU = {
    "know": {
        "pages": [
            {"page": "profile", "tiers": {"confirmed": 3, "typed": 1, "agent": 2}, "live": 4},
            {"page": "me/habits", "tiers": {"exposed": 1}, "live": 1},
            {"page": "me/secret", "private": True},
        ],
        "total": {"tiers": {"confirmed": 3, "typed": 1, "agent": 2, "exposed": 1}},
    },
    "unconfirmed": [{"text": "I like mornings", "since": "2026-12-09"}, {"text": "I drink tea"}],
    "changes": [chain(i) for i in range(10)],
}


def data(**over) -> dict:
    d = home_data(
        pages=PAGES,
        you=YOU,
        day=TODAY,
        as_of="2026-12-12T14:05:00+05:30",
        edition="student",
        studies=True,
        clusters=[{"id": "c1", "title": "Maths"}],
        graph={"nodes": [{"id": p["id"], "title": p["title"]} for p in PAGES], "links": []},
        brain={"nodes": {"ids": ["notes/limits", "profile"]}},
    )
    return {**d, **over}


EMPTY = {"know": {"pages": [], "total": {"tiers": {}}}, "unconfirmed": [], "changes": []}


def app(home=None, extra="") -> list:
    return [STUB, serve(home if home is not None else data()) + extra]


YOU_TAB = [
    {"op": "eval", "js": "location.hash = '#you'; 1"},
    until(
        "!document.querySelector('#view-you').hidden && !!document.querySelector('#view-you .board')"
    ),
]
TL_TAB = [
    {"op": "eval", "js": "location.hash = '#timeline'; 1"},
    until(
        "!document.querySelector('#view-timeline').hidden && !!document.querySelector('#view-timeline .board, #view-timeline .dnote')"
    ),
]
ARROW = {
    k: key(k, k, vk)
    for k, vk in (
        ("ArrowLeft", 37),
        ("ArrowUp", 38),
        ("ArrowRight", 39),
        ("ArrowDown", 40),
        ("Home", 36),
        ("End", 35),
    )
}
ENTER, SPACE = key("Enter", "Enter", 13), key(" ", "Space", 32)
READER = "document.body.dataset.reader || null"
ACTIVE = "document.activeElement.getAttribute('aria-label') || document.activeElement.id || document.activeElement.tagName"
DAY = "document.activeElement.dataset.day || null"
BARS = "document.querySelectorAll('#view-you .mm-bar').length"
BUS = "window.__bus = []; for (const n of ['kf:brain-hover', 'kf:brain-show']) document.addEventListener(n, (e) => window.__bus.push([n.slice(9), e.detail])); 1"


def focus(sel: str) -> dict:
    return {"op": "eval", "js": f"document.querySelector({json.dumps(sel)}).focus(); 1"}


# ---- no browser: the scale and the bundle ----


def test_scale_puts_month_ticks_at_fixed_pixels_for_fixed_dates(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("needs node")
    probe = tmp_path / "probe.mjs"
    probe.write_text(
        f"""import {{ DAY, linear, monthTicks, floorMonth, monthsBetween, tickStep, utcDay }} from {json.dumps((SRC / "scale.ts").as_uri())};
const lo = floorMonth(utcDay('2026-01-15')), hi = utcDay('2026-04-01'), x = linear(lo, hi, 900);
console.log(JSON.stringify({{ lo: lo === Date.UTC(2026, 0, 1), ticks: monthTicks(lo, hi).map((t) => Math.round(x(t))), two: monthTicks(lo, hi, 2).map((t) => Math.round(x(t))),
  yearEnd: monthTicks(utcDay('2026-11-10'), utcDay('2027-02-01')).map((t) => new Date(t).toISOString().slice(0, 7)), mid: linear(0, 10, 100)(5), flat: linear(5, 5, 100)(5),
  months: monthsBetween(lo, floorMonth(hi)), step: [tickStep(900, 3), tickStep(300, 12), tickStep(100, 24)], day: DAY }}));
""",
        encoding="utf-8",
    )
    r = subprocess.run(
        [node, "--experimental-strip-types", "--no-warnings", str(probe)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if r.returncode and "strip-types" in (r.stderr or ""):
        pytest.skip("this node cannot run TypeScript")
    assert r.returncode == 0, r.stderr
    v = json.loads(r.stdout)
    # Jan 1 to Apr 1 is 90 days over 900 px: Feb 1 at 310 px, Mar 1 at 590 px
    assert v["lo"] and v["ticks"] == [0, 310, 590, 900] and v["two"] == [0, 590]
    assert (
        v["yearEnd"] == ["2026-11", "2026-12", "2027-01", "2027-02"]
        and v["mid"] == 50
        and v["flat"] == 0
    )
    assert v["months"] == 3 and v["step"] == [1, 3, 12] and v["day"] == 864e5


def test_no_d3_and_no_html_sink_in_the_dash_bundle_and_source():
    js = (WEB / "dash.js").read_text(encoding="utf-8")
    assert not re.search(
        r"scaleUtc|utcMonth|d3-scale|d3-time|d3-array|d3-selection|d3\.v7|d3js", js
    )  # (a minified variable may be called d3)
    sinks = re.compile(
        r"dangerouslySetInnerHTML|innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\s*\(|new Function|console\."
    )
    files = [
        SRC / "scale.ts",
        SRC / "chartTip.tsx",
    ]  # You and Timeline moved to the app's pages
    assert all(p.is_file() for p in files)
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert (
            not sinks.search(text)
            and "·" not in text
            and 'style="' not in text
            and "<style" not in text
            and "XMLHttpRequest" not in text
        ), p.name
    assert "·" not in (SRC / "you.css").read_text(encoding="utf-8")


# ---- 1. the Mind Mirror ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_mind_mirror_draws_a_timeline_wide_and_a_list_narrow_with_one_tab_stop_and_arrows(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            {"op": "viewport", "w": 1200, "h": 900},
            *YOU_TAB,
            until(f"{BARS} > 0"),
            E("heads", "[...document.querySelectorAll('#view-you h2')].map((h) => h.textContent)"),
            E(
                "wide",
                f"[document.querySelectorAll('#view-you .mm-lane').length, {BARS}, !!document.querySelector('#view-you .mm-list'), document.querySelector('#b-mind .board-band .btn').textContent, document.querySelector('#b-mind .board-band .btn').getAttribute('aria-pressed'), document.querySelector('#b-mind .board-note').textContent]",
            ),
            E(
                "stops",
                "[...document.querySelectorAll('#view-you .mm-bar')].filter((b) => b.tabIndex === 0).length",
            ),
            E("label", "document.querySelector('#view-you .mm-bar').getAttribute('aria-label')"),
            E("live", "document.querySelector('#view-you .mm-live').getAttribute('aria-label')"),
            E(
                "show",
                "[...document.querySelectorAll('#b-mind .linkbtn')].map((b) => b.textContent)",
            ),
            focus("#view-you .mm-bar"),
            E(
                "tip",
                "[!!document.querySelector('.ctip'), document.querySelector('.ctip')?.textContent]",
            ),
            ARROW["ArrowRight"],
            E("right", ACTIVE),
            ARROW["ArrowLeft"],
            E("left", ACTIVE),
            ARROW["ArrowDown"],
            E(
                "down",
                f"({ACTIVE}) + ' ' + document.activeElement.closest('.mm-lane') .getAttribute('aria-label')",
            ),
            ARROW["End"],
            E("end", "document.activeElement.classList.contains('mm-live')"),
            E(
                "stops2",
                "[...document.querySelectorAll('#view-you .mm-bar')].filter((b) => b.tabIndex === 0).length",
            ),
            key("Escape", "Escape", 27),
            E("tipgone", "!document.querySelector('.ctip')"),
            ENTER,
            E("reader", READER),
            key("Escape", "Escape", 27),
            until(
                "!document.querySelector('#reader')"
            ),  # the reader opens over the page: close it before the clicks
            # the redraw keeps the focused bar
            focus("#view-you .mm-bar"),
            {"op": "eval", "js": "window.__b = document.activeElement; 1"},
            {"op": "viewport", "w": 1000, "h": 900},
            wait(300),
            E(
                "kept",
                "[document.activeElement === window.__b, document.body.contains(window.__b), document.querySelector('.mm').dataset.w]",
            ),
            # show all
            click("#b-mind .linkbtn"),
            E(
                "all",
                "[document.querySelectorAll('#view-you .mm-lane').length, document.querySelectorAll('#b-mind .linkbtn').length, document.activeElement.dataset.first !== undefined]",
            ),
            # toggle to the list and back
            click("#b-mind .board-band .btn"),
            E(
                "list",
                "[!!document.querySelector('#view-you .mm-list'), document.querySelector('#b-mind .board-band .btn').textContent, document.querySelector('#b-mind .board-band .btn').getAttribute('aria-pressed'), document.querySelectorAll('#view-you .mm-list > li').length, document.querySelector('.mm-chain').textContent]",
            ),
            click("#b-mind .board-band .btn"),
            E("back", f"[!!document.querySelector('#view-you .mm-lane'), {BARS}]"),
        ],
        init=app(),
    )
    v = out["by"]
    assert (
        v["heads"][:1] == ["Waiting for your yes"]
        and "How your mind changed" in v["heads"]
        and "Your pages" in v["heads"]
        and "Patterns" in v["heads"]
    )
    assert v["wide"] == [8, 16, False, "Show as a list", None, "10 changes"]
    assert v["stops"] == 1  # one Tab stop in the whole chart
    assert (
        v["label"] == "Replaced on 4 Nov 2026: Old line 0"
        and v["live"] == "Current since 4 Nov 2026: New line 0"
    )
    assert v["show"] == ["Show all 10"]
    assert (
        v["tip"][0] is True
        and "Old line 0" in v["tip"][1]
        and "from 1 Jun 2026 to 4 Nov 2026" in v["tip"][1]
        and "Profile page" in v["tip"][1]
    )
    assert (
        v["right"].startswith("Current since 4 Nov 2026: New line 0")
        and v["left"] == "Replaced on 4 Nov 2026: Old line 0"
    )
    assert (
        v["down"].startswith("Replaced on 4 Nov 2026: Old line 1 ")
        and v["end"] is True
        and v["stops2"] == 1
    )
    assert v["tipgone"] is True and v["reader"] == "profile"
    assert v["kept"][:2] == [True, True] and int(v["kept"][2]) > 0
    assert v["all"] == [10, 0, True]
    assert (
        v["list"][:4] == [True, "Show as a timeline", None, 10]
        and "Old line 0" in v["list"][4]
        and "1 Jun 2026 to 4 Nov 2026" in v["list"][4]
        and "4 Nov 2026 to now" in v["list"][4]
    )
    assert v["back"] == [True, 20]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_mind_mirror_is_a_list_under_560_px_and_a_retired_line_says_so(tmp_path, url):
    home = data(you={**YOU, "changes": [chain(0, status="retired")]})
    out = run(
        tmp_path,
        url,
        [
            *YOU_TAB,
            until("!!document.querySelector('#view-you .mm-list')"),
            E(
                "narrow",
                "[!!document.querySelector('#view-you .mm-lane'), document.querySelector('#b-mind .board-band .btn').textContent, document.querySelector('#b-mind .board-band .btn').getAttribute('aria-pressed'), document.querySelector('#b-mind .linkbtn')?.textContent, document.querySelector('.mm-chain').textContent]",
            ),
            click("#b-mind .board-band .btn"),
            until("!!document.querySelector('#view-you .mm-bar')"),
            E(
                "retired",
                "document.querySelector('#view-you .mm-retired').getAttribute('aria-label')",
            ),
            E(
                "noscroll",
                "document.documentElement.scrollWidth <= document.documentElement.clientWidth",
            ),
        ],
        init=app(home),
        width=480,
        height=800,
    )  # loaded narrow: the list is the default only at load
    v = out["by"]
    assert (
        v["narrow"][:3] == [False, "Show as a timeline", None]
        and v["narrow"][3] == "Profile page"
        and "4 Nov 2026 to 1 Dec 2026, retired" in v["narrow"][4]
    )
    assert v["retired"] == "Retired on 1 Dec 2026: New line 0" and v["noscroll"] is True
    clean(out)


# ---- 3. the lead, the guess chip, the private page line ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_you_names_the_owner_leads_with_the_counts_and_marks_each_guess_with_a_chip(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            *YOU_TAB,
            E(
                "h1",
                "[document.querySelector('#view-you h1').textContent, document.querySelector('#tab-you').textContent]",
            ),
            E("lead", "document.querySelector('#view-you .you-lead').textContent"),
            E("wait", "[...document.querySelectorAll('#b-wait .brow')].map((r) => r.textContent)"),
            E(
                "chip",
                "[...document.querySelectorAll('#b-wait .chip-guess')].map((c) => [c.getAttribute('role'), c.getAttribute('aria-label'), c.textContent, !!c.querySelector('svg')])",
            ),
            E("band", "document.querySelector('#b-wait .board-band .btn').textContent"),
            click("#b-wait .board-band .btn"),
            until("window.__copied.length > 0"),
            E("copied", "[window.__copied, document.querySelector('.toast-msg')?.textContent]"),
            E(
                "know",
                "[...document.querySelectorAll('#b-know .krow')].map((r) => [r.querySelector('.krow-ttl').textContent, [...r.querySelectorAll('.kbar-l')].map((l) => l.textContent), [...r.querySelectorAll('.kbar-t')].map((t) => t.getAttribute('aria-label')), [...r.querySelectorAll('.kbar-v')].map((v) => v.textContent), r.querySelectorAll('.kbar-t').length, r.querySelector('.brow-sub')?.textContent || null])",
            ),
            E(
                "bar",
                "(() => { const f = [...document.querySelectorAll('#b-know .kbar-f')].map((e) => e.getBoundingClientRect().height); const t = document.querySelector('#b-know .kbar-t'); return [f, getComputedStyle(t).height, getComputedStyle(document.querySelector('#b-know .kbar-v')).fontVariantNumeric]; })()",
            ),
            click("#b-know .krow-ttl"),
            E("reader", READER),
        ],
        init=app(),
    )
    v = out["by"]
    assert (
        v["h1"] == ["Asha", "You"]
        and v["lead"] == "Keepfold has 4 confirmed lines about you across 2 pages."
    )
    assert (
        v["wait"][0].startswith("I like mornings")
        and "Proposed 9 Dec" in v["wait"][0]
        and "Guess" in v["wait"][0]
        and "In inbox.md" in v["wait"][1]
    )
    assert (
        v["chip"][0] == ["img", "A guess Keepfold made: not confirmed by you", "Guess", True]
        and len(v["chip"]) == 2
    )
    assert v["band"] == "Copy /keepfold reflect" and v["copied"] == [
        ["/keepfold reflect"],
        "Copied.",
    ]
    assert v["know"][0][:4] == [
        "Profile page",
        ["You confirmed", "A chat relayed (ask)", "A chat saved (ask)"],
        ["4 lines you confirmed", "2 lines a chat relayed (ask)", "0 lines a chat saved (ask)"],
        ["4", "2", "0"],
    ]
    assert (
        v["know"][2][0] == "me/secret"
        and v["know"][2][4] == 0
        and v["know"][2][5] == "A private page; not shown here."
    )  # a private page has the sentence and no bars
    assert (
        v["bar"][1] == "6px" and "tabular-nums" in v["bar"][2] and all(h == 6 for h in v["bar"][0])
    )
    assert v["reader"] == "profile"
    clean(out)


# ---- 4. About you and Profile ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_about_you_marks_the_page_beside_the_list_and_profile_shows_its_body_through_md(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            {"op": "viewport", "w": 1400, "h": 900},
            *YOU_TAB,
            {"op": "eval", "js": BUS},
            E(
                "start",
                "[...document.querySelectorAll('#b-about [aria-label*=beside]')].map((b) => [b.getAttribute('aria-label'), b.getAttribute('aria-pressed')])",
            ),
            E(
                "body",
                "[document.querySelector('#b-profile .me-view strong')?.textContent, document.querySelector('#b-profile .me-view .wl')?.textContent, document.querySelector('#b-profile .board-note').textContent, document.querySelector('#b-about .board-note').textContent]",
            ),
            E(
                "split",
                "[document.querySelector('#b-about').getBoundingClientRect().right <= document.querySelector('#b-profile').getBoundingClientRect().left + 1, document.querySelector('#b-about').getBoundingClientRect().top === document.querySelector('#b-profile').getBoundingClientRect().top]",
            ),
            click("button[aria-label='Show Habits beside the list']"),
            E(
                "after",
                "[...document.querySelectorAll('#b-about [aria-label*=beside]')].map((b) => b.getAttribute('aria-pressed')).concat([document.querySelector('#b-profile .me-view').textContent, document.querySelector('#b-profile .board-note').textContent])",
            ),
            # a row lights its page in the brain and has Show in brain (the old :547 and :750)
            {"op": "move", "sel": "#b-about .hrow"},
            E("hover", "window.__bus"),
            click("#b-about button[aria-label='Show in brain']"),
            E("bus", "window.__bus.filter((b) => b[0] === 'show')"),
            *YOU_TAB,  # Show in brain now opens the Brain tab; come back to You
            click("#b-about .brow-ttl"),
            E("reader", READER),
            # patterns
            E(
                "pat",
                "[document.querySelector('#b-patterns .brow-ttl').textContent, document.querySelector('#b-patterns .brow-sub').textContent]",
            ),
            {"op": "viewport", "w": 900, "h": 900},
            wait(300),
            E(
                "stack",
                "document.querySelector('#b-profile').getBoundingClientRect().top > document.querySelector('#b-about').getBoundingClientRect().bottom - 2",
            ),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["start"] == [
        ["Show Profile page beside the list", "true"],
        ["Show Habits beside the list", "false"],
    ]
    assert v["body"] == ["Asha", "Limits and continuity", "Profile page", "2 pages"] and v[
        "split"
    ] == [True, True]
    assert v["after"] == ["false", "true", "I study at night.", "Habits"]
    assert (
        ["hover", "profile"] in v["hover"]
        and v["bus"] == [["show", "profile"]]
        and v["reader"] == "profile"
    )
    assert v["pat"] == ["Night owl", "You work late."] and v["stack"] is True
    clean(out)


# ---- 5. the heat grid ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_heat_grid_is_a_grid_with_one_tab_stop_arrows_and_a_day_list_that_takes_the_focus(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            *TL_TAB,
            E(
                "shape",
                "(() => { const t = document.querySelector('#view-timeline table'); return [t.tagName, t.getAttribute('role'), t.getAttribute('aria-label'), t.querySelectorAll('tbody tr').length, [...t.querySelectorAll('tbody th')].map((h) => h.textContent + ':' + h.getAttribute('scope')), t.querySelectorAll('tbody tr:first-child td').length]; })()",
            ),
            E(
                "note",
                "[document.querySelector('#b-activity .board-note').textContent, document.querySelector('#view-timeline .tl-lead').textContent, document.querySelector('.hg-key').textContent]",
            ),
            E(
                "stops",
                "[...document.querySelectorAll('.hg [tabindex]')].filter((c) => c.tabIndex === 0).map((c) => c.dataset.day)",
            ),
            E(
                "labels",
                "['2026-12-09', '2026-12-03', '2026-12-10'].map((d) => document.querySelector(`td[data-day='${d}']`).getAttribute('aria-label'))",
            ),
            E(
                "off",
                "[...document.querySelectorAll('#view-timeline tbody tr')].find((r) => r.querySelector('th').textContent === 'Nov 2026').querySelectorAll('td.hg-off').length + ' ' + document.querySelector('td.hg-off').getAttribute('aria-hidden') + ' ' + document.querySelectorAll('td.hg-off[aria-label]').length",
            ),
            E(
                "bins",
                "['2026-12-03', '2026-12-10', '2026-12-09', '2026-12-11'].map((d) => { const r = document.querySelector(`td[data-day='${d}'] .dot`).getBoundingClientRect(); return [Math.round(r.width), Math.round(r.height)]; })",
            ),
            E(
                "total",
                "[...document.querySelectorAll('.hg tbody tr')].map((r) => r.querySelector('td.hg-total').textContent)",
            ),
            focus("td[data-day='2026-12-11']"),
            E("tip", "document.querySelector('.ctip')?.textContent"),
            ARROW["ArrowLeft"],
            E("l", DAY),
            ARROW["ArrowUp"],
            E("u", DAY),
            ARROW["ArrowDown"],
            E("d", DAY),
            ARROW["ArrowRight"],
            E("r", DAY),
            ARROW["Home"],
            E("home", DAY),
            ARROW["End"],
            E("end", DAY),
            ARROW["ArrowUp"],
            E("up2", DAY),
            E(
                "stops2",
                "[...document.querySelectorAll('.hg [tabindex]')].filter((c) => c.tabIndex === 0).map((c) => c.dataset.day)",
            ),
            # Enter on an empty day does nothing
            ENTER,
            E("empty", "!!document.querySelector('#tl-day-h')"),
            {
                "op": "eval",
                "js": "window.__sc = []; const o = Element.prototype.scrollIntoView; Element.prototype.scrollIntoView = function (a) { window.__sc.push(a); return o.call(this, a); }; 1",
            },
            focus("td[data-day='2026-12-09']"),
            ENTER,
            E(
                "pick",
                "[document.querySelector('#tl-day-h').textContent, document.activeElement.id, document.activeElement.tagName, window.__sc.map((a) => a && a.behavior), document.querySelector(\"td[data-day='2026-12-09']\").getAttribute('aria-selected')]",
            ),
            E(
                "list",
                "[document.querySelector('#tl-day-h').parentElement.querySelector('.board-note').textContent, [...document.querySelectorAll('.tl-day h4')].map((h) => h.textContent), document.querySelectorAll('.tl-day .hrow').length, document.querySelectorAll('.tl-day button[aria-label=\"Show in brain\"]').length]",
            ),
            # picking with Space and with a click, and the day list follows
            focus("td[data-day='2026-12-10']"),
            SPACE,
            E("space", "document.querySelector('#tl-day-h').textContent"),
            click("td[data-day='2026-12-11']"),
            E(
                "click",
                "[document.querySelector('#tl-day-h').textContent, document.querySelectorAll('.tl-day .hrow').length]",
            ),
            # a row in the day list opens the reader; Show in brain tells the brain
            {"op": "eval", "js": BUS},
            click(".tl-day .brow-ttl"),
            E("reader", READER),
            key("Escape", "Escape", 27),
            until("!document.querySelector('#reader')"),  # the reader covers the day list
            click(".tl-day button[aria-label='Show in brain']"),
            E("bus", "window.__bus.filter((b) => b[0] === 'show').length"),
            *TL_TAB,  # Show in brain now opens the Brain tab; come back to Timeline
            # a focus ring on a cell (the old :587)
            focus("td[data-day='2026-12-09']"),
            ARROW["ArrowRight"],
            E(
                "ring",
                "[getComputedStyle(document.activeElement).outlineStyle, getComputedStyle(document.activeElement).outlineWidth]",
            ),
        ],
        init=app(),
    )
    v = out["by"]
    assert (
        v["shape"][:4] == ["TABLE", "grid", "Pages per day, one row per month", 2]
        and v["shape"][4] == ["Dec 2026:row", "Nov 2026:row"]
        and v["shape"][5] == 32
    )  # 31 days and the total (the month is a th)
    assert v["note"][0] == "5 days with dated pages"
    assert (
        v["note"][1].startswith("Pages by the day they were written, newest month first.")
        and v["note"][2] == "None1 to 23 to 78 or morePick a day to list its pages."
    )
    assert v["stops"] == ["2026-12-11"]
    assert v["labels"] == [
        "9 Dec 2026, 4 pages",
        "3 Dec 2026, no pages",
        "10 Dec 2026, 1 page",
    ]  # a comma, not a dot
    assert v["off"] == "1 true 0"  # Nov has 30 days: one empty cell, hidden, with no label
    assert v["bins"] == [[3, 3], [8, 8], [10, 10], [12, 12]]
    assert v["total"] == ["14", "5"]
    assert v["tip"] == "11 Dec 2026, 9 pages"
    # Up is a newer month (none above Dec), Down an older one; Home and End run along the row
    assert (v["l"], v["u"], v["d"], v["r"]) == (
        "2026-12-10",
        "2026-12-10",
        "2026-11-10",
        "2026-11-11",
    )
    assert (
        v["home"] == "2026-11-01"
        and v["end"] == "2026-11-30"
        and v["up2"] == "2026-12-30"
        and v["stops2"] == ["2026-12-30"]
    )
    assert v["empty"] is False
    assert (
        v["pick"][:3] == ["9 Dec 2026", "tl-day-h", "H3"]
        and v["pick"][3][-1] == "instant"
        and v["pick"][4] == "true"
    )
    assert v["list"] == ["4 pages", ["Claude", "Gemini", "Note"], 4, 4]
    assert v["space"] == "10 Dec 2026" and v["click"] == ["11 Dec 2026", 9]
    assert v["reader"] and v["bus"] == 1 and v["ring"][0] != "none" and v["ring"][1] != "0px"
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_bin_sizes_hold_in_forced_colours_and_the_dots_use_the_ink_tokens(tmp_path, url):
    SIZES = "['2026-12-03', '2026-12-10', '2026-12-09', '2026-12-11'].map((d) => Math.round(document.querySelector(`td[data-day='${d}'] .dot`).getBoundingClientRect().width))"
    COL = "['2026-12-03', '2026-12-10', '2026-12-09', '2026-12-11'].map((d) => getComputedStyle(document.querySelector(`td[data-day='${d}'] .dot`)).backgroundColor)"
    TOK = "['--color-crease', '--color-edge', '--color-ink-soft', '--color-ink'].map((t) => { const e = document.createElement('i'); e.style.setProperty('background-color', `var(${t})`); document.body.append(e); const c = getComputedStyle(e).backgroundColor; e.remove(); return c; })"
    out = run(
        tmp_path,
        url,
        [
            *TL_TAB,
            E("light", f"[{SIZES}, {COL}, {TOK}]"),
            {"op": "media", "features": [{"name": "prefers-color-scheme", "value": "dark"}]},
            wait(200),
            E("dark", f"[{SIZES}, {COL}, {TOK}]"),
            {"op": "media", "features": [{"name": "forced-colors", "value": "active"}]},
            wait(200),
            E(
                "forced",
                f"[{SIZES}, new Set({COL}).size, getComputedStyle(document.querySelector(\"td[data-day='2026-12-11'] .dot\")).backgroundColor]",
            ),
        ],
        init=app(),
    )
    v = out["by"]
    for scheme in ("light", "dark"):
        sizes, cols, toks = v[scheme]
        assert sizes == [3, 8, 10, 12] and cols == toks, (
            scheme,
            cols,
            toks,
        )  # the four inks, in order
    assert v["light"][2][3] != v["dark"][2][3]
    assert (
        v["forced"][0] == [3, 8, 10, 12] and v["forced"][1] == 1
    )  # one colour (CanvasText), so size alone carries the bin
    clean(out)


# ---- 6, 7. Months and the empty states ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_months_list_counts_per_source_with_the_journal_and_youtube_links(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            *TL_TAB,
            {"op": "eval", "js": BUS},
            E(
                "months",
                "[...document.querySelectorAll('#b-months li')].map((li) => [li.querySelector('.m').textContent, [...li.querySelectorAll('.muted')].map((s) => s.textContent), [...li.querySelectorAll('.linkbtn')].map((b) => b.textContent)])",
            ),
            E(
                "head",
                "[...document.querySelectorAll('#view-timeline h2')].map((h) => h.textContent)",
            ),
            E(
                "tabular",
                "getComputedStyle(document.querySelector('#b-months .muted')).fontVariantNumeric",
            ),
            click("#b-months li:nth-child(2) .linkbtn"),
            E("reader", READER),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["months"][0] == ["Dec 2026", ["Claude 11", "Gemini 1", "Perplexity 1", "notes 14"], []]
    assert (
        v["months"][1][0] == "Nov 2026"
        and "YouTube 1" in v["months"][1][1]
        and "journal 2" in v["months"][1][1]
        and v["months"][1][2] == ["Journal", "YouTube month"]
    )
    assert (
        "Months" in v["head"]
        and "tabular-nums" in v["tabular"]
        and v["reader"] == "2026-11-journal"
    )
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_both_tabs_have_their_empty_states(tmp_path, url):
    home = data(pages=[], you=EMPTY, graph={"nodes": [], "links": []}, brain={"nodes": {"ids": []}})
    out = run(
        tmp_path,
        url,
        [
            *YOU_TAB,
            E(
                "you",
                "[document.querySelector('#view-you h1').textContent, document.querySelector('#view-you .you-lead').textContent, [...document.querySelectorAll('#view-you .hempty')].map((p) => p.textContent), !!document.querySelector('#b-mind .btn')]",
            ),
            *TL_TAB,
            E(
                "tl",
                "[document.querySelector('#view-timeline h1').textContent, document.querySelector('#view-timeline .dnote').textContent, document.querySelectorAll('#view-timeline table').length]",
            ),
        ],
        init=app(home),
    )
    v = out["by"]
    assert v["you"][:2] == ["Asha", "Keepfold has 0 confirmed lines about you across 0 pages."]
    assert v["you"][2] == [
        "Nothing waiting. Lines a chat proposes about you wait here for your yes.",
        "No pages about you yet. Tell any Claude chat about yourself.",
        "Nothing has changed yet. When you revise a line about you or replace a decision, both versions show here.",
        "No me/ pages yet. Tell any Claude chat about yourself.",
        "No profile yet. Tell any Claude chat about yourself.",
        "No pattern notes yet. Ask a Claude chat to look for patterns in your imports.",
    ]
    assert v["you"][3] is False  # no chains, no toggle
    assert v["tl"] == [
        "Timeline",
        "No dated pages yet. Import your chats or keep a journal and they appear here.",
        0,
    ]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_without_an_owner_name_the_h1_is_you(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [*YOU_TAB, E("h1", "document.querySelector('#view-you h1').textContent")],
        init=app(data(owner={})),
    )
    assert out["by"]["h1"] == "You"


# ---- 8. a live update keeps the view ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_live_update_keeps_the_picked_day_the_grid_focus_the_mind_mirror_focus_and_the_profile_page(
    tmp_path, url
):
    more = {
        **YOU,
        "unconfirmed": [*YOU["unconfirmed"], {"text": "I sleep late", "since": "2026-12-11"}],
    }
    delta = json.dumps({"v": "v2", "full": False, "sections": {"you": more}})
    out = run(
        tmp_path,
        url,
        [
            {"op": "viewport", "w": 1400, "h": 900},
            *YOU_TAB,
            click("button[aria-label='Show Habits beside the list']"),
            focus("#view-you .mm-bar"),
            {
                "op": "eval",
                "js": "window.__b = document.activeElement; window.__bl = document.activeElement.getAttribute('aria-label'); 1",
            },
            {
                "op": "eval",
                "js": "window.__stub['/api/home/version'] = { v: 'v2', private: false, update: null }; window.__stub['/api/home/delta'] = "
                + delta
                + "; 1",
            },
            until("document.querySelectorAll('#b-wait .brow').length === 3", 9000),
            E(
                "mm",
                "[document.activeElement === window.__b, document.activeElement.getAttribute('aria-label') === window.__bl, document.body.contains(window.__b)]",
            ),
            E(
                "profile",
                "[document.querySelector('#b-profile .board-note').textContent, document.querySelector('#b-about [aria-label*=beside][aria-pressed=true]').getAttribute('aria-label')]",
            ),
            {"op": "eval", "js": "location.hash = '#timeline'; 1"},
            until("!document.querySelector('#view-timeline').hidden"),
            focus("td[data-day='2026-12-09']"),
            ENTER,
            E("picked", "document.querySelector('#tl-day-h').textContent"),
            focus("td[data-day='2026-12-09']"),
            ARROW["ArrowLeft"],
            ARROW["ArrowLeft"],
            E("at", DAY),
            {
                "op": "eval",
                "js": "window.__stub['/api/home/version'] = { v: 'v3', private: false, update: null }; window.__stub['/api/home/delta'] = "
                + json.dumps({"v": "v3", "full": False, "sections": {"you": YOU}})
                + "; 1",
            },
            until("document.querySelectorAll('#b-wait .brow').length === 2", 9000),
            E(
                "grid",
                f"[{DAY}, document.querySelector('#tl-day-h')?.textContent, document.querySelector(\"td[data-day='2026-12-09']\").getAttribute('aria-selected'), document.querySelectorAll('.hg [tabindex]:not([tabindex=\"-1\"])').length]",
            ),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["mm"] == [True, True, True]
    assert v["profile"] == ["Habits", "Show Habits beside the list"]
    assert v["picked"] == "9 Dec 2026" and v["at"] == "2026-12-07"
    assert v["grid"] == ["2026-12-07", "9 Dec 2026", "true", 1]
    clean(out)


# ---- 9. untrusted text ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_hostile_text_in_a_line_a_chain_a_title_and_a_me_body_renders_as_text_or_drops(
    tmp_path, url
):
    bad = {
        **YOU,
        "unconfirmed": [{"text": HOSTILE, "since": "2026-12-09"}],
        "changes": [
            {
                **chain(0),
                "versions": [{**chain(0)["versions"][0], "text": HOSTILE}, chain(0)["versions"][1]],
            }
        ],
    }
    pages = [
        pg(
            "profile",
            "Prof <img src=x onerror=alert(3)>",
            "me",
            body=HOSTILE + "\n\n![x](http://evil.test/a.png) [click](http://evil.test)",
        ),
        pg("notes/limits", "Limits and continuity", "concept"),
        pg(
            "chats/x",
            "Day <script>alert(4)</script>",
            "note",
            date="2026-12-09",
            summary="<img src=x onerror=alert(5)>",
        ),
    ]
    out = run(
        tmp_path,
        url,
        [
            {"op": "viewport", "w": 1200, "h": 900},
            *YOU_TAB,
            until(f"{BARS} > 0"),
            E(
                "you",
                "[document.querySelectorAll('#view-you img, #view-you script, #view-you a').length, document.querySelector('#b-wait .brow-ttl').textContent, document.querySelector('#view-you .mm-bar').getAttribute('aria-label'), document.querySelector('#b-profile .me-view').textContent]",
            ),
            focus("#view-you .mm-bar"),
            E(
                "tip",
                "document.querySelector('.ctip').textContent + '|' + document.querySelectorAll('.ctip img, .ctip script').length",
            ),
            *TL_TAB,
            focus("td[data-day='2026-12-09']"),
            ENTER,
            E(
                "tl",
                "[document.querySelectorAll('#view-timeline img, #view-timeline script, #view-timeline a').length, document.querySelector('.tl-day .brow-ttl').textContent, document.querySelector('.tl-day .brow-sub').textContent]",
            ),
            E("fired", "window.__fired || null"),
        ],
        init=app(data(pages=pages, you=bad), "window.alert = () => { window.__fired = true; };"),
    )
    v = out["by"]
    assert (
        v["you"][0] == 0
        and v["you"][1] == HOSTILE
        and HOSTILE in v["you"][2]
        and "![x]" not in v["you"][3]
        and "evil.test" not in v["you"][3]
        and "click" in v["you"][3]
    )
    assert HOSTILE in v["tip"] and v["tip"].endswith("|0")
    assert (
        v["tl"] == [0, "Day <script>alert(4)</script>", "<img src=x onerror=alert(5)>"]
        and v["fired"] is None
    )
    clean(out)


# ---- 10. the accessibility harness ----


def _serve(live, monkeypatch, **over):
    monkeypatch.setitem(live.get, "/api/home", lambda *_: data(**over))
    monkeypatch.setitem(
        live.get, "/api/home/version", lambda *_: {"v": "v1", "private": False, "update": None}
    )
    return f"http://127.0.0.1:{live.port}/?t={live.token}"


READY_YOU = "(location.hash !== '#you' && (location.hash = '#you'), !document.querySelector('#view-you').hidden && !!document.querySelector('#b-mind .mm-bar'))"
READY_TL = "(location.hash !== '#timeline' && (location.hash = '#timeline'), !document.querySelector('#view-timeline').hidden && !!document.querySelector('.hg'))"
PICK = "(() => { document.querySelector(\"td[data-day='2026-12-09']\").click(); return true; })()"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize(
    "name, over, ready, setup",
    [
        ("you", {}, READY_YOU, None),
        ("you-list", {}, READY_YOU, "document.querySelector('#b-mind .board-band .btn').click()"),
        (
            "you-empty",
            {"you": EMPTY, "pages": []},
            "(location.hash !== '#you' && (location.hash = '#you'), !document.querySelector('#view-you').hidden && !!document.querySelector('#b-know'))",
            None,
        ),
        ("timeline", {}, READY_TL, None),
        ("timeline-picked", {}, READY_TL, PICK),
        (
            "timeline-empty",
            {"pages": []},
            "(location.hash !== '#timeline' && (location.hash = '#timeline'), !document.querySelector('#view-timeline').hidden && !!document.querySelector('#view-timeline .dnote'))",
            None,
        ),
    ],
)
def test_both_tabs_pass_the_accessibility_harness(
    tmp_path, live, monkeypatch, name, over, ready, setup
):
    report = check_a11y(_serve(live, monkeypatch, **over), tmp_path, ready_js=ready, setup=setup)
    assert report["problems"] == [], (name, report["problems"])


# ---- 11. the snapshot ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_renders_both_tabs_with_zero_api_requests(tmp_path):
    f = _snap(tmp_path, data(as_of=_now_iso(), day=TODAY), "you.html")
    out = run(
        tmp_path,
        f,
        [
            until("!!document.querySelector('#view-home h1')"),
            *YOU_TAB,
            until(f"{BARS} > 0"),
            E(
                "you",
                "[document.querySelectorAll('#view-you .board').length, document.querySelector('#view-you h1').textContent, document.querySelectorAll('#b-wait .brow').length]",
            ),
            *TL_TAB,
            focus("td[data-day='2026-12-09']"),
            ENTER,
            E(
                "tl",
                "[document.querySelectorAll('.hg tbody tr').length, document.querySelector('#tl-day-h').textContent]",
            ),
            wait(3600),
            E("calls", "window.__calls"),
            E(
                "resources",
                "performance.getEntriesByType('resource').map((r) => r.name).filter((n) => !n.startsWith('data:'))",
            ),
        ],
        init=[STUB],
    )
    v = out["by"]
    assert (
        v["you"][0] >= 6
        and v["you"][1] == "Asha"
        and v["you"][2] == 2
        and v["tl"] == [2, "9 Dec 2026"]
    )
    assert v["calls"] == [] and v["resources"] == []
    assert out["errors"] == [] and out["csp"] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_passes_the_accessibility_harness_on_both_tabs(tmp_path):
    f = _snap(tmp_path, data(as_of=_now_iso(), day=TODAY), "a11y.html")
    for ready in (READY_YOU, READY_TL):
        report = check_a11y(f, tmp_path, ready_js=ready)
        assert report["problems"] == [], (ready, report["problems"])


# ---- the screenshots (KEEPFOLD_SHOTS=<folder>) ----

SCHEMES = {
    "light": [("prefers-color-scheme", "light"), ("forced-colors", "none")],
    "dark": [("prefers-color-scheme", "dark"), ("forced-colors", "none")],
    "forced": [("prefers-color-scheme", "light"), ("forced-colors", "active")],
}


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    scroll = lambda t: (  # noqa: E731
        f"(() => {{ window.scrollTo(0, 0); const e = {json.dumps(t)} && document.querySelector({json.dumps(t)}); if (e) {{ e.scrollIntoView({{ block: 'start' }}); window.scrollBy(0, -72); }} return 1; }})()"
    )
    no_guess = data(you={**YOU, "unconfirmed": []})
    states = {  # name: (home, steps to reach it, what to scroll to)
        "you": (data(), YOU_TAB, None),
        "you-know": (data(), YOU_TAB, "#b-know"),
        "you-mind-timeline": (
            data(),
            [*YOU_TAB, {"op": "viewport", "w": 1440, "h": 900}, until(f"{BARS} > 0")],
            "#b-mind",
        ),
        "you-mind-list": (
            data(),
            [
                *YOU_TAB,
                click("#b-mind .board-band .btn"),
                until("!!document.querySelector('.mm-list')"),
            ],
            "#b-mind",
        ),
        "you-profile": (
            data(),
            [*YOU_TAB, click("button[aria-label='Show Habits beside the list']")],
            "#b-about",
        ),
        "you-no-guesses": (no_guess, YOU_TAB, None),
        "you-empty": (data(you=EMPTY, pages=[]), YOU_TAB, None),
        "timeline": (data(), TL_TAB, None),
        "timeline-day": (
            data(),
            [*TL_TAB, focus("td[data-day='2026-12-09']"), ENTER, wait(200)],
            "#b-activity",
        ),
        "timeline-months": (data(), TL_TAB, "#b-months"),
        "timeline-empty": (data(pages=[]), TL_TAB, None),
    }
    for name, (home, pre, target) in states.items():
        steps = list(pre)
        for scheme, feats in SCHEMES.items():
            for w, h in ((1440, 900), (320, 700)):
                steps += [
                    {"op": "media", "features": [{"name": n, "value": v} for n, v in feats]},
                    {"op": "viewport", "w": w, "h": h},
                    wait(400),
                    {"op": "eval", "js": scroll(target)},
                    wait(150),
                    {"op": "shot", "path": str(d / f"{name}-{scheme}-{w}.png")},
                ]
        out = run(tmp_path, url, steps, init=app(home))
        assert out["errors"] == [], (name, out["errors"])


def test_the_heat_grid_scroll_cue_is_css_only_two_local_covers_and_two_fixed_shadows():
    css = (ROOT / "web" / "src" / "dash" / "you.css").read_text(encoding="utf-8")
    rule = css[css.index(".hg-wrap {") :].split("}", 1)[0]
    assert (
        rule.count("local,") == 2
        and rule.count("scroll") >= 2
        and "overscroll-behavior-x: contain" in rule
    )
    assert "transition" not in rule and "animation" not in rule


# The You and Timeline pages left the dashboard (About you and Wrap-up now live in the app). The tests below drove that
# page and wait for its successor; the source checks and the ones that need no page of it stay live.
_MOVED = "the page moved out of the dashboard; the builder of its successor ports this test"
_KEEP = [
    "test_no_d3_and_no_html_sink_in_the_dash_bundle_and_source",
    "test_scale_puts_month_ticks_at_fixed_pixels_for_fixed_dates",
    "test_the_heat_grid_scroll_cue_is_css_only_two_local_covers_and_two_fixed_shadows",
]
for _name, _fn in list(globals().items()):
    if _name.startswith("test_") and _name not in _KEEP:
        globals()[_name] = pytest.mark.skip(reason=_MOVED)(_fn)
