"""R58 T8f: `lint._mention_scanner` (the text lowercased once, one regex without IGNORECASE)
finds, in every text, the same mentions as the old `_mention_re` regex's findall: the same
lowercased keys and the same matched text, over titles and texts with Unicode letters, case
partners (dotless i, long s, Kelvin, sharp s, Greek variants), Indic marks, digits, underscores,
hyphens, apostrophes, titles that prefix other titles, repeated and adjacent mentions and links
that lint strips first."""

import re
from types import SimpleNamespace

from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold import lint

WORDS = [
    "ab",
    "a",
    "bc",
    "i",
    "ı",
    "İ",
    "s",
    "ſ",
    "ss",
    "ß",
    "ẞ",
    "K",
    "k",
    "\u212a",
    "é",
    "É",
    "σ",
    "Σ",
    "ς",
    "π",
    "ϖ",
    "µ",
    "μ",
    "θ",
    "ϑ",
    "क्ष",
    "कि",
    "മാ",
    "ⓐ",
    "Ⓐ",
    "x1",
    "9",
    "a_b",
    "o'k",
    "a-b",
    "ǅ",
    "ǆ",
    "Ǆ",
    "ﬅ",
    "ﬆ",
    "ä",
    "ΐ",
    "ΐ",
    "ẛ",
    "ṡ",
]
SEPS = [" ", "  ", ", ", "-", "\n", ". ", "'", "_", " [[x]] ", "\u00a0"]


def _notes(titles):
    return [
        SimpleNamespace(id=f"c{i}", kind="concept", fields={"title": t}, body="")
        for i, t in enumerate(titles)
    ]


def _old(rx, text):
    return {m.lower(): m for m in rx.findall(text)}


def _new(scan, text):
    return {k: text[a:b] for k, (a, b) in scan(text).items()}


title = st.lists(st.sampled_from(WORDS), min_size=2, max_size=4).map(" ".join)
piece = st.one_of(
    st.sampled_from(WORDS),
    st.sampled_from(SEPS),
    title,
    title.map(str.upper),
    title.map(str.title),
    title.map(str.swapcase),
)
text = st.lists(piece, max_size=30).map("".join)


@settings(max_examples=800, deadline=None)
@given(st.lists(title, min_size=1, max_size=6), st.lists(text, min_size=1, max_size=4))
def test_scan_equals_findall(titles, texts):
    mention = lint._mention_re(_notes(titles), set())
    if mention is None:
        return
    scan = lint._mention_scanner(mention)
    for t in texts:
        t = lint._ANY_LINK_RE.sub(" ", t)
        assert _new(scan, t) == _old(mention[0], t), (titles, t)


@settings(max_examples=200, deadline=None)
@given(
    st.lists(st.from_regex(r"[a-zA-Z0-9' _-]{1,8}", fullmatch=True), min_size=2, max_size=8),
    st.lists(st.from_regex(r"[a-zA-Z0-9' _.-]{0,80}", fullmatch=True), min_size=1, max_size=5),
)
def test_ascii_scan_equals_findall(words, texts):
    titles = [f"{a} {b}" for a, b in zip(words, words[1:], strict=False)]
    mention = lint._mention_re(_notes(titles), set())
    if mention is None:
        return
    scan = lint._mention_scanner(mention)
    for t in texts + [" ".join(words + words), " ".join(titles).upper()]:
        assert _new(scan, t) == _old(mention[0], t), (titles, t)


def test_prefix_titles_and_adjacent_mentions():
    mention = lint._mention_re(_notes(["big data", "big data lake", "data lake"]), set())
    scan = lint._mention_scanner(mention)
    for t in (
        "Big Data Lake and big data. BIG DATA big data",
        "big data lakes data lake",
        "big data  lake",
        "xbig data lake",
        "data lake data lake",
    ):
        assert _new(scan, t) == _old(mention[0], t)
    assert _new(scan, "Big Data Lake, big data") == {
        "big data lake": "Big Data Lake",
        "big data": "big data",
    }


def test_case_partners_fall_back_to_the_regex():
    mention = lint._mention_re(_notes(["fish is", "ſtone cold"]), set())
    scan = lint._mention_scanner(mention)
    for t in ("FISH ıs here", "fiſh iſ", "ſTONE cold", "stone cold", "İ fish is"):
        assert _new(scan, t) == _old(mention[0], t)


def test_unicode_facts_the_scanner_relies_on():
    """Over every code point: `.lower()` keeps the length (but for U+0130), keeps \\w-ness, and
    sre's case-insensitive match of a literal is the lowercase comparison (but for the partners
    in `re._casefix._EXTRA_CASES`, which the scanner sends to the regex)."""
    import _sre
    from re._casefix import _EXTRA_CASES as partners

    w = re.compile(r"\w")
    for i in range(0x110000):
        c = chr(i)
        low = c.lower()
        if i == 0x130:
            assert len(low) == 2
            continue
        assert len(low) == 1
        assert bool(w.match(c)) == bool(w.match(low))
        if low != c:  # a character with a case partner is "cased" to sre, so it folds
            assert _sre.unicode_iscased(ord(low)) and low.lower() == low
    for p in partners:
        assert chr(p).lower() == chr(p)
