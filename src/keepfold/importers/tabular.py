"""Spreadsheets as a `sources.Source`: `.csv`, `.tsv` and `.xlsx` files, one page per file (per
sheet for a workbook with several), the header row and the first ROWS_MAX rows as a table. A
sheet is the owner's own data (grades, a budget, a reading list), so the pages default to
private. Cells are another file's text: links, images and markup go (`_plain`), a cell is one
short line. A row that does not fit its header (more cells than columns) is left out and counted,
never guessed at. `.xlsx` is read with the standard library (zip and XML): hidden sheets are
skipped, a formula is read as the value Excel saved, and a date is the serial number Excel keeps
(shortcut: turning serials into dates needs the workbook's number formats).
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from keepfold import sources
from keepfold.vault import VaultError

from .files import _day, _files
from .plain_text import _plain

__all__ = [
    "SHEET_SUFFIXES",
    "SHEET_SKIPS",
    "is_sheet",
    "sheets_source",
]

SHEET_SUFFIXES = (".csv", ".tsv", ".xlsx")
ROWS_MAX = 500  # rows shown per sheet, then "and N more rows"
CELL_MAX = 200  # characters kept of a cell
COLS_MAX = 30  # columns read
SHEETS_MAX = 20  # sheets read per workbook
SHEET_BYTES = 50 * 1024 * 1024  # a larger file is skipped, not read whole
MISFIT = "row that does not fit its header"
SHEET_SKIPS = ("not UTF-8 text", "unreadable", "empty", "over 50 MB", MISFIT)
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_COL = re.compile(r"[A-Z]+")


def is_sheet(name: str) -> bool:
    low = name.lower()
    return low.endswith(SHEET_SUFFIXES) and not PurePosixPath(low).name.startswith((".", "~$"))


def _csv_rows(text: str) -> Iterator[list[str]]:
    head = text[:4096].split("\n", 1)[0]
    delimiter = max(",;\t", key=head.count) if any(d in head for d in ",;\t") else ","
    yield from csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)


def _xml_text(el) -> str:
    return "".join(t.text or "" for t in el.iter(_NS + "t"))


def _shared(z: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in z.namelist():
        return []
    root = ElementTree.fromstring(z.read("xl/sharedStrings.xml"))
    return [_xml_text(si) for si in root.iter(_NS + "si")]


def _col_index(ref: str) -> int:
    n = 0
    for ch in _COL.match(ref or "A").group():  # type: ignore[union-attr]
        n = n * 26 + ord(ch) - 64
    return n - 1


def _cell(c, strings: list[str]) -> str:
    kind, v = c.get("t"), c.find(_NS + "v")
    if kind == "inlineStr":
        return _xml_text(c)
    text = "" if v is None else v.text or ""
    if kind == "s":
        return strings[int(text)] if text.isdigit() and int(text) < len(strings) else ""
    return ("TRUE" if text == "1" else "FALSE") if kind == "b" else text


def _sheet_rows(z: zipfile.ZipFile, member: str, strings: list[str]) -> Iterator[list[str]]:
    with z.open(member) as f:
        for _, row in ElementTree.iterparse(f):
            if row.tag != _NS + "row":
                continue
            cells: dict[int, str] = {}
            for c in row.iter(_NS + "c"):
                at = _col_index(c.get("r", ""))
                if at < COLS_MAX:
                    cells[at] = _cell(c, strings)
            row.clear()
            yield [cells.get(i, "") for i in range(max(cells, default=-1) + 1)]


def _sheet_members(z: zipfile.ZipFile) -> list[tuple[str, str]]:
    """(sheet name, its xml member) of every visible sheet, in the workbook's order."""
    book = ElementTree.fromstring(z.read("xl/workbook.xml"))
    rels = ElementTree.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    target = {r.get("Id"): r.get("Target", "") for r in rels}
    out = []
    for s in book.iter(_NS + "sheet"):
        to = target.get(s.get(_REL + "id"), "")
        if s.get("state") not in ("hidden", "veryHidden") and to:
            out.append((s.get("name") or "Sheet", to.lstrip("/").removeprefix("xl/")))
    return [(n, "xl/" + m) for n, m in out[:SHEETS_MAX]]


def _xlsx_sheets(data: bytes) -> list[tuple[str, Iterator[list[str]]]]:
    z = zipfile.ZipFile(io.BytesIO(data))
    if any(i.file_size > SHEET_BYTES for i in z.infolist()):
        raise OverflowError
    strings = _shared(z)
    return [(n, _sheet_rows(z, m, strings)) for n, m in _sheet_members(z)]


def _sheets(name: str, data: bytes) -> list[tuple[str, Iterator[list[str]]]] | str:
    """(sheet name, rows) of a file, or the reason it is not read."""
    if len(data) > SHEET_BYTES:
        return "over 50 MB"
    try:
        if name.lower().endswith(".xlsx"):
            return _xlsx_sheets(data)
        return [("", _csv_rows(data.decode("utf-8-sig")))]
    except UnicodeDecodeError:
        return "not UTF-8 text"
    except OverflowError:
        return "over 50 MB"
    except zipfile.BadZipFile, ElementTree.ParseError, KeyError, ValueError, csv.Error:
        return "unreadable"


def _line(cells: list[str]) -> str:
    return "| " + " | ".join(c.replace("|", "/") for c in cells) + " |"


def _fits(row: list[str], width: int) -> bool:
    """A row fits its header unless it has a filled cell past the last column."""
    return not any(c.strip() for c in row[width:])


def _table(rows: Iterator[list[str]]) -> tuple[str, int, int]:
    """(the table as Markdown, rows after the header, of them the misfits left out); the text is
    "" for a sheet with no header row. Rows are counted to the end, shown up to ROWS_MAX."""
    rows = (r for r in rows if any(c.strip() for c in r))
    head = next(rows, None)
    if head is None:
        return "", 0, 0
    names = [_plain(c, 60) or f"column {i + 1}" for i, c in enumerate(head[:COLS_MAX])]
    shown, total, misfit = [], 0, 0
    for r in rows:
        total += 1
        if not _fits(r, len(names)):
            misfit += 1
        elif len(shown) < ROWS_MAX:
            cells = [_plain(c, CELL_MAX) for c in r[: len(names)]]
            shown.append(_line(cells + [""] * (len(names) - len(cells))))
    more = total - misfit - len(shown)
    lines = [_line(names), _line(["---"] * len(names)), *shown]
    if more > 0:
        lines.append(f"\nand {more:,} more row{'s' * (more != 1)}.")
    return "\n".join(lines), total, misfit


def _sheet_items(name: str, mtime: float, read) -> Iterator[sources.Item | str]:
    """The pages of one file, and a skip reason for each misfit row or unreadable file."""
    try:
        got = _sheets(name, read())
    except VaultError:  # past the import's total cap
        got = "over 50 MB"
    if isinstance(got, str):
        yield got
        return
    stem = PurePosixPath(name).stem
    for sheet, rows in got:
        try:
            table, total, misfit = _table(rows)
        except csv.Error, zipfile.BadZipFile, ElementTree.ParseError, ValueError:
            yield "unreadable"
            continue
        if not table:
            yield "empty"
            continue
        title = f"{stem} - {_plain(sheet, 60)}" if sheet and len(got) > 1 else stem
        yield from [MISFIT] * misfit
        yield sources.Item(
            title,
            _day(mtime),
            f"{total - misfit:,} rows.\n\n{table}",
            name,
        )


def sheets_source(path: Path, files: list | None = None) -> sources.Source:
    """One page per sheet of every .csv, .tsv and .xlsx under `path` (a file, folder or .zip),
    private unless the owner chooses otherwise. Other files are not read."""
    found = [f for f in (files if files is not None else _files(path)) if is_sheet(f[0])]
    if not found:
        raise VaultError(
            "invalid_argument", f"Found no .csv, .tsv or .xlsx spreadsheet in {Path(path).name}."
        )

    def items():
        for name, _size, mtime, read in found:
            yield from _sheet_items(name, mtime, read)

    return sources.Source(
        "sheets",
        "Spreadsheet",
        "file",
        items,
        default_tier=sources.Audience.LOCAL,
        prefix="sheet",
        skips=SHEET_SKIPS,
    )
