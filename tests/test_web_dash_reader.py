# ruff: noqa: E501, F811
"""The reader's trust rules on the dashboard's new frame (Home's Just kept tile opens it): a hostile note stays text with no
element and no href, a relock or a live removal closes an open page at once, and the snapshot's reader makes no request. They
carry the checks of the old Library and reader tests, whose page left the dashboard (the data is test_web_dash_library's)."""

import json

import pytest
from a11y_harness import check_a11y
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_dash import STUB, E, U, clean, run, url  # noqa: F401  (url is a fixture)
from test_web_dash_library import (
    EVIL,
    HOSTILE,
    RELOCK,
    SAID,
    SECRET,
    P,
    app,
    lib_home,
    snap,
)
from test_web_shell import click, until, wait
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

HOME = until("!!document.querySelector('#home .hm-kept .hm-open')")
FIRST = "#home .hm-kept .hm-open"  # the newest page: the first of Just kept
RDR = "!!document.querySelector('#reader')"
READER = "document.body.dataset.reader || null"
BAD = "img, iframe, object, embed, script, svg[onload], [onerror], [onclick], a[href^=javascript], a[href^=data]"


def test_a_relock_closes_an_open_private_page_and_says_so_and_none_of_its_text_stays(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            HOME,
            click("button[aria-label='Show private items']"),
            U(
                "first",
                "document.querySelector('#home .hm-kept .hm-open').textContent === 'Private diary'",
            ),
            click(FIRST),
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
            E(
                "lock",
                "document.querySelector('[aria-label=\"Show private items\"]').getAttribute('aria-pressed')",
            ),
        ],
        init=app(lib_home(), RELOCK),
    )
    v = out["by"]
    assert v["text"] is True and v["body"] == "private/diary"
    assert (
        v["closed"] is True
        and v["said"] is True
        and v["body2"] is None
        and v["gone"] is True
        and v["lock"] == "false"
    )
    clean(out)


def test_a_page_removed_by_a_live_delta_closes_the_reader_the_same_way(tmp_path, url):
    keep = [p["id"] for p in P if p["id"] != "notes/rust"]
    delta = f"window.__stub['/api/home/delta'] = {{ v: 'v2', pages: {{ upsert: [], removed: ['notes/rust'], order: {json.dumps(keep)} }} }};"
    out = run(
        tmp_path,
        url,
        [
            HOME,
            click(FIRST),
            U("open", RDR),
            E("title", "document.querySelector('#reader h2').textContent"),
            E(
                "flip",
                "window.__stub['/api/home/version'] = { v: 'v2', private: false, update: null }; 1",
            ),
            U("closed", "!" + RDR, 9000),
            U("said", SAID + " === 'That page is no longer shown.'", 3000),
            E("body", READER),
        ],
        init=app(lib_home(), delta),
    )
    v = out["by"]
    assert (
        v["title"] == "Rust ownership"
        and v["closed"] is True
        and v["said"] is True
        and v["body"] is None
    )
    clean(out)


def test_hostile_titles_summaries_properties_tags_and_body_stay_text_with_no_element_and_no_href(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            HOME,
            E("pwn0", "typeof window.__pwn"),
            E("kept", "document.querySelector('#home .hm-kept .hm-open').textContent"),
            click(FIRST),
            U("open", RDR),
            E("h2", "document.querySelector('#reader h2').textContent"),
            E("sum", "document.querySelector('.rd-sum').textContent"),
            E("prop", "document.querySelector('.rd-props td').textContent"),
            E("tag", "document.querySelector('#rd-tags button').textContent"),
            E("body", "document.querySelector('#rd-md').textContent.replace(/\\s+/g, ' ').trim()"),
            E(
                "reader_bad",
                f"document.querySelectorAll('#reader {BAD.replace(', ', ', #reader ')}').length",
            ),
            E(
                "hrefs",
                "[...document.querySelectorAll('#reader a')].map((a) => a.getAttribute('href'))",
            ),
            E("wl", "document.querySelectorAll('#rd-md .wl').length"),
            E("quote", "document.querySelector('#rd-md blockquote').textContent"),
            E("cell", "document.querySelector('#rd-md td').textContent"),
            E("pwn", "typeof window.__pwn"),
            E(
                "all_bad",
                f"document.querySelectorAll('main {BAD.replace(', ', ', main ')}').length",
            ),
        ],
        init=app(lib_home([EVIL, *P])),
    )
    v = out["by"]
    assert v["pwn0"] == "undefined" and v["pwn"] == "undefined" and v["kept"] == HOSTILE
    assert (
        v["h2"] == HOSTILE
        and v["sum"] == HOSTILE
        and v["prop"] == HOSTILE
        and v["tag"] == "#" + HOSTILE
    )
    assert v["body"].startswith(
        f"before after a end {HOSTILE} <b>bold</b> <script>window.__pwn=3</script>"
    ), v["body"]  # the image is gone, the link keeps its label
    assert (
        "x](y)" not in v["body"]
        and "evil.example" not in v["body"]
        and "data:image" not in v["body"]
        and "b and done" in v["body"]
    )
    assert v["reader_bad"] == 0 and v["all_bad"] == 0 and v["wl"] == 0
    assert v["hrefs"] == ["obsidian://open?vault=My%20Vault&file=evil%2Fnote.md"], v[
        "hrefs"
    ]  # the one href is the Obsidian one
    assert v["quote"] == HOSTILE and v["cell"] == HOSTILE
    clean(out)


def test_the_snapshot_reader_makes_no_request_and_keeps_obsidian_and_drops_from_this_chat(tmp_path):
    f = snap(tmp_path, lib_home())
    out = run(
        tmp_path,
        f,
        [
            HOME,
            click(FIRST),
            U("open", RDR),
            wait(800),
            E(
                "rd",
                "[document.querySelector('#reader h2').textContent, !!document.querySelector('#rd-from'), !!document.querySelector('#rd-obsidian'), document.querySelector('#rd-obsidian').getAttribute('href')]",
            ),
            E("calls", "window.__calls"),
            E(
                "resources",
                "performance.getEntriesByType('resource').map((r) => r.name).filter((n) => !n.startsWith('data:'))",
            ),
            E(
                "meta",
                "document.querySelector('meta[http-equiv=Content-Security-Policy]').content.slice(0, 40)",
            ),
        ],
        init=[STUB],
    )
    v = out["by"]
    assert v["rd"] == [
        "Rust ownership",
        False,
        True,
        "obsidian://open?vault=My%20Vault&file=notes%2Frust.md",
    ]
    assert (
        v["calls"] == []
        and v["resources"] == []
        and v["meta"].startswith("default-src 'none'; script-src")
    )
    assert (
        out["errors"] == [] and out["csp"] == [] and out["styles"] == 1
    )  # the one <style> is the snapshot's own


OPEN = "(async () => { document.querySelector('#home .hm-kept .hm-open').click(); await new Promise((r) => setTimeout(r, 600)); })()"


@pytest.mark.parametrize("kind", ["note", "hostile"])
def test_the_reader_opened_from_home_passes_the_accessibility_helper(tmp_path, url, kind):
    home = lib_home([EVIL, *P]) if kind == "hostile" else lib_home()
    rep = check_a11y(
        url,
        tmp_path,
        ready_js="!!document.querySelector('#home .hm-kept .hm-open')",
        init=app(home),
        setup=OPEN,
    )
    assert rep["problems"] == [], rep["problems"]


def test_the_snapshot_reader_passes_the_accessibility_helper(tmp_path):
    rep = check_a11y(
        snap(tmp_path, lib_home()),
        tmp_path,
        ready_js="!!document.querySelector('#home .hm-kept .hm-open')",
        setup=OPEN,
    )
    assert rep["problems"] == [], rep["problems"]
