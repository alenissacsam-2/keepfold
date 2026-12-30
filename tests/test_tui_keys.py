"""Key input: the POSIX byte parser, the lone-Esc timeout, and the Windows msvcrt reader.

No terminal is involved: bytes and fake msvcrt calls go in, key tokens come out.
"""

import types

import pytest

from keepfold.tui.keys import (
    ESC_WAIT,
    PASTE_MAX,
    PASTE_WAIT,
    FakeKeys,
    Parser,
    PosixKeys,
    WindowsKeys,
    paste_text,
)


def parse(data: bytes) -> list[str]:
    return Parser().feed(data)


# ---------- POSIX parser ----------


@pytest.mark.parametrize(
    ("data", "keys"),
    [
        (b"abc", ["a", "b", "c"]),
        (b" ", [" "]),
        (b"\r", ["ENTER"]),
        (b"\n", ["ENTER"]),
        (b"\t", ["TAB"]),
        (b"\x7f", ["BACKSPACE"]),
        (b"\x08", ["BACKSPACE"]),
        (b"\x03", ["C-C"]),
        (b"\x04", ["C-D"]),
        (b"\x0b", ["C-K"]),
        (b"\x15", ["C-U"]),
        (b"\x01\x1a", ["C-A", "C-Z"]),
        (b"\x00\x1c", []),  # Ctrl+Space and the file separators mean nothing
        (b"\x1b[A\x1b[B\x1b[C\x1b[D", ["UP", "DOWN", "RIGHT", "LEFT"]),
        (b"\x1bOA\x1bOB\x1bOC\x1bOD", ["UP", "DOWN", "RIGHT", "LEFT"]),  # application mode
        (b"\x1b[H\x1b[F", ["HOME", "END"]),
        (b"\x1b[1~\x1b[4~\x1b[7~\x1b[8~", ["HOME", "END", "HOME", "END"]),
        (b"\x1b[2~\x1b[3~\x1b[5~\x1b[6~", ["INS", "DEL", "PGUP", "PGDN"]),
        (b"\x1b[Z", ["S-TAB"]),
        (b"\x1b[1;5C\x1b[1;5D", ["C-RIGHT", "C-LEFT"]),
        (b"\x1b[1;5A\x1b[1;5B", ["C-UP", "C-DOWN"]),
        (b"\x1b[1;2A", ["S-UP"]),
        (b"\x1b[1;3C", ["A-RIGHT"]),
        (b"\x1b[1;1A", ["UP"]),  # modifier 1 is "none"
        (b"\x1b[1;4A", []),  # a combination we have no name for
        (b"\x1b[5;5~", ["C-PGUP"]),
        (b"\x1bf", ["A-f"]),
        (b"\x1b\x1b", ["ESC"]),  # the second ESC waits to see what follows
        (b"\x1b\r", ["ESC", "ENTER"]),
        (b"\x1b[999z", []),  # an unknown sequence is swallowed whole
    ],
)
def test_posix_parser_table(data, keys):
    assert parse(data) == keys


def test_every_function_key_in_every_common_encoding():
    ss3 = {1: b"P", 2: b"Q", 3: b"R", 4: b"S"}
    tilde = {1: 11, 2: 12, 3: 13, 4: 14, 5: 15, 6: 17, 7: 18, 8: 19, 9: 20, 10: 21, 11: 23, 12: 24}
    for n in range(1, 13):
        assert parse(b"\x1b[" + b"%d~" % tilde[n]) == [f"F{n}"]
        if n <= 4:
            assert parse(b"\x1bO" + ss3[n]) == [f"F{n}"]
            assert parse(b"\x1b[1;5" + ss3[n]) == [f"C-F{n}"]
    assert parse(b"\x1b[[A\x1b[[E") == ["F1", "F5"]  # the Linux console
    assert parse(b"\x1b[15;5~") == ["C-F5"]


def test_utf8_text_is_one_token_per_character():
    assert parse("é漢".encode()) == ["é", "漢"]
    assert parse("\u0d1e\u0d3e\u0d7b".encode()) == ["\u0d1e", "\u0d3e", "\u0d7b"]


def test_a_utf8_character_split_across_reads_is_not_lost():
    parser, raw = Parser(), "\u0d1e".encode()  # three bytes
    assert parser.feed(raw[:1]) == []
    assert parser.feed(raw[1:2]) == []
    assert parser.feed(raw[2:]) == ["\u0d1e"]


@pytest.mark.parametrize("cut", range(1, 6))
def test_an_escape_sequence_split_at_every_point_gives_the_same_key(cut):
    data = b"\x1b[1;5C"
    parser = Parser()
    keys = parser.feed(data[:cut]) + parser.feed(data[cut:])
    assert keys == ["C-RIGHT"]
    assert parser.pending == ""


def test_the_second_half_of_a_split_sequence_never_becomes_text():
    parser = Parser()
    assert parser.feed(b"x\x1b[") == ["x"]
    assert parser.pending == "\x1b["
    assert parser.feed(b"A") == ["UP"]
    assert parser.feed(b"\x1bO") == []
    assert parser.feed(b"P") == ["F1"]
    assert parser.feed(b"\x1b[[") == []
    assert parser.feed(b"B") == ["F2"]


def test_a_lone_escape_waits_and_flush_turns_it_into_the_esc_key():
    parser = Parser()
    assert parser.feed(b"\x1b") == []
    assert parser.pending == "\x1b"
    assert parser.flush() == ["ESC"]
    assert parser.pending == ""
    assert parser.flush() == []


def test_flush_drops_an_unfinished_sequence_without_inventing_keys():
    parser = Parser()
    parser.feed(b"\x1b[12")
    assert parser.flush() == []
    assert parser.feed(b"a") == ["a"]


# ---------- bracketed paste ----------


def test_a_paste_is_one_token_and_its_line_breaks_cannot_press_enter():
    keys = parse(b"\x1b[200~hello\nworld\r\n\tend\x1b[201~")
    assert keys == ["PASTE:hello world end"]
    assert paste_text(keys[0]) == "hello world end" and paste_text("a") is None


def test_keys_before_and_after_a_paste_still_work():
    assert parse(b"\x03\x1b[200~ab\x1b[201~\x1b[A") == ["C-C", "PASTE:ab", "UP"]


def test_an_escape_sequence_inside_a_paste_is_text_not_a_key():
    keys = parse(b"\x1b[200~\x1b[A rm -rf\x1b[201~")
    assert keys == ["PASTE:[A rm -rf"]  # the ESC is a control character and is dropped


def test_a_paste_split_anywhere_including_inside_its_end_marker():
    data = b"\x1b[200~a\nb\x1b[201~z"
    for cut in range(1, len(data)):
        parser = Parser()
        assert parser.feed(data[:cut]) + parser.feed(data[cut:]) == ["PASTE:a b", "z"], cut


def test_a_paste_that_never_ends_keeps_waiting_and_is_not_cut_by_the_esc_timeout():
    parser = Parser()
    parser.feed(b"\x1b[200~abc\x1b")
    assert parser.flush() == []  # that ESC may be the start of the end marker
    assert parser.feed(b"[201~") == ["PASTE:abc"]
    assert parser.feed(b"q") == ["q"]


def test_an_empty_or_blank_paste_makes_no_token():
    assert parse(b"\x1b[200~\x1b[201~\x1b[200~ \n\x1b[201~") == []


def test_a_paste_is_cut_to_the_limit():
    keys = parse(b"\x1b[200~" + b"x" * (PASTE_MAX + 500) + b"\x1b[201~")
    assert len(paste_text(keys[0]) or "") == PASTE_MAX


def test_ctrl_c_inside_a_paste_ends_it_and_is_a_key():
    parser = Parser()
    assert parser.feed(b"\x1b[200~abc\x03def") == ["PASTE:abc", "C-C", "d", "e", "f"]
    assert not parser.pasting


def test_a_paste_with_no_end_marker_unlocks_after_the_wait():
    now = [0.0]
    keys = PosixKeys(source=Chunks(b"\x1b[200~one\ntwo"), clock=lambda: now[0])
    assert keys.read() == []
    now[0] += PASTE_WAIT / 2
    assert keys.read() == []
    now[0] += PASTE_WAIT
    assert keys.read() == ["PASTE:one two"]
    assert not keys.parser.pasting
    keys.parser.feed(b"")
    assert keys.parser.feed(b"a\r\x03") == ["a", "ENTER", "C-C"]  # typed keys work again


def test_bytes_still_coming_keep_a_long_paste_open():
    now = [0.0]
    keys = PosixKeys(source=Chunks(b"\x1b[200~a", b"b", b"c\x1b[201~"), clock=lambda: now[0])
    out = []
    for _ in range(3):
        now[0] += PASTE_WAIT * 0.6  # more than the wait in all, never without bytes for it
        out += keys.read()
    assert out == ["PASTE:abc"]


# ---------- PosixKeys: reading without blocking, and the Esc timeout ----------


class Chunks:
    """A `source` that hands out one chunk per call, then nothing."""

    def __init__(self, *chunks: bytes):
        self.chunks = list(chunks)

    def __call__(self) -> bytes:
        return self.chunks.pop(0) if self.chunks else b""


def test_posix_keys_returns_what_arrived_and_nothing_when_idle():
    keys = PosixKeys(source=Chunks(b"ab", b"\x1b[A"))
    assert keys.read() == ["a", "b"]
    assert keys.read() == ["UP"]
    assert keys.read() == []


def test_a_lone_esc_becomes_the_esc_key_only_after_the_timeout():
    now = [100.0]
    keys = PosixKeys(source=Chunks(b"\x1b"), clock=lambda: now[0])
    assert keys.read() == []  # might be the start of an arrow
    now[0] += ESC_WAIT / 2
    assert keys.read() == []
    now[0] += ESC_WAIT
    assert keys.read() == ["ESC"]
    assert keys.read() == []


def test_an_esc_followed_in_time_by_the_rest_is_one_key_not_esc_plus_text():
    now = [0.0]
    keys = PosixKeys(source=Chunks(b"\x1b", b"[B"), clock=lambda: now[0])
    assert keys.read() == []
    now[0] += ESC_WAIT / 2
    assert keys.read() == ["DOWN"]


def test_the_default_source_reads_a_real_descriptor():
    import os

    read_end, write_end = os.pipe()
    try:
        os.write(write_end, b"q\x1b[C")
        keys = PosixKeys(read_end) if os.name != "nt" else None
        if keys:  # select() only takes sockets on Windows, where PosixKeys is never used
            assert keys.read() == ["q", "RIGHT"]
    finally:
        os.close(read_end)
        os.close(write_end)


# ---------- Windows reader through a fake msvcrt ----------


def fake_msvcrt(*chars: str) -> types.ModuleType:
    """A module that looks like msvcrt and types the given characters, one getwch() each."""
    queue = list(chars)
    module = types.ModuleType("msvcrt")
    module.kbhit = lambda: bool(queue)  # type: ignore[attr-defined]
    module.getwch = lambda: queue.pop(0)  # type: ignore[attr-defined]
    return module


def win_read(*chars: str) -> list[str]:
    return WindowsKeys(fake_msvcrt(*chars)).read()


@pytest.mark.parametrize(
    ("chars", "keys"),
    [
        (("a", "b"), ["a", "b"]),
        (("\r",), ["ENTER"]),
        (("\t",), ["TAB"]),
        (("\x08",), ["BACKSPACE"]),
        (("\x7f",), ["BACKSPACE"]),  # Ctrl+Backspace
        (("\x03",), ["C-C"]),
        (("\x01", "\x1a"), ["C-A", "C-Z"]),
        (("\x1b",), ["ESC"]),
        (("\xe0", "H", "\xe0", "P", "\xe0", "K", "\xe0", "M"), ["UP", "DOWN", "LEFT", "RIGHT"]),
        (("\x00", "H"), ["UP"]),  # the keypad variant
        (("\xe0", "G", "\xe0", "O"), ["HOME", "END"]),
        (("\xe0", "S", "\xe0", "R"), ["DEL", "INS"]),
        (("\xe0", "I", "\xe0", "Q"), ["PGUP", "PGDN"]),
        (("\xe0", "s", "\xe0", "t"), ["C-LEFT", "C-RIGHT"]),
        (("\xe0", "\x8d", "\xe0", "\x91"), ["C-UP", "C-DOWN"]),
        (("\x00", "\x0f"), ["S-TAB"]),
        (("\x00", "\xff"), []),  # a key we do not name
        (("\ud83d", "\ude00"), ["\U0001f600"]),  # an emoji arrives as a surrogate pair
        (("\ud83d", "x"), ["x"]),  # a broken pair loses the stray half, keeps the character
    ],
)
def test_windows_reader_table(chars, keys):
    assert win_read(*chars) == keys


def test_windows_function_keys_f1_to_f12():
    low = [(";", "F1"), ("<", "F2"), ("=", "F3"), (">", "F4"), ("?", "F5"), ("@", "F6")]
    low += [("A", "F7"), ("B", "F8"), ("C", "F9"), ("D", "F10")]
    for code, name in low:
        assert win_read("\x00", code) == [name]
    assert win_read("\xe0", "\x85") == ["F11"]
    assert win_read("\xe0", "\x86") == ["F12"]


def test_windows_keys_waiting_together_are_one_paste_and_a_newline_is_not_enter():
    assert win_read(*"one\rtwo\r\nend") == ["PASTE:one two end"]
    assert win_read("a", "\r") == ["PASTE:a"]  # two with a line break is a paste too
    assert win_read("x", "\x03", "y") == ["x", "C-C", "y"]  # Ctrl+C always stands alone


def test_windows_ctrl_c_and_arrows_inside_a_burst_split_it():
    assert win_read(*"abc", "\x03", *"def") == ["PASTE:abc", "C-C", "PASTE:def"]
    assert win_read(*"abc", "\xe0", "H", *"d") == ["PASTE:abc", "UP", "d"]
    assert win_read("\r") == ["ENTER"]  # one typed key is still a key


def test_windows_reader_reads_nothing_when_no_key_is_waiting():
    assert win_read() == []


def test_windows_reader_does_not_import_msvcrt_until_used(monkeypatch):
    import sys

    monkeypatch.delitem(sys.modules, "msvcrt", raising=False)
    assert WindowsKeys(fake_msvcrt()).read() == []
    assert "msvcrt" not in sys.modules or sys.platform == "win32"


# ---------- scripted keys for the app's tests ----------


def test_fake_keys_hand_out_one_batch_per_read_then_nothing():
    keys = FakeKeys(["ab", ["ENTER"], []])
    assert keys.read() == ["a", "b"]
    assert keys.read() == ["ENTER"]
    assert keys.read() == []
    assert keys.read() == []
    keys.close()
