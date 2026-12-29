"""The shell's canvas, screen and text rules: no terminal needed, only strings.

Note text is untrusted input, so the central test is that nothing a note can contain reaches
the terminal except the renderer's own escapes.
"""

import re
import unicodedata

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold.tui import cells
from keepfold.tui.canvas import (
    DIM,
    PAPER,
    SEL,
    SYNC_OFF,
    SYNC_ON,
    VERM,
    Canvas,
    Screen,
    Style,
    detect_depth,
    render_row,
    sgr,
)
from keepfold.tui.term import FakeTerm

OWN_ESCAPES = re.compile(r"\x1b\[[0-9;]*[mG]")  # the SGR and CHA sequences the renderer writes
JAPANESE, WIDE_EMOJI, SUN = "\u6f22\u5b57", "\U0001f600", "\u2600"
HINDI = "\u0915\u094d\u0937\u0924\u094d\u0930\u093f\u092f"  # क्षत्रिय
MALAYALAM = "\u0d1e\u0d3e\u0d7b"  # ഞാൻ
FLAGGED = "\u0d28\u0d4d\u200d"  # a chillu spelled with a ZWJ


def visible(row: str) -> str:
    """A rendered row with the renderer's own escapes taken out: what the terminal would show."""
    return OWN_ESCAPES.sub("", row)


def render_text(text: str, cols: int = 40) -> str:
    canvas = Canvas(cols, 1)
    canvas.put(0, 0, text)
    return render_row(canvas.cells[0], last=False)


# ---------- the escape-injection defence ----------


@pytest.mark.parametrize(
    "hostile",
    [
        "\x1b[31mred\x1b[0m",  # a colour escape in a note title
        "\x1b]0;owned\x07",  # an OSC that would retitle the window
        "\x9b31m",  # the one-byte CSI
        "a\x00b\x07c\x08d",  # NUL, bell, backspace
        "\x7fdel",
        "\u202eevil\u202c",  # bidi override
        "\u2066x\u2069",  # bidi isolates
        "\u061c\u200e\u200f",  # Arabic mark, LRM, RLM
        "a\u2028b\u2029c",  # line and paragraph separators
        "\ud800lone",  # a surrogate would crash the UTF-8 write
        "soft\u00adhyphen\u200bzero\ufeffbom",  # other format characters
        "\U000e0041tag",
    ],
)
def test_put_drops_every_control_and_bidi_character(hostile):
    row = visible(render_text(hostile))
    assert "\x1b" not in row
    for ch in row:
        assert unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Zl", "Zp"), hex(ord(ch))


def test_tab_and_newline_become_spaces_and_the_text_survives():
    assert visible(render_text("a\tb\nc")).startswith("a b c")


@settings(max_examples=300, deadline=None)
@given(st.text(alphabet=st.characters(exclude_categories=[]), max_size=60))
def test_nothing_but_the_renderers_own_escapes_reaches_the_terminal(text):
    row = visible(render_text(text, cols=30))
    for ch in row:
        category = unicodedata.category(ch)
        assert category not in ("Cc", "Cs", "Zl", "Zp")
        assert category != "Cf" or ch in cells.ZWJ + cells.ZWNJ
    assert "\x1b" not in row


def test_a_hostile_title_cannot_split_the_frame_or_move_the_cursor():
    canvas = Canvas(20, 2)
    canvas.put(0, 0, "ok\x1b[2J\x1b[1;1Hpwn")
    frame = Screen(FakeTerm()).frame(canvas)
    assert frame.count("\x1b[2J") == 1  # only the screen's own clear on the first frame
    assert frame.count("\x1b[1;1H") == 1


# ---------- width ----------


@pytest.mark.parametrize(
    ("text", "columns"),
    [
        ("hello", 5),
        (JAPANESE, 4),
        (WIDE_EMOJI, 2),
        (SUN, 1),  # text presentation
        (SUN + "\ufe0f", 2),  # VS16 makes it an emoji
        ("e\u0301", 1),  # a combining accent
        (HINDI, 6),  # क्ष त्रि य: the virama and the vowel sign add no column of their own
        (MALAYALAM, 3),
        (FLAGGED, 1),  # virama and ZWJ take no column
        ("a\x1b[31mb", 6),  # the ESC is dropped, the rest is text: widths follow what is drawn
    ],
)
def test_text_width_counts_the_columns_the_terminal_uses(text, columns):
    assert cells.text_width(text) == columns


@pytest.mark.parametrize("text", [JAPANESE, WIDE_EMOJI, SUN + "\ufe0f", HINDI, MALAYALAM, "abc"])
def test_put_advances_by_exactly_the_text_width(text):
    assert Canvas(20, 1).put(3, 0, text) == 3 + cells.text_width(text)


def test_a_wide_character_fills_two_cells():
    canvas = Canvas(6, 1)
    canvas.put(1, 0, JAPANESE)
    assert [c[0] for c in canvas.cells[0]] == [" ", "\u6f22", "", "\u5b57", "", " "]


def test_a_wide_character_that_does_not_fit_becomes_a_space():
    canvas = Canvas(3, 1)
    canvas.put(2, 0, "\u6f22")
    assert canvas.cells[0][2][0] == " "


def test_overwriting_half_of_a_wide_character_blanks_the_other_half():
    canvas = Canvas(6, 1)
    canvas.put(0, 0, JAPANESE)
    canvas.put(1, 0, "x")  # lands on the tail of the first character
    assert [c[0] for c in canvas.cells[0][:4]] == [" ", "x", "\u5b57", ""]
    canvas.put(2, 0, "y")  # lands on the lead of the second
    assert [c[0] for c in canvas.cells[0][:4]] == [" ", "x", "y", " "]


def test_a_vs16_symbol_takes_two_cells_and_the_mark_rides_on_it():
    canvas = Canvas(6, 1)
    assert canvas.put(0, 0, SUN + "\ufe0f!") == 3
    assert [c[0] for c in canvas.cells[0][:4]] == [SUN + "\ufe0f", "", "!", " "]


def test_a_mark_with_nothing_before_it_in_the_text_is_dropped():
    canvas = Canvas(4, 1)
    canvas.put(0, 0, "a")
    canvas.put(1, 0, "\u0301b")  # the accent belongs to nothing written by this call
    assert [c[0] for c in canvas.cells[0][:3]] == ["a", "b", " "]


def test_text_clips_at_both_edges_without_error():
    canvas = Canvas(4, 1)
    assert canvas.put(-2, 0, "abcdef") == 4
    assert [c[0] for c in canvas.cells[0]] == ["c", "d", "e", "f"]
    assert canvas.put(0, 5, "off screen") == 10  # a row that does not exist


@pytest.mark.parametrize(
    ("text", "columns", "expected"),
    [
        ("hello", 10, "hello"),
        ("hello", 3, "he\u2026"),
        ("hello", 0, ""),
        (JAPANESE * 2, 5, JAPANESE + "\u2026"),
        (HINDI, 4, "\u0915\u094d\u0937" + "\u2026"),  # cuts between clusters, never inside क्ष
        (MALAYALAM, 2, "\u2026"),  # ഞാ is one cluster, two columns: it does not fit in one
        ("\U0001f468\u200d\U0001f469", 3, "\u2026"),  # a ZWJ sequence is not cut
    ],
)
def test_truncate_cuts_at_cluster_boundaries(text, columns, expected):
    assert cells.truncate(text, columns) == expected


def test_clusters_keep_conjuncts_and_vowel_signs_with_their_consonant():
    assert list(cells.clusters(HINDI)) == [
        "\u0915\u094d\u0937",
        "\u0924\u094d\u0930\u093f",
        "\u092f",
    ]
    assert list(cells.clusters(MALAYALAM)) == ["\u0d1e\u0d3e", "\u0d7b"]


# ---------- rendering ----------


def test_render_snapshot_with_runs_of_style_and_a_blank_tail():
    canvas = Canvas(6, 2)
    canvas.put(0, 0, "ab", fg=VERM, bold=True)
    frame = Screen(FakeTerm()).frame(canvas)
    assert frame == (
        f"{SYNC_ON}\x1b[2J"
        "\x1b[1;1H\x1b[0;1;38;2;226;73;43mab\x1b[0m    \x1b[0m"
        "\x1b[2;1H\x1b[0m     \x1b[0m"  # the last row loses its final cell
        f"{SYNC_OFF}"
    )


def test_the_last_cell_of_the_last_row_is_never_written():
    canvas = Canvas(4, 2)
    for y in range(2):
        canvas.put(0, y, "xxxx")
    frame = Screen(FakeTerm()).frame(canvas)
    first, last = frame.split("\x1b[2;1H")
    assert "xxxx" in first
    assert visible(last).replace(SYNC_OFF, "").replace("\x1b[0m", "").count("x") == 3


def test_a_wide_character_straddling_the_last_cell_is_dropped_with_it():
    canvas = Canvas(4, 1)
    canvas.put(2, 0, "\u6f22")
    assert "\u6f22" not in render_row(canvas.cells[0], last=True)
    assert "\u6f22" in render_row(canvas.cells[0], last=False)


def test_an_unchanged_frame_writes_nothing_and_a_changed_row_writes_only_itself():
    term = FakeTerm()
    screen = Screen(term)
    first = Canvas(5, 3)
    first.put(0, 0, "one")
    first.put(0, 1, "two")
    screen.show(first)
    screen.show(first)  # same object, nothing new
    second = Canvas(5, 3)
    second.put(0, 0, "one")
    second.put(0, 1, "TWO")
    screen.show(second)
    assert len(term.writes) == 2
    assert "\x1b[2;1H" in term.writes[1]
    assert "\x1b[1;1H" not in term.writes[1]
    assert "\x1b[2J" not in term.writes[1]


def test_a_resize_clears_and_repaints_everything():
    term = FakeTerm()
    screen = Screen(term)
    screen.show(Canvas(5, 3))
    screen.show(Canvas(6, 3))
    assert term.writes[1].count("\x1b[2J") == 1
    assert term.writes[1].count("H") == 3  # all three rows again


def test_invalidate_repaints_after_a_suspend():
    term = FakeTerm()
    screen = Screen(term)
    canvas = Canvas(5, 2)
    screen.show(canvas)
    screen.invalidate()
    screen.show(Canvas(5, 2))
    assert len(term.writes) == 2


def test_each_frame_is_one_write_wrapped_in_synchronized_output():
    term = FakeTerm()
    screen = Screen(term)
    for text in ("a", "b", "c"):
        canvas = Canvas(5, 2)
        canvas.put(0, 0, text)
        canvas.put(0, 1, text)
        screen.show(canvas)
    assert len(term.writes) == 3
    for write in term.writes:
        assert write.startswith(SYNC_ON)
        assert write.endswith(SYNC_OFF)
        assert write.count(SYNC_ON) == write.count(SYNC_OFF) == 1


def test_a_row_is_re_anchored_after_malayalam_so_the_border_stays_straight():
    canvas = Canvas(8, 1)
    end = canvas.put(0, 0, MALAYALAM)
    canvas.put(end, 0, "\u2502")  # a box edge right after the run
    row = render_row(canvas.cells[0], last=False)
    assert f"{MALAYALAM}\x1b[4G\u2502" in row


def test_plain_ascii_rows_carry_no_column_anchors():
    assert "G" not in render_text("just ascii and \u2500\u2502 boxes").replace("\x1b[0m", "")


def test_box_and_band_and_segs_and_fill_and_dimmed():
    canvas = Canvas(6, 4)
    canvas.box(0, 0, 6, 3, VERM, fill=SEL)
    assert canvas.cells[0][0][0] == "\u256d"
    assert canvas.cells[1][1][2] == SEL
    canvas.band(3, SEL)
    assert all(cell[2] == SEL for cell in canvas.cells[3])
    assert canvas.segs(0, 3, [("ab", VERM, True), ("c", DIM)], bg=SEL) == 3
    assert canvas.cells[3][0] == ("a", VERM, SEL, True)
    assert canvas.cells[3][2] == ("c", DIM, SEL, False)
    canvas.fill(0, 0, 2, 1, PAPER)
    assert canvas.cells[0][1][2] == PAPER
    assert canvas.dimmed(8).cells[3][0][0] == "a"
    assert canvas.dimmed(8).cells[3][0][1] != VERM


def test_put_takes_its_style_by_keyword_only():
    with pytest.raises(TypeError):
        Canvas(3, 1).put(0, 0, "a", VERM)


# ---------- colour depth ----------


@pytest.mark.parametrize(
    ("depth", "expected"),
    [
        ("truecolor", "\x1b[0;1;38;2;226;73;43;48;2;54;51;46m"),
        ("256", "\x1b[0;1;38;5;166;48;5;236m"),
        ("16", "\x1b[0;1;91;100m"),
        ("none", "\x1b[0;1;7m"),
    ],
)
def test_one_style_in_each_colour_depth(depth, expected):
    assert sgr(Style(depth), VERM, SEL, True) == expected


def test_with_no_colour_only_bold_dim_and_reverse_remain():
    assert sgr(Style("none"), DIM, None, False) == "\x1b[0;2m"
    assert sgr(Style("none"), VERM, PAPER, False) == "\x1b[0;7m"
    assert sgr(Style("none"), None, None, False) == "\x1b[0m"


def test_the_ink_accent_draws_vermilion_as_bold_paper():
    assert sgr(Style("truecolor", "ink"), VERM, None, False) == "\x1b[0;1;38;2;246;242;234m"


def test_every_frame_in_none_depth_has_no_colour_codes():
    canvas = Canvas(8, 2)
    canvas.put(0, 0, "hi", fg=VERM, bg=SEL, bold=True)
    frame = Screen(FakeTerm(), Style("none")).frame(canvas)
    assert "38;" not in frame
    assert "48;" not in frame


@pytest.mark.parametrize(
    ("env", "setting", "expected"),
    [
        ({}, "auto", "256"),
        ({"COLORTERM": "truecolor"}, "auto", "truecolor"),
        ({"COLORTERM": "24bit"}, "auto", "truecolor"),
        ({"WT_SESSION": "x"}, "auto", "truecolor"),
        ({"TERM_PROGRAM": "vscode"}, "auto", "truecolor"),
        ({"TERM_PROGRAM": "Apple_Terminal"}, "auto", "256"),
        ({"COLORTERM": "truecolor"}, "16", "16"),
        ({"COLORTERM": "truecolor"}, "none", "none"),
        ({"COLORTERM": "truecolor", "NO_COLOR": "1"}, "auto", "none"),
        ({"NO_COLOR": "1"}, "16", "none"),  # NO_COLOR beats the setting
        ({"NO_COLOR": ""}, "auto", "256"),  # an empty value does not count (no-color.org)
    ],
)
def test_detect_depth(env, setting, expected):
    assert detect_depth(env, setting) == expected
