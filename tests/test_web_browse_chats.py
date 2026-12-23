# ruff: noqa: E501, F811
"""Browsing in the real browser: refused starts, locked chats, the chat table, a11y and sources.
Part 2 of 2; the shared setup is in _web_browse_helpers.py."""

import json
import os
import re
from pathlib import Path

import pytest
from _web_browse_helpers import (
    CHAT2,
    CHROME,
    CLOUD,
    COMET,
    FULL,
    HISTORY,
    LOCKED,
    LOGIN,
    NONE_FOUND,
    OPEN1,
    POSTS,
    READY_B,
    RUN,
    SCANNED,
    SETTINGS,
    URLS,
    clean,
    commit,
    page,
    pages,
    press,
    run,
    setup,
    typ,
    view,
    wt,
)
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    TOASTS,
    click,
    ev,
    key,
    live,
    url,
    wait,
)
from _web_status_helpers import fnstub
from a11y_harness import AXE, check_a11y
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


ROOT = Path(__file__).resolve().parents[1]


SRC = ROOT / "web" / "src"


SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/w3dbro-shots"))


UNAVAILABLE = {
    "available": False,
    "settings": {"available": False},
    "login": {"supported": False},
    "last_processed": None,
}


CHAT3 = {
    "title": "A very long chat title " * 8,
    "app": "Gemini",
    "date": "2026-10-19",
    "category": "dating",
}


OPEN2 = {
    "rows": [CHAT3],
    "total": 3,
    "offset": 2,
    "locked": False,
    "by_category": {"health": 1, "money": 1, "dating": 1},
}


NO_CHATS = {"rows": [], "total": 0, "offset": 0, "locked": False, "by_category": {}}


SAID = "window.__said"


# ---- the disk stop, from an action button (test_app_js.py::test_installs_offer_admin_override_and_licenses) ----

DISK = "(o) => JSON.parse(o.body).override ? {job: true} : {disk: 'Only 1.1 GB is free on C:. This needs about 4 GB.'}"


DISK_DIALOG = "(() => { const d = [...document.querySelectorAll('.dialog')]; return [d.length, d.length && d[0].querySelector('.dialog-title').textContent, d.length && d[0].querySelector('.dialog-body').textContent, d.length && [...d[0].querySelectorAll('button')].map((b) => b.textContent)]; })()"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_start_refused_for_disk_space_asks_once_and_continue_anyway_posts_the_same_body_with_override_exactly_once(
    tmp_path, url
):
    """, an action button: the app answers {disk}: one confirm "Not enough free space" with the app's words; Cancel posts nothing more;
    Continue anyway re-posts the same path and body plus override: true, once."""
    init = setup(view(), LOCKED, fnstub("/api/browse/process", DISK))
    out = page(
        tmp_path,
        url,
        init,
        [
            press("#s-browse", "Process now"),
            wt("!!document.querySelector('.dialog')"),
            ev(DISK_DIALOG),
            ev(POSTS),
            click("#confirm-no"),
            wt("!document.querySelector('.dialog')"),
            wait(300),
            ev(POSTS),
            press("#s-browse", "Process now"),
            wt("!!document.querySelector('.dialog')"),
            click("#confirm-ok"),
            wt("window.__posts.length === 3"),
            wt("!document.querySelector('.dialog')"),
            wait(300),
            ev(POSTS),
        ],
    )
    clean(out)
    dialog, first, cancelled, last = out["v"]
    assert dialog == [
        1,
        "Not enough free space",
        "Only 1.1 GB is free on C:. This needs about 4 GB.",
        ["Cancel", "Continue anyway"],
    ]
    assert first == [["/api/browse/process", {}]]
    assert cancelled == first  # Cancel sends nothing
    assert last == [
        ["/api/browse/process", {}],
        ["/api/browse/process", {}],
        ["/api/browse/process", {"override": True}],
    ]  # once, the same path and body plus override


# ---- a start refused as busy shows the other job at once (test_app_js.py::test_a_job_the_page_did_not_start_shows_with_cancel) ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_start_refused_as_busy_shows_the_running_job_with_cancel_at_once(tmp_path, url):
    """The history import holds the one job slot by itself. A start answered 409 names that job in the toast, and the job line shows it
    with Cancel straight away: the page looks at /api/job because of the refusal, not at its next 15 s look."""
    running = {
        "job": {
            "name": "Importing new history",
            "section": "browse",
            "running": True,
            "cancellable": True,
            "line": "chrome/Default: 120 visits read",
            "seconds": 4,
            "error": None,
            "result": None,
            "progress": None,
        }
    }
    refuse = (
        "(o) => { window.__stub['/api/job'] = "
        + json.dumps(running)
        + "; return {status: 409, json: {error: 'Wait: Importing new history is still running.'}}; }"
    )
    line = "(() => { const l = document.querySelector('#jobline'); return [l.dataset.state, l.querySelector('#job-name').textContent, l.querySelector('#job-line').textContent, !l.querySelector('#job-cancel').hidden]; })()"
    init = setup(view(), LOCKED, fnstub("/api/browse/process", refuse))
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(line),
            press("#s-browse", "Process now"),
            wt(
                "document.querySelector('#jobline').dataset.state === 'running'", 3000
            ),  # well under the 15 s look
            ev(line),
            ev(TOASTS),
            ev(POSTS),
        ],
    )
    clean(out)
    before, shown, toasts, posts = out["v"]
    assert before[:2] == ["idle", "Nothing running."]
    assert shown == ["running", "Importing new history", "chrome/Default: 120 visits read", True]
    assert "Wait: Importing new history is still running." in toasts
    assert posts == [["/api/browse/process", {}]]


# ---- Chats kept private: locked, unlocked, paged ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_locked_chats_show_counts_by_category_and_unlock_shows_the_table(tmp_path, url):
    """Locked: one row with the counts and Unlock Private; no title. Unlocked (POST /api/home/unlock): a real table, columns Chat, App, Date, Category
    with th scope=col, titles as text that wraps (never markup, never cut). A refused unlock says so in a toast."""
    init = setup(
        view(),
        LOCKED,
        **{"/api/home/unlock": {"unlocked": False, "message": "Private items stay hidden."}},
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev("document.querySelector('#b-chats .kr-row').textContent"),
            ev("document.querySelectorAll('#b-chats table').length"),
            press("#b-chats", "Unlock Private"),
            wt("(" + TOASTS + ").includes('Private items stay hidden.')"),
            run(
                "window.__pages['0'] = "
                + json.dumps(OPEN1)
                + "; window.__stub['/api/home/unlock'] = {unlocked: true}; 0"
            ),
            press("#b-chats", "Unlock Private"),
            wt("!!document.querySelector('#b-chats table')"),
            ev(
                "[...document.querySelectorAll('#b-chats th')].map((h) => [h.textContent, h.getAttribute('scope')])"
            ),
            ev(
                "[...document.querySelectorAll('#b-chats tbody tr')].map((r) => [...r.children].map((c) => c.textContent))"
            ),
            ev("document.querySelectorAll('#b-chats img, #b-chats a').length"),
            ev("getComputedStyle(document.querySelector('#b-chats td')).textOverflow"),
            ev("[...document.querySelectorAll('#b-chats button')].map((b) => b.textContent)"),
            ev(POSTS),
        ],
    )
    clean(out)
    v = out["v"]
    assert (
        v[0]
        == "3 chats kept private (Health 1, Money and banking 1, Dating 1).Unlock Private to see their titles.Unlock Private"
        and v[1] == 0
    )
    assert v[2] == [["Chat", "col"], ["App", "col"], ["Date", "col"], ["Category", "col"]]
    assert v[3] == [
        ["Heaps and sorting", "Claude", "2026-11-02", "Health"],
        [CHAT2["title"], "ChatGPT", "2026-10-20", "Money and banking"],
    ]
    assert v[4] == 0 and v[5] != "ellipsis"
    assert v[6] == ["Show more"]
    assert [p[0] for p in v[7]] == ["/api/home/unlock", "/api/home/unlock"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_show_more_adds_the_next_page_moves_focus_to_its_first_title_and_announces_the_count(
    tmp_path, url
):
    """Show more asks GET /api/browse/private-chats?offset=N; after it loads focus is on the first new row's title cell (tabindex -1) and the
    new count is said in the live region; the button goes when everything is shown."""
    init = setup(view(), OPEN1, pages(o0=OPEN1, o2=OPEN2))
    out = page(
        tmp_path,
        url,
        init,
        [
            press("#b-chats", "Show more"),
            wt("document.querySelectorAll('#b-chats tbody tr').length === 3"),
            wait(200),
            ev(
                "(() => { const a = document.activeElement; return [a.tagName, a.getAttribute('tabindex'), a.textContent.slice(0, 18), a === document.querySelectorAll('#b-chats tbody tr')[2].children[0]]; })()"
            ),
            ev(SAID),
            ev("[...document.querySelectorAll('#b-chats button')].map((b) => b.textContent)"),
            ev(URLS + ".filter((u) => u.includes('private-chats'))"),
        ],
    )
    clean(out)
    focus, said, buttons, urls = out["v"][-4:]
    assert focus == ["TD", "-1", "A very long chat t", True]
    assert "3 of 3 chats shown." in said and buttons == []
    assert urls == [
        "GET /api/browse/private-chats?offset=0",
        "GET /api/browse/private-chats?offset=2",
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_private_chats_and_a_failing_list_each_say_so(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(view(), NO_CHATS),
        [ev("document.querySelector('#b-chats').textContent")],
    )
    clean(out)
    assert "No imported chat was made private." in out["v"][0]
    out = page(
        tmp_path, url, setup(view(), "fail"), [ev("document.querySelector('#b-chats').textContent")]
    )
    assert "The chat list could not be read." in out["v"][0]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_chat_table_stacks_under_720_px_and_keeps_its_table_roles(tmp_path, url):
    """Under 720 px each chat is a row: the title as a line, then 'App, Date, Category' as a sub line; the header stays for assistive tech."""
    init = setup(view(), OPEN1)
    geo = "(() => { const r = document.querySelector('#b-chats tbody tr'); const t = document.querySelector('#b-chats table'); const c = [...r.children]; return [getComputedStyle(r).display, c.map((x) => Math.round(x.getBoundingClientRect().top)), t.getAttribute('role'), r.getAttribute('role'), document.querySelector('#b-chats thead').getBoundingClientRect().height, document.documentElement.scrollWidth > document.documentElement.clientWidth, getComputedStyle(c[0]).fontWeight]; })()"
    out = page(
        tmp_path,
        url,
        init,
        [
            {"op": "viewport", "w": 1280, "h": 900},
            wait(300),
            ev(geo),
            {"op": "viewport", "w": 700, "h": 900},
            wait(300),
            ev(geo),
            {"op": "viewport", "w": 320, "h": 900},
            wait(300),
            ev(geo),
        ],
    )
    clean(out)
    wide, mid, narrow = out["v"][-3:]
    assert wide[0] == "table-row" and len(set(wide[1])) == 1
    for g in (mid, narrow):
        assert (
            g[0] == "block" and g[1][1] > g[1][0] and g[1][1] == g[1][2] == g[1][3]
        )  # the title above the one sub line
        assert (
            g[2] == "table" and g[3] == "row" and g[4] <= 1 and g[5] is False and int(g[6]) >= 500
        )


# ---- PRIVACY: the no-titles test ----

TITLES = [
    "ZQX-TITLE secret page title",
    "https://private.example/secret?q=ZQX-SEARCH",
    "ZQX-SEARCH how to hide from my parents",
]


HOT = {
    "title": TITLES[0],
    "titles": TITLES,
    "url": TITLES[1],
    "urls": [TITLES[1]],
    "search": TITLES[2],
    "searches": [TITLES[2]],
    "site": "private.example",
    "top_sites": [{"site": "private.example", "title": TITLES[0]}],
    "pages": [{"title": TITLES[0], "url": TITLES[1]}],
}


PRIVATE_CHAT = {
    "title": "ZQX-TITLE a chat kept private",
    "app": "Claude",
    "date": "2026-11-02",
    "category": "health",
    **{k: v for k, v in HOT.items() if k != "title"},
}


HOT_VIEW = {
    **view(),
    **HOT,
    "settings": {**SETTINGS, **HOT},
    "history": {
        **HISTORY,
        **HOT,
        "sources": [
            {
                **CHROME,
                **HOT,
                "visits": 9,
                "first": "2026-09-01",
                "last": "2026-12-09",
                "dropped": 1,
                "private": 2,
            },
            {**COMET, **HOT},
        ],
    },
    "cloud": {**CLOUD, **HOT, "runs": [{**RUN, **HOT}]},
    "login": {**LOGIN, **HOT},
}


MARKS = ["ZQX", "private.example"]


LEAKS = """((marks) => {
  const bad = (s) => typeof s === 'string' && marks.some((m) => s.includes(m));
  const hits = [];
  for (const e of document.querySelectorAll('*')) {
    for (const a of e.attributes) if (bad(a.value) || bad(a.name)) hits.push(['attribute', e.tagName, a.name]);
    if (typeof e.value === 'string' && bad(e.value)) hits.push(['value', e.tagName, e.id]);
  }
  if (bad(document.title)) hits.push(['document.title']);
  const body = document.body.cloneNode(true);
  for (const c of body.querySelectorAll('#b-chats td[data-label=Chat]')) c.remove();  // the one exception: chat titles, while unlocked
  if (bad(body.textContent)) hits.push(['text']);
  for (const s of window.__said) if (bad(s)) hits.push(['live region']);
  for (const s of window.__console) if (bad(s)) hits.push(['console']);
  for (const t of [...document.querySelectorAll('.toast')]) if (bad(t.textContent)) hits.push(['toast']);
  return hits;
})(__MARKS__)""".replace("__MARKS__", json.dumps(MARKS))


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_no_title_url_or_search_reaches_the_page_locked_or_unlocked_except_chat_titles_while_unlocked(
    tmp_path, url
):
    """The page is drawn from an answer full of titles, addresses and searches (extra fields on the answer, the settings, the profiles,
    the cloud runs, the login and every chat row). While locked, nothing of them is in the DOM text, any attribute, any field value, a toast, a
    live region, the title or the console, even when the server also sent rows with its locked answer. Unlocked, only the chat title cells show a
    title; everything else stays clean. A job, a save and a refused unlock add none."""
    locked_with_rows = {**LOCKED, "rows": [PRIVATE_CHAT, PRIVATE_CHAT], **HOT}
    unlocked = {
        **NO_CHATS,
        "total": 2,
        "rows": [PRIVATE_CHAT, {**PRIVATE_CHAT, "title": "ZQX-TITLE second chat"}],
        "by_category": {"health": 2},
        **HOT,
    }
    init = setup(
        HOT_VIEW,
        locked_with_rows,
        **{
            "/api/home/unlock": {"unlocked": False, "message": "Private items stay hidden.", **HOT},
            "/api/browse/settings": {"ok": True, **HOT},
            "/api/browse/process": {"job": True, **HOT},
        },
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(LEAKS),
            ev("document.querySelectorAll('#b-chats td').length"),
            press("#b-chats", "Unlock Private"),
            wt("(" + TOASTS + ").includes('Private items stay hidden.')"),
            ev(LEAKS),
            click(
                "#b-vis [role=switch]"
            ),  # letting cloud apps read asks first, then applies at once
            wt("!!document.querySelector('#confirm-ok')"),
            click("#confirm-ok"),
            wt("(" + TOASTS + ").includes('Saved.')"),
            press("#b-actions", "Process now"),
            wait(300),
            ev(LEAKS),
            run(
                "window.__pages['0'] = "
                + json.dumps(unlocked)
                + "; window.__stub['/api/home/unlock'] = {unlocked: true}; 0"
            ),
            press("#b-chats", "Unlock Private"),
            wt("!!document.querySelector('#b-chats table')"),
            wait(200),
            ev(LEAKS),
            ev(
                "[...document.querySelectorAll('#b-chats td[data-label=Chat]')].map((c) => c.textContent)"
            ),
            ev(
                "[...document.querySelectorAll('#b-chats td')].map((c) => c.textContent).filter((t) => t.includes('ZQX')).length"
            ),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] == [] and v[1] == 0, v[0]  # locked, with rows in the answer: none drawn
    assert v[2] == [] and v[3] == [], (v[2], v[3])  # a refused unlock, a save, a job
    assert v[4] == [], v[4]  # unlocked: only the title cells carry a title
    assert v[5] == ["ZQX-TITLE a chat kept private", "ZQX-TITLE second chat"] and v[6] == 2


# ---- states through the accessibility harness (light, dark, forced colours, 320 px, 200 % zoom) ----

STATES = {
    "everything": (FULL, LOCKED),
    "scanned": (SCANNED, OPEN1),
    "no-browsers": (NONE_FOUND, NO_CHATS),
    "unlocked-chats": (view(), OPEN1),
    "empty": (
        view(
            history={"available": True, "imported": None, "scanned": False, "sources": []},
            login={"supported": False},
        ),
        NO_CHATS,
    ),
    "unavailable": (UNAVAILABLE, LOCKED),
    "receiver-on": (view(login={**LOGIN, "exists": True}), LOCKED),
}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(STATES))
def test_every_browsing_state_passes_the_accessibility_harness(tmp_path, url, state):
    v, chats = STATES[state]
    report = check_a11y(url + "#browse", tmp_path, ready_js=READY_B, init=setup(v, chats))
    assert report["problems"] == [], report["problems"]


AXE_RUN = "axe.run(document, {resultTypes: ['violations']}).then((x) => x.violations.filter((v) => ['serious', 'critical'].includes(v.impact)).map((v) => v.id + ' ' + v.nodes.map((n) => n.target.join(' ')).join(';')))"


# axe reads the colours on screen: after the scheme flips, the 100 to 160 ms colour transitions of buttons and chips (and an open list's own
# animation) must have ended, or it reads a colour half way between the two schemes. Two frames first, so the flip's transitions have started
SETTLED_FRAMES = ev("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))") | {
    "skip": True
}


SETTLED = wt(
    "document.getAnimations().every((a) => a.playState !== 'running' || !isFinite(a.effect.getComputedTiming().endTime))"
)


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
    """A select's list, the hours error, the unlocked table after Show more, a toast."""
    init = setup(FULL, LOCKED, pages(o2=OPEN2), **{"/api/home/unlock": {"unlocked": True}})
    steps = [ev(AXE.read_text(encoding="utf-8")) | {"skip": True}]
    for _name, open_steps, close_steps in [
        (
            "select list",
            [
                click("#b-aud-adult"),
                wt("!!document.querySelector('.k-pop[data-open] .k-pop-item')"),
                wait(300),
            ],
            [key("Escape", "Escape", 27), wait(300)],
        ),
        (
            "hours error",
            [commit("#b-auto", "999"), wt("!!document.querySelector('#b-auto-err')"), wait(200)],
            [],
        ),
        (
            "unlocked table",
            [
                run("window.__pages['0'] = " + json.dumps(OPEN1) + "; 0"),
                press("#b-chats", "Unlock Private"),
                wt("!!document.querySelector('#b-chats table')"),
                wait(300),
            ],
            [],
        ),
        (
            "more rows",
            [
                press("#b-chats", "Show more"),
                wt("document.querySelectorAll('#b-chats tbody tr').length === 3"),
                wait(300),
            ],
            [],
        ),
    ]:
        for scheme, mode in (("light", LIGHT), ("dark", DARK)):
            if scheme == "light":
                steps += open_steps
            steps += [mode, wait(150), SETTLED_FRAMES, SETTLED, ev(AXE_RUN)]
        steps += [LIGHT] + close_steps
    out = page(tmp_path, url, init, steps)
    clean(out)
    found = [v for v in out["v"] if isinstance(v, list)]
    assert len(found) == 8 and not any(found), [v for v in found if v]


# ---- motion: under reduced motion nothing animates after any action ----

# reduced motion keeps the fades (opacity and colours) and drops everything that moves: any other animation or transition is a failure
ANIMS = "document.getAnimations().filter((a) => !(a instanceof CSSTransition) || !/^(opacity|background-color|color|border-color|outline-color|fill|stroke)$/.test(a.transitionProperty)).map((a) => a.animationName || a.transitionProperty || a.constructor.name)"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_under_reduced_motion_no_animation_runs_after_any_action(tmp_path, url):
    init = setup(
        FULL,
        LOCKED,
        pages(o2=OPEN2),
        **{
            "/api/browse/settings": {"ok": True},
            "/api/home/unlock": {"unlocked": True},
            "/api/browse/process": {"job": True},
            "/api/browse/auto": {"ok": True},
        },
    )
    none = ev(ANIMS)
    out = page(
        tmp_path,
        url,
        init,
        [
            click("#b-vis [role=switch]"),
            wt("!!document.querySelector('#confirm-ok')"),
            click("#confirm-ok"),
            wait(400),
            none,
            click("#b-aud-health"),
            wt("!!document.querySelector('.k-pop[data-open] .k-pop-item')"),
            wait(300),
            none,
            key("Escape", "Escape", 27),
            wait(300),
            none,
            typ("#b-domains", "x.example.net"),
            run(
                "document.activeElement.blur(); true"
            ),  # the list applies when its field loses focus
            wt("(" + TOASTS + ").includes('Saved.')"),
            wait(400),
            none,
            run("window.__pages['0'] = " + json.dumps(OPEN1) + "; 0"),
            press("#b-chats", "Unlock Private"),
            wt("document.querySelectorAll('#b-chats tbody tr').length === 2"),
            wait(400),
            none,
            press("#b-chats", "Show more"),
            wt("document.querySelectorAll('#b-chats tbody tr').length === 3"),
            wait(400),
            none,
            commit("#b-auto", "999"),
            wait(400),
            none,
            commit("#b-auto", "5"),
            wait(900),
            none,
            press("#b-actions", "Process now"),
            wait(500),
            none,
        ],
        reduced=True,
    )
    clean(out)
    lists = [x for x in out["v"] if isinstance(x, list)]
    assert lists and all(x == [] for x in lists), lists


# ---- the source: text only, one fetch path, shared kit ----


def test_the_browse_sources_have_no_html_sinks_no_second_fetch_and_no_middle_dots():
    files = (SRC / "screens" / "browse.tsx", SRC / "HistoryRows.tsx", SRC / "browse.css")
    for f in files:
        t = f.read_text(encoding="utf-8")
        for bad in (
            "innerHTML",
            "dangerouslySetInnerHTML",
            "eval(",
            "outerHTML",
            "insertAdjacentHTML",
            "document.write",
            "<style",
            'style="',
            "transition: none",
            "console.",
            "localStorage",
            "sessionStorage",
        ):
            assert bad not in t, (f.name, bad)
        for ch in ("·", "→", "↻", "•"):
            assert ch not in t, (f.name, repr(ch))
    t = (SRC / "screens" / "browse.tsx").read_text(encoding="utf-8")
    assert (
        "fetch(" not in t
        and len(re.findall(r"\bapi[<(]", t)) == 1
        and "/api/browse/private-chats?offset=" in t
    )  # the paged chat list is the one read besides the lifecycle
    assert (
        "post(" in t
        and "loadSection('browse')" in t
        and "<SettingsRow" in t
        and "Hide ID numbers" not in t
    )
    assert (
        "toast(" not in t.replace("toast.ok(", "").replace("toast.error(", "") or "toast(m)" in t
    )  # the shell's toast only
    assert re.search(
        r"^import .*Pick.* from '../settings/ui';$", t, re.MULTILINE
    )  # the one Select the settings pages share, not a second
    css = re.sub(
        r"/\*.*?\*/", "", (SRC / "browse.css").read_text(encoding="utf-8"), flags=re.DOTALL
    )
    assert (
        "#" not in css and "!important" not in css and "ellipsis" not in css
    )  # tokens only; titles wrap
    assert "'/api/browse/private-chats" in t and "browse:" in (SRC / "screens.ts").read_text(
        encoding="utf-8"
    )


# ---- screenshots: KEEPFOLD_SHOTS=<folder> (default D:/tmp/pt/w3dbro-shots), light, dark and forced colours at 1440 and 320 px ----

SHOT_STATES = {
    "everything": (FULL, LOCKED, []),
    "scanned-unlocked": (SCANNED, OPEN1, []),
    "no-browsers": (NONE_FOUND, NO_CHATS, []),
    "unavailable": (UNAVAILABLE, LOCKED, []),
    "hours-error": (
        view(),
        LOCKED,
        [commit("#b-auto", "999"), wt("!!document.querySelector('#b-auto-err')")],
    ),
}


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("state", list(SHOT_STATES))
def test_screenshots_of_the_browsing_states(tmp_path, url, state):
    SHOTS.mkdir(parents=True, exist_ok=True)
    v, chats, pre = SHOT_STATES[state]
    steps = list(pre)
    for scheme, features in (
        ("light", [{"name": "prefers-color-scheme", "value": "light"}]),
        ("dark", [{"name": "prefers-color-scheme", "value": "dark"}]),
        (
            "forced",
            [
                {"name": "prefers-color-scheme", "value": "light"},
                {"name": "forced-colors", "value": "active"},
            ],
        ),
    ):
        for w, h in ((1440, 3600), (320, 9000)):
            steps += [
                {"op": "media", "features": features},
                {"op": "viewport", "w": w, "h": h},
                wait(500),
                {"op": "shot", "path": str(SHOTS / f"browse-{state}-{scheme}-{w}.png")},
            ]
    out = page(tmp_path, url, setup(v, chats), steps)
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_toast_close_button_is_never_tabbable_inside_an_aria_hidden_subtree(tmp_path, url):
    """Base UI marks a toast's Close aria-hidden while the stack is not expanded, yet it stays tabbable: axe aria-hidden-focus, and a
    screen reader tabs to a button it cannot hear. One toast at a time, so Close stays exposed, with a modal list open or not."""
    init = setup(
        FULL,
        LOCKED,
        fnstub("/api/browse/settings", "{status: 400, json: {error: 'domain list is too long'}}"),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            typ("#b-domains", "edited.example.net"),
            run(
                "document.activeElement.blur(); true"
            ),  # the list applies when its field loses focus
            wt("(" + TOASTS + ").includes('domain list is too long')"),
            wait(300),
            ev("document.querySelector('.toast-x').closest('[aria-hidden=true]') === null"),
            click("#b-aud-adult"),
            wt("!!document.querySelector('.k-pop[data-open] .k-pop-item')"),
            wait(300),
            ev("document.querySelector('.toast-x').closest('[aria-hidden=true]') === null"),
        ],
    )
    clean(out)
    assert out["v"][-2:] == [True, True], out["v"]
