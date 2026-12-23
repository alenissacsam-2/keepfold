# ruff: noqa: E501, F811
"""The reader in the real browser: wikilinks, blocks, columns, chat lists, relock and live deltas.
Part 2 of 3; the shared setup is in _web_dash_library_helpers.py."""

import json

import pytest
from _web_dash_helpers import (  # noqa: F401  (a fixture)
    PAGES,
    E,
    U,
    clean,
    run,
    url,
)
from _web_dash_library_helpers import (
    ACT,
    CHATS,
    ESC,
    FROM,
    HOSTILE,
    LIBTAB,
    RDR,
    READER,
    RELOCK,
    RH2,
    SAID,
    SECRET,
    TITLES,
    P,
    app,
    lib_home,
    tab,
)
from _web_shell_helpers import click, until, wait
from test_app import (  # noqa: F401  (a fixture)
    call,
    fakes,
)
from test_web_dash_brain import (  # noqa: F401  (a fixture)
    demo,
)
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


# ---- 6. the reader from every opener: focus on its h2, Esc closes, focus returns to the opener ----

TOAST = "(document.querySelector('.toast-msg') || {}).textContent || ''"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_wikilinks_requires_chips_missing_and_self_links_and_the_first_opener_stays(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            *LIBTAB,
            click("#ltable tbody tr:nth-child(3) .linkbtn"),
            U("open", RDR),
            E("first", RH2 + ".textContent"),
            E("links", "[...document.querySelectorAll('#rd-md .wl')].map((b) => b.textContent)"),
            E(
                "missing",
                "[...document.querySelectorAll('#rd-md .wl-missing')].map((b) => b.textContent)",
            ),
            E(
                "self_btn",
                "[...document.querySelectorAll('#rd-md button')].some((b) => b.textContent === 'Limits and continuity')",
            ),
            E(
                "self_text",
                "document.querySelector('#rd-md').textContent.includes('Limits and continuity itself')",
            ),
            # a wikilink opens that page in the same reader, focus on the new h2
            click("#rd-md .wl"),
            U("second", RH2 + ".textContent === 'Series'"),
            E("w_focus", ACT),
            E("w_one", "document.querySelectorAll('aside#reader').length"),
            E("w_body", READER),
            # Requires and Required by are chips that open pages
            click("#rd-md .wl"),
            U("back_to", RH2 + ".textContent === 'Limits and continuity'"),
            E(
                "chips",
                "[...document.querySelectorAll('#rd-concept .rd-chips button')].map((b) => b.textContent)",
            ),
            click("#rd-concept .rd-chips button"),
            U("req", RH2 + ".textContent === 'Series'"),
            E("r_focus", ACT),
            # the first opener is where focus goes back to, after two pages
            ESC,
            U("closed", "!" + RDR),
            E(
                "opener",
                "document.activeElement.classList.contains('linkbtn') && !!document.activeElement.closest('#ltable') && document.activeElement.textContent",
            ),
        ],
        init=app(),
    )
    v = out["by"]
    assert (
        v["first"] == "Limits and continuity"
        and v["links"] == ["Series"]
        and v["missing"] == ["ghost"]
        and v["self_btn"] is False
        and v["self_text"] is True
    )
    assert (
        v["second"]
        and v["w_focus"][0] == "H2"
        and v["w_one"] == 1
        and v["w_body"] == "notes/series"
        and v["r_focus"][0] == "H2"
    )
    assert v["chips"] == ["Series", "Rust ownership"] and v["opener"] == "Limits and continuity"
    clean(out)


# ---- 7/8. the page view and the concept block ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_concept_block_shows_every_field_and_the_page_view_every_part(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            *LIBTAB,
            click("#ltable tbody tr:nth-child(3) .linkbtn"),
            U("open", RDR),
            E(
                "meta",
                "[...document.querySelectorAll('#reader .rd-meta > *')].map((e) => e.textContent)",
            ),
            E(
                "acts",
                "[...document.querySelectorAll('#reader .rd-acts > *')].map((e) => [e.tagName, e.textContent.trim(), e.getAttribute('href')])",
            ),
            E("concept", "document.querySelector('#rd-concept').innerText"),
            E(
                "order",
                "(() => { const q = (s) => document.querySelector(s); const after = (a, b) => !!(q(a).compareDocumentPosition(q(b)) & Node.DOCUMENT_POSITION_FOLLOWING); return [after('#rd-md', '#rd-concept'), after('#rd-concept', '#reader details.rd-fold'), q('#reader details.rd-fold summary').textContent, !!q('#reader details.rd-fold .rd-props')]; })()",
            ),
            E("h3", "[...document.querySelectorAll('#reader h3')].map((h) => h.textContent)"),
            E(
                "ev",
                "[...document.querySelectorAll('#rd-concept .rd-ev li')].map((l) => l.innerText.replace(/\\s+/g, ' ').trim())",
            ),
            E("sum", "document.querySelector('.rd-sum').textContent"),
            E(
                "tags",
                "[...document.querySelectorAll('#rd-tags button')].map((b) => [b.textContent, b.getAttribute('aria-label')])",
            ),
            E(
                "props",
                "[...document.querySelectorAll('.rd-props tr')].map((r) => [r.querySelector('th').textContent, r.querySelector('td').textContent, r.querySelector('th').scope, r.querySelectorAll('td button').length])",
            ),
            E(
                "body_size",
                "[getComputedStyle(document.querySelector('#rd-md')).fontSize, getComputedStyle(document.querySelector('#rd-md')).maxWidth, document.querySelector('#rd-md').getBoundingClientRect().width <= 72 * 16]",
            ),
            E(
                "links",
                "[...document.querySelectorAll('#reader h3')].filter((h) => h.textContent === 'Links').map((h) => [...h.nextElementSibling.children].map((c) => [c.tagName, c.textContent]))",
            ),
            E(
                "back",
                "[...document.querySelectorAll('.rd-back li')].map((l) => [l.querySelector('button').textContent, l.querySelector('.muted').textContent])",
            ),
            E(
                "h2_style",
                "(() => { const s = getComputedStyle("
                + RH2
                + "); return [s.fontSize, s.fontWeight, s.overflowWrap, s.textOverflow]; })()",
            ),
            E(
                "scroll",
                "(() => { const r = document.querySelector('#reader'); return [getComputedStyle(r).overflowY, r.scrollHeight > r.clientHeight, r.getBoundingClientRect().top >= document.querySelector('.dtop').getBoundingClientRect().bottom - 1, Math.round(r.getBoundingClientRect().bottom) === innerHeight]; })()",
            ),
            # actions: Show in brain tells the brain; Copy prompt copies the id only and crossfades to a check
            E(
                "watch",
                "window.__bus = []; document.addEventListener('kf:brain-show', (e) => window.__bus.push(e.detail)); 1",
            ),
            click("#reader .rd-acts button:nth-child(1)"),
            E("show", "window.__bus.slice()"),
            E("shown_tab", "document.querySelector('[role=tab][aria-selected=true]').id"),
            tab("library"),
            until("!!document.querySelector('#ltable')"),
            click("#reader .rd-acts button:nth-child(3)"),
            U("copied", "window.__copied.length === 1"),
            E("copied", "window.__copied.slice()"),
            E(
                "check",
                "[...document.querySelectorAll('.rd-acts .ic-swap svg')].map((s) => s.hasAttribute('data-on'))",
            ),
            E(
                "btn_state",
                "document.querySelector('.rd-acts button:nth-child(3)').getAttribute('title')",
            ),
            # other kinds copy their own commands
            click("#reader .dbtn"),
            U("closed", "!" + RDR),
            click("#ltable tbody tr:nth-child(2) .linkbtn"),
            U("chat_open", RDR),
            click("#reader .rd-acts button:nth-child(3)"),
            U("copied2", "window.__copied.length === 2"),
            E("copied2", "window.__copied.slice(1)"),
            click("#reader .dbtn"),
            click("#lpresets [data-k=project]"),
            click("#ltable tbody tr:nth-child(1) .linkbtn"),
            U("proj_open", RDR),
            click("#reader .rd-acts button:nth-child(3)"),
            U("copied3", "window.__copied.length === 3"),
            E("copied3", "window.__copied.slice(2)"),
        ],
        init=app(),
    )
    v = out["by"]
    assert v["meta"] == ["Concept", "Maths", "1 Dec 2026", "Obsidian"]
    assert v["acts"] == [
        ["BUTTON", "Show in brain", None],
        ["A", "Open in Obsidian", "obsidian://open?vault=My%20Vault&file=notes%2Flimits.md"],
        ["BUTTON", "Copy prompt", None],
    ]
    c = v["concept"]
    assert (
        "Learning" in c
        and "Calculus › Limits area" in c
        and "refresh in 3 days" in c
        and "A topic you keep forgetting: forgotten 5 times" in c
        and "Usually answers in about 42 s" in c
    )
    assert (
        "Open mistakes" in c
        and "Sign slip" in c
        and "(3×)" in c
        and "Epsilon proofs" in c
        and "open" in c
    )
    assert v["h3"] == [
        "Open mistakes",
        "Evidence trail",
        "Requires",
        "Required by",
        "Problems",
        "Links",
        "Backlinks",
    ], v["h3"]
    # a concept leads with its own text: the status block follows the body, and the properties wait in a Details fold after it
    assert v["order"] == [True, True, "Details", True]
    assert v["ev"] == ["1 Dec ✓ correct quiz Claude", "2 Dec ✗ wrong problem Codex"]
    assert v["sum"] == "How a function behaves near a point." and v["tags"] == [
        ["#calculus", "Show pages tagged calculus in the Library"]
    ]
    assert v["props"] == [
        ["aliases", "epsilon limit", "row", 0],
        ["author", "Ada, Bo", "row", 0],
        ["see", "Series", "row", 1],
    ]
    assert v["body_size"][0] == "15px" and v["body_size"][2] is True
    assert v["links"] == [[["BUTTON", "Series"], ["SPAN", "ghost"]]]
    assert v["back"] == [["Series", "A series is a sum. Limits decide if it converges."]]
    assert (
        v["h2_style"][0] == "26px"
        and v["h2_style"][1] == "700"
        and v["h2_style"][2] == "anywhere"
        and v["h2_style"][3] == "clip"
    )
    assert v["scroll"] == ["auto", True, True, True] and v["show"] == ["notes/limits"]
    assert (
        v["copied"] == ["/keepfold learn notes/limits"]
        and v["check"] == [False, True]
        and v["copied2"] == ["/keepfold about chat-cache"]
        and v["copied3"] == ["/keepfold project projects/parser"]
    )
    clean(out)


# ---- the reader's place: the right column on the Library, over the page elsewhere, full width when narrow ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_reader_is_the_right_column_on_the_library_and_lies_over_other_tabs_and_over_the_page_when_narrow(
    tmp_path, url
):
    geo = "(() => { const r = document.querySelector('#reader').getBoundingClientRect(), s = getComputedStyle(document.querySelector('#reader')); return [Math.round(r.left), Math.round(r.width), Math.round(r.top), s.boxShadow === 'none', Math.round(r.bottom) === innerHeight, Math.round(r.right) === document.documentElement.clientWidth]; })()"
    out = run(
        tmp_path,
        url,
        [
            *LIBTAB,
            click("#ltable tbody tr:nth-child(3) .linkbtn"),
            U("open", RDR),
            E("w1440", geo),
            E(
                "table1440",
                "Math.round(document.querySelector('#ltable').getBoundingClientRect().right) <= Math.round(document.querySelector('#reader').getBoundingClientRect().left)",
            ),
            {"op": "viewport", "w": 1200, "h": 900},
            E("w1200", geo),
            E(
                "table1200",
                "Math.round(document.querySelector('#ltable').getBoundingClientRect().right) <= Math.round(document.querySelector('#reader').getBoundingClientRect().left)",
            ),
            {"op": "viewport", "w": 800, "h": 900},
            E("w800", geo),
            {"op": "viewport", "w": 320, "h": 700},
            E("w320", geo),
            {"op": "viewport", "w": 1440, "h": 900},
            tab("home"),
            U("lifted", f"({geo})[3] === false"),
            E("home", geo),
            E("still", RDR),
            E(
                "dialog",
                "[document.querySelector('#reader').getAttribute('role'), document.querySelector('#reader').getAttribute('aria-modal'), document.querySelector('[inert]') === null]",
            ),
        ],
        init=app(),
    )
    v = out["by"]
    assert (
        v["w1440"][1] == 600
        and v["w1440"][5] is True
        and v["w1440"][3] is True
        and v["w1440"][4] is True
        and v["table1440"] is True
    )
    assert v["w1200"][1] == 480 and v["w1200"][5] is True and v["table1200"] is True
    assert v["w800"][0] == 0 and v["w800"][1] >= 780 and v["w320"][0] == 0 and v["w320"][1] >= 300
    assert (
        v["w800"][2] >= 56 - 1 and v["home"][1] == 600 and v["home"][3] is False
    )  # over another tab it is lifted
    assert v["still"] is True and v["dialog"] == [None, None, True]  # never a modal dialog
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_from_this_chat_lists_the_night_items_as_text_with_undo_and_announces_undone(tmp_path, url):
    rows = "[...document.querySelectorAll('#rd-from li')].map((l) => [[...l.querySelectorAll('span')].map((s) => s.textContent), [...l.querySelectorAll('button')].map((b) => [b.textContent, b.getAttribute('aria-label')])])"
    out = run(
        tmp_path,
        url,
        [
            *LIBTAB,
            click("#lpresets [data-k=chat]"),
            E("chats", TITLES),
            click("#ltable tbody tr:nth-child(1) .linkbtn"),
            U("open", RDR),
            U("box", "!!document.querySelector('#rd-from li')"),
            E("title", "document.querySelector('#rd-from h3').textContent"),
            E("rows", rows),
            E(
                "imgs",
                "document.querySelectorAll('#reader img, #rd-from a, #rd-from script').length",
            ),
            E("calls", "window.__calls.filter((c) => c.includes('/api/page/from'))"),
            click("#rd-from li:nth-child(1) button"),
            U("undone", "window.__undo.length === 1"),
            U("toast", f"({TOAST}) === 'Undone.'"),
            E("body", "window.__undo"),
            U("redrawn", "document.querySelectorAll('#rd-from li button').length === 1"),
            E("rows2", rows),
            E(
                "calls2",
                "window.__calls.filter((c) => c.includes('/api/page/from') || c.includes('/api/night/undo'))",
            ),
            # an empty box says what it is
            click("#reader .dbtn"),
            click("#ltable tbody tr:nth-child(2) .linkbtn"),
            U(
                "open2",
                "!!document.querySelector('#rd-from') && !!document.querySelector('#rd-from p')",
            ),
            E("empty", "document.querySelector('#rd-from p').textContent"),
        ],
        init=app(lib_home(CHATS), FROM),
    )
    v = out["by"]
    assert v["chats"] == ["Cache design chat", "An empty chat"]
    assert v["title"] == "From this chat" and v["imgs"] == 0
    filed, linked, old = v["rows"]
    assert filed[0] == [f"Filed under {HOSTILE}", "Night shift, 5 Dec"] and filed[1] == [
        ["Undo", f"Undo: Filed under {HOSTILE}"]
    ]  # the title is text: no tag, no image
    assert linked[0] == ["Linked: no-such-page", "Night shift, 5 Dec"] and linked[1] == [
        ["Undo", "Undo: Linked: no-such-page"]
    ]
    assert (
        old[0] == ["Filed under Maths hub", "Night shift, 4 Dec", "Undone or changed since"]
        and old[1] == []
    )
    assert v["body"] == [{"event": "e1", "page": "chat-cache"}]
    assert v["rows2"][0][0][2] == "Undone or changed since" and v["rows2"][0][1] == []
    assert v["calls"] == ["GET /api/page/from?id=chat-cache"] and v["calls2"][-1].startswith(
        "GET /api/page/from"
    )
    assert (
        v["empty"]
        == "Nothing yet. When the Night shift files or links this chat, it shows here with Undo."
    )
    clean(out)


def blob_with_beacons() -> dict:
    """The smallest blob the reader reads: three pages, the chat in an unsorted ring that has a beacon to Maths, and a near table."""
    import base64
    import struct

    near = [2, 1, *[65535] * 6, *[65535] * 8, *[65535] * 8]

    def b64(raw: bytes) -> str:
        return base64.b64encode(raw).decode()

    return {
        "version": 4,
        "lobes": [
            {
                "id": "archive",
                "title": "Unsorted chats",
                "kind": "topic",
                "count": 1,
                "archive": True,
            },
            {"id": "c1", "title": "Maths", "kind": "topic", "count": 2},
        ],
        "nodes": {
            "ids": ["chat-cache", "notes/series", "notes/rust"],
            "xyz": b64(struct.pack("<9f", *[0.0] * 9)),
            "lobe": b64(struct.pack("<3H", 0, 1, 1)),
            "weight": b64(struct.pack("<3f", 0.5, 0.5, 0.5)),
        },
        "near": {"ids": b64(struct.pack("<24H", *near))},
        "beacons": {"0": [1]},
    }


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_file_this_chat_under_and_similar_meaning_live_in_the_reader_from_the_blob(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            *LIBTAB,
            click("#lpresets [data-k=chat]"),
            click("#ltable tbody tr:nth-child(1) .linkbtn"),
            U("open", RDR),
            E(
                "file",
                "[...document.querySelectorAll('#rd-file button')].map((b) => [b.textContent.trim(), b.getAttribute('title')])",
            ),
            E("head", "document.querySelector('#rd-file h3').textContent"),
            E(
                "similar",
                "[...document.querySelectorAll('#rd-similar button')].map((b) => b.textContent)",
            ),
            click("#rd-file button"),
            U("copied", "window.__copied.length === 1"),
            E("copied", "window.__copied.slice()"),
            click("#rd-similar button"),
            U("next", RH2 + ".textContent === 'Rust ownership'"),
            E(
                "none",
                "[!!document.querySelector('#rd-file'), !!document.querySelector('#rd-similar')]",
            ),
        ],
        init=app(lib_home(CHATS, brain=blob_with_beacons())),
    )
    v = out["by"]
    assert v["head"] == "File this chat under…" and v["file"] == [
        ["Maths", "Copy: file this chat under Maths"]
    ]
    assert (
        v["similar"] == ["Rust ownership", "Series"]
        and v["copied"] == ["File the chat [[chat-cache]] under the topic [[c1]] in Keepfold."]
        and v["none"] == [False, False]
    )
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_relock_closes_an_open_private_page_and_says_so_and_none_of_its_text_stays(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            *LIBTAB,
            E("before", TITLES + ".length"),
            click("button[aria-label='Show private items']"),
            U("unlocked", TITLES + ".length === 11"),
            E("first", TITLES + "[0]"),
            click("#ltable tbody tr:nth-child(1) .linkbtn"),
            U("open", RDR),
            E(
                "text",
                "document.querySelector('#reader').textContent.includes("
                + json.dumps(SECRET)
                + ")",
            ),
            E("body", READER),
            # the server relocked (the 10 minutes ran out): the poll fetches the public home whole
            E(
                "flip",
                "window.__stub['/api/home/version'] = { v: 'v1', private: false, update: null }; 1",
            ),
            U("closed", "!" + RDR, 9000),
            U("said", SAID + " === 'That page is no longer shown.'", 3000),
            E("body2", READER),
            E(
                "gone",
                f"!document.body.innerText.includes({json.dumps(SECRET)}) && !document.body.innerText.includes('Private diary')",
            ),
            U("h1", "document.activeElement.tagName === 'H1'"),
            E("rows", TITLES + ".length"),
            E(
                "lock",
                "document.querySelector('[aria-label=\"Show private items\"]').getAttribute('aria-pressed')",
            ),
        ],
        init=app(lib_home(), RELOCK),
    )
    v = out["by"]
    assert (
        v["before"] == 10
        and v["first"] == "Private diary"
        and v["text"] is True
        and v["body"] == "private/diary"
    )
    assert (
        v["closed"] is True
        and v["said"] is True
        and v["body2"] is None
        and v["gone"] is True
        and v["rows"] == 10
        and v["lock"] == "false"
    )
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_page_removed_by_a_live_delta_closes_the_reader_the_same_way(tmp_path, url):
    keep = [p["id"] for p in P if p["id"] != "notes/series"]
    delta = f"window.__stub['/api/home/delta'] = {{ v: 'v2', pages: {{ upsert: [], removed: ['notes/series'], order: {json.dumps(keep)} }} }};"
    out = run(
        tmp_path,
        url,
        [
            *LIBTAB,
            click("#ltable tbody tr:nth-child(1) .linkbtn"),
            U("open", RDR),
            E("title", RH2 + ".textContent"),
            E(
                "flip",
                "window.__stub['/api/home/version'] = { v: 'v2', private: false, update: null }; 1",
            ),
            U("closed", "!" + RDR, 9000),
            U("said", SAID + " === 'That page is no longer shown.'", 3000),
            E("body", READER),
            U("rows", TITLES + ".length === 9"),
        ],
        init=app(lib_home(), delta),
    )
    v = out["by"]
    assert (
        v["title"] == "Series"
        and v["closed"] is True
        and v["said"] is True
        and v["body"] is None
        and v["rows"] is True
    )
    clean(out)


# ---- 11. a live delta keeps the reader's scroll and the table's focused row ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_live_delta_redraws_the_open_page_in_place_and_keeps_scroll_and_the_focused_row(
    tmp_path, url
):
    changed = {**P[0], "summary": "A new summary after the delta."}
    order = [p["id"] for p in P]
    delta = f"window.__stub['/api/home/delta'] = {{ v: 'v2', pages: {{ upsert: [{json.dumps(changed)}], removed: [], order: {json.dumps(order)} }} }};"
    out = run(
        tmp_path,
        url,
        [
            *LIBTAB,
            click("#ltable tbody tr:nth-child(3) .linkbtn"),
            U("open", RDR),
            E(
                "scroll",
                "(() => { const r = document.querySelector('#reader'); r.scrollTop = 300; return r.scrollTop; })()",
            ),
            E(
                "focus",
                "(() => { const b = document.querySelector('#ltable tbody tr:nth-child(5) .linkbtn'); b.focus(); window.__btn = b; window.__h2 = document.querySelector('#reader h2'); return b.textContent; })()",
            ),
            E(
                "flip",
                "window.__stub['/api/home/version'] = { v: 'v2', private: false, update: null }; 1",
            ),
            U(
                "summary",
                "document.querySelector('.rd-sum').textContent === 'A new summary after the delta.'",
                9000,
            ),
            wait(200),
            E(
                "after",
                "[document.querySelector('#reader').scrollTop, document.activeElement === window.__btn, document.querySelector('#reader h2') === window.__h2, document.querySelector('#ltable tbody tr:nth-child(5) .linkbtn') === window.__btn, "
                + RDR
                + "]",
            ),
            E(
                "sum_row",
                "document.querySelector('#ltable tbody tr:nth-child(3) .lib-sum').textContent",
            ),
        ],
        init=app(lib_home(), delta),
    )
    v = out["by"]
    assert (
        v["scroll"] == 300
        and v["after"] == [300, True, True, True, True]
        and v["sum_row"] == "A new summary after the delta."
    )
    clean(out)


# The Library page left the dashboard (its rows join the Brain list). The tests below drove that
# page and wait for its successor; the source checks and the ones that need no page of it stay live.
_MOVED = "the page moved out of the dashboard; the builder of its successor ports this test"


_KEEP = [
    "test_every_opener_goes_through_the_reader_bus_and_no_d3_placeholder_is_left",
    "test_no_html_sink_and_no_fetch_in_the_brain_list_and_the_reader_source",
    "test_the_quick_capture_boxs_hit_opens_the_reader_from_the_address",
]


for _name, _fn in list(globals().items()):
    if _name.startswith("test_") and _name not in _KEEP:
        globals()[_name] = pytest.mark.skip(reason=_MOVED)(_fn)
