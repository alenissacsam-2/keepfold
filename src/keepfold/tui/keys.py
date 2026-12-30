"""Keyboard input: one token per key, the same names on Windows and POSIX.

A printable character is its own token ("a", "é", " "). Everything else is a name:
ENTER TAB S-TAB ESC BACKSPACE UP DOWN LEFT RIGHT HOME END PGUP PGDN INS DEL F1..F12,
C-A..C-Z (Ctrl+letter), C-UP C-DOWN C-LEFT C-RIGHT (and Ctrl+Home, Ctrl+F5, ...),
A-<char> (Alt+character). Unknown keys produce no token.

A key source has `read() -> list[str]` (never blocks; returns what arrived since the last
call) and `close()`. The terminal modes (raw input, Ctrl+C as a key) are `term.Term`'s job.

A pasted block is ONE token, "PASTE:<text>" (`paste_text` reads it), never a run of keys, so it
cannot press Enter or grade a card. Its line breaks are already spaces and its control
characters are gone. POSIX knows the block exactly (bracketed paste, ESC [ 200 ~ ... ESC [ 201 ~);
a block that never ends is cut after `PASTE_WAIT` seconds without bytes, and Ctrl+C inside one
ends it. The Windows console has no bracketed paste here, so a paste is a guess: three or more
characters (two, with a line break) that were already waiting in one read. Typing that fast is
not human, so a few type-ahead letters left waiting by a slow frame may count as a paste too.
"""

import codecs
import os
import re
from types import ModuleType

ESC_WAIT = 0.025  # a lone ESC byte is the Esc key once nothing follows it for this long (seconds)
PASTE_WAIT = 1.0  # a paste with no end marker is over once no byte came for this long (seconds)
PASTE_MAX = 1000  # characters kept from one paste (the shell's input line holds this many)
_ESC, _PASTE_END = "\x1b", "\x1b[201~"
_PASTE = "PASTE:"

CTRL = {
    "\r": "ENTER",
    "\n": "ENTER",
    "\t": "TAB",
    "\x1b": "ESC",
    "\x08": "BACKSPACE",
    "\x7f": "BACKSPACE",
}
_MODIFIER = {"2": "S-", "3": "A-", "5": "C-"}  # xterm's modifier parameter, e.g. ESC [ 1 ; 5 C
CSI_FINAL = {
    "A": "UP",
    "B": "DOWN",
    "C": "RIGHT",
    "D": "LEFT",
    "H": "HOME",
    "F": "END",
    "P": "F1",
    "Q": "F2",
    "R": "F3",
    "S": "F4",
    "Z": "S-TAB",
}
CSI_TILDE = {
    "1": "HOME",
    "2": "INS",
    "3": "DEL",
    "4": "END",
    "5": "PGUP",
    "6": "PGDN",
    "7": "HOME",
    "8": "END",
    "11": "F1",
    "12": "F2",
    "13": "F3",
    "14": "F4",
    "15": "F5",
    "17": "F6",
    "18": "F7",
    "19": "F8",
    "20": "F9",
    "21": "F10",
    "23": "F11",
    "24": "F12",
}
SS3 = {  # ESC O x: application-mode arrows and F1-F4
    "P": "F1",
    "Q": "F2",
    "R": "F3",
    "S": "F4",
    "A": "UP",
    "B": "DOWN",
    "C": "RIGHT",
    "D": "LEFT",
    "H": "HOME",
    "F": "END",
}
LINUX_CONSOLE_F = {"A": "F1", "B": "F2", "C": "F3", "D": "F4", "E": "F5"}  # ESC [ [ A
WIN_EXT = {  # the byte after \x00 or \xe0 from msvcrt.getwch()
    "H": "UP",
    "P": "DOWN",
    "K": "LEFT",
    "M": "RIGHT",
    "G": "HOME",
    "O": "END",
    "I": "PGUP",
    "Q": "PGDN",
    "R": "INS",
    "S": "DEL",
    "s": "C-LEFT",
    "t": "C-RIGHT",
    "\x8d": "C-UP",
    "\x91": "C-DOWN",
    "\x0f": "S-TAB",
    ";": "F1",
    "<": "F2",
    "=": "F3",
    ">": "F4",
    "?": "F5",
    "@": "F6",
    "A": "F7",
    "B": "F8",
    "C": "F9",
    "D": "F10",
    "\x85": "F11",
    "\x86": "F12",
}


def plain(ch: str) -> str:
    """The token for one character: its own name, "C-X" for a control character, or nothing."""
    if ch in CTRL:
        return CTRL[ch]
    if ch.isprintable():
        return ch
    if "\x01" <= ch <= "\x1a":  # Ctrl+A is \x01; Tab, Enter and Backspace were handled above
        return "C-" + chr(ord(ch) + 64)
    return ""


def paste_token(text: str) -> str:
    """The one token for pasted text: line breaks and tabs become one space, control characters
    go, the ends are trimmed, and it is cut to PASTE_MAX. "" when nothing printable is left."""
    text = re.sub(r"[\r\n\t]+", " ", text)
    text = "".join(c for c in text if c.isprintable()).strip()
    return _PASTE + text[:PASTE_MAX] if text else ""


def paste_text(key: str) -> str | None:
    """The text of a paste token, or None when `key` is an ordinary key."""
    return key[len(_PASTE) :] if key.startswith(_PASTE) else None


def csi_key(body: str, final: str) -> str:
    """The token for ESC [ body final; a modifier (ESC [ 1 ; 5 C) becomes a prefix."""
    params = body.split(";")
    name = CSI_TILDE.get(params[0], "") if final == "~" else CSI_FINAL.get(final, "")
    if not name or len(params) < 2 or params[1] in ("", "1"):
        return name
    prefix = _MODIFIER.get(params[1])
    return prefix + name if prefix else ""


class Parser:
    """Turns POSIX terminal bytes into key tokens; a half sequence waits for the next read."""

    def __init__(self):
        self.pending = ""  # an unfinished escape sequence (or the start of a paste end marker)
        self.pasting = False
        self._paste_buf = ""  # the text of the paste in progress
        self._decoder = codecs.getincrementaldecoder("utf-8")("ignore")

    def feed(self, data: bytes) -> list[str]:
        """Keys for these bytes; an unfinished sequence waits for more bytes."""
        text = self.pending + self._decoder.decode(data)
        self.pending = ""
        keys: list[str] = []
        i = 0
        while i < len(text):
            nxt = self._paste(text, i, keys) if self.pasting else self._key(text, i, keys)
            if nxt is None:  # the sequence at text[i:] is unfinished
                self.pending = text[i:]
                break
            i = nxt
        return [k for k in keys if k]

    def end_paste(self) -> list[str]:
        """Close the paste in progress (its end marker never came): the text so far is the paste."""
        token = paste_token(self._paste_buf)
        self.pasting, self._paste_buf, self.pending = False, "", ""
        return [token] if token else []

    def flush(self) -> list[str]:
        """Give up waiting: a lone ESC is the Esc key; any other unfinished sequence is dropped."""
        if self.pasting:
            return []
        lone, self.pending = self.pending == _ESC, ""
        return ["ESC"] if lone else []

    def _paste(self, text: str, i: int, keys: list) -> int:
        """Collect text inside a bracketed paste; returns the next index. Ctrl+C ends the paste."""
        end = text.find(_PASTE_END, i)
        stop = end if end >= 0 else _hold_back(text, i)
        chunk = text[i:stop]
        if "\x03" in chunk:  # Ctrl+C mid-paste: keep what came, then quit
            cut = chunk.index("\x03")
            self._paste_buf += chunk[:cut]
            keys.extend(self.end_paste())
            keys.append("C-C")
            return i + cut + 1
        self._paste_buf = (self._paste_buf + chunk)[:PASTE_MAX]
        if end >= 0:
            keys.extend(self.end_paste())
            return end + len(_PASTE_END)
        self.pending = text[stop:]  # a possible start of the end marker waits for its other bytes
        return len(text)

    def _key(self, text: str, i: int, keys: list) -> int | None:
        """Parse one key at text[i]; returns the next index, or None when it is unfinished."""
        if text[i] != _ESC:
            keys.append(plain(text[i]))
            return i + 1
        nxt = text[i + 1 : i + 2]
        if nxt == "[":
            return self._csi(text, i, keys)
        if nxt == "O":
            return self._ss3(text, i, keys)
        if not nxt:
            return None  # ESC alone: the Esc key, or the start of a sequence; flush() decides
        if nxt.isprintable():
            keys.append("A-" + nxt)
            return i + 2
        keys.append("ESC")
        return i + 1

    def _ss3(self, text: str, i: int, keys: list) -> int | None:
        """ESC O x: application-mode arrows and F1-F4."""
        if i + 2 >= len(text):
            return None
        keys.append(SS3.get(text[i + 2], ""))
        return i + 3

    def _csi(self, text: str, i: int, keys: list) -> int | None:
        """ESC [ parameters final, plus the Linux console's ESC [ [ A."""
        if text[i + 2 : i + 3] == "[":
            if i + 3 >= len(text):
                return None
            keys.append(LINUX_CONSOLE_F.get(text[i + 3], ""))
            return i + 4
        j = i + 2
        while j < len(text) and not "@" <= text[j] <= "~":
            j += 1
        if j >= len(text):
            return None
        body, final = text[i + 2 : j], text[j]
        if final == "~" and body == "200":
            self.pasting, self._paste_buf = True, ""
        else:
            keys.append(csi_key(body, final))
        return j + 1


def _hold_back(text: str, start: int) -> int:
    """Where text[start:] stops being surely paste: before a tail that may begin the end marker."""
    for size in range(min(len(_PASTE_END) - 1, len(text) - start), 0, -1):
        if _PASTE_END.startswith(text[-size:]):
            return len(text) - size
    return len(text)


class PosixKeys:
    """Reads stdin bytes without blocking and parses them; the terminal mode is set by Term."""

    def __init__(self, fd: int = 0, *, source=None, clock=None):
        """`source` returns the bytes ready now (b"" if none): the default polls `fd`."""
        import time

        self.parser = Parser()
        self._source = source or _fd_source(fd)
        self._clock = clock or time.monotonic
        self._waiting_since: float | None = None
        self._paste_seen: float | None = None  # when bytes last came during the paste in progress

    def read(self) -> list[str]:
        data = self._source()
        keys = self.parser.feed(data)
        if self.parser.pasting:
            now = self._clock()
            if data or self._paste_seen is None:
                self._paste_seen = now
            elif now - self._paste_seen >= PASTE_WAIT:  # no end marker: do not stay pasting
                keys += self.parser.end_paste()
        else:
            self._paste_seen = None
        if not self.parser.pending:
            self._waiting_since = None
            return keys
        now = self._clock()
        if self._waiting_since is None:
            self._waiting_since = now
        elif now - self._waiting_since >= ESC_WAIT:
            keys += self.parser.flush()
            self._waiting_since = None
        return keys

    def close(self) -> None:
        pass


def _fd_source(fd: int):
    """A function that returns whatever bytes are ready on `fd` right now."""

    def ready() -> bytes:
        import select

        data = b""
        while select.select([fd], [], [], 0)[0]:
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            data += chunk
        return data

    return ready


def _burst(run: str) -> list[str]:
    """Plain text that was already waiting together: a paste if long enough, else ordinary keys."""
    if len(run) >= 3 or (len(run) == 2 and re.search("[\r\n]", run)):
        return [paste_token(run)]
    return [plain(c) for c in run]


class WindowsKeys:
    """Reads the Windows console through msvcrt: extended keys arrive as a two-character pair."""

    def __init__(self, msvcrt: ModuleType | None = None):
        """`msvcrt` is a module-like object with kbhit() and getwch(); tests pass a fake."""
        if msvcrt is None:
            import importlib

            msvcrt = importlib.import_module("msvcrt")
        self._m: ModuleType = msvcrt

    def read(self) -> list[str]:
        keys: list[str] = []
        run = ""  # the plain text (letters, spaces, line breaks) that was waiting together
        while self._m.kbhit():
            ch = self._m.getwch()
            if ch in ("\x00", "\xe0"):
                keys += _burst(run)
                run = ""
                keys.append(WIN_EXT.get(self._m.getwch(), ""))
                continue
            ch = self._pair(ch)
            if ch and (ch in "\r\n\t" or ch.isprintable()):
                run += ch
            else:  # Ctrl+C, Esc and the other control keys always stand alone
                keys += _burst(run)
                run = ""
                keys.append(plain(ch))
        return [k for k in keys + _burst(run) if k]

    def _pair(self, ch: str) -> str:
        """Join the two halves of a UTF-16 surrogate pair (emoji arrive that way)."""
        if "\ud800" <= ch <= "\udbff":
            ch = (
                (ch + self._m.getwch())
                .encode("utf-16-le", "surrogatepass")
                .decode("utf-16-le", "ignore")
            )
        return ch if len(ch) == 1 else ""

    def close(self) -> None:
        pass


class FakeKeys:
    """Scripted keys for tests: each read() hands out the next batch (a token list or a string)."""

    def __init__(self, batches):
        self.batches = [list(b) if isinstance(b, str) else b for b in batches]

    def read(self) -> list[str]:
        return self.batches.pop(0) if self.batches else []

    def close(self) -> None:
        pass


def open_keys(fd: int = 0):
    """The real key source for this platform."""
    return WindowsKeys() if os.name == "nt" else PosixKeys(fd)
