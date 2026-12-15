"""Turn a page into the texts that get embedded, and find the passage shown under a hit.

A page is one head chunk (`_text`) plus overlapping windows over the rest of its body
(`_chunks`), each under a header line. Bump `TEXT_VERSION` when `_text` or `_chunks` change, so
cached vectors are rebuilt."""

from __future__ import annotations

import bisect
import re

from keepfold.index import STOPWORDS, _one_line
from keepfold.textnorm import WORD_RE
from keepfold.topics import page_date

__all__ = [
    "BODY_CHARS",
    "CHUNK_CHARS",
    "CHUNK_OVERLAP",
    "TEXT_VERSION",
    "CHUNKING",
    "_filled",
    "_HEAD",
    "_text",
    "HEADER_CHARS",
    "_header",
    "_heads",
    "_chunks",
    "_cut",
    "_SENTENCE",
    "_HEAD_LINE",
    "_FENCE",
    "_TURN",
    "PASSAGE",
    "passage",
    "_chunk_text",
]

BODY_CHARS = 1500
CHUNK_CHARS, CHUNK_OVERLAP = 1000, 200  # ~250-300 tokens: well under bge-small's 512
TEXT_VERSION = 5  # bump when _text or _chunks change, so cached vectors are rebuilt
CHUNKING = [BODY_CHARS, CHUNK_CHARS, CHUNK_OVERLAP]  # in the cache meta: a change rebuilds


def _filled(body: str) -> str:
    """The body without headings of empty sections: template headings ("## How I write to
    them" on a fresh people page) otherwise match queries they say nothing about."""
    lines, out = body.splitlines(), []
    for i, line in enumerate(lines):
        if h := _HEAD.match(line):
            nxt = next((x for x in lines[i + 1 :] if x.strip()), "")
            sub = _HEAD.match(nxt)
            if not nxt or (sub and len(sub[1]) <= len(h[1])):  # nothing under it
                continue
        out.append(line)
    return "\n".join(out)


_HEAD = re.compile(r"^(#{1,6})\s")


def _text(n: dict) -> str:
    summary = n["fields"].get("summary") or ""
    return f"{n['title']}\n{summary}\n{_filled(n['body'].strip())[:BODY_CHARS]}"


HEADER_CHARS = 150


def _header(title: str, path: list[str], day: str, kind: str) -> str:
    """A deep chunk's first line, `title › heading path · day · kind`, at most HEADER_CHARS
    (the title and path are cut first), so a chunk read alone says where it is from."""
    tail = " · ".join(x for x in (day, kind) if x)
    head = " › ".join([" ".join(title.split()), *path])
    return f"{head[: HEADER_CHARS - len(tail) - 3]} · {tail}" if tail else head[:HEADER_CHARS]


def _heads(body: str, code: bool = False):
    """The heading lines of `body` outside fenced code blocks; with `code`, the heading-like
    lines inside them instead (a "# install deps" comment: no heading)."""
    fences = [m.start() for m in _FENCE.finditer(body)]  # inside one: an odd count before
    return (h for h in _HEAD_LINE.finditer(body) if bisect.bisect(fences, h.start()) % 2 == code)


def _chunks(n: dict) -> list[tuple[int, str]]:
    """(start in the filled body, text) per chunk. Chunk 0 is `_text` (start 0). The rest are
    windows of about CHUNK_CHARS over the body from BODY_CHARS - CHUNK_OVERLAP on, each under
    a `_header` line (the last 2 levels of headings above the window start), overlapping the
    one before by CHUNK_OVERLAP and cut at the best boundary in the window's final
    CHUNK_OVERLAP characters (`_cut`: turn, paragraph, line, sentence, then space)."""
    body = _filled(n["body"].strip())
    out = [(0, _text(n))]
    if len(body) <= BODY_CHARS:
        return out
    day = page_date("", n["fields"], n["body"])
    heads = _heads(body)
    h, stack = next(heads, None), []  # [(level, "## heading")] open above the window start

    def header(s: int) -> str:
        nonlocal h
        while h is not None and h.start() < s:  # one pass: windows only move forward
            stack[:] = [x for x in stack if x[0] < len(h[1])] + [(len(h[1]), h[0].strip())]
            h = next(heads, None)
        path = [t for _, t in stack if t.lstrip("#").strip() != n["title"]]  # not "# Title"
        return _header(n["title"], path[-2:], day, n["kind"])

    s = BODY_CHARS - CHUNK_OVERLAP
    while True:
        end = s + CHUNK_CHARS
        if end >= len(body) - CHUNK_OVERLAP:  # the rest, rather than a short last window
            out.append((s, f"{header(s)}\n{body[s:]}"))
            break
        cut = _cut(body[end - CHUNK_OVERLAP : end])
        if cut > 0:
            end += cut - CHUNK_OVERLAP
        out.append((s, f"{header(s)}\n{body[s:end]}"))
        s = end - CHUNK_OVERLAP
    return out


def _cut(seg: str) -> int:
    """Where in `seg` (a window's last CHUNK_OVERLAP characters) the window ends, by a ladder:
    before the last turn, else at a paragraph break, a line end, after a sentence's end, a
    space, so a word is never split; -1 (a hard cut) only when `seg` has none of them."""
    turns = [m.start() for m in _TURN.finditer(seg)]
    if turns:
        return turns[-1]
    for at in (
        seg.rfind("\n\n"),
        seg.rfind("\n"),
        max((m.end() for m in _SENTENCE.finditer(seg)), default=-1),
        seg.rfind(" "),
    ):
        if at > 0:
            return at
    return -1


_SENTENCE = re.compile(r"[.!?][\"')\]]*(?=\s)")
_HEAD_LINE = re.compile(r"^(#{1,6})[ \t][^\n]*", re.MULTILINE)
_FENCE = re.compile(r"^[ \t]*(?:```|~~~)", re.MULTILINE)
# a turn starts at its `### <time>` line when it has one, else at `**Me:**`
_TURN = re.compile(r"\n(?:### [^\n]*\n)?\*\*Me:\*\*|\n### ")


PASSAGE = 300  # characters of the passage shown under a recall hit


def passage(n: dict, at: int, query: str) -> tuple[int, str]:
    """The passage shown under a hit: (offset in the page body, at a line start; the best
    passage, one line of at most PASSAGE characters) from the best chunk starting at `at` (an
    offset in the filled body): its first line holding a query word, else its start; else the first
    line holding a query word, else the body's start."""
    body = n["body"]
    words = [t for t in WORD_RE.findall(query.lower()) if len(t) > 2 and t not in STOPWORDS]
    # the matching line, not the chunk's first: a chunk starts up to CHUNK_CHARS before its
    # match, and its first 60 characters may repeat earlier in the page (a log's same line)
    chunk = _chunk_text(n, at).split("\n", 1)[-1] if at else ""  # without the header line
    line = next(
        (
            ln.strip()
            for ln in chunk.splitlines()
            if ln.strip() and any(w in ln.lower() for w in words)
        ),
        "",
    )
    probe = line or (_filled(body.strip())[at : at + 60] if at else "")
    pos = body.find(probe) if probe.strip() else -1
    if pos < 0:
        low = body.lower()
        found = [i for t in words if (i := low.find(t)) >= 0]
        pos = min(found) if found else len(body) - len(body.lstrip())
    pos = body.rfind("\n", 0, pos) + 1
    return pos, _one_line(body[pos : pos + 2 * PASSAGE], PASSAGE)


def _chunk_text(n: dict, at: int) -> str:
    """The text of the chunk starting at `at`, as embedded; chunk 0 when there is none."""
    return next((t for s, t in _chunks(n) if s == at), _text(n)) if at else _text(n)
