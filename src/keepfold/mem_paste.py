"""The paste adapter: memory lines a person copied out of a consumer AI app.

No consumer app exports its saved memories as a file, so the person pastes the list
into a text file: dated lines, bullet or numbered lines, or a fenced block of them (the shape the
Claude import prompt asks for). One line is one `claim`, written by the app (origin `ai`). A line
carries a time only when it starts with a valid ISO date, and that date is when the app saved it
(`created`). Pure: no vault, no network, no lock, no write. Text goes in as-is; the writer escapes.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

from keepfold import memrec

TOOLS = ("paste", "chatgpt", "claude", "gemini", "copilot", "perplexity", "glean", "grok")
ADAPTER_VERSION = "1"

_LINE_END = re.compile(r"\r\n|\r|\n")
_BULLET = re.compile(r"(?:[-*•+]|[0-9]+[.)]) ")
_D = r"([0-9]{4}-[0-9]{2}-[0-9]{2})"
_DATE_FORMS = tuple(
    re.compile(p)
    for p in (rf"\[{_D}\]", rf"\({_D}\)", rf"{_D}:", rf"{_D}\s+[-–—](?=\s|$)", rf"{_D}(?=\s|$)")
)


def _tool(tool: object) -> str:
    return tool if isinstance(tool, str) and tool in TOOLS else "paste"


def _split_date(s: str) -> tuple[str | None, str]:
    """(valid ISO date or None, the line without its date prefix). An invalid date is no prefix."""
    for form in _DATE_FORMS:
        if m := form.match(s):
            try:
                return date.fromisoformat(m.group(1)).isoformat(), s[m.end() :].strip()
            except ValueError:
                return None, s
    return None, s


def _key(text: str) -> str:
    norm = " ".join(unicodedata.normalize("NFC", text).split()).casefold()
    return "paste-" + hashlib.sha256(norm.encode("utf-8", "replace")).hexdigest()[:16]


def _entry(s: str, in_fence: bool, tool: str, seen: set[str]) -> dict[str, Any] | str:
    """One non-blank line as an interchange dict, or the reason it is no entry."""
    bullet = _BULLET.match(s)
    when, text = _split_date(s[bullet.end() :] if bullet else s)
    if not (in_fence or bullet or when):
        return "not an entry"
    text = text.strip()
    if not text:
        return "no text"
    sid = _key(text)
    if sid in seen:
        return "duplicate"
    seen.add(sid)
    item: dict[str, Any] = {
        "kind": "claim",
        "source_tool": tool,
        "source_id": sid,
        "text": text,
        "origin": "ai",
        "note": f"pasted from {tool}",
    }
    if when:
        item["source_time"], item["time_source"] = when, "created"
    return item


def _items(lines: list[str], tool: str, rep: memrec.Report) -> Iterator[tuple[int, Any]]:
    seen: set[str] = set()
    in_fence = False
    for n, raw in enumerate(lines, 1):
        s = raw.lstrip()
        if not s.strip():
            rep.lines += 1  # from_items counts only the items it gets
            rep.blank += 1
        elif s.startswith(("```", "~~~")):
            in_fence = not in_fence
            yield n, "fence"
        else:
            yield n, _entry(s, in_fence, tool, seen)


def plain_lines(text: str, tool: str = "paste") -> list[str]:
    """The memories of a pasted list: every non-blank line outside a fence counts, bulleted or
    not (the Silo Diff's boxes hold one memory a line), a leading date is dropped."""
    seen: set[str] = set()
    out = []
    for raw in _LINE_END.split(text.removeprefix("﻿")):
        s = raw.lstrip()
        if s.strip() and not s.startswith(("```", "~~~")):
            item = _entry(s, True, _tool(tool), seen)
            if isinstance(item, dict):
                out.append(item["text"])
    return out


def read(
    path: str | Path, report: memrec.Report | None = None, *, tool: str = "paste"
) -> Iterator[memrec.Record]:
    """Records from a pasted memory list. Never raises on content; a missing file raises OSError."""
    rep = report if report is not None else memrec.Report()
    p = Path(path)
    if p.stat().st_size > memrec.MAX_TOTAL:
        rep.truncated = True
        return
    text = p.read_bytes().decode("utf-8", errors="replace").removeprefix("﻿")
    lines = _LINE_END.split(text)
    if lines[-1] == "":  # the newline that ends the file is not a line
        lines.pop()
    yield from memrec.from_items(_items(lines, _tool(tool), rep), rep)


def manifest(path: str | Path, *, tool: str = "paste") -> dict[str, Any]:
    """Counts of the pasted claims, and how many of them carry a date."""
    recs = list(read(path, tool=tool))
    dated = sum(1 for r in recs if r.source_time)
    return memrec.Manifest(
        source_tool=_tool(tool),
        adapter_version=ADAPTER_VERSION,
        counts={"claim": len(recs), "dated": dated, "undated": len(recs) - dated},
    ).to_dict()
