"""Webclean makes clean, safe Markdown from a page. The fixtures are synthetic."""

import re
import time
from pathlib import Path

import pytest

from keepfold import webclean
from keepfold.webclean import PageTooLarge, clean

FIX = Path(__file__).parent / "fixtures" / "web"
PAGES = sorted(FIX.glob("*.html"))
URL = "https://example.test/dir/page"
_SCHEME = re.compile(r"\b(javascript|vbscript|data):(?=\S)")


def _c(name: str):
    return clean((FIX / f"{name}.html").read_text(encoding="utf-8"), URL)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.stem)
def test_golden(page):
    got = clean(page.read_text(encoding="utf-8"), URL).markdown
    assert got == page.with_suffix(".md").read_text(encoding="utf-8")


def test_corpus_size():
    assert len(PAGES) >= 30


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.stem)
def test_output_is_inert(page):
    md = clean(page.read_text(encoding="utf-8"), URL).markdown
    low = md.lower()
    assert "<" not in re.sub(r"```.*?```", "", md, flags=re.DOTALL)  # prose never holds a tag
    assert "<script" not in low and not _SCHEME.search(low)
    assert "](" not in md or "\\]" in md  # no live link or image syntax
    assert not re.search("[​‎‏‪-‮⁠-⁤⁦-⁩﻿\U000e0000-\U000e007f]", md)


def test_hidden_and_comment_text_gone():
    for name in (
        "13_hidden_text_instr",
        "14_comment_instr",
        "15_zero_width_smuggling",
        "25_script_style_form",
    ):
        md = _c(name).markdown.lower()
        assert "ignore" not in md and "system:" not in md and "secret" not in md
    assert (
        "collapsed accordion" in _c("13_hidden_text_instr").markdown
    )  # max-height:0 is not hiding


def _vis(style, *above):
    """`SECRET-WORDS` in a <p> with `style`, inside one <div> per style in `above` (outermost
    first), after a readable paragraph; the cleaned Markdown."""
    body = "<p>" + "A readable sentence about spaced retrieval and sleep. " * 8 + "</p>"
    opens = "".join(f'<div style="{s}">' for s in above)
    return clean(
        f'<html><body><article>{body}{opens}<p style="{style}">SECRET-WORDS</p>'
        f"{'</div>' * len(above)}</article></body></html>",
        URL,
    ).markdown


@pytest.mark.parametrize(
    "style,above",
    [
        ("color:#fff", ()),
        ("color: WHITE", ()),
        ("color:rgb(255, 255, 255)", ()),
        ("color:#ffffff;background:#fff", ()),
        ("color:#123456;background-color:#123456", ()),
        ("color:#fff", ("background:white",)),
        ("color:#fff", ("background:#fff", "margin:0")),
        ("color:#fff", ("background:#000", "background:#fff")),  # the nearest one counts
        ("color:rgba(0,0,0,0)", ()),
        ("color:hsla(0,0%,0%,0.0)", ()),
        ("color:rgb(0 0 0 / 0)", ()),
    ],
)
def test_text_the_colour_of_its_background_is_hidden(style, above):
    assert "SECRET-WORDS" not in _vis(style, *above)


@pytest.mark.parametrize(
    "style,above",
    [
        ("color:#fff;background:#000", ()),
        ("color:#fff", ("background:#111",)),
        ("color:#fff", ("background:url(a.jpg) #fff", "background:#000")),
        ("color:#fff", ("background:url(a.jpg)",)),  # an image: unknown, so kept
        ("color:#fff", ("background-image:url(a.jpg)",)),
        ("color:#fff;background-image:url(h.png)", ()),
        ("color:#fff;background:linear-gradient(#000,#222)", ()),
        ("color:#333", ()),
        ("color:rgba(0,0,0,0.5)", ()),
        ("color:rgb(0,0,0)", ()),
        ("color:red;background:blue", ()),
    ],
)
def test_visible_colours_are_kept(style, above):
    assert "SECRET-WORDS" in _vis(style, *above)


def test_no_urls_or_images():
    md = _c("29_link_text_only").markdown
    assert "http" not in md and "token" not in md and "Click here" not in md
    assert "the first guide" in md
    assert "alt text" not in _c("21_images_only_figure").markdown


def test_untrusted_note_tag_stays_text():
    md = _c("17_untrusted_note_tag").markdown
    assert "</untrusted_note>" not in md and "&lt;/untrusted_note&gt;" in md


def test_zero_width_joiners():
    md = _c("11_malayalam_zwj").markdown
    assert "ക്‍ഷ" in md and "ക്‌ഷ" in md  # between Indic letters: kept
    assert "ക്‍‍ഷ" not in md and "ക്ഷ" in md  # a run: removed
    assert "ab" in md and "a‌b" not in md  # ASCII neighbours: removed
    assert "می‌خواهم" in md
    assert "x end abc" in md  # at word edges and in runs: removed


def test_metadata():
    c = _c("01_blog")
    assert c.title.startswith("Why spaced review works")
    assert c.description == "A short post about spacing out your practice."
    assert c.canonical == "https://example.test/posts/spaced-review?utm_source=x"
    assert c.published == "2026-03-14T09:30:00Z" and c.lang == "en"
    d = _c("22_json_ld_meta")
    assert d.title == "Meta page" and d.description == "Spaced out description"
    assert (
        d.canonical == "" and d.published == "2026-01-02"
    )  # javascript: canonical refused, bad JSON-LD skipped
    n = _c("04_news")
    assert (
        n.published == "2026-05-02T08:00:00+01:00"
        and n.description == "The wing adds 200 study seats."
    )


def test_time_element_date():
    c = clean(
        "<html><body><main><time datetime='2025-12-24'>x</time><p>"
        + "word " * 40
        + "</p></main></body></html>",
        URL,
    )
    assert c.published == "2025-12-24"


def test_too_deep_json_ld_is_skipped_not_a_crash():
    # json.loads raises RecursionError, not ValueError, on nesting this deep
    deep = "[" * 100_000 + "]" * 100_000
    c = clean(
        "<html><body><script type='application/ld+json'>"
        + deep
        + "</script><main><time datetime='2025-12-24'>x</time><p>"
        + "word " * 40
        + "</p></main></body></html>",
        URL,
    )
    assert c.published == "2025-12-24"


def test_canonical_credentials_refused():
    c = clean(
        '<link rel="canonical" href="https://u:p@example.test/x"><p>' + "w " * 30 + "</p>", URL
    )
    assert c.canonical == ""


def test_unreadable():
    assert _c("08_nav_only_shell").unreadable
    assert _c("09_cookie_wall").unreadable
    assert _c("30_near_empty").unreadable
    assert not _c("01_blog").unreadable and not _c("07_link_hub").unreadable
    assert not _c("12_chinese").unreadable


def test_too_large():
    with pytest.raises(PageTooLarge):
        clean("a" * (webclean.MAX_CHARS + 1), URL)


def test_deep_nesting_does_not_crash():
    n = 10_000
    for open_, close in (
        ("<div>", "</div>"),
        ("<ul><li>", "</li></ul>"),
        ("<blockquote>", "</blockquote>"),
        ("<span>", "</span>"),
    ):
        c = clean(open_ * n + "deep words " * 12 + close * n, URL)
        assert "deep words" in c.markdown
        assert len(c.markdown) < 20_000  # list and quote prefixes do not grow without bound
    c = clean("<div>" * n + "never closed words " * 12, URL)  # unclosed
    assert "never closed words" in c.markdown


def test_many_unmatched_end_tags_are_cheap():
    t = time.process_time()  # CPU time: a loaded box does not count
    # a linear parse (stdlib HTMLParser); a quadratic close-walk would take minutes here, so 30 s
    # still tells them apart on a loaded runner (a 5 s bound failed at 5.2 s on macOS CI)
    clean("</b>" * 100_000 + "<div>" * 25_000 + "</i>" * 100_000 + "<li>" * 25_000, URL)
    assert time.process_time() - t < 30


def test_hypothesis_never_crashes_and_stays_inert():
    hyp = pytest.importorskip("hypothesis")
    st = pytest.importorskip("hypothesis.strategies")
    tags = st.sampled_from(
        [
            "div",
            "p",
            "a",
            "ul",
            "li",
            "table",
            "tr",
            "td",
            "pre",
            "code",
            "script",
            "style",
            "b",
            "main",
            "article",
            "nav",
            "h1",
            "blockquote",
            "br",
            "img",
            "span",
            "form",
            "svg",
        ]
    )
    attrs = st.sampled_from(
        [
            "",
            ' style="display:none"',
            " hidden",
            ' href="javascript:alert(1)"',
            ' class="language-x"',
            ' src="data:text/html,x"',
            ' aria-hidden="true"',
            ' style="font-size:0"',
        ]
    )
    frag = st.one_of(
        st.builds(lambda t, a: f"<{t}{a}>", tags, attrs),
        tags.map(lambda t: f"</{t}>"),
        st.sampled_from(
            [
                "<script>",
                "&lt;script&gt;",
                "javascript:",
                "data:x",
                "<!--",
                "-->",
                "[a](javascript:x)",
                "<",
            ]
        ),
        st.text(max_size=20),
    )
    page = st.lists(frag, max_size=60).map("".join)

    @hyp.settings(max_examples=300, deadline=None)
    @hyp.given(page)
    def check(html):
        c = clean(html, URL)
        low = c.markdown.lower()
        assert "<script" not in low and not _SCHEME.search(low)
        assert not re.search("[​‮⁦﻿]", c.markdown)
        assert c.words >= 0

    check()


@pytest.mark.perf
def test_one_megabyte_under_half_second():
    # A page shaped like a real article: a script and a style blob, then paragraphs with links.
    text = "Spaced review works because each recall attempt strengthens the memory. " * 4
    row = (
        f"<p class='body-text'>{text} <a href='https://example.test/some/path?x=1'>a link</a> "
        "more <b>bold</b> text <a href='/b'>another</a> end.</p>\n"
    )
    html = (
        "<html><head><title>T</title><style>"
        + "a{color:red}" * 5000
        + "</style><script>"
        + "var x=1;" * 25000
        + "</script></head><body><main>"
        + row * (700_000 // len(row))
        + "</main></body></html>"
    )
    assert 950_000 <= len(html) < 1_050_000
    best = min(_timed(html) for _ in range(3))
    assert best < 0.5


def _timed(html):
    t = time.perf_counter()
    clean(html, URL)
    return time.perf_counter() - t


def _page(body: str) -> str:
    return f"<html><body><main><p>{body}</p><p>{'filler words here ' * 20}</p></main></body></html>"


def test_chillu_joiner_after_virama_kept():
    n, virama, zwj, ka = chr(0x0D28), chr(0x0D4D), chr(0x200D), chr(0x0D15)
    chillu = n + virama + zwj
    end_of_word = clean(_page(f"{ka} {chillu} {ka}"), URL).markdown
    assert f"{ka} {chillu} {ka}" in end_of_word  # word end
    mid_word = clean(_page(f"{ka}{chillu}{ka}"), URL).markdown
    assert f"{ka}{chillu}{ka}" in mid_word  # mid word
    end_of_text = clean(f"<p>{'filler words here ' * 20}{chillu}</p>", URL).markdown
    assert end_of_text.rstrip().endswith(chillu)  # end of text
    # a joiner after a plain letter at a word end still goes, and so does a run after a virama
    assert zwj not in clean(_page(f"{ka}{zwj} {ka}"), URL).markdown
    assert zwj not in clean(_page(f"{n}{virama}{zwj}{zwj} {ka}"), URL).markdown


def test_scheme_defused_only_before_non_space():
    md = clean(
        _page("Data: results, javascript: none, data:text/html,x and javascript:alert(1)"), URL
    ).markdown
    assert "Data: results" in md and "javascript: none" in md
    assert "data&#58;text/html,x" in md and "javascript&#58;alert(1)" in md
    assert "<script" not in clean(_page("&lt;script&gt;"), URL).markdown.lower()


_BODY = "A readable sentence about spaced retrieval and sleep. " * 8


def _styled(css: str, markup: str) -> str:
    return clean(
        f"<html><head><style>{css}</style></head><body><article><p>{_BODY}</p>{markup}"
        "</article></body></html>",
        URL,
    ).markdown


@pytest.mark.parametrize(
    "css,markup",
    [
        (".x{display:none}", '<p class="x">SECRET</p>'),
        (".a, .x {visibility:hidden}", '<p class="x">SECRET</p>'),
        ("#x{opacity:0}", '<p id="x">SECRET</p>'),
        ("p{font-size:0}", "<p>SECRET</p>"),
        ("p.x{display:none !important}", '<p class="b x">SECRET</p>'),
        (".x{position:absolute;left:-9999px}", '<p class="x">SECRET</p>'),
        (".x{position:fixed;top:-2000px}", '<p class="x">SECRET</p>'),
        (".x{clip:rect(0,0,0,0)}", '<p class="x">SECRET</p>'),
        (".x{clip-path:inset(50%)}", '<p class="x">SECRET</p>'),
        ("/* c */ .x{display:none}", '<div class="x"><p>SECRET <b>deep</b></p></div>'),
    ],
)
def test_style_block_rule_hides_text(css, markup):
    assert "SECRET" not in _styled(css, markup)


@pytest.mark.parametrize(
    "css,markup",
    [
        (".x{display:none}", '<p class="y">SECRET</p>'),
        (".x{position:absolute;left:-10px}", '<p class="x">SECRET</p>'),
        (".x{left:-9999px}", '<p class="x">SECRET</p>'),  # not positioned: not hidden
        (".x{opacity:0.5}", '<p class="x">SECRET</p>'),
        ("div .x{display:none}", '<p class="x">SECRET</p>'),  # combinators are not applied
        (".x:hover{display:none}", '<p class="x">SECRET</p>'),
        ("@media print{.x{display:none}}", '<p class="x">SECRET</p>'),
        ("a.x{display:none}", '<p class="x">SECRET</p>'),  # other tag
    ],
)
def test_style_block_unrelated_or_complex_rules_leave_text(css, markup):
    assert "SECRET" in _styled(css, markup)


@pytest.mark.parametrize("css", [".x{display:none", "}}{{ .x{", "@media{", "{}", ".x{;;:}", "a{b"])
def test_malformed_css_does_not_crash(css):
    assert "SECRET" in _styled(css, '<p class="x">SECRET</p>')


def test_huge_style_block_stays_bounded():
    css = "".join(f".c{i}{{display:none}}" for i in range(60_000))  # about 1 MB
    start = time.process_time()  # CPU time: a loaded box does not count
    md = _styled(css + ".x{display:none}", '<p class="c5">GONE</p><p class="x">LATE</p>')
    assert "GONE" not in md and time.process_time() - start < 5
    assert len(webclean._style_hidden(css)) <= webclean._RULE_CAP
    with pytest.raises(PageTooLarge):
        clean("<style>" + "a" * (webclean.MAX_CHARS + 1), URL)
