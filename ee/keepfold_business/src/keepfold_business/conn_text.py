"""R47 X4: text out of docx, xlsx and pptx files, stdlib only, for the gdrive and sharepoint kinds.

An Office file is hostile input. This module never writes to disk, never evaluates a formula,
never follows a relationship (the `.rels` parts are not read, so `TargetMode="External"` is
inert) and never parses a part that holds a DTD or an entity declaration. Any refusal gives
`office` -> None (skip the item); `why` gives the reason word for the audit line. No reason ever
carries file content or a traceback text.

shortcut: no PDF text; add pypdf after a supply-chain check if customers ask.
shortcut: pptx slides read in slide-file order and without speaker notes (the plan names neither);
xlsx sheets read in sheet-file order. Read presentation.xml / workbook.xml if order ever matters.
"""

from __future__ import annotations

import io
import re
import zipfile
from xml.etree import ElementTree as ET

MAX_MEMBERS = 2000
MAX_TOTAL = 4 * 1024 * 1024  # uncompressed bytes over all members, and over any one member
MAX_RATIO = 100
MAX_INPUT = 64 * 1024 * 1024  # compressed file: the caller's fetch cap should be lower anyway
TEXT_MAX = 1_000_000  # characters out; longer text is cut (the framework caps the item again)

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_BAD = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)


class _Refuse(Exception):
    pass


def _read_parts(data: bytes, want) -> dict[str, bytes]:
    """The members `want(name)` picks, after every zip cap held. Reads are bounded by what is
    really inflated, not by the sizes the header claims."""
    if len(data) > MAX_INPUT:
        raise _Refuse("too_big")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = zf.infolist()
    except zipfile.BadZipFile, ValueError, OSError, EOFError:
        raise _Refuse("corrupt") from None
    if len(infos) > MAX_MEMBERS:
        raise _Refuse("members")
    total = packed = 0
    for i in infos:
        if i.flag_bits & 0x1:
            raise _Refuse("encrypted")
        if i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise _Refuse("method")
        if i.file_size > MAX_TOTAL:
            raise _Refuse("size")
        total += i.file_size
        packed += i.compress_size
    if total > MAX_TOTAL:
        raise _Refuse("size")
    if total > MAX_RATIO * max(packed, 1):
        raise _Refuse("ratio")
    out: dict[str, bytes] = {}
    budget = MAX_TOTAL
    for i in infos:
        if not want(i.filename):
            continue
        try:
            with zf.open(i) as f:
                blob = f.read(budget + 1)
        except zipfile.BadZipFile, RuntimeError, NotImplementedError, ValueError, OSError, EOFError:
            raise _Refuse("corrupt") from None
        budget -= len(blob)
        if budget < 0:
            raise _Refuse("size")
        out[i.filename] = blob
    return out


def _xml(blob: bytes) -> ET.Element:
    try:
        blob.decode("utf-8")  # a part that is not UTF-8 (UTF-16 would hide a DOCTYPE) is refused
    except UnicodeDecodeError:
        raise _Refuse("encoding") from None
    if _BAD.search(blob):
        raise _Refuse("dtd")
    try:
        return ET.fromstring(blob)
    except ET.ParseError, ValueError:
        raise _Refuse("xml") from None


def _num(pattern: str, parts: dict[str, bytes]) -> list[str]:
    hits = [(int(m.group(1)), n) for n in parts if (m := re.fullmatch(pattern, n))]
    return [n for _, n in sorted(hits)]


def _wtext(p: ET.Element) -> str:
    bits = []
    for e in p.iter():
        if e.tag == _W + "t":
            bits.append(e.text or "")
        elif e.tag == _W + "tab":
            bits.append("\t")
        elif e.tag in (_W + "br", _W + "cr"):
            bits.append("\n")
    return "".join(bits)


def _wwalk(el: ET.Element, out: list[str]) -> None:
    for c in el:
        if c.tag == _W + "p":
            out.append(_wtext(c))
        elif c.tag == _W + "tbl":
            for tr in c.findall(_W + "tr"):
                cells = []
                for tc in tr.findall(_W + "tc"):
                    inner: list[str] = []
                    _wwalk(tc, inner)
                    cells.append(" ".join(s for s in inner if s))
                out.append("\t".join(cells))
        else:
            _wwalk(c, out)


def _docx(data: bytes) -> list[str]:
    parts = _read_parts(data, lambda n: n == "word/document.xml")
    if "word/document.xml" not in parts:
        raise _Refuse("shape")
    out: list[str] = []
    _wwalk(_xml(parts["word/document.xml"]), out)
    return out


def _stext(si: ET.Element) -> str:
    # <rPh> holds phonetic hints: skipped so they do not double the text
    skip = {t for r in si.iter(_S + "rPh") for t in r.iter(_S + "t")}
    return "".join(t.text or "" for t in si.iter(_S + "t") if t not in skip)


def _xlsx(data: bytes) -> list[str]:
    parts = _read_parts(
        data,
        lambda n: (
            n == "xl/sharedStrings.xml"
            or re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n) is not None
        ),
    )
    sheets = _num(r"xl/worksheets/sheet(\d+)\.xml", parts)
    if not sheets:
        raise _Refuse("shape")
    shared = []
    if "xl/sharedStrings.xml" in parts:
        shared = [_stext(si) for si in _xml(parts["xl/sharedStrings.xml"]).iter(_S + "si")]
    out: list[str] = []
    for name in sheets:
        for row in _xml(parts[name]).iter(_S + "row"):
            cells = []
            for c in row.findall(_S + "c"):
                kind = c.get("t", "n")
                v = c.findtext(_S + "v")
                if kind == "s":
                    try:
                        cells.append(shared[int(v or "")])
                    except ValueError, IndexError:
                        pass  # a bad index is one lost cell, not a refusal
                elif kind == "inlineStr":
                    is_ = c.find(_S + "is")
                    if is_ is not None:
                        cells.append(_stext(is_))
                elif kind in ("n", "str") and v:  # b (boolean) and e (error) carry no text
                    cells.append(v)
            if cells:
                out.append("\t".join(cells))
    return out


def _pptx(data: bytes) -> list[str]:
    parts = _read_parts(data, lambda n: re.fullmatch(r"ppt/slides/slide\d+\.xml", n) is not None)
    slides = _num(r"ppt/slides/slide(\d+)\.xml", parts)
    if not slides:
        raise _Refuse("shape")
    out: list[str] = []
    for name in slides:
        for p in _xml(parts[name]).iter(_A + "p"):
            line = "".join(
                (e.text or "") if e.tag == _A + "t" else "\n"
                for e in p.iter()
                if e.tag in (_A + "t", _A + "br")
            )
            if line:
                out.append(line)
    return out


_KINDS = {".docx": _docx, ".xlsx": _xlsx, ".pptx": _pptx}


def _run(name: str, data: bytes) -> str:
    fn = _KINDS.get(name[name.rfind(".") :].lower())
    if fn is None or not isinstance(data, bytes | bytearray):
        raise _Refuse("type")
    try:
        lines = fn(bytes(data))
    except _Refuse:
        raise
    except Exception:  # noqa: BLE001 - hostile input: any surprise is a refusal, never a traceback
        raise _Refuse("failed") from None
    return "\n".join(lines).strip()[:TEXT_MAX]


def office(name: str, data: bytes) -> str | None:
    """The text of a docx, xlsx or pptx file (by the file name's extension), or None when the
    file is refused (a cap, a DTD, encryption, a corrupt zip, another type)."""
    try:
        return _run(name, data)
    except _Refuse:
        return None


def why(name: str, data: bytes) -> str | None:
    """The reason word `office` refused the file for, or None if it reads."""
    try:
        _run(name, data)
    except _Refuse as e:
        return str(e)
    return None
