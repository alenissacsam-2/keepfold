"""Cleaning a transcript (subtitles, a lecture or call transcript saved as text) before it
becomes a page: cue numbers, timestamps, caption tags and filler sounds ("um", "uh") go, a
caption line shown twice is kept once, and the words run on as paragraphs. Pure text in, text
out. `is_transcript` says when a note is one, so a note with a few times in it is left
as the owner wrote it.
"""

from __future__ import annotations

import re

__all__ = [
    "TRANSCRIPT_SUFFIXES",
    "clean",
    "is_transcript",
]

TRANSCRIPT_SUFFIXES = (".srt", ".vtt")
_CLOCK = r"(?:\d{1,2}:)?\d{1,2}:\d{2}(?:[.,]\d{1,3})?"
_CUE = re.compile(rf"^\s*{_CLOCK}\s*-->\s*{_CLOCK}.*$")  # an SRT or VTT timing line
_STAMP = re.compile(rf"^\s*[\[(]?{_CLOCK}[\])]?\s*[-–—:]?\s+(?=\S)")  # "[00:12:03] text"
_INLINE = re.compile(rf"\[{_CLOCK}\]|<{_CLOCK}>|<[^>\n]{{1,40}}>|\{{\\an?\d\}}")
# a sound ("um"), or a phrase only when a comma sets it off ("you know, ..."): never "I mean it"
_FILLER = re.compile(
    r"\b(?:um+|uh+|uhm+|erm?|ah+|hmm+|mm+-?hmm)\b[,.…]*\s*|\b(?:you know|i mean),\s*",
    re.IGNORECASE,
)
PARAGRAPH = 600  # characters, cut at the next sentence end
_HEAD = re.compile(r"^(?:WEBVTT\b.*|NOTE\b.*|STYLE\b.*|Kind:.*|Language:.*)$")


def is_transcript(name: str, text: str) -> bool:
    """Whether a note is a transcript: a subtitle file, a WEBVTT or SRT text (two or more timing
    lines), or a file named "transcript" where a third of the lines (3 or more) start with a time.
    A note that merely holds some times (a timed to-do list) is not one: its times are content."""
    if name.lower().endswith(TRANSCRIPT_SUFFIXES) or text.lstrip("\ufeff").startswith("WEBVTT"):
        return True
    lines = [x for x in text.splitlines() if x.strip()]
    if sum(bool(_CUE.match(x)) for x in lines) >= 2:
        return True
    timed = sum(bool(_STAMP.match(x)) for x in lines)
    return "transcript" in name.lower() and timed >= 3 and timed * 3 >= len(lines)


def _speech(lines: list[str]) -> list[str]:
    """The spoken lines: no cue numbers, timing lines, headers or caption repeats."""
    out: list[str] = []
    for i, line in enumerate(lines):
        s = line.strip()
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if not s or _CUE.match(s) or _HEAD.match(s) or (s.isdigit() and _CUE.match(nxt)):
            continue
        s = _INLINE.sub("", _STAMP.sub("", s)).strip()
        if s and (not out or out[-1] != s):  # auto-captions repeat a line
            out.append(s)
    return out


def clean(text: str) -> str:
    """The spoken words of `text` without times, tags, filler words or caption repeats, in
    paragraphs of about PARAGRAPH characters."""
    spoken = _FILLER.sub("", " ".join(_speech(text.lstrip("\ufeff").splitlines())))
    spoken = re.sub(r"\s{2,}", " ", spoken).strip()
    out, start = [], 0
    for m in re.finditer(r"[.!?…]\s", spoken):
        if m.end() - start >= PARAGRAPH:
            out.append(spoken[start : m.end()].strip())
            start = m.end()
    out.append(spoken[start:].strip())
    return "\n\n".join(x for x in out if x)
