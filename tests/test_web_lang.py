# ruff: noqa: E501, F811
"""G19 A1: user text carries its own lang (WCAG 3.1.2): a Hindi page on the English dashboard reads lang=hi in the Library
and the reader, an English one lang=en, and the accessibility harness stays clean. Fixture pages are built here."""

import pytest
from a11y_harness import check_a11y
from test_app import fakes  # noqa: F401  (a fixture)
from test_web_dash import STUB, E, U, clean, run, url  # noqa: F401  (a fixture)
from test_web_dash_brain import TIME
from test_web_dash_library import LIBTAB, RDR, A, P, app, lib_home, page  # noqa: F401
from test_web_shell import click, until
from test_web_skeleton import live  # noqa: F401  (a fixture)

pytestmark = pytest.mark.usefixtures("home", "fakes")
HI = page(
    "notes/hindi",
    "सीमा और सांतत्य",
    date="2026-12-09",
    updated="2026-12-09",
    summary="एक फलन बिंदु के पास कैसे व्यवहार करता है।",
    body="सीमा बताती है कि फलन किस ओर जाता है। यह एक छोटा नोट है।",
)
HOME = lib_home([HI, *P])
LANG = "(sel) => [...document.querySelectorAll(sel)].map((e) => e.lang)"


def test_the_library_and_the_reader_mark_each_text_with_its_own_lang(tmp_path, url):
    out = run(
        tmp_path,
        url,
        [
            *LIBTAB,
            E("titles", f"({LANG})('#ltable tbody tr .lib-ttl .linkbtn').slice(0, 2)"),
            E("sums", f"({LANG})('#ltable tbody tr:nth-child(1) .lib-sum')"),
            click("#ltable tbody tr:nth-child(1) .linkbtn"),
            until("!!document.querySelector('#reader')"),
            E("hi", f"[({LANG})('#rd-md')[0], ({LANG})('.rd-sum')[0]]"),
            click("#ltable tbody tr:nth-child(2) .linkbtn"),
            until(
                "document.querySelector('#rd-md') && document.querySelector('#reader h2').textContent === 'Series'"
            ),
            E("en", f"({LANG})('#rd-md')"),
        ],
        init=app(HOME),
    )
    v = out["by"]
    assert (
        v["titles"] == ["hi", "en"]
        and v["sums"] == ["hi"]
        and v["hi"] == ["hi", "hi"]
        and v["en"] == ["en"]
    )
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_hindi_page_in_the_library_and_the_reader_passes_the_accessibility_helper(tmp_path, url):
    setup = (
        "(async () => { "
        + TIME
        + " document.querySelector('#tab-library').click(); await sleep(500); document.querySelector('#ltable tbody tr:nth-child(1) .linkbtn').click(); await sleep(500); })()"
    )
    rep = check_a11y(
        url,
        tmp_path,
        ready_js="!!document.querySelector('#view-home h1')",
        init=app(HOME),
        setup=setup,
    )
    assert rep["problems"] == [], rep["problems"]
