"""One streaming pass over an `.mbox` file for the mail import: where each message starts and
stops (the rule of the standard library's `mailbox.mbox`: a line starting "From " opens a
message, the blank line before the next one belongs to the separator) and its From,
X-Gmail-Labels and Message-ID headers, kept compactly. A 2 GB mailbox of 400,000 messages held
a parsed message each before and used over 600 MB; this keeps about 40 bytes a message (two
offsets, two word numbers and a hash) and reads the file once, so the import stays small and
fast however big the mailbox is. A message's bytes are read again only when it is the owner's.
"""

from __future__ import annotations

from array import array
from pathlib import Path

__all__ = ["MboxScan"]

_KEPT = {b"from": 0, b"x-gmail-labels": 1, b"message-id": 2}
_BLANK = (b"\n", b"\r\n")


class MboxScan:
    """The messages of one .mbox. Raises OSError when the file cannot be opened."""

    def __init__(self, path: Path):
        self._f = open(path, "rb")  # noqa: SIM115 - held open for `raw`, closed by `close`
        self._start, self._stop = array("Q"), array("Q")
        self._sender, self._labels, self._mid = array("I"), array("I"), array("q")
        self._words: dict[str, int] = {"": 0}
        self._list = [""]
        self._cur: list[str] = ["", "", ""]
        self._scan()

    def __len__(self) -> int:
        return len(self._start)

    def sender(self, i: int) -> str:
        """Message `i`'s From header as written ("" when it has none)."""
        return self._list[self._sender[i]]

    def labels(self, i: int) -> str:
        """Its X-Gmail-Labels header ("" when it has none)."""
        return self._list[self._labels[i]]

    def mid(self, i: int) -> int:
        """A hash of its Message-ID (0 when it has none); equal ids give equal numbers."""
        return self._mid[i]

    def raw(self, i: int) -> bytes:
        """Message `i`'s bytes without its "From " line."""
        self._f.seek(self._start[i])
        self._f.readline()
        return self._f.read(self._stop[i] - self._f.tell())

    def close(self) -> None:
        self._f.close()

    def _word(self, text: str) -> int:
        n = self._words.get(text)
        if n is None:
            n = self._words[text] = len(self._list)
            self._list.append(text)
        return n

    def _finish_head(self) -> None:
        sender, labels, mid = self._cur
        self._sender[-1], self._labels[-1] = self._word(sender), self._word(labels)
        self._mid[-1] = hash(mid) if mid else 0
        self._cur = ["", "", ""]

    def _head_line(self, line: bytes, last: int | None) -> int | None:
        """Keep the header on `line` when it is one of the three; the header it continues or is."""
        if line[:1] in (b" ", b"\t"):  # a folded header continues the one before it
            if last is not None:
                self._cur[last] += " " + line.strip().decode("utf-8", "replace")
            return last
        name, _, value = line.partition(b":")
        last = _KEPT.get(name.strip().lower())
        if last is not None:
            self._cur[last] = value.strip().decode("utf-8", "replace")
        return last

    def _begin(self, pos: int, gap: int) -> None:
        """A "From " line at `pos` opens a message and closes the one before it."""
        self._end(pos - gap)
        self._start.append(pos)
        for a in (self._sender, self._labels, self._mid):
            a.append(0)

    def _end(self, stop: int) -> None:
        if len(self._stop) < len(self._start):
            self._stop.append(stop)

    def _scan(self) -> None:
        pos, gap, in_head, last = 0, 0, False, None  # gap: the blank line just before `pos`
        for line in self._f:
            blank = line in _BLANK
            if line.startswith(b"From "):
                if in_head:
                    self._finish_head()
                self._begin(pos, gap)
                in_head, last = True, None
            elif in_head and blank:
                self._finish_head()
                in_head = False
            elif in_head:
                last = self._head_line(line, last)
            gap = len(line) if blank else 0
            pos += len(line)
        if in_head:
            self._finish_head()
        self._end(pos - gap)
