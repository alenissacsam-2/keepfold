"""`detect`: which importers an export needs, read from its file names and the first bytes of
a few files. Chat exports go to `chats.import_export`, Google activity to `browse.takeout`.
"""

from __future__ import annotations

import re
from pathlib import Path

from keepfold.vault import VaultError

from .files import _files
from .notes import _is_note

__all__ = [
    "_GEMINI_HEAD",
    "detect",
]


# a lone activity file is Gemini's when a row's product (JSON header, HTML title) in its head names
# Gemini in any language, so a search for "gemini" does not count
_GEMINI_HEAD = re.compile(rb'(?:"header"\s*:\s*"|--title">)[^"<]*Gemini')


def detect(path: Path) -> list[str]:
    """The importers an export needs, in order: "chats" (claude.ai, ChatGPT, Gemini,
    Perplexity), "takeout" (Search, YouTube, Chrome activity), "calendar", "notes", "anki"
    (an .apkg/.colpkg export or Anki's profile collection) and the rest of SOURCES' kinds."""
    from keepfold import anki, more_sources  # they import this module
    from keepfold.browse import takeout  # takeout imports this module

    if more_sources.holds_repos(path):  # before _files, which would walk every repo
        return ["repos"]
    if anki.holds(path):  # before _files, which would walk a profile's collection.media
        return ["anki"]
    files = _files(path)
    names = [n.lower() for n, *_ in files]
    from keepfold import life_sources

    # Sources B decide only when nothing else does, so a full Takeout keeps its old kinds
    life = next(
        (
            k
            for k, hit in (
                ("mail", lambda n: n.endswith(".mbox")),
                ("location", life_sources.location_file),
                ("spotify", life_sources.spotify_file),
            )
            if any(map(hit, names))
        ),
        None,
    )
    # an HTML activity file counts only when its head holds a row (`html_rows` can read it)
    heads = {
        n: read(takeout.HEAD)
        for n, (_, _, _, read) in zip(names, files, strict=True)
        if takeout.activity_file(n) == "html"
    }
    acts = [
        n
        for n in names
        if takeout.activity_file(n) == "json" or b'class="outer-cell' in heads.get(n, b"")
    ]
    gemini = [
        n
        for n, (_, _, _, read) in zip(names, files, strict=True)
        if n in acts
        and (
            "gemini" in n
            or ("/" not in n and _GEMINI_HEAD.search(heads[n] if n in heads else read(4096)))
        )
    ]
    head = next((read(300).lstrip() for n, _, _, read in files if n.endswith(".md")), b"")
    pplx = head.startswith(b"<img") and b"perplexity" in head  # its export starts with a logo
    json1 = (
        len(names) == 1
        and names[0].endswith(".json")
        and not takeout.activity_file(names[0])
        and not life
    )
    kinds = (
        ["chats"]
        if gemini
        or pplx
        or json1
        or any(
            n.rsplit("/", 1)[-1].startswith("conversations") and n.endswith(".json") for n in names
        )
        else []
    )
    if any(takeout.wanted(n) for n in acts if n not in gemini):
        kinds.append("takeout")
    if any(n.endswith(".ics") for n in names):
        kinds.append("calendar")
    if not kinds and life:
        kinds.append(life)
    if not kinds and heads:
        raise VaultError(
            "invalid_argument",
            f"{Path(path).name} holds HTML activity but no "
            "Search, YouTube, Chrome or Gemini Apps rows Keepfold can read. " + takeout.READ_HINT,
        )
    if not kinds and any(more_sources.highlight_format(n, read) for n, _, _, read in files):
        kinds.append("highlights")
    if not kinds and any(_is_note(n) for n in names):
        kinds.append("notes")
    elif not kinds and any(n.endswith(more_sources.DOC_SUFFIXES) for n in names):
        kinds.append("docs")  # PDFs among notes (attachments) still mean notes
    from keepfold import voice_memos

    if not kinds and any(n.endswith(voice_memos.AUDIO) for n in names):
        kinds.append("voice-memos")  # last: a notes folder with a recording is still notes
    if anki.holds(path, top=True):  # .apkg/.colpkg files at a folder's top, beside the rest
        kinds.append("anki")
    return kinds
