"""Column widths in the shell for Hindi, Malayalam, CJK and emoji text.

Combining marks take no column, CJK takes two, a cut must never split a cluster, and every
place that pads, centres or slices text must count columns, not characters."""

from __future__ import annotations

import re
from datetime import datetime

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold.tui import cells, chrome, jobs, messages
from keepfold.tui.boot import Ctx
from keepfold.tui.canvas import Canvas, render_row
from keepfold.tui.pages import search
from keepfold.tui.pages.search import Hit
from keepfold.tui.state import Shell

NOW = datetime(2026, 12, 30, 9, 41).timestamp()
HINDI = "\u0915\u094d\u0937\u0924\u094d\u0930\u093f\u092f"  # क्षत्रिय
MALAYALAM = (
    "\u0d1e\u0d3e\u0d7b\u0d15\u0d4d\u0d15\u0d4d\u0d15\u0d33\u0d4d\u200d"  # with a ZWJ chillu
)
CJK = "\u65e5\u672c\u8a9e\u306e\u30bf\u30a4\u30c8\u30eb"
EMOJI = "\U0001f468\u200d\U0001f469\u200d\U0001f467 \U0001f600\U0001f600\U0001f600"
ESCAPE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


@pytest.fixture(autouse=True)
def fresh_language():
    messages.reset_language()
    yield
    messages.reset_language()


@pytest.fixture
def language(monkeypatch):
    def set_to(code: str) -> None:
        monkeypatch.setenv("KEEPFOLD_LANG", code)
        messages.reset_language()

    return set_to


def drawn_width(canvas: Canvas, y: int) -> int:
    """Columns the terminal shows for row y: the rendered text without its escapes."""
    return cells.text_width(ESCAPE.sub("", render_row(canvas.cells[y], last=True)))


# ---------- the width functions ----------


def test_pad_fills_to_the_column_not_the_character_count():
    for text in (HINDI, MALAYALAM, CJK, "abc"):
        assert cells.text_width(cells.pad(text, 12)) == 12
    assert cells.text_width(cells.pad(CJK, 5)) <= 5  # cut when too long, never wider


def test_cjk_counts_two_columns_a_character():
    assert cells.text_width(CJK) == 2 * len(CJK)
    assert cells.truncate(CJK, 7) == CJK[:3] + "\u2026"  # 6 columns and the ellipsis


@pytest.mark.parametrize("columns", range(14))
def test_an_emoji_title_never_overflows_its_columns(columns):
    assert cells.text_width(cells.truncate(EMOJI, columns)) <= columns


ALPHABET = st.sampled_from(
    list(HINDI + MALAYALAM + CJK + "ab \u200d\u200c\u093e\u0d3e\U0001f600\u2764\ufe0f")
)


@settings(max_examples=300, deadline=None)
@given(st.lists(ALPHABET, max_size=30).map("".join), st.integers(0, 20))
def test_truncate_fits_and_never_cuts_a_cluster(text, columns):
    out = cells.truncate(text, columns)
    assert cells.text_width(out) <= columns
    if out.endswith(cells.ELLIPSIS):
        kept = out[:-1]
        assert not kept.endswith((cells.ZWJ, "\u094d", "\u0d4d"))  # no dangling virama or joiner
        units = list(cells.clusters(cells.clean(text)))
        assert "".join(units[: len(list(cells.clusters(kept)))]) == kept  # a whole-cluster prefix


# ---------- the drawing sites ----------


def test_the_too_small_message_is_cut_by_columns(language):
    language("ml")
    canvas = chrome.too_small(12, 3)
    assert drawn_width(canvas, 1) <= 12
    row = "".join(c[0] for c in canvas.cells[1])
    assert not re.search(r"\s[\u0d3e-\u0d4d]", row)  # no vowel sign left without its consonant


def test_the_placeholder_is_cut_on_a_cluster(language):
    language("ml")
    shell = Shell(Ctx(root=None), spawner=jobs.Spawner(threaded=False))
    canvas = Canvas(30, 6)
    chrome.input_box(canvas, shell, 1, MALAYALAM * 12, NOW)
    assert drawn_width(canvas, 2) <= 30
    assert "\u2026" in "".join(c[0] for c in canvas.cells[2])


def test_a_typed_line_scrolls_by_columns_and_keeps_the_caret_inside():
    shell = Shell(Ctx(root=None), spawner=jobs.Spawner(threaded=False))
    shell.set_text(CJK * 4, NOW)  # 64 columns in a 22-column box
    canvas = Canvas(30, 6)
    chrome.input_box(canvas, shell, 1, "", 0.0)
    assert drawn_width(canvas, 2) <= 30
    assert any(c[0] == "\u30eb" for c in canvas.cells[2])  # the end, where the caret is, shows


def test_highlight_keeps_marks_on_their_consonant():
    canvas = Canvas(30, 1)
    chrome.highlight(canvas, 2, 0, HINDI, [1], base=None)
    assert "".join(c[0] for c in canvas.cells[0]).strip() == HINDI


def test_hints_are_dropped_by_columns_not_characters():
    from keepfold.tui import widgets

    hints = [("enter", MALAYALAM), ("esc", HINDI)]
    canvas = Canvas(60, 1)
    end = widgets.hint_row(canvas, 0, 0, hints, 40)
    assert end <= 40 + 3  # the trailing gap of the last pair


# ---------- whole pages ----------


def _home_shell() -> Shell:
    ctx = Ctx(joined=True)
    ctx.hub = {"server": {"version": "0.21.9"}, "error": None, "ms": 41}
    ctx.home = {
        "counts": {"note": 40, "concept": 2},
        "pages": 42,
        "changed_since_yesterday": 3,
        "recent": [
            {"id": "a", "kind": "note", "title": CJK * 3, "mtime_ns": 1},
            {"id": "b", "kind": "note", "title": EMOJI * 3, "mtime_ns": 1},
            {"id": "c", "kind": "note", "title": MALAYALAM * 3, "mtime_ns": 1},
        ],
        "due": 5,
        "due_titles": [HINDI * 4, CJK * 5, EMOJI * 4],
        "status": {"index": {"state": "ready", "pages": 42}, "ai_apps": True},
    }
    shell = Shell(ctx, spawner=jobs.Spawner(threaded=False))
    shell.page = "home"
    return shell


def _search_shell() -> Shell:
    shell = Shell(Ctx(root=None), spawner=jobs.Spawner(threaded=False))
    shell.page = "search"
    st_ = search.state(shell)
    st_.results = [
        Hit("a", CJK * 4, 0.9, "note", 10**18, 2, MALAYALAM * 9, HINDI),
        Hit("b", EMOJI * 3, 0.5, "note", 10**18, 0, HINDI * 9, MALAYALAM),
        Hit("c", HINDI * 6, None, "note", 10**18, 1, CJK * 9, CJK),
    ]
    st_.shown_for = st_.asked = st_.text = "\u0d1e\u0d3e"
    shell.set_text("\u0d1e\u0d3e", NOW)
    return shell


@pytest.mark.parametrize("code", ["hi", "ml"])
@pytest.mark.parametrize(("cols", "rows"), [(80, 24), (60, 20)])
@pytest.mark.parametrize("make", [_home_shell, _search_shell])
def test_no_row_is_wider_than_the_terminal(language, monkeypatch, code, cols, rows, make):
    language(code)
    monkeypatch.setattr(
        Shell, "vault_label", property(lambda self: "~/\u0d35\u0d3e\u0d7e\u0d1f\u0d4d")
    )
    frame = make().canvas(cols, rows, NOW)
    assert [y for y in range(rows) if drawn_width(frame, y) > cols] == []


def test_the_home_status_names_line_up_in_hindi(language, monkeypatch):
    language("hi")
    monkeypatch.setattr(Shell, "vault_label", property(lambda self: "~"))
    frame = _home_shell().canvas(120, 34, NOW)
    firsts = {  # the first character of each row's detail text, which starts 11 columns on
        messages.say("status.search"): messages.say("scope.hub")[0],
        messages.say("status.ai"): messages.say("status.ai.on")[0],
    }
    seen = 0
    for row in frame.cells[5:]:  # below the header, which has its own dot
        for x, cell in enumerate(row):
            name = next(
                (n for n in firsts if "".join(c[0] for c in row[x + 2 : x + 2 + len(n)]) == n), None
            )
            if cell[0] in "\u25cf\u25cb" and name:
                assert row[x + 11][0][0] == firsts[name], (name, x)
                seen += 1
    assert seen == 2  # the hub row has no host text here, so its detail starts with a space


# ---------- the input line moves and deletes by cluster ----------

KSSA = "\u0915\u094d\u0937"  # क्ष
KKA = "\u0d15\u0d4d\u0d15"  # ക്ക
FAMILY = "\U0001f468\u200d\U0001f469\u200d\U0001f467"


def typing_shell(text: str, cur: int | None = None) -> Shell:
    shell = Shell(Ctx(root=None), spawner=jobs.Spawner(threaded=False))
    shell.set_text(text, NOW)
    shell.cur = len(text) if cur is None else cur
    return shell


def test_backspace_after_a_conjunct_removes_the_whole_cluster():
    shell = typing_shell("a" + KSSA)
    shell.handle("BACKSPACE", NOW)
    assert (shell.text, shell.cur) == ("a", 1)


def test_right_over_a_malayalam_conjunct_moves_one_cluster_and_left_comes_back():
    shell = typing_shell(KKA + "b", 0)
    shell.handle("RIGHT", NOW)
    assert shell.cur == len(KKA)
    shell.handle("LEFT", NOW)
    assert shell.cur == 0


def test_delete_at_a_zwj_emoji_removes_it_whole():
    shell = typing_shell(FAMILY + "z", 0)
    shell.handle("DEL", NOW)
    assert (shell.text, shell.cur) == ("z", 0)


def test_a_vowel_sign_is_deleted_with_its_consonant():
    shell = typing_shell("\u0924\u094d\u0930\u093f")  # त्रि
    shell.handle("BACKSPACE", NOW)
    assert shell.text == ""


def test_plain_text_still_moves_and_deletes_one_character():
    shell = typing_shell("abc", 1)
    shell.handle("RIGHT", NOW)
    shell.handle("BACKSPACE", NOW)
    assert (shell.text, shell.cur) == ("ac", 1)


# ---------- Hub devices and Brain kinds ----------


def column_of(row, text: str) -> int | None:
    """The column where `text` starts in a canvas row (one cell a column)."""
    for x in range(len(row)):
        if "".join(c[0] for c in row[x:]).startswith(text):
            return x
    return None


@pytest.mark.parametrize("code", ["hi", "ml"])
def test_hub_device_rows_fit_and_line_up(language, monkeypatch, code):
    from keepfold.tui.pages import hub

    language(code)
    monkeypatch.setattr(Shell, "vault_label", property(lambda self: "~"))
    shell = Shell(Ctx(joined=True), spawner=jobs.Spawner(threaded=False))
    shell.page = "hub"
    names = (HINDI, MALAYALAM, CJK * 3)
    hub.state(shell).devices = [
        (names[0], True, True),
        (names[1], False, False),
        (names[2], True, False),
    ]
    frame = shell.canvas(80, 24, NOW)
    assert [y for y in range(24) if drawn_width(frame, y) > 80] == []
    tags = [messages.say(k) for k in ("hub.device.me", "hub.device.revoked", "hub.device.active")]
    for row in frame.cells[5:]:
        for tag in tags:
            x = column_of(row, tag)
            if x is not None and row[x - 17][0] in "\u25cf\u25cb":
                tags.remove(tag)  # the tag sits 2 + 15 columns after its dot
                break
    assert tags == []


@pytest.mark.parametrize("code", ["hi", "ml"])
def test_brain_kind_rows_fit_and_the_bars_line_up(language, monkeypatch, code):
    language(code)
    monkeypatch.setattr(Shell, "vault_label", property(lambda self: "~"))
    shell = Shell(Ctx(root=None), spawner=jobs.Spawner(threaded=False))
    shell.page = "brain"
    kinds = [(HINDI, 9), (MALAYALAM, 4), (EMOJI, 2)]
    shell.brain = {
        "mapped": True,
        "lobes": [{"title": CJK, "count": 9, "colour": (200, 120, 90)}],
        "links": [],
        "kinds": kinds,
        "growth": [1, 2, 3],
        "strong": [],
        "weak": [],
    }
    frame = shell.canvas(80, 24, NOW)
    assert [y for y in range(24) if drawn_width(frame, y) > 80] == []
    for name, _n in kinds:
        shown = cells.truncate(name, 9)
        hits = [(r, column_of(r, shown)) for r in frame.cells if column_of(r, shown) is not None]
        assert hits, name
        row, x = hits[0]
        assert row[x + 10][0] in "\u2501\u2500"  # the bar starts 10 columns after the name


# ---------- input caret scroll: same window as the old per-character scan, in O(visible) ----------

_PIECES = [
    "a",
    "b",
    " ",
    "\u4e2d",
    "\u6587",
    "e\u0301",
    "\u2764\ufe0f",
    "\U0001f468\u200d\U0001f469",
    HINDI,
    MALAYALAM,
    "\ufe0f",
    "\u0301",
]


def _old_scroll_start(text: str, cur: int, room: int) -> int:
    start = max(0, cur - 4 * room)
    while start < cur and cells.text_width(text[start:cur]) > room - 1:
        start += 1
    return start


@settings(max_examples=400, deadline=None)
@given(
    st.lists(st.sampled_from(_PIECES), max_size=120).map("".join),
    st.integers(min_value=2, max_value=60),
    st.data(),
)
def test_scroll_start_matches_old_scan(text, room, data):
    cur = data.draw(st.integers(min_value=0, max_value=len(text)))
    assert chrome.scroll_start(text, cur, room) == _old_scroll_start(text, cur, room)


def test_input_box_cost_is_flat_on_a_long_line():
    import time
    from types import SimpleNamespace

    canvas = Canvas(300, 6)
    shell = SimpleNamespace(text="x" * 1000, cur=1000, sel=0)
    t0 = time.process_time()
    for _ in range(20):
        chrome.input_box(canvas, shell, 1, "ph", 0.0)
    assert (time.process_time() - t0) / 20 < 0.02  # was 0.3 s per frame


def test_a_long_add_echo_ends_in_an_ellipsis():
    from keepfold.tui import transcript

    canvas = Canvas(40, 6)
    transcript.draw(canvas, [transcript.Entry("/add " + "word " * 30)], 0, 5, NOW)
    rows = ["".join(c[0] for c in line).rstrip() for line in canvas.cells]
    row = next(r for r in rows if r.strip().startswith("\u203a"))
    assert row.endswith("\u2026") and cells.text_width(row) <= 40


# ---------- small screens: keys list, footer, toast, preview ----------


def _rows(canvas: Canvas) -> list[str]:
    return ["".join(c[0] or "" for c in line).rstrip() for line in canvas.cells]


@pytest.mark.parametrize("code", ["en", "hi", "ml"])
@pytest.mark.parametrize(("cols", "rows"), [(60, 20), (80, 24), (120, 40)])
def test_keys_list_leaves_the_input_box_and_footer_alone(language, code, cols, rows):
    language(code)
    shell = _home_shell()
    plain = _rows(shell.canvas(cols, rows, NOW))
    shell.overlay = "keys"
    shown = _rows(shell.canvas(cols, rows, NOW))
    assert "ctrl+c" in "\n".join(shown)
    assert shown[rows - 5 :] == plain[rows - 5 :]  # input box, blank row and status line


@pytest.mark.parametrize("code", ["en", "hi", "ml"])
def test_footer_keeps_help_and_quit_at_60_by_20(language, code):
    language(code)
    footer = _rows(_home_shell().canvas(60, 20, NOW))[-1]
    assert "?" in footer and "ctrl+c" in footer


@pytest.mark.parametrize("code", ["en", "hi", "ml"])
@pytest.mark.parametrize(("cols", "rows"), [(60, 20), (80, 24), (120, 40)])
def test_a_toast_covers_the_footer_only_while_it_shows(language, code, cols, rows):
    language(code)
    shell = _search_shell()
    plain = _rows(shell.canvas(cols, rows, NOW))
    shell.toast_at("TOASTMARK", NOW)
    shown = _rows(shell.canvas(cols, rows, NOW + 1))
    assert "TOASTMARK" in shown[-1]
    assert shown[:-1] == plain[:-1]  # no page row, input row or popup row is touched
    assert chrome.grid(Canvas(cols, rows)).bot == rows - 6  # pages keep their full height
    later = _rows(shell.canvas(cols, rows, NOW + 10))  # past 2.5 s the toast clears itself
    assert later == plain


def test_a_toast_is_cleared_when_the_page_changes():
    shell = _home_shell()
    shell.toast_at("Saved", NOW)
    shell.goto("search", NOW)
    assert shell.toast is None


def test_the_preview_of_a_long_note_is_capped(language, tmp_path):
    language("en")
    shell = _search_shell()
    shell.ctx.root = tmp_path
    st_ = search.state(shell)
    st_.results = [Hit("a", "Long", None, "note", 10**18, 0, "word " * 400, "x")]
    shown = _rows(shell.canvas(120, 40, NOW))
    preview = [r for r in shown if "word word" in r.split("\u2502")[-1]]
    assert 0 < len(preview) <= search.PREVIEW_LINES
    assert preview[-1].rstrip().endswith("\u2026")
