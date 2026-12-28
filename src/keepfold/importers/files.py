"""The one reader every importer and `detect` use: the files of a .zip (and the zips inside
it, one level), a folder or one file, each with a capped `read`. A file over its cap, or a
whole import past MAX_TOTAL, is refused before it is decompressed (a zip bomb fails early); a
JSON list streams element by element (`json_value`). Nothing here writes.
"""

from __future__ import annotations

import codecs
import json
import os
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from keepfold.events import local_day
from keepfold.vault import VaultError

__all__ = [
    "MAX_BYTES",
    "MAX_ENTRY",
    "MAX_STREAM",
    "MAX_TOTAL",
    "STREAM_CHUNK",
    "zip_bomb",
    "refuse_bomb",
    "NOTE_SUFFIXES",
    "_files",
    "_walk",
    "_zip_files",
    "_too_big",
    "_read",
    "_items",
    "json_value",
    "_day",
]


MAX_BYTES = 5 * 1024 * 1024  # bigger files are attachments or dumps, not notes


MAX_ENTRY = 200 * 1024 * 1024  # one export file read whole (a calendar, a JSON non-list)


MAX_STREAM = 2 * 1024**3  # C11: one JSON list read element by element (conversations.json)


MAX_TOTAL = 2 * 1024**3  # everything one import decompresses, so a zip bomb fails early


STREAM_CHUNK = 1 << 20


RATIO, RATIO_FROM = 100, 1 << 20  # a member over 1 MB that unpacks to over 100x its packed size


def zip_bomb(i: zipfile.ZipInfo) -> VaultError | None:
    """The refusal for a member that unpacks to over RATIO times its packed size (what a zip
    bomb does; backup restore uses the same bar), else None. Reads nothing."""
    if i.file_size > RATIO_FROM and i.file_size > RATIO * max(i.compress_size, 1):
        return VaultError(
            "invalid_argument",
            f"{i.filename[:200]} unpacks to over {RATIO} times its packed size, as a zip bomb "
            "does; it was not read.",
        )
    return None


NOTE_SUFFIXES = (".md", ".txt", ".srt", ".vtt")  # subtitles are notes: `transcript.clean`


def _files(
    path: Path, skip_dir: Callable[[str], bool] | None = None, errors: list[OSError] | None = None
) -> list[tuple[str, int, float, partial]]:
    """(relative name, size, mtime, read) of every file in a .zip (and in zips inside it, one
    level: Notion nests its export parts), a folder, or one file. The one reader every
    importer and `detect` use. `read()` refuses a file over MAX_ENTRY (MAX_BYTES for a note)
    or past MAX_TOTAL for the whole call, before it decompresses it; `read(n)` reads only the
    first n bytes; `read(items=True)` streams a JSON list up to MAX_STREAM (json_value).
    In a folder, `skip_dir(relative folder path)` prunes a folder before it is walked
    (node_modules is never listed), and a subfolder that cannot be read goes to `errors`."""
    path, left = Path(path), [MAX_TOTAL]
    try:
        if path.suffix.lower() == ".zip":
            return _zip_files(zipfile.ZipFile(path), left)
        if path.is_dir():
            return [
                (
                    p.relative_to(path).as_posix(),
                    p.stat().st_size,
                    p.stat().st_mtime,
                    partial(
                        _read,
                        p.relative_to(path).as_posix(),
                        p.stat().st_size,
                        partial(p.open, "rb"),
                        left,
                    ),
                )
                for p in _walk(path, skip_dir, [] if errors is None else errors)
                if p.is_file()
            ]
        return [
            (
                path.name,
                path.stat().st_size,
                path.stat().st_mtime,
                partial(_read, path.name, path.stat().st_size, partial(path.open, "rb"), left),
            )
        ]
    except (OSError, zipfile.BadZipFile) as e:
        raise VaultError("invalid_argument", f"Cannot read {path.name}: {e}") from None


def _walk(root: Path, skip_dir: Callable[[str], bool] | None, errors: list) -> list[Path]:
    """Every path under `root`, sorted, minus the folders `skip_dir` prunes; unreadable
    folders are appended to `errors` instead of stopping the walk."""
    out = []
    for d, dirs, names in os.walk(root, onerror=errors.append):
        rel = Path(d).relative_to(root)
        if skip_dir:
            dirs[:] = [x for x in dirs if not skip_dir((rel / x).as_posix())]
        out += [Path(d, n) for n in names]
    return sorted(out)


def refuse_bomb(i: zipfile.ZipInfo) -> None:
    """Raise `zip_bomb(i)`'s refusal, if it has one."""
    if bomb := zip_bomb(i):
        raise bomb


def _zip_files(z: zipfile.ZipFile, left: list[int], nested: bool = False) -> list:
    out = []
    for i in z.infolist():
        if i.is_dir():
            continue
        bomb = zip_bomb(i)
        if bomb and i.filename.lower().endswith(".zip") and not nested:
            raise bomb  # opening a zip inside decompresses all of it to find its directory
        if i.filename.lower().endswith(".zip") and not nested:
            out += _zip_files(zipfile.ZipFile(z.open(i)), left, True)
        else:
            out.append(
                (
                    i.filename,
                    i.file_size,
                    datetime(*i.date_time).timestamp(),
                    partial(_read, i.filename, i.file_size, partial(z.open, i), left, bomb=bomb),
                )
            )
    return out


def _too_big(name: str, one: int) -> VaultError:
    return VaultError(
        "invalid_argument",
        f"{name} is too big to import: the limit is "
        f"{one // 2**20:,} MB for one file and {MAX_TOTAL // 2**20:,} MB "
        "for a whole export, uncompressed.",
    )


def _read(
    name: str,
    size: int,
    opener,
    left: list[int],
    n: int | None = None,
    *,
    items: bool = False,
    cap: int | None = None,
    bomb: VaultError | None = None,
):
    """A file's bytes, streamed and capped so a zip bomb fails before it fills memory. With
    `items`, an iterator over the elements of its top-level JSON array (see _items). `cap`:
    one file's limit when it is not the default (a .txt export that is not a note)."""
    if bomb and n is None:  # `read(n)` (detect's first bytes) is safe: it stops at n
        raise bomb
    if items:
        return _items(name, size, opener, left)
    with opener() as f:
        if n is not None:
            return f.read(n)
        one = cap or (MAX_BYTES if name.lower().endswith(NOTE_SUFFIXES) else MAX_ENTRY)
        cap = min(one, left[0])
        # the declared size is checked first; reading cap + 1 catches a size that lies
        data = f.read(cap + 1) if size <= cap else b""
        if size > cap or len(data) > cap:
            raise _too_big(name, one)
        left[0] -= len(data)
        return data


class _ListReader:
    """Decodes the elements of a JSON array from chunked reads of `f`, holding the unread rest
    of the text in `buf` (from `pos`). `left` is the whole import's remaining byte budget."""

    def __init__(self, name: str, cap: int, f, left: list[int]) -> None:
        self.name, self.cap, self.f, self.left = name, cap, f, left
        self.dec = json.JSONDecoder()
        self.utf8 = codecs.getincrementaldecoder("utf-8-sig")()
        self.buf, self.pos, self.eof, self.got = "", 0, False, 0

    def more(self, n: int | None = None) -> None:
        """Keep buf[pos:] and append the next chunk of `n` (a chunk) bytes."""
        chunk = self.f.read(STREAM_CHUNK if n is None else n)
        self.got += len(chunk)
        if self.got > self.cap:  # a declared size that lies
            raise _too_big(self.name, MAX_STREAM)
        self.left[0] -= len(chunk)
        self.eof = not chunk
        self.buf, self.pos = self.buf[self.pos :] + self.utf8.decode(chunk, final=self.eof), 0

    def peek(self) -> str:
        """The next character that is not whitespace, "" at the end."""
        while True:
            while self.pos < len(self.buf) and self.buf[self.pos] in " \t\r\n":
                self.pos += 1
            if self.pos < len(self.buf) or self.eof:
                return self.buf[self.pos : self.pos + 1]
            self.more()

    def next_item(self):
        """Decode the value at `pos`, reading more chunks until it is whole, and move past it."""
        while True:
            self.peek()
            try:
                item, end = self.dec.raw_decode(self.buf, self.pos)
            except json.JSONDecodeError:
                if self.eof:
                    raise
                if len(self.buf) - self.pos > MAX_ENTRY:
                    raise ValueError(
                        f"an item over {MAX_ENTRY // 2**20:,} MB, or malformed JSON"
                    ) from None
                self.more(max(STREAM_CHUNK, len(self.buf) - self.pos))  # doubles: O(n) in all
                continue
            if end == len(self.buf) and not self.eof:  # a number may go on in the next chunk
                self.more()
                continue
            self.pos = end
            return item

    def items(self):
        if self.peek() != "[":
            raise ValueError("not a JSON list")
        self.pos += 1
        if self.peek() == "]":
            return
        while True:
            item = self.next_item()
            sep = self.peek()
            if sep not in (",", "]"):
                raise ValueError(
                    "expected , or ] after an item: the file is cut short or malformed"
                )
            yield item
            if sep == "]":
                return
            self.pos += 1


def _items(name: str, size: int, opener, left: list[int]):
    """The elements of a file's top-level JSON array, decoded one at a time from chunked
    reads, so an export up to MAX_STREAM never sits in memory whole: only one element (at
    most MAX_ENTRY) and one chunk do. Malformed or truncated JSON raises ValueError."""
    cap = min(MAX_STREAM, left[0])
    if size > cap:
        raise _too_big(name, MAX_STREAM)
    with opener() as f:
        yield from _ListReader(name, cap, f, left).items()


def json_value(read):
    """C11: a chat or activity export file's JSON. A top-level array comes back as a lazy
    iterator over its elements (_items: up to MAX_STREAM, memory bounded); anything else,
    including a UTF-16 file, is parsed whole (up to MAX_ENTRY)."""
    if read(64).lstrip(b"\xef\xbb\xbf \t\r\n")[:1] == b"[":
        return read(items=True)
    return json.loads(read())


def _day(ts: float) -> str:
    """A file time's Keepfold day (events.local_day: local, 04:00 rollover), never its UTC
    date."""
    return local_day(datetime.fromtimestamp(ts, UTC))
