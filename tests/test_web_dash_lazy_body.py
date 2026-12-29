# ruff: noqa: E501, F811
"""The live dashboard's page rows carry an excerpt and no note text: the reader asks for the text of the page it opens, a
refresh of that page asks again, and the palette asks the server for the pages whose text holds the words. A snapshot's rows
keep their text, so it asks for nothing (test_web_dash_reader.py). The routes are test_home_slim.py's."""

import pytest
from _web_dash_helpers import OPEN_PAL, STUB, E, U, clean, run, type_text, url  # noqa: F401  (url is a fixture)
from _web_dash_library_helpers import P, app, lib_home
from _web_shell_helpers import click, until
from test_app import fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = [
    pytest.mark.usefixtures("home", "fakes"),
    pytest.mark.slow,
    pytest.mark.xdist_group("browser"),
]

HOME = until("!!document.querySelector('#home .hm-kept .hm-open')")
FIRST = "#home .hm-kept .hm-open"  # the newest page: Rust ownership
READER_TEXT = "document.querySelector('#rd-md') ? document.querySelector('#rd-md').textContent : ''"
CALLS = "window.__calls.filter((c) => c.includes('/api/home/page') || c.includes('/api/home/find'))"
# the live rows: the text is replaced by an excerpt, as GET /api/home sends them
LIVE_ROWS = [
    {**{k: v for k, v in p.items() if k != "body"}, "excerpt": "excerpt of " + p["id"]} for p in P
]
ANSWERS = """
window.__stub['/api/home/page'] = (url) => ({ id: url.searchParams.get('id'), body: 'FULL TEXT of ' + url.searchParams.get('id') + '. See also [[notes/series]].', back: { 'notes/series': 'THE LINE THAT LINKS HERE' } });
window.__stub['/api/home/find'] = (url, o) => ({ hits: [{ id: 'notes/series', snippet: 'a sentence the server found for ' + JSON.parse(o.body).q }] });
"""


def test_the_reader_fetches_the_page_it_opens_and_shows_the_excerpt_until_it_comes(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            HOME,
            click(FIRST),
            U("text", f"({READER_TEXT}).includes('FULL TEXT of notes/rust')"),
            E("title", "document.querySelector('#reader h2').textContent"),
            E("calls", CALLS),
            E("snippet_only", "!document.body.innerText.includes('excerpt of notes/rust')"),
        ],
        init=app(lib_home(LIVE_ROWS), ANSWERS),
    )
    v = out["by"]
    assert v["title"] == "Rust ownership" and v["text"] is True
    assert v["calls"] == ["GET /api/home/page?id=notes%2Frust"]
    assert v["snippet_only"] is True  # the fetched text replaced the stand-in
    clean(out)


def test_the_reader_names_a_backlink_by_the_line_the_server_found(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            HOME,
            *OPEN_PAL,
            *type_text("limits and"),
            U("row", "document.querySelectorAll('[cmdk-item]').length > 0"),
            click("[cmdk-item]"),  # Limits and continuity, which Series links to
            U("text", f"({READER_TEXT}).includes('FULL TEXT of notes/limits')"),
            E("back", "[...document.querySelectorAll('.rd-back li')].map((l) => l.textContent)"),
        ],
        init=app(lib_home(LIVE_ROWS), ANSWERS),
    )
    assert out["by"]["back"] == ["SeriesTHE LINE THAT LINKS HERE"]
    clean(out)


def test_the_palette_adds_the_pages_whose_text_holds_the_words_with_the_servers_sentence(
    tmp_path, url
):
    out = run(
        tmp_path,
        url,
        [
            HOME,
            *OPEN_PAL,
            *type_text("heads"),
            U(
                "row",
                "[...document.querySelectorAll('[cmdk-item]')].some((o) => o.textContent.includes('a sentence the server found for heads'))",
            ),
            E("items", "[...document.querySelectorAll('[cmdk-item]')].map((o) => o.textContent)"),
            E("calls", CALLS),
        ],
        init=app(lib_home(LIVE_ROWS), ANSWERS),
    )
    v = out["by"]
    assert any(
        i.startswith("Series") and "a sentence the server found for heads" in i for i in v["items"]
    )
    assert v["calls"] and set(v["calls"]) == {
        "POST /api/home/find"
    }  # (a slow typist's early words ask too)
    clean(out)


def test_a_row_with_its_text_in_it_is_never_fetched(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [HOME, click(FIRST), until("!!document.querySelector('#reader')"), E("calls", CALLS)],
        init=app(lib_home(), ANSWERS),
    )
    assert out["by"]["calls"] == []
    clean(out)
