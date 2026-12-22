# ruff: noqa: E501, F811
"""User text carries its own lang (WCAG 3.1.2): a Hindi page on the English dashboard reads lang=hi in the reader, an
English one lang=en, and the accessibility harness stays clean. Fixture pages are built here (the reader opens from the address)."""

import pytest
from _web_dash_helpers import STUB, E, U, clean, run, url  # noqa: F401  (a fixture)
from _web_dash_library_helpers import RDR, P, app, lib_home, page
from _web_shell_helpers import until
from a11y_harness import check_a11y
from test_app import fakes  # noqa: F401  (a fixture)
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


def test_the_reader_marks_each_text_with_its_own_lang(tmp_path, url):
    out = run(
        tmp_path,
        url + "#read=notes%2Fhindi",
        [
            until(RDR),
            E("hi", f"[({LANG})('#rd-md')[0], ({LANG})('.rd-sum')[0]]"),
            {"op": "goto", "url": url + "#read=notes%2Fseries"},
            until(
                "document.querySelector('#rd-md') && document.querySelector('#reader h2').textContent === 'Series'"
            ),
            E("en", f"({LANG})('#rd-md')"),
        ],
        init=app(HOME),
    )
    v = out["by"]
    assert v["hi"] == ["hi", "hi"] and v["en"] == ["en"]
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_hindi_page_in_the_reader_passes_the_accessibility_helper(tmp_path, url):
    rep = check_a11y(
        url + "#read=notes%2Fhindi",
        tmp_path,
        ready_js="!!document.querySelector('#reader')",
        init=app(HOME),
    )
    assert rep["problems"] == [], rep["problems"]
