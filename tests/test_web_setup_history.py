# ruff: noqa: E501, F811
"""Setup in the real browser: the history cards, upload, git row, watch form and unticks.
Part 2 of 5; the shared setup is in _web_setup_helpers.py."""

import copy
import json
import re

import pytest
from _web_setup_helpers import (  # noqa: F401  (fixtures)
    SRC,
    act,
    base,
    clean,
    page,
    sp,
    uw,
    variant,
)
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    TOASTS,
    click,
    ev,
    live,
    url,
    wait,
)
from _web_status_helpers import fnstub
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


FILE = "(name, mb) => { const dt = new DataTransfer(); dt.items.add(new File([new Uint8Array(mb * 2 ** 20)], name)); const i = document.querySelector('#imp-file'); i.files = dt.files; i.dispatchEvent(new Event('change', {bubbles: true})); return 1; }"


GUIDE_JOB = """(o) => ({job: {name: 'Checking the file', section: 'setup', running: false, cancellable: false, line: '', seconds: 1, error: null, progress: null,
  result: window.__last === '/api/import/run' ? {ok: true, lines: ['Added 3 notes.'], counts: {notes: 3}} : window.__prev || {found: true, lines: ['3 notes found'], note: 'Pages stay private.', tier: 'cloud'}}})"""


def hist_page(tmp_path, url, p, steps, *more, **routes):
    q = copy.deepcopy(p)
    return page(
        tmp_path,
        url,
        sp(q, *more, **routes),
        [uw("!!document.querySelector('#card-chatgpt')"), *steps],
        ready="!!document.querySelector('#step-history')",
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_history_cards_are_a_grid_one_guide_opens_under_its_row_and_walks_three_steps(
    tmp_path, url, base
):
    p = variant(base, vault=1, connect=1, embed=1)
    p["imports"] = {
        "claude": {"count": 12, "when": "2026-11-30T10:00:00Z"},
        "chatgpt": {"count": 0, "when": ""},
    }
    cols = (
        "getComputedStyle(document.querySelector('.gcards')).gridTemplateColumns.split(' ').length"
    )
    start = lambda i: f"document.querySelector('#card-{i} .k-btn').click(); 0"  # noqa: E731
    out = hist_page(
        tmp_path,
        url,
        p,
        [
            ev("[...document.querySelectorAll('.gcard')].map((c) => c.id.slice(5))"),
            ev(cols),
            ev(
                "[...document.querySelectorAll('.gcard')].slice(0, 2).map((c) => [c.querySelector('.gcard-name').textContent, (c.querySelector('.gcard-stat') || {}).textContent])"
            ),
            ev(
                "[...document.querySelectorAll('.gcard .k-btn')].slice(0, 3).map((b) => [b.textContent, b.getAttribute('aria-label'), b.getAttribute('aria-expanded')])"
            ),
            act(start("notes")),
            wait(400),
            ev(
                "[document.querySelector('#guide-panel').previousElementSibling.id, Math.abs(document.querySelector('#guide-panel').getBoundingClientRect().left - document.querySelector('.gcard').getBoundingClientRect().left) < 2 && Math.abs(document.querySelector('#guide-panel').getBoundingClientRect().right - document.querySelector('.gcard:nth-child(2)').getBoundingClientRect().right) < 2, document.querySelector('#card-notes .k-btn').textContent, document.querySelector('#card-notes .k-btn').getAttribute('aria-expanded'), document.querySelectorAll('#guide-panel').length]"
            ),
            ev(
                "[...document.querySelectorAll('.gsteps > li')].map((l) => [l.textContent.slice(0, 20), l.getAttribute('aria-current'), l.className, !!l.querySelector('.gstep-b')])"
            ),
            ev(
                "[document.querySelector('.gstep-b ol').children.length, document.querySelector('.gstep-b a').getAttribute('href'), document.querySelector('.gstep-b a').getAttribute('aria-label'), [...document.querySelectorAll('.gstep-b .help')].map((h) => h.textContent)]"
            ),
            act(start("chatgpt")),
            wait(300),
            ev(
                "[document.querySelectorAll('#guide-panel').length, document.querySelector('#card-notes .k-btn').textContent, document.querySelector('#card-chatgpt .k-btn').textContent, document.querySelector('.gsteps > li.on .gstep-t').textContent]"
            ),  # one panel at a time
            act("__btn('.gstep-b', 'I have the file').click(); 0"),
            wait(300),
            ev(
                "[...document.querySelectorAll('.gsteps > li')].map((l) => [l.className, l.getAttribute('aria-current'), !!l.querySelector('.glyph')])"
            ),
            ev(
                "[document.querySelector('.drop strong').textContent, document.querySelector('.drop label').textContent, document.querySelector('.drop label input').id, document.querySelector('.drop label input').type, getComputedStyle(document.querySelector('.drop')).borderStyle, document.querySelector('.drop').getBoundingClientRect().height >= 120, document.querySelector('#imp-path').placeholder, document.querySelector('label[for=imp-path]').textContent]"
            ),
            act("__btn('.gstep-b', 'Check this file').click(); 0"),
            wait(300),
            ev(
                "[window.__posts.length, document.querySelector('.toast-msg') && document.querySelector('.toast-msg').textContent]"
            ),
            act("__set('#imp-path', 'C:\\\\Downloads\\\\chatgpt.zip')"),
            act("__btn('.gstep-b', 'Check this file').click(); 0"),
            wait(600),
            ev(
                "[window.__posts, [...document.querySelectorAll('.gfound p:not(.help)')].map((p) => p.textContent), document.querySelector('.gfound .help') && document.querySelector('.gfound .help').textContent, !!document.querySelector('#imp-tier'), document.querySelector('#imp-tier') && document.querySelector('#imp-tier').getAttribute('aria-label'), document.querySelector('#imp-tier') && document.querySelector('#imp-tier').textContent]"
            ),
            ev(
                "[...document.querySelectorAll('.gstep-b .k-btn')].map((b) => [b.textContent, b.dataset.variant])"
            ),
            click("#imp-tier"),
            uw("!!document.querySelector('.k-pop[data-open] .k-pop-item')"),
            wait(250),
            ev("[...document.querySelectorAll('.k-pop [role=option]')].map((o) => o.textContent)"),
            click(".k-pop-item[data-opt='local']"),
            wait(250),
            act("__btn('.gstep-b', 'Import').click(); 0"),
            wait(700),
            ev(
                "[window.__posts.slice(1), [...document.querySelectorAll('.gstep-b pre, .gstep-b table td')].map((x) => x.textContent), [...document.querySelectorAll('.gstep-b .k-btn')].map((b) => b.textContent)]"
            ),
            act("__btn('.gstep-b', 'Done').click(); 0"),
            wait(400),
            ev(
                "[document.querySelectorAll('#guide-panel').length, document.querySelector('#card-chatgpt .k-btn').textContent]"
            ),
        ],
        fnstub("/api/job", GUIDE_JOB),
        **{"/api/import/preview": {}, "/api/import/run": {}},
    )
    clean(out)
    v = out["v"]
    assert v[0] == [
        "claude",
        "chatgpt",
        "gemini",
        "perplexity",
        "google-activity",
        "notes",
        "calendar",
        "docs",
        "repos",
        "highlights",
        "mail",
        "selfchat",
        "location",
        "photos",
        "spotify",
        "voice-memos",
        "anki",
        "browser",
    ]  # the 18 sources
    assert v[1] == 2  # Two columns of rows at 1440
    assert (
        v[2][0] == ["Claude (claude.ai)", "imported 12 on 2026-11-30"] and v[2][1][1] == "Not yet"
    )  # A chip
    assert v[3] == [
        ["Start", "Start: Claude (claude.ai)", "false"],
        ["Start", "Start: ChatGPT", "false"],
        ["Start", "Start: Gemini", "false"],
    ]
    assert v[4][0] == "card-notes"  # the last card of its row of two
    assert (
        v[4][1] is True and v[4][2] == "Close" and v[4][3] == "true" and v[4][4] == 1
    )  # the panel spans the grid, under the row of its card
    assert (
        v[5][0][1] == "step" and v[5][0][3] is True and v[5][1][3] is False and v[5][2][3] is False
    )  # aria-current on the current step, only its body shows
    assert (
        v[6][0] >= 2
        and v[6][1].startswith("https://")
        and v[6][2].startswith("Open ")
        and v[6][2].endswith("opens a website")
        and any("Typical wait: " in h for h in v[6][3])
        and any(h.startswith("The file to pick: ") for h in v[6][3])
    )
    assert (
        v[7][0] == 1 and v[7][1] == "Start" and v[7][2] == "Close" and v[7][3] == "Get your export"
    )  # Plain headings, the inner list is the only numbered one
    assert [x[:2] for x in v[8]] == [["done", None], ["on", "step"], ["", None]]
    assert v[8][0][2] is True  # a done step carries the filled glyph
    assert (
        v[9][:4] == ["Drop the file here", "Choose a file", "imp-file", "file"]
        and v[9][4] == "dashed"
        and v[9][5] is True
        and v[9][6] == "C:\\Users\\you\\Downloads\\export.zip"
        and v[9][7] == "Or paste its full path (a file or a folder)"
    )
    assert v[10] == [0, "Paste the path first."]  # an empty path sends nothing
    assert v[11][0] == [
        ["/api/import/preview", {"source": "chatgpt", "path": "C:\\Downloads\\chatgpt.zip"}]
    ]
    assert (
        v[11][1] == ["3 notes found"]
        and v[11][2] == "Pages stay private."
        and v[11][3] is True
        and v[11][4] == "ChatGPT: who may read it"
        and v[11][5] == "Cloud AI apps can read"
    )
    assert v[12] == [["Import", "primary"], ["Back", "secondary"]]
    assert v[13] == ["Don't save", "Local AI only", "Cloud AI apps can read"]
    assert v[14][0] == [
        [
            "/api/import/run",
            {"source": "chatgpt", "path": "C:\\Downloads\\chatgpt.zip", "tier": "local"},
        ]
    ]
    assert "Added 3 notes." in v[14][1] and "notes" in v[14][1] and "Done" in v[14][2]
    assert v[15] == [0, "Start"]  # Done closes the guide


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_upload_sends_the_file_raw_with_the_key_and_shows_the_busy_state_until_it_lands(
    tmp_path, url, base
):
    """test_app_js.py :495: a raw octet-stream POST with the key, the name URL-encoded (through the app's fetch helper, no XMLHttpRequest); while it is out the drop zone says Adding and the step bar
    stands empty with the words (no percent); a file over 4 GB is refused in the panel."""
    p = variant(base, vault=1, connect=1, embed=1)
    hold = "(o) => new Promise((r) => { window.__up = {m: o.method, h: o.headers, size: o.body && o.body.size}; window.__upDone = () => r({upload: 'u1'}); })"
    out = hist_page(
        tmp_path,
        url,
        p,
        [
            act("document.querySelector('#card-chatgpt .k-btn').click(); 0"),
            wait(300),
            act("__btn('.gstep-b', 'I have the file').click(); 0"),
            wait(300),
            act(f"({FILE})('my export.zip', 4)"),
            wait(300),
            ev(
                "[window.__up, document.querySelector('.drop strong').textContent, document.querySelector('#imp-file').disabled, document.querySelector('#up-bar').getAttribute('role'), document.querySelector('#up-bar').getAttribute('aria-valuenow'), document.querySelector('#up-bar').getAttribute('aria-valuetext'), !!document.querySelector('#up-text')]"
            ),
            act("window.__upDone(); 0"),
            wait(600),
            ev(
                "[window.__posts, !!document.querySelector('#up-bar'), document.querySelector('.gsteps > li.on .gstep-t').textContent]"
            ),
        ],
        fnstub("/api/job", GUIDE_JOB),
        fnstub("/api/import/upload", hold),
        **{"/api/import/preview": {}},
    )
    clean(out)
    v = out["v"]
    up = v[0][0]
    assert up["m"] == "POST" and up["size"] == 4 * 2**20
    assert (
        up["h"]["Content-Type"] == "application/octet-stream"
        and up["h"]["X-Keepfold-Name"] == "my%20export.zip"
        and "X-Keepfold-Token"
        in up[
            "h"
        ]  # still sent; the page opened by the ?t= link now holds no key (939c748d: the HttpOnly cookie carries it), so it is empty
    )
    assert v[0][1:] == [
        "Adding my export.zip…",
        True,
        "progressbar",
        "0",
        "Adding my export.zip…",
        False,
    ]  # the words and an empty step bar, no percent
    assert v[1] == [
        [
            ["/api/import/upload", {"file": "my export.zip", "size": 4 * 2**20}],
            ["/api/import/preview", {"source": "chatgpt", "upload": "u1"}],
        ],
        False,
        "Check and import",
    ]
    big = hist_page(
        tmp_path,
        url,
        p,
        [
            act("document.querySelector('#card-chatgpt .k-btn').click(); 0"),
            wait(300),
            act("__btn('.gstep-b', 'I have the file').click(); 0"),
            wait(300),
            act(
                "(() => { const i = document.querySelector('#imp-file'); Object.defineProperty(i, 'files', {value: [{name: 'big.zip', size: 5 * 2 ** 30}]}); i.dispatchEvent(new Event('change', {bubbles: true})); return 1; })()"
            ),
            wait(300),
            ev(
                "[window.__urls.filter((c) => c.includes('/api/import/upload')).length, document.querySelector('.gpanel .kr-detail') && document.querySelector('.gpanel .kr-detail').textContent]"
            ),
        ],
    )
    assert big["v"][-1] == [
        0,
        "The file is larger than 4 GB; unzip it and paste the path of the file inside instead.",
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_git_row_on_linux_shows_its_command_to_run_by_hand_and_no_install_button(
    tmp_path, url, base
):
    """(test_app_js.py::test_copy_hint_uses_cmd_on_mac, "Linux's Git row shows its command"): the app answers an install with no command of
    its own and one to show; on a Linux user agent the row says "Run this yourself:" with that text and a Copy, and offers no Install."""
    p = variant(base)
    p["git"] = {
        "found": False,
        "enabled": True,
        "install": {
            "run": None,
            "show": "sudo apt install git",
            "source": "Ubuntu's apt",
            "size": "about 60 MB",
            "page": "https://git-scm.com/downloads",
            "license": None,
        },
    }
    out = page(
        tmp_path,
        url,
        sp(p),
        [
            ev(
                "(() => { const s = document.querySelector('#step-vault'); return [[...s.querySelectorAll('.pad')].map((d) => d.querySelector('.soft') && d.querySelector('.soft').textContent), s.querySelector('pre').textContent, s.querySelector('.st-code .k-btn').textContent, [...s.querySelectorAll('button')].map((b) => b.textContent).filter((t) => t.startsWith('Install'))]; })()"
            ),
        ],
        useragent="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36",
        platform="Linux x86_64",
    )
    clean(out)
    pads, command, copy, installs = out["v"][0]
    assert (
        "Run this yourself:" in pads
        and command == "sudo apt install git"
        and copy == "Copy"
        and installs == []
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_every_history_card_starts_by_name_and_the_file_picker_takes_a_takeout_html(
    tmp_path, url, base
):
    """(test_app_js.py::test_app_js_boots_into_setup_and_upload_progress, "every history card's Start names its source") and
    (test_app.py::test_html_my_activity_uploads_for_google_activity_and_gemini, the picker's accept): the cards past Claude, ChatGPT and
    Gemini, Notes, Calendar, Browser history and Anki decks, say "Start" and name their source; the file picker accepts.html."""
    p = variant(base, vault=1, connect=1, embed=1)
    out = hist_page(
        tmp_path,
        url,
        p,
        [
            ev(
                "[...document.querySelectorAll('.gcard')].map((c) => [c.id, c.querySelector('.k-btn').textContent, c.querySelector('.k-btn').getAttribute('aria-label')])"
            ),
            act("document.querySelector('#card-chatgpt .k-btn').click(); 0"),
            wait(300),
            act("__btn('.gstep-b', 'I have the file').click(); 0"),
            wait(300),
            ev("document.querySelector('#imp-file').getAttribute('accept').split(',')"),
        ],
    )
    clean(out)
    cards, accept = out["v"]
    by = {c[0]: c[1:] for c in cards}
    assert all(c[1] == "Start" for c in cards)
    assert by["card-notes"] == ["Start", "Start: Notes (Obsidian, Notion or a folder)"]
    assert by["card-calendar"] == ["Start", "Start: Calendar (Google, Outlook or Apple)"]
    assert by["card-browser"] == ["Start", "Start: Browser history"]
    assert by["card-anki"] == ["Start", "Start: Anki decks"]
    assert (
        ".html" in accept and ".zip" in accept and ".json" in accept
    )  # a Takeout My Activity page is a file the picker offers


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_guide_says_what_failed_in_a_row_and_asks_for_the_search_model_before_any_import(
    tmp_path, url, base
):
    p = variant(base, vault=1, connect=1, embed=1)
    need = {"found": True, "need": "embed", "lines": ["Needs the search model."], "tier": None}
    out = hist_page(
        tmp_path,
        url,
        p,
        [
            act(
                "window.__prev = "
                + json.dumps(need)
                + "; document.querySelector('#card-notes .k-btn').click(); 0"
            ),
            wait(300),
            act("__btn('.gstep-b', 'I have the file').click(); 0"),
            wait(300),
            act("__set('#imp-path', 'C:\\\\x')"),
            act("__btn('.gstep-b', 'Check this file').click(); 0"),
            wait(600),
            ev("[...document.querySelectorAll('.gstep-b .k-btn')].map((b) => b.textContent)"),
            act("__btn('.gstep-b', 'Download the search model').click(); 0"),
            wait(300),
            ev("window.__posts.slice(-1)"),
            act(
                "window.__prev = {found: true, need: 'voice', lines: ['Needs the speech model.']}; __btn('.gstep-b', 'Check again').click(); 0"
            ),
            wait(600),
            ev("[...document.querySelectorAll('.gstep-b .k-btn')].map((b) => b.textContent)"),
        ],
        fnstub("/api/job", GUIDE_JOB),
        **{
            "/api/import/preview": {},
            "/api/setup/embed": {"job": True},
            "/api/setup/voice": {"job": True},
        },
    )
    clean(out)
    assert (
        out["v"][0] == ["Download the search model", "Check again", "Back"]
        and out["v"][1] == [["/api/setup/embed", {}]]
        and out["v"][2] == ["Install", "Check again", "Back"]
    )
    bad = {"status": 400, "json": {"error": "That is not an export."}}
    out = hist_page(
        tmp_path,
        url,
        p,
        [
            act("document.querySelector('#card-notes .k-btn').click(); 0"),
            wait(300),
            act("__btn('.gstep-b', 'I have the file').click(); 0"),
            wait(300),
            act("__set('#imp-path', 'C:\\\\x')"),
            act("__btn('.gstep-b', 'Check this file').click(); 0"),
            wait(600),
            ev(
                "[document.querySelector('.gpanel .kr-label').textContent, document.querySelector('.gpanel .kr-label .st-alert') !== null, document.querySelector('.gpanel .kr-detail').textContent, [...document.querySelectorAll('.gstep-b .k-btn')].map((b) => b.textContent), document.querySelector('.gsteps > li.on .gstep-t').textContent]"
            ),
        ],
        **{"/api/import/preview": bad},
    )
    clean(out)
    assert out["v"][0] == [
        "That did not work",
        True,
        "That is not an export.",
        ["Back"],
        "Check and import",
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_saved_unticks_start_unticked_and_the_import_sends_them(tmp_path, url, base):
    """test_app_js.py :1523: browse.skip_profiles starts unticked; Import sends the ticked keys as sources and the unticked as skip; ticking again moves it back."""
    p = variant(base, vault=1, connect=1, embed=1)
    p["history"] = {
        "available": True,
        "imported": None,
        "scanned": False,
        "done": False,
        "sources": [
            {"key": "chrome/Default", "browser": "chrome", "profile": "Default", "skip": True},
            {
                "key": "comet/Default",
                "browser": "comet",
                "profile": "Default",
                "skip": False,
                "visits": 1234,
                "first": "2026-01-01",
                "last": "2026-12-01",
                "dropped": 3,
                "private": 4,
            },
        ],
    }
    checked = "[...document.querySelectorAll('#guide-panel [role=checkbox]')].map((c) => [c.closest('.kr-row').id, c.getAttribute('aria-checked')])"
    out = hist_page(
        tmp_path,
        url,
        p,
        [
            act("document.querySelector('#card-browser .k-btn').click(); 0"),
            wait(400),
            ev(checked),
            ev(
                "[...document.querySelectorAll('#guide-panel .kr-row')].map((r) => [r.querySelector('.kr-label').textContent, (r.querySelector('.kr-val') || {}).textContent || null, (r.querySelector('.hrow-sub') || {}).textContent])"
            ),
            act("__btn('#guide-panel', 'Import my past history').click(); 0"),
            wait(300),
            click("#h-setup-chrome_Default [role=checkbox]"),
            wait(200),
            ev(checked),
            act("__btn('#guide-panel', 'Import my past history').click(); 0"),
            wait(300),
            act("__btn('#guide-panel', 'Scan (counts only)').click(); 0"),
            wait(300),
            ev(
                "[window.__posts, document.querySelector('#guide-panel .hrow-help').textContent, document.querySelector('#guide-panel .hrow-foot .hrow-sub').textContent]"
            ),
        ],
        **{"/api/browse/import": {"job": True}, "/api/browse/scan": {"job": True}},
    )
    clean(out)
    v = out["v"]
    assert v[0] == [["h-setup-chrome_Default", "false"], ["h-setup-comet_Default", "true"]]
    assert v[1] == [
        ["Chrome, Default", None, "Not counted yet: Scan reads the counts only."],
        [
            "Comet, Default",
            "1,234 visits",
            "From 2026-01-01 to 2026-12-01. The privacy filter would leave out 3 and keep 4 private.",
        ],
    ]
    assert v[2] == [["h-setup-chrome_Default", "true"], ["h-setup-comet_Default", "true"]]
    assert v[3][0] == [
        [
            "/api/browse/import",
            {"sources": ["comet/Default"], "skip": ["chrome/Default"], "from": "setup"},
        ],
        [
            "/api/browse/import",
            {"sources": ["chrome/Default", "comet/Default"], "skip": [], "from": "setup"},
        ],
        ["/api/browse/scan", {"from": "setup"}],
    ]
    assert (
        v[3][1] == "Unticked profiles are also left out of the automatic imports."
        and v[3][2] == "Never imported."
    )


WATCH = "[...document.querySelectorAll('#step-history .kr-row')].filter((r) => r.querySelector('.kr-label').textContent !== 'Watched folders').map((r) => [r.querySelector('.kr-label').textContent, (r.querySelector('.kr-val') || {}).textContent, r.querySelector('.kr-detail').textContent])"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_watch_form_offers_every_watched_source_resets_the_tier_per_kind_and_paths_are_text(
    tmp_path, url, base
):
    """test_app_js.py :488 and the watched folders: every source watch.py accepts, each source's last tier on a kind change, Stop watching, untrusted paths as text."""
    from keepfold import watch

    kinds = re.search(
        r"const WATCH_KINDS[^=]*= \{([^}]*)\}",
        (SRC / "setup" / "history.tsx").read_text(encoding="utf-8"),
    )
    assert tuple(re.findall(r"(\w+):", kinds.group(1))) == watch.SOURCES
    evil = "C:\\Papers <img src=x>"
    p = variant(base, vault=1, connect=1, embed=1)
    p["watched"] = {
        "rows": [
            {
                "path": evil,
                "source": "docs",
                "tier": "cloud",
                "missing": False,
                "last": {"at": "2026-12-01T10:02:33", "line": "3 files <b>read</b>"},
            },
            {"path": "D:\\Gone", "source": "notes", "tier": "local", "missing": True, "last": None},
        ],
        "tiers": {"docs": "cloud", "notes": "local"},
    }
    out = hist_page(
        tmp_path,
        url,
        p,
        [
            ev(WATCH),
            ev("document.querySelectorAll('#step-history img, #step-history b').length"),
            ev(
                "[...document.querySelectorAll('#step-history .kr-acts .k-btn[data-variant=ghost]')].map((b) => b.getAttribute('aria-label'))"
            ),
            click("#w-source"),
            uw("!!document.querySelector('.k-pop[data-open] .k-pop-item')"),
            wait(250),
            ev("[...document.querySelectorAll('.k-pop [role=option]')].map((o) => o.textContent)"),
            click(".k-pop-item[data-opt='notes']"),
            wait(250),
            ev(
                "[document.querySelector('#w-source').textContent, document.querySelector('#w-tier').textContent, document.querySelector('#w-source').getAttribute('aria-label'), document.querySelector('#w-tier').getAttribute('aria-label')]"
            ),
            act("__set('#w-path', 'D:\\\\Notes2')"),
            act("__btn('#step-history', 'Watch').click(); 0"),
            wait(400),
            ev("[window.__posts, " + TOASTS + "]"),
            act(
                "[...document.querySelectorAll('#step-history .kr-acts .k-btn[data-variant=ghost]')][0].click(); 0"
            ),
            wait(300),
            ev("window.__posts.slice(-1)"),
        ],
        **{"/api/import/watch/add": {}, "/api/import/watch/remove": {}},
    )
    clean(out)
    v = out["v"]
    assert (
        v[0]
        == [
            [evil, "Documents, Cloud AI apps can read", "2026-12-01 10:02: 3 files <b>read</b>"],
            [
                "D:\\Gone",
                "Notes, Local AI only",
                "Not found; kept, and checked again on the next pass.",
            ],
        ]
        and v[1] == 0
    )
    assert v[2] == [f"Stop watching: {evil}", "Stop watching: D:\\Gone"]
    assert v[3] == ["Documents", "Notes", "Code projects", "Calendar", "Zotero"]
    assert v[4] == [
        "Notes",
        "Local AI only",
        "What the folder holds",
        "Who may read its pages",
    ]  # the kind's own last choice
    assert v[5][0] == [
        [
            "/api/import/watch/add",
            {"path": "D:\\Notes2", "source": "notes", "tier": "local", "images": False},
        ]
    ] and v[5][1] == ["Watching it: the first pass runs within 10 minutes."]
    assert v[6] == [["/api/import/watch/remove", {"path": evil}]]
