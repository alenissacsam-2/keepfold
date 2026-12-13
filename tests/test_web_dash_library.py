# ruff: noqa: E501, F811
"""D3: the dashboard's Library (R21), the reader and the rest of the brain inspector (X6) in the React build
(web/src/dash/library, web/src/dash/reader), live (the page at /next-dash, under the app's CSP) and as a snapshot (a file under
the hash-only CSP), in a real headless Chrome or Edge driven by tests/shell_driver.cjs. They port the old dashboard's Library and
reader tests (INVENTORY R21 and X6: test_dashboard_js.py :547 :587 :750 :1241 :1306 :1660, test_dashboard.py) and add the S-9 list.
Skipped without node 22+ or a Chromium browser. The app's answers are stubbed in the page (window.__stub)."""

import json
import os
import re
from pathlib import Path

import pytest
from a11y_harness import check_a11y
from test_app import call, fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_dash import OPEN_PAL, PAGES, STUB, E, U, _snap, clean, run, serve, type_text, url  # noqa: F401  (a fixture)
from test_web_dash_brain import APP as BRAIN_APP
from test_web_dash_brain import BRAIN, TIME, demo  # noqa: F401  (a fixture)
from test_web_dash_brain import snap as brain_snap
from test_web_dash_home import APP as HOME_APP
from test_web_dash_home import CHAT_EVENTS, STREAM
from test_web_dash_home import rich as rich_home
from test_web_shell import click, key, until, wait
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src" / "dash"
SHOTS = Path(os.environ.get("KEEPFOLD_SHOTS", "D:/tmp/pt/d3lib-shots"))
READY = until("!!document.querySelector('#view-home h1')")

# ---- the data: a small vault with every kind, a concept with every field, a chat, and hostile text ----

HOSTILE = "<img src=x onerror=window.__pwn=1>"


def page(id, title, kind="note", cluster="c1", **kw) -> dict:
    return {"id": id, "title": title, "kind": kind, "cluster": cluster, "summary": None, "body": "", "tags": [], "props": {}, "links": [],
            "date": "2026-11-01", "updated": "2026-11-02", "source": "", "path": f"{id}.md", **kw}


P = [
    page("notes/limits", "Limits and continuity", "concept", date="2026-12-01", updated="2026-12-10", source="Obsidian", tags=["calculus"],
         summary="How a function behaves near a point.", links=["notes/series", "ghost"],
         props={"aliases": ["epsilon limit"], "author": ["Ada", "Bo"], "see": "[[notes/series]]"},
         body="A limit says where f(x) heads. See [[notes/series]], [[ghost]] and [[notes/limits]] itself, and **epsilon**.\n\nMore text.\n" + "\nA long line of the body.\n" * 60),
    page("notes/series", "Series", date="2026-12-05", updated="2026-12-06", body="# Series\n\nA series is a sum. [[notes/limits|Limits]] decide if it converges.\n- item", links=["notes/limits"]),
    page("notes/rust", "Rust ownership", cluster="c2", date="2026-10-10", updated="2026-12-11", source="Obsidian", summary="Who frees what.", body="Each value has one owner."),
    page("projects/parser", "Parser project", "project", cluster="c2", date="2026-09-01", updated="2026-09-02"),
    page("decisions/db", "Pick a database", "decision", date="2026-08-01", updated="2026-08-02"),
    page("chat-cache", "Cache design chat", "resource", cluster=None, date="2026-12-03", updated="2026-12-03", source="Claude", body="We talked about caches."),
    page("media/rust-talk", "A Rust talk", "resource", cluster="c2", date="2026-07-07", updated="2026-07-08", source="YouTube"),
    page("reading/book", "A book on types", "resource", date="2026-06-01", updated="2026-06-02", source="Pocket"),
    page("people/ada", "Ada", "person", cluster=None, date="2026-05-01", updated="2026-05-02"),
    page("topics/maths", "Maths hub", "note", date="2026-04-01", updated="2026-04-02", tags=["topic"]),
]
CLUSTERS = [{"id": "c1", "title": "Maths", "kind": "topic", "count": 7}, {"id": "c2", "title": "Rust", "kind": "topic", "count": 3}]
GRAPH = {"nodes": [
    {"id": "notes/limits", "title": "Limits and continuity", "kind": "concept", "state": "learning", "domain": "dom1", "area": "area1", "next_due": "2026-12-15"},
    {"id": "dom1", "title": "Calculus", "kind": "domain"}, {"id": "area1", "title": "Limits area", "kind": "area", "domain": "dom1"},
], "links": []}
DETAILS = {"notes/limits": {
    "leech": "A topic you keep forgetting: forgotten 5 times", "answer_secs": 42, "mistakes": ["m1"],
    "evidence": [{"day": "2026-12-01", "verdict": "correct", "item_type": "quiz", "source": "Claude"}, {"day": "2026-12-02", "verdict": "wrong", "item_type": "problem", "source": "Codex"}],
    "requires": ["notes/series"], "required_by": ["notes/rust"], "problems": [{"title": "Epsilon proofs", "status": "open"}]}}


def lib_home(pages=None, **over) -> dict:
    d = {"v": "v1", "as_of": "2026-12-12T14:05:00+05:30", "day": "2026-12-12", "owner": {"name": "Asha"}, "edition": "student", "studies": True,
         "pages": P if pages is None else pages, "clusters": CLUSTERS, "graph": GRAPH, "details": DETAILS, "mistakes": [{"id": "m1", "title": "Sign slip", "count": 3}],
         "vault_name": "My Vault", "help": {"commands_md": "", "glossary_md": ""}}
    return {**d, **over}


def app(home=None, extra: str = "") -> list:
    return [STUB, serve(home if home is not None else lib_home()) + HOME_APP + BRAIN_APP + extra]


def snap(tmp_path, home, name="lib.html") -> str:
    from datetime import datetime

    return _snap(tmp_path, {**home, "as_of": datetime.now().astimezone().isoformat(timespec="seconds"), "day": datetime.now().strftime("%Y-%m-%d")}, name)


SETV = "const setv = (sel, v, evt = 'input') => { const e = document.querySelector(sel); Object.getOwnPropertyDescriptor(e.constructor.prototype, 'value').set.call(e, v); e.dispatchEvent(new Event(evt, { bubbles: true })); };"
SLEEP = "const sleep = (ms) => new Promise((r) => setTimeout(r, ms));"


def A(js: str) -> str:
    return "(async () => {" + SETV + SLEEP + js + "})()"


def tab(name: str) -> dict:
    return click(f"#tab-{name}")


LIBTAB = [READY, tab("library"), until("!!document.querySelector('#ltable, .lib-empty')")]
TITLES = "[...document.querySelectorAll('#ltable tbody tr')].map((r) => r.querySelector('.lib-ttl .linkbtn').textContent)"
COUNT = "document.querySelector('#lcount').textContent"
ACT = "(() => { const a = document.activeElement; return a ? [a.tagName, a.id, a.textContent.trim().slice(0, 40), a.getAttribute('aria-label')] : null; })()"
RDR = "!!document.querySelector('#reader')"
RH2 = "document.querySelector('#reader h2')"
READER = "document.body.dataset.reader || null"
ESC = key("Escape", "Escape", 27)


def by_date(pages, key_="date", rev=True):
    s = sorted(pages, key=lambda p: p["title"].lower())
    return sorted(s, key=lambda p: p.get(key_) or p["updated"], reverse=rev)


# ---- the files: no HTML sink, one fetch site ----

def test_no_html_sink_and_no_fetch_in_the_library_and_the_reader_source():
    sinks = re.compile(r"dangerouslySetInnerHTML|innerHTML|outerHTML|insertAdjacentHTML|document\.write|createContextualFragment|eval\s*\(|new Function")
    files = [*sorted((SRC / "reader").glob("*.ts*")), *sorted((SRC / "library").glob("*.ts*")), SRC / "library.css"]
    assert len(files) >= 6
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert not sinks.search(text), p.name
        assert not re.search(r"\bfetch\(|XMLHttpRequest|setAttribute\(\s*[`'\"]style|<style", text), p.name
    # the one href the reader builds is the Obsidian one, from the vault's name and path, each encoded
    reader = (SRC / "reader" / "Reader.tsx").read_text(encoding="utf-8")
    assert re.findall(r"href=\{[^}]+\}", reader) == ["href={obsidianUrl(vault, p.path)}"]
    model = (SRC / "reader" / "model.ts").read_text(encoding="utf-8")
    assert "encodeURIComponent(vault)" in model and "encodeURIComponent(path)" in model


def test_every_opener_goes_through_the_reader_bus_and_no_d3_placeholder_is_left():
    for p in sorted(SRC.rglob("*.ts*")):
        text = p.read_text(encoding="utf-8")
        assert "openPage" not in text, p.name
        assert not re.search(r"\bD3\b.*(draws|builds|waits)|until D3|waits for the reader", text), p.name
    assert "readerBus" in (SRC / "reader" / "bus.ts").read_text(encoding="utf-8")


# ---- 1. search: the weights, every word, the 160 ms debounce, Enter ----

@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_search_weights_every_word_the_debounce_and_enter(tmp_path, url):
    pages = [
        page("a", "Plain A", body="the zeta word is only in the body"), page("b", "Plain B", summary="a zeta in the summary"),
        page("c", "Plain C", props={"aliases": ["zeta alias"]}), page("d", "Zeta in the title"), page("e", "Other", body="nothing here"),
        page("f", "Both", body="zeta and omega"), page("g", "Omega only", body="omega"),
    ]
    out = run(tmp_path, url, [
        *LIBTAB,
        # the palette and the Library use one function: the weight order is the palette's list order
        *OPEN_PAL, *type_text("zeta"), U("rows", "document.querySelectorAll('[cmdk-item]').length === 5"),
        E("ranked", "[...document.querySelectorAll('[cmdk-item] .pal-ttl')].map((t) => t.textContent)"),
        ESC, U("closed", "!document.querySelector('.palette')"),
        E("all", COUNT),
        # the debounce: nothing yet at once, the filter by 160 ms
        E("typed", A("setv('#lq', 'zeta'); const a = document.querySelectorAll('#ltable tbody tr').length; await sleep(60); const b = document.querySelectorAll('#ltable tbody tr').length; await sleep(250); return [a, b, document.querySelectorAll('#ltable tbody tr').length, document.querySelector('#lcount').textContent]; ")),
        # every word must hit: two words that no one page holds together in a different place still need both
        E("two", A("setv('#lq', 'zeta omega'); await sleep(350); return [" + TITLES + ", document.querySelector('#lcount').textContent]; ")),
        # Enter flushes the debounce at once
        E("enter", A("setv('#lq', 'omega'); document.querySelector('#lq').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))); return " + TITLES + "; ")),
        E("label", "[document.querySelector('label[for=lq]').textContent, document.querySelector('#lq').type]"),
        E("cleared", A("setv('#lq', ''); await sleep(350); return document.querySelector('#lcount').textContent; ")),
    ], init=app(lib_home(pages)))
    v = out["by"]
    assert v["ranked"] == ["Zeta in the title", "Plain C", "Plain B", "Both", "Plain A"]  # title 4, alias 3, summary 2, body 1 (a tie by title)
    assert v["all"] == "7 of 7 pages"
    assert v["typed"][:2] == [7, 7] and v["typed"][2:] == [5, "5 of 7 pages"]
    assert v["two"] == [["Both"], "1 of 7 pages"]
    assert v["enter"] == ["Both", "Omega only"]
    assert v["label"] == ["Search titles, summaries and text", "search"] and v["cleared"] == "7 of 7 pages"
    clean(out)


# ---- 2. the filters, the count line, Show 100 more ----

@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_presets_topic_select_tag_and_topic_chips_and_the_count_line(tmp_path, url):
    pressed = "[...document.querySelectorAll('#lpresets button')].filter((b) => b.getAttribute('aria-pressed') === 'true').map((b) => b.textContent)"
    out = run(tmp_path, url, [
        *LIBTAB,
        E("presets", "[...document.querySelectorAll('#lpresets button')].map((b) => b.textContent)"), E("group", "[document.querySelector('#lpresets').getAttribute('role'), document.querySelector('#lpresets').getAttribute('aria-label')]"),
        E("p0", pressed), E("n0", COUNT),
        click("#lpresets [data-k=project]"), E("projects", TITLES), E("p1", pressed),
        click("#lpresets [data-k=note]"), E("notes", TITLES),
        click("#lpresets [data-k=decision]"), E("decisions", TITLES),
        click("#lpresets [data-k=reading]"), E("reading", TITLES),
        click("#lpresets [data-k=chat]"), E("chats", TITLES),
        click("#lpresets [data-k=youtube]"), E("youtube", TITLES),
        click("#lpresets [data-k=person]"), E("people", TITLES),
        click("#lpresets [data-k=topic]"), E("topics", TITLES),
        # a pressed chip pressed again stays chosen (a single choice)
        click("#lpresets [data-k=topic]"), E("p2", pressed),
        click("#lpresets [data-k=all]"),
        # the topic select
        E("opts", "[...document.querySelectorAll('#llobe option')].map((o) => o.textContent)"), E("sel_label", "document.querySelector('label[for=llobe]').textContent"), E("dis", "document.querySelector('#llobe').disabled"),
        E("pick", A("setv('#llobe', 'c2', 'change'); await sleep(100); return [" + TITLES + ", document.querySelector('#lcount').textContent, document.querySelector('#llobe-chip').textContent]; ")),
        click("#llobe-chip button"), E("topic_cleared", [COUNT][0] + " + '|' + !!document.querySelector('#llobe-chip')"),
        # a topic chip in a row filters by that topic
        click("#ltable tbody tr:first-child .lib-topic"), E("row_chip", "[document.querySelector('#llobe').value, document.querySelector('#llobe-chip button').textContent, document.querySelector('#llobe-chip button').getAttribute('aria-label')]"),
        click("#llobe-chip button"),
        # the tag chip from the reader sets the tag and switches to the Library; Clear tag
        click("#ltable tbody tr:nth-child(3) .linkbtn"), U("rd", RDR), click("#rd-tags button"), E("tag", "[document.querySelector('#ltag').textContent, " + COUNT + ", " + TITLES + "]"),
        E("ltag_btn", "document.querySelector('#ltag button').textContent"), click("#ltag button"), E("tag_gone", "!!document.querySelector('#ltag') + '|' + " + COUNT),
    ], init=app())
    v = out["by"]
    assert v["presets"] == ["All", "Projects", "Notes", "Decisions", "Reading", "Chats", "YouTube", "People", "Topics"]
    assert v["group"] == ["group", "Show"] and v["p0"] == ["All"] and v["n0"] == "10 of 10 pages" and v["p1"] == ["Projects"] and v["p2"] == ["Topics"]
    assert v["projects"] == ["Parser project"] and v["notes"] == ["Series", "Rust ownership", "Maths hub"]
    assert v["decisions"] == ["Pick a database"] and v["reading"] == ["A book on types"] and v["chats"] == ["Cache design chat"]
    assert v["youtube"] == ["A Rust talk"] and v["people"] == ["Ada"] and v["topics"] == ["Maths hub"]
    assert v["opts"] == ["All topics", "Maths (7)", "Rust (3)"] and v["sel_label"] == "Topic" and v["dis"] is False
    assert v["pick"][0] == ["Rust ownership", "Parser project", "A Rust talk"] and v["pick"][1] == "3 of 10 pages" and v["pick"][2].startswith("Filtered by Rust") and "×" not in v["pick"][2]
    assert v["pick"][2].endswith("Clear topic filter")
    assert v["topic_cleared"] == "10 of 10 pages|false"
    assert v["row_chip"][0] == "c1" and v["row_chip"][1] == "Clear topic filter"
    assert v["tag"][0] == "#calculusClear tag" and v["tag"][1] == "1 of 10 pages" and v["tag"][2] == ["Limits and continuity"] and v["ltag_btn"] == "Clear tag" and v["tag_gone"] == "false|10 of 10 pages"
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_topic_select_is_disabled_with_no_topics_and_the_cut_line_shows_the_first_100_and_more(tmp_path, url):
    many = [page(f"p/{i:03d}", f"Page {i:03d}", cluster=None, date=f"2026-01-{1 + i % 28:02d}", updated=f"2026-02-{1 + i % 28:02d}") for i in range(230)]
    out = run(tmp_path, url, [
        *LIBTAB,
        E("n", COUNT), E("rows", "document.querySelectorAll('#ltable tbody tr').length"), E("dis", "document.querySelector('#llobe').disabled"), E("opts", "document.querySelectorAll('#llobe option').length"),
        E("more", "[document.querySelector('#lmore').textContent, document.querySelector('.lib-more').textContent]"),
        click("#lmore"), E("n2", COUNT), E("rows2", "document.querySelectorAll('#ltable tbody tr').length"), E("more2", "document.querySelector('.lib-more').textContent"),
        click("#lmore"), E("n3", COUNT), E("rows3", "document.querySelectorAll('#ltable tbody tr').length"), E("gone", "!!document.querySelector('#lmore')"),
    ], init=app(lib_home(many, clusters=[])))
    v = out["by"]
    assert v["n"] == "230 of 230 pages, showing the first 100" and v["rows"] == 100 and v["dis"] is True and v["opts"] == 1
    assert v["more"] == ["Show 100 more", "Show 100 more130 more"]
    assert v["n2"] == "230 of 230 pages, showing the first 200" and v["rows2"] == 200 and v["more2"] == "Show 100 more30 more"
    assert v["n3"] == "230 of 230 pages" and v["rows3"] == 230 and v["gone"] is False
    clean(out)


# ---- 3. the sort headers ----

@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_sort_headers_aria_sort_the_three_orders_and_an_active_header_does_nothing(tmp_path, url):
    sorts = "[...document.querySelectorAll('#ltable thead th')].map((t) => [t.textContent, t.getAttribute('aria-sort')])"
    out = run(tmp_path, url, [
        *LIBTAB,
        E("heads", sorts), E("caption", "document.querySelector('#ltable caption').textContent"), E("names", "[...document.querySelectorAll('#ltable thead button')].map((b) => b.getAttribute('aria-label'))"),
        E("date", TITLES), click("#ltable thead th:nth-child(1) button"), E("date_again", TITLES),
        click("#ltable thead th:nth-child(6) button"), E("upd_heads", sorts), E("upd", TITLES),
        click("#ltable thead th:nth-child(2) button"), E("ttl_heads", sorts), E("ttl", TITLES),
        click("#ltable thead th:nth-child(2) button"), E("ttl_again", TITLES), E("ttl_heads2", sorts),
        click("#ltable thead th:nth-child(1) button"), E("back", TITLES),
        E("row_h", "Math.min(...[...document.querySelectorAll('#ltable tbody tr')].map((r) => r.getBoundingClientRect().height))"),
        E("cells", "[...document.querySelectorAll('#ltable tbody tr:nth-child(3) td')].map((c) => c.textContent)"),
        E("num", "[getComputedStyle(document.querySelector('#ltable .lib-date')).fontVariantNumeric, getComputedStyle(document.querySelector('#lcount')).fontVariantNumeric]"),
    ], init=app())
    v = out["by"]
    assert v["heads"] == [["Date", "descending"], ["Title", None], ["Kind", None], ["Topic", None], ["Source", None], ["Updated", None]]
    assert v["caption"] == "Pages" and v["names"] == ["Newest date first", "Title A to Z", "Recently updated first"]
    by_d = [p["title"] for p in by_date(P)]
    assert v["date"] == by_d and v["date_again"] == by_d  # a click on the active header changes nothing
    assert v["upd_heads"][5] == ["Updated", "descending"] and v["upd_heads"][0][1] is None and v["upd"] == [p["title"] for p in by_date(P, "updated")]
    assert v["ttl_heads"][1] == ["Title", "ascending"] and v["ttl"] == sorted((p["title"] for p in P), key=str.lower) and v["ttl_again"] == v["ttl"] and v["ttl_heads2"] == v["ttl_heads"]
    assert v["back"] == by_d and v["row_h"] >= 44
    assert v["cells"] == ["1 Dec 2026", "Limits and continuityHow a function behaves near a point.", "Concept", "Maths", "Obsidian", "10 Dec"]
    assert v["num"] == ["tabular-nums", "tabular-nums"]
    clean(out)


# ---- 4. the empty states ----

@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_both_empty_states_in_todays_words(tmp_path, url):
    out = run(tmp_path, url, [
        *LIBTAB, E("hit", A("setv('#lq', 'no page has this'); await sleep(350); return [document.querySelector('.lib-empty').textContent, document.querySelector('#lcount').textContent, !!document.querySelector('#ltable'), !!document.querySelector('#lmore')]; ")),
    ], init=app())
    assert out["by"]["hit"] == ["No pages match. Clear the search, preset, topic or tag to see more.", "0 of 10 pages", False, False]
    clean(out)
    out = run(tmp_path, url, [*LIBTAB, E("none", "[document.querySelector('.lib-empty').textContent, document.querySelector('#lcount').textContent, document.querySelector('#llobe').disabled]")], init=app(lib_home([], clusters=[])))
    assert out["by"]["none"] == ["No pages yet. Import your chats or notes, or save something from a Claude chat.", "0 of 0 pages", True]
    clean(out)


# ---- 5. a row lights its page in the brain ----

@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_row_hover_and_focus_call_the_brain_bus(tmp_path, url):
    out = run(tmp_path, url, [
        *LIBTAB, E("watch", "window.__bus = []; for (const n of ['hover', 'show']) document.addEventListener('kf:brain-' + n, (e) => window.__bus.push([n, e.detail])); 1"),
        {"op": "move", "sel": "#ltable tbody tr:nth-child(2)"}, E("h1", "window.__bus.slice()"),
        {"op": "moveaway"}, E("h2", "window.__bus.slice(1)"),
        E("focus", "document.querySelector('#ltable tbody tr:nth-child(3) .linkbtn').focus(); window.__bus.slice(2)"),
        E("blur", "document.activeElement.blur(); window.__bus.slice(3)"),
    ], init=app())
    v = out["by"]
    second = by_date(P)[1]["id"]
    assert v["h1"] == [["hover", second]] and v["h2"] == [["hover", None]]
    assert v["focus"] == [["hover", by_date(P)[2]["id"]]] and v["blur"] == [["hover", None]]
    clean(out)


# ---- 6. the reader from every opener: focus on its h2, Esc closes, focus returns to the opener ----

TOAST = "(document.querySelector('.toast-msg') || {}).textContent || ''"
NEXTUP = "table.nu tbody tr:nth-child(2) .nu-ttl"


def focus_is(sel: str) -> str:
    return f"(() => {{ const a = document.activeElement, e = document.querySelector({json.dumps(sel)}); return !!a && a === e; }})()"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_reader_opens_from_the_palette_next_up_the_feed_and_a_library_row_and_esc_gives_focus_back(tmp_path, url):
    out = run(tmp_path, url, [
        READY, until("!!document.querySelector('#home .board')"), E("none", "[" + RDR + ", " + READER + "]"),
        # the palette: the element focused when it opened gets focus back
        tab("home"), *OPEN_PAL, *type_text("series", settle=False), key("Enter", "Enter", 13), U("p_open", RDR),
        E("p_aside", "[document.querySelector('#reader').tagName, document.querySelector('#reader').getAttribute('aria-label'), " + RH2 + ".textContent, " + RH2 + ".getAttribute('tabindex')]"),
        E("p_focus", ACT), E("p_body", READER), ESC, U("p_closed", "!" + RDR), U("p_back", "document.activeElement.id === 'tab-home'"), E("p_after", READER),
        # Next up (Home)
        click(NEXTUP), U("n_open", RDR), E("n_focus", ACT), E("n_label", "document.querySelector('#reader').getAttribute('aria-label')"),
        ESC, U("n_closed", "!" + RDR), E("n_back", "document.activeElement.classList.contains('nu-ttl') ? document.activeElement.textContent : document.activeElement.outerHTML.slice(0, 80)"),
        # a live feed item
        click("#b-feed .brow-ttl"), U("f_open", RDR), E("f_focus", ACT), ESC, U("f_closed", "!" + RDR), E("f_back", "document.activeElement.closest('#b-feed') !== null"),
        # the Library title button
        tab("library"), until("!!document.querySelector('#ltable')"), click("#ltable tbody tr:nth-child(1) .linkbtn"), U("l_open", RDR), E("l_focus", ACT),
        E("l_docked", "[document.querySelector('#reader').classList.contains('rd-docked'), getComputedStyle(document.querySelector('#reader')).boxShadow]"),
        ESC, U("l_closed", "!" + RDR), E("l_back", "document.activeElement.classList.contains('linkbtn') && !!document.activeElement.closest('#ltable')"),
        # the opener is gone: focus goes to the h1 of the tab (a title in a table that left the page)
        click("#ltable tbody tr:nth-child(1) .linkbtn"), U("g_open", RDR), tab("home"), E("g_still", RDR), ESC, U("g_closed", "!" + RDR), U("g_h1", "document.activeElement.tagName === 'H1' && document.activeElement.closest('#view-home') !== null"),
        E("anims", "document.getAnimations().length"),
    ], init=[STUB, serve(rich_home()) + HOME_APP + BRAIN_APP])
    v = out["by"]
    assert v["none"] == [False, None]
    assert v["p_aside"][:2] == ["ASIDE", "Reader"] and v["p_aside"][2] == "Series" and v["p_aside"][3] == "-1"
    assert v["p_focus"][0] == "H2" and v["p_body"] == "notes/series" and v["p_after"] is None
    assert v["n_focus"][0] == "H2" and v["n_focus"][2] == "Limits and continuity" and v["n_label"] == "Reader" and "Limits" in v["n_back"]
    assert v["f_focus"][0] == "H2" and v["f_back"] is True
    assert v["l_focus"][0] == "H2" and v["l_docked"][0] is True and v["l_docked"][1] == "none" and v["l_back"] is True
    assert v["g_still"] is True and v["anims"] == 0
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_reader_opens_from_a_quick_chat_source_chip(tmp_path, url):
    from test_web_dash_home import SETV as HSETV

    out = run(tmp_path, url, [
        READY, until("!!document.querySelector('#home .board')"), E("setv", HSETV + " window.__setv = setv; 1"), E("stream", STREAM % json.dumps(CHAT_EVENTS, ensure_ascii=False) + " 1"),
        E("ask", "window.__ask([])"), click("button.chip-btn"), U("open", RDR), E("focus", ACT), E("title", RH2 + ".textContent"),
        ESC, U("closed", "!" + RDR), E("back", "document.activeElement.classList.contains('chip-btn')"),
    ], init=[STUB, serve(rich_home()) + HOME_APP])
    v = out["by"]
    assert v["focus"][0] == "H2" and v["title"] == "Limits and continuity" and v["back"] is True
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_reader_opens_from_the_brain_inspector_which_hides_and_comes_back_and_the_topic_inspector(tmp_path, url, demo):
    pick = [wait(500), click("#outline li.lobe > .ti"), until("!!document.querySelector('#inspector')"), wait(300)]
    out = run(tmp_path, url, [
        READY, U("b", BRAIN), tab("brain"), wait(1200), *pick,
        # the topic inspector: swatch and name, the page count, Show in Library, connections, the best-linked pages
        E("t_head", "[document.querySelector('#inspector h2').textContent, !!document.querySelector('#inspector h2 .ti-sw'), document.querySelector('#inspector .insp-meta').textContent]"),
        E("t_btns", "[...document.querySelectorAll('#inspector button')].map((b) => b.textContent.trim() || b.getAttribute('aria-label'))"),
        E("t_heads", "[...document.querySelectorAll('#inspector h3')].map((h) => h.textContent)"),
        E("t_pages", "[...document.querySelectorAll('#inspector ul button')].length"),
        # a page of the topic opens the reader from the topic inspector; focus returns to it
        click("#inspector ul button"), U("t_open", RDR), E("t_focus", ACT), ESC, U("t_closed", "!" + RDR), E("t_back", "document.activeElement.closest('#inspector') !== null"),
        # Show in Library for the topic filters the Library by it and switches to it
        E("t_lobe_name", "document.querySelector('#inspector h2').textContent"), click("#inspector .insp-acts button"), U("t_lib", "document.querySelector('[role=tab][aria-selected=true]').id === 'tab-library'"),
        E("t_chip", "[document.querySelector('#llobe-chip') && document.querySelector('#llobe-chip').textContent, document.querySelector('#llobe').value !== '']"),
        tab("brain"), wait(500), click("#outline li.page > .ti"), U("p_pick", "!!document.querySelector('#inspector') && !!document.querySelector('#inspector .insp-dl')"),
        E("p_btns", "[...document.querySelectorAll('#inspector .insp-acts button')].map((b) => b.textContent.trim())"),
        E("p_title", "document.querySelector('#inspector h2').textContent"),
        click("#inspector .insp-acts button"), U("p_open", RDR), E("p_hidden", "document.querySelector('#inspector').hidden"), E("p_focus", ACT), E("p_one", "[document.querySelectorAll('aside#reader').length, document.querySelectorAll('#inspector:not([hidden])').length]"),
        E("p_rtitle", RH2 + ".textContent"),
        ESC, U("p_closed", "!" + RDR), U("p_back", "!document.querySelector('#inspector').hidden"), U("p_open_focus", "document.activeElement.textContent.trim() === 'Open' && !!document.activeElement.closest('#inspector')"),
        # Esc then closes the inspector itself
        ESC, U("p_gone", "!document.querySelector('#inspector')"),
        # a page pick's Show in Library searches the title
        click("#outline li.page > .ti"), U("p2", "!!document.querySelector('#inspector .insp-dl')"), E("p2_title", "document.querySelector('#inspector h2').textContent"),
        click("#inspector .insp-acts button:nth-child(2)"), U("lib", "document.querySelector('[role=tab][aria-selected=true]').id === 'tab-library'"),
        E("lq", "[document.querySelector('#lq').value, " + COUNT + "]"),
    ], init=[STUB, serve(demo) + BRAIN_APP])
    v = out["by"]
    assert v["t_head"][0] and v["t_head"][1] is True and re.fullmatch(r"[\d,]+ pages?", v["t_head"][2]), v["t_head"]
    assert "Close" in v["t_btns"] and "Show in Library" in v["t_btns"] and v["t_heads"][-1].startswith("Pages (top ") and v["t_pages"] >= 1
    assert v["t_focus"][0] == "H2" and v["t_back"] is True
    assert v["t_chip"][0].startswith("Filtered by " + v["t_lobe_name"]) and v["t_chip"][1] is True
    assert v["p_btns"][:2] == ["Open", "Show in Library"], v["p_btns"]
    assert v["p_hidden"] is True and v["p_focus"][0] == "H2" and v["p_one"] == [1, 0] and v["p_rtitle"] == v["p_title"]
    assert v["lq"][0] == v["p2_title"]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_wikilinks_requires_chips_missing_and_self_links_and_the_first_opener_stays(tmp_path, url):
    out = run(tmp_path, url, [
        *LIBTAB, click("#ltable tbody tr:nth-child(3) .linkbtn"), U("open", RDR), E("first", RH2 + ".textContent"),
        E("links", "[...document.querySelectorAll('#rd-md .wl')].map((b) => b.textContent)"), E("missing", "[...document.querySelectorAll('#rd-md .wl-missing')].map((b) => b.textContent)"),
        E("self_btn", "[...document.querySelectorAll('#rd-md button')].some((b) => b.textContent === 'Limits and continuity')"), E("self_text", "document.querySelector('#rd-md').textContent.includes('Limits and continuity itself')"),
        # a wikilink opens that page in the same reader, focus on the new h2
        click("#rd-md .wl"), U("second", RH2 + ".textContent === 'Series'"), E("w_focus", ACT), E("w_one", "document.querySelectorAll('aside#reader').length"), E("w_body", READER),
        # Requires and Required by are chips that open pages
        click("#rd-md .wl"), U("back_to", RH2 + ".textContent === 'Limits and continuity'"),
        E("chips", "[...document.querySelectorAll('#rd-concept .rd-chips button')].map((b) => b.textContent)"), click("#rd-concept .rd-chips button"), U("req", RH2 + ".textContent === 'Series'"), E("r_focus", ACT),
        # the first opener is where focus goes back to, after two pages
        ESC, U("closed", "!" + RDR), E("opener", "document.activeElement.classList.contains('linkbtn') && !!document.activeElement.closest('#ltable') && document.activeElement.textContent"),
    ], init=app())
    v = out["by"]
    assert v["first"] == "Limits and continuity" and v["links"] == ["Series"] and v["missing"] == ["ghost"] and v["self_btn"] is False and v["self_text"] is True
    assert v["second"] and v["w_focus"][0] == "H2" and v["w_one"] == 1 and v["w_body"] == "notes/series" and v["r_focus"][0] == "H2"
    assert v["chips"] == ["Series", "Rust ownership"] and v["opener"] == "Limits and continuity"
    clean(out)


# ---- 7/8. the page view and the concept block ----

@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_concept_block_shows_every_field_and_the_page_view_every_part(tmp_path, url):
    out = run(tmp_path, url, [
        *LIBTAB, click("#ltable tbody tr:nth-child(3) .linkbtn"), U("open", RDR),
        E("meta", "[...document.querySelectorAll('#reader .rd-meta > *')].map((e) => e.textContent)"),
        E("acts", "[...document.querySelectorAll('#reader .rd-acts > *')].map((e) => [e.tagName, e.textContent.trim(), e.getAttribute('href')])"),
        E("concept", "document.querySelector('#rd-concept').innerText"),
        E("h3", "[...document.querySelectorAll('#reader h3')].map((h) => h.textContent)"),
        E("ev", "[...document.querySelectorAll('#rd-concept .rd-ev li')].map((l) => l.innerText.replace(/\\s+/g, ' ').trim())"),
        E("sum", "document.querySelector('.rd-sum').textContent"), E("tags", "[...document.querySelectorAll('#rd-tags button')].map((b) => [b.textContent, b.getAttribute('aria-label')])"),
        E("props", "[...document.querySelectorAll('.rd-props tr')].map((r) => [r.querySelector('th').textContent, r.querySelector('td').textContent, r.querySelector('th').scope, r.querySelectorAll('td button').length])"),
        E("body_size", "[getComputedStyle(document.querySelector('#rd-md')).fontSize, getComputedStyle(document.querySelector('#rd-md')).maxWidth, document.querySelector('#rd-md').getBoundingClientRect().width <= 72 * 16]"),
        E("links", "[...document.querySelectorAll('#reader h3')].filter((h) => h.textContent === 'Links').map((h) => [...h.nextElementSibling.children].map((c) => [c.tagName, c.textContent]))"),
        E("back", "[...document.querySelectorAll('.rd-back li')].map((l) => [l.querySelector('button').textContent, l.querySelector('.muted').textContent])"),
        E("h2_style", "(() => { const s = getComputedStyle(" + RH2 + "); return [s.fontSize, s.fontWeight, s.overflowWrap, s.textOverflow]; })()"),
        E("scroll", "(() => { const r = document.querySelector('#reader'); return [getComputedStyle(r).overflowY, r.scrollHeight > r.clientHeight, r.getBoundingClientRect().top >= document.querySelector('.dtop').getBoundingClientRect().bottom - 1, Math.round(r.getBoundingClientRect().bottom) === innerHeight]; })()"),
        # actions: Show in brain tells the brain; Copy prompt copies the id only and crossfades to a check
        E("watch", "window.__bus = []; document.addEventListener('kf:brain-show', (e) => window.__bus.push(e.detail)); 1"),
        click("#reader .rd-acts button:nth-child(2)"), E("show", "window.__bus.slice()"), E("shown_tab", "document.querySelector('[role=tab][aria-selected=true]').id"), tab("library"), until("!!document.querySelector('#ltable')"),
        click("#reader .rd-acts button:nth-child(3)"), U("copied", "window.__copied.length === 1"), E("copied", "window.__copied.slice()"), E("check", "[...document.querySelectorAll('.rd-acts .ic-swap svg')].map((s) => s.hasAttribute('data-on'))"),
        E("btn_state", "document.querySelector('.rd-acts button:nth-child(3)').getAttribute('title')"),
        # other kinds copy their own commands
        click("#reader .dbtn"), U("closed", "!" + RDR), click("#ltable tbody tr:nth-child(2) .linkbtn"), U("chat_open", RDR),
        click("#reader .rd-acts button:nth-child(3)"), U("copied2", "window.__copied.length === 2"), E("copied2", "window.__copied.slice(1)"),
        click("#reader .dbtn"), click("#lpresets [data-k=project]"), click("#ltable tbody tr:nth-child(1) .linkbtn"), U("proj_open", RDR),
        click("#reader .rd-acts button:nth-child(3)"), U("copied3", "window.__copied.length === 3"), E("copied3", "window.__copied.slice(2)"),
    ], init=app())
    v = out["by"]
    assert v["meta"] == ["Concept", "Maths", "1 Dec 2026", "Obsidian"]
    assert v["acts"] == [["A", "Open in Obsidian", "obsidian://open?vault=My%20Vault&file=notes%2Flimits.md"], ["BUTTON", "Show in brain", None], ["BUTTON", "Copy prompt", None]]
    c = v["concept"]
    assert "Learning" in c and "Calculus › Limits area" in c and "refresh in 3 days" in c and "A topic you keep forgetting: forgotten 5 times" in c and "Usually answers in about 42 s" in c
    assert "Open mistakes" in c and "Sign slip" in c and "(3×)" in c and "Epsilon proofs" in c and "open" in c
    assert v["h3"] == ["Open mistakes", "Evidence trail", "Requires", "Required by", "Problems", "Properties", "Links", "Backlinks"], v["h3"]
    assert v["ev"] == ["1 Dec ✓ correct quiz Claude", "2 Dec ✗ wrong problem Codex"]
    assert v["sum"] == "How a function behaves near a point." and v["tags"] == [["#calculus", "Show pages tagged calculus in the Library"]]
    assert v["props"] == [["aliases", "epsilon limit", "row", 0], ["author", "Ada, Bo", "row", 0], ["see", "Series", "row", 1]]
    assert v["body_size"][0] == "15px" and v["body_size"][2] is True
    assert v["links"] == [[["BUTTON", "Series"], ["SPAN", "ghost"]]]
    assert v["back"] == [["Series", "A series is a sum. Limits decide if it converges."]]
    assert v["h2_style"][0] == "26px" and v["h2_style"][1] == "700" and v["h2_style"][2] == "anywhere" and v["h2_style"][3] == "clip"
    assert v["scroll"] == ["auto", True, True, True] and v["show"] == ["notes/limits"]
    assert v["copied"] == ["/keepfold learn notes/limits"] and v["check"] == [False, True] and v["copied2"] == ["/keepfold about chat-cache"] and v["copied3"] == ["/keepfold project projects/parser"]
    clean(out)


# ---- the reader's place: the right column on the Library, over the page elsewhere, full width when narrow ----

@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_reader_is_the_right_column_on_the_library_and_lies_over_other_tabs_and_over_the_page_when_narrow(tmp_path, url):
    geo = "(() => { const r = document.querySelector('#reader').getBoundingClientRect(), s = getComputedStyle(document.querySelector('#reader')); return [Math.round(r.left), Math.round(r.width), Math.round(r.top), s.boxShadow === 'none', Math.round(r.bottom) === innerHeight, Math.round(r.right) === document.documentElement.clientWidth]; })()"
    out = run(tmp_path, url, [
        *LIBTAB, click("#ltable tbody tr:nth-child(3) .linkbtn"), U("open", RDR),
        E("w1440", geo), E("table1440", "Math.round(document.querySelector('#ltable').getBoundingClientRect().right) <= Math.round(document.querySelector('#reader').getBoundingClientRect().left)"),
        {"op": "viewport", "w": 1200, "h": 900}, E("w1200", geo), E("table1200", "Math.round(document.querySelector('#ltable').getBoundingClientRect().right) <= Math.round(document.querySelector('#reader').getBoundingClientRect().left)"),
        {"op": "viewport", "w": 800, "h": 900}, E("w800", geo), {"op": "viewport", "w": 320, "h": 700}, E("w320", geo),
        {"op": "viewport", "w": 1440, "h": 900}, tab("home"), E("home", geo), E("still", RDR),
        E("dialog", "[document.querySelector('#reader').getAttribute('role'), document.querySelector('#reader').getAttribute('aria-modal'), document.querySelector('[inert]') === null]"),
    ], init=app())
    v = out["by"]
    assert v["w1440"][1] == 600 and v["w1440"][5] is True and v["w1440"][3] is True and v["w1440"][4] is True and v["table1440"] is True
    assert v["w1200"][1] == 480 and v["w1200"][5] is True and v["table1200"] is True
    assert v["w800"][0] == 0 and v["w800"][1] >= 780 and v["w320"][0] == 0 and v["w320"][1] >= 300
    assert v["w800"][2] >= 56 - 1 and v["home"][1] == 600 and v["home"][3] is False  # over another tab it is lifted
    assert v["still"] is True and v["dialog"] == [None, None, True]  # never a modal dialog
    clean(out)


# ---- 9. From this chat ----

FROM = r"""
window.__undo = []; window.__undone = false;
window.__stub['/api/page/from'] = (url) => ({ rows: url.searchParams.get('id') === 'chat-cache' ? [
  { event: 'e1', day: '2026-12-05', kind: 'filed', in_effect: !window.__undone, hubs: ['topics/hostile'] },
  { event: 'e2', day: '2026-12-05', kind: 'linked', in_effect: true, add: ['no-such-page'] },
  { event: 'e0', day: '2026-12-04', kind: 'filed', in_effect: false, hubs: ['topics/maths'] }] : [] });
window.__stub['/api/night/undo'] = (url, o) => { window.__undo.push(JSON.parse(o.body)); window.__undone = true; return { undone: 1 }; };
"""
CHATS = [*P, page("topics/hostile", HOSTILE), page("chat-empty", "An empty chat", "resource", cluster=None, source="Claude")]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_from_this_chat_lists_the_night_items_as_text_with_undo_and_announces_undone(tmp_path, url):
    rows = "[...document.querySelectorAll('#rd-from li')].map((l) => [[...l.querySelectorAll('span')].map((s) => s.textContent), [...l.querySelectorAll('button')].map((b) => [b.textContent, b.getAttribute('aria-label')])])"
    out = run(tmp_path, url, [
        *LIBTAB, click("#lpresets [data-k=chat]"), E("chats", TITLES),
        click("#ltable tbody tr:nth-child(1) .linkbtn"), U("open", RDR), U("box", "!!document.querySelector('#rd-from li')"),
        E("title", "document.querySelector('#rd-from h3').textContent"), E("rows", rows), E("imgs", "document.querySelectorAll('#reader img, #rd-from a, #rd-from script').length"),
        E("calls", "window.__calls.filter((c) => c.includes('/api/page/from'))"),
        click("#rd-from li:nth-child(1) button"), U("undone", "window.__undo.length === 1"), U("toast", f"({TOAST}) === 'Undone.'"), E("body", "window.__undo"),
        U("redrawn", "document.querySelectorAll('#rd-from li button').length === 1"), E("rows2", rows),
        E("calls2", "window.__calls.filter((c) => c.includes('/api/page/from') || c.includes('/api/night/undo'))"),
        # an empty box says what it is
        click("#reader .dbtn"), click("#ltable tbody tr:nth-child(2) .linkbtn"), U("open2", "!!document.querySelector('#rd-from') && document.querySelector('#rd-from p')"), E("empty", "document.querySelector('#rd-from p').textContent"),
    ], init=app(lib_home(CHATS), FROM))
    v = out["by"]
    assert v["chats"] == ["Cache design chat", "An empty chat"]
    assert v["title"] == "From this chat" and v["imgs"] == 0
    filed, linked, old = v["rows"]
    assert filed[0] == [f"Filed under {HOSTILE}", "Night shift, 5 Dec"] and filed[1] == [["Undo", f"Undo: Filed under {HOSTILE}"]]  # the title is text: no tag, no image
    assert linked[0] == ["Linked: no-such-page", "Night shift, 5 Dec"] and linked[1] == [["Undo", "Undo: Linked: no-such-page"]]
    assert old[0] == ["Filed under Maths hub", "Night shift, 4 Dec", "Undone or changed since"] and old[1] == []
    assert v["body"] == [{"event": "e1", "page": "chat-cache"}]
    assert v["rows2"][0][0][2] == "Undone or changed since" and v["rows2"][0][1] == []
    assert v["calls"] == ["GET /api/page/from?id=chat-cache"] and v["calls2"][-1].startswith("GET /api/page/from")
    assert v["empty"] == "Nothing yet. When the Night shift files or links this chat, it shows here with Undo."
    clean(out)
def blob_with_beacons() -> dict:
    """The smallest blob the reader reads: three pages, the chat in an unsorted ring that has a beacon to Maths, and a near table."""
    import base64
    import struct

    near = [2, 1, *[65535] * 6, *[65535] * 8, *[65535] * 8]

    def b64(raw: bytes) -> str:
        return base64.b64encode(raw).decode()

    return {"version": 4, "lobes": [{"id": "archive", "title": "Unsorted chats", "kind": "topic", "count": 1, "archive": True}, {"id": "c1", "title": "Maths", "kind": "topic", "count": 2}],
            "nodes": {"ids": ["chat-cache", "notes/series", "notes/rust"], "xyz": b64(struct.pack("<9f", *[0.0] * 9)), "lobe": b64(struct.pack("<3H", 0, 1, 1)), "weight": b64(struct.pack("<3f", 0.5, 0.5, 0.5))},
            "near": {"ids": b64(struct.pack("<24H", *near))}, "beacons": {"0": [1]}}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_file_this_chat_under_and_similar_meaning_live_in_the_reader_from_the_blob(tmp_path, url):
    out = run(tmp_path, url, [
        *LIBTAB, click("#lpresets [data-k=chat]"), click("#ltable tbody tr:nth-child(1) .linkbtn"), U("open", RDR),
        E("file", "[...document.querySelectorAll('#rd-file button')].map((b) => [b.textContent.trim(), b.getAttribute('title')])"), E("head", "document.querySelector('#rd-file h3').textContent"),
        E("similar", "[...document.querySelectorAll('#rd-similar button')].map((b) => b.textContent)"),
        click("#rd-file button"), U("copied", "window.__copied.length === 1"), E("copied", "window.__copied.slice()"),
        click("#rd-similar button"), U("next", RH2 + ".textContent === 'Rust ownership'"), E("none", "[!!document.querySelector('#rd-file'), !!document.querySelector('#rd-similar')]"),
    ], init=app(lib_home(CHATS, brain=blob_with_beacons())))
    v = out["by"]
    assert v["head"] == "File this chat under…" and v["file"] == [["Maths", "Copy: file this chat under Maths"]]
    assert v["similar"] == ["Rust ownership", "Series"] and v["copied"] == ["File the chat [[chat-cache]] under the topic [[c1]] in Keepfold."] and v["none"] == [False, False]
    clean(out)
