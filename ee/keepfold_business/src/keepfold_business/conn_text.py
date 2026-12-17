"""R47 X4: text out of docx, xlsx and pptx files, stdlib only, for the gdrive and sharepoint kinds.
The module also turns an HTML body into plain text (`html_to_text`), for the Microsoft kinds.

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
from html.parser import HTMLParser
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


class _BlockText(HTMLParser):
    """The text of an HTML body: scripts and styles dropped, a line break at each block tag."""

    def __init__(self, blocks: frozenset[str]):
        super().__init__()
        self.bits: list[str] = []
        self._blocks = blocks
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in self._blocks:
            self.bits.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.bits.append(data)


def html_to_text(html: str, blocks: frozenset[str]) -> str:
    """The text of an HTML body, with a line break at each of the `blocks` tags. Hostile markup
    gives "" and never a crash."""
    parser = _BlockText(blocks)
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # noqa: BLE001  hostile markup: no text, never a crash
        return ""
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t]+", " ", "".join(parser.bits))).strip()


class _SpacedText(HTMLParser):
    """The text of markup with a line break at the start and the end of each block tag. Everything
    between a `skip_tags` start and its end tag is dropped (nesting is counted)."""

    def __init__(self, blocks: frozenset[str], skip_tags: tuple[str, ...]):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._blocks = blocks
        self._skip_tags = skip_tags
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._skip_tags:
            self._skip += 1
        elif tag in self._blocks:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self._skip_tags:
            self._skip = max(0, self._skip - 1)
        elif tag in self._blocks:
            self.out.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.out.append(data)


def markup_to_text(markup: str, blocks: frozenset[str], skip_tags: tuple[str, ...]) -> str:
    """The plain text of an HTML or XHTML body: blank-space runs squeezed, at most one empty line
    between paragraphs. Unlike `html_to_text` a parse error is raised, not turned into ""."""
    parser = _SpacedText(blocks, skip_tags)
    parser.feed(markup)
    parser.close()
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(parser.out))
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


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
    _check_member_caps(infos)
    return _inflate_wanted(zf, infos, want)


def _check_member_caps(infos: list[zipfile.ZipInfo]) -> None:
    """Refuse a zip with too many members, an encrypted or odd-method member, or a size or
    compression ratio past the caps (read from the headers; `_inflate_wanted` re-checks reality)."""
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


def _inflate_wanted(zf: zipfile.ZipFile, infos, want) -> dict[str, bytes]:
    """Read the members `want` picks, stopping at the first byte over the total budget."""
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


def _xlsx_cell(c: ET.Element, shared: list[str]) -> str | None:
    """The text of one sheet cell, or None when it carries none."""
    kind = c.get("t", "n")
    v = c.findtext(_S + "v")
    if kind == "s":
        try:
            return shared[int(v or "")]
        except ValueError, IndexError:
            return None  # a bad index is one lost cell, not a refusal
    if kind == "inlineStr":
        inline = c.find(_S + "is")
        return _stext(inline) if inline is not None else None
    if kind in ("n", "str") and v:  # b (boolean) and e (error) carry no text
        return v
    return None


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
            cells = [t for c in row.findall(_S + "c") if (t := _xlsx_cell(c, shared)) is not None]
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
