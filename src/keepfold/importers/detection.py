"""`detect`: which importers an export needs, read from its file names and the first bytes of
a few files. Chat exports go to `chats.import_export`, Google activity to `browse.takeout`.
"""

from __future__ import annotations

import re
from pathlib import Path

from keepfold.vault import VaultError

from .files import _files
from .notes import _is_note
from .tabular import is_sheet
from .whatsapp import is_whatsapp

__all__ = [
    "_GEMINI_HEAD",
    "detect",
]


# a lone activity file is Gemini's when a row's product (JSON header, HTML title) in its head names
# Gemini in any language, so a search for "gemini" does not count
_GEMINI_HEAD = re.compile(rb'(?:"header"\s*:\s*"|--title">)[^"<]*Gemini')


def _life_kind(names: list[str]) -> str | None:
    """The first of mail, location and spotify whose file names are in the export."""
    from keepfold import life_sources

    return next(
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


def _is_chat_export(names: list[str], files: list, gemini: list[str], has_life: bool) -> bool:
    """Whether the export is a chat one: Gemini's, Perplexity's, one bare .json file, or any
    file called conversations*.json."""
    from keepfold.browse import takeout

    # Perplexity's export starts with a logo
    head = next((read(300).lstrip() for n, _, _, read in files if n.endswith(".md")), b"")
    pplx = head.startswith(b"<img") and b"perplexity" in head
    json1 = (
        len(names) == 1
        and names[0].endswith(".json")
        and not takeout.activity_file(names[0])
        and not has_life
    )
    return bool(
        gemini
        or pplx
        or json1
        or any(
            n.rsplit("/", 1)[-1].startswith("conversations") and n.endswith(".json") for n in names
        )
    )


def _activity(names: list[str], files: list) -> tuple[dict, list[str], list[str]]:
    """(the head bytes of each HTML activity file, the activity files that hold rows, those of
    them that are Gemini's)."""
    from keepfold.browse import takeout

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
    return heads, acts, gemini


def _kind_from_content(path: Path, files: list, names: list[str], has_html: bool) -> str | None:
    """The importer for an export no chat, activity or calendar file names: highlights, notes,
    documents or voice memos, read from the files (raises for HTML activity nothing in it reads)."""
    from keepfold import more_sources, voice_memos
    from keepfold.browse import takeout

    if has_html:
        raise VaultError(
            "invalid_argument",
            f"{Path(path).name} holds HTML activity but no "
            "Search, YouTube, Chrome or Gemini Apps rows Keepfold can read. " + takeout.READ_HINT,
        )
    chat_txt = not any(n.endswith(".md") for n in names) and any(
        n.endswith(".txt") and is_whatsapp(n, read(512)) for n, _, _, read in files
    )
    # the first that holds wins: a WhatsApp .txt before notes (which would take it), PDFs among
    # notes (attachments) still mean notes, a Notion export's .csv databases still mean notes,
    # and a notes folder with a recording is still notes
    found = (
        ("highlights", any(more_sources.highlight_format(n, read) for n, _, _, read in files)),
        ("whatsapp", chat_txt),
        ("notes", any(_is_note(n) for n in names)),
        ("docs", any(n.endswith(more_sources.DOC_SUFFIXES) for n in names)),
        ("sheets", any(is_sheet(n) for n in names)),
        ("voice-memos", any(n.endswith(voice_memos.AUDIO) for n in names)),
    )
    return next((kind for kind, hit in found if hit), None)


def detect(path: Path) -> list[str]:
    """The importers an export needs, in order: "chats" (claude.ai, ChatGPT, Gemini,
    Perplexity), "takeout" (Search, YouTube, Chrome activity), "calendar", "notes", "anki"
    (an .apkg/.colpkg export or Anki's profile collection), "whatsapp" (a chat .txt), "sheets"
    (.csv, .tsv, .xlsx) and the rest of SOURCES' kinds."""
    from keepfold import anki, more_sources  # they import this package
    from keepfold.browse import takeout  # takeout imports this package

    if more_sources.holds_repos(path):  # before _files, which would walk every repo
        return ["repos"]
    if anki.holds(path):  # before _files, which would walk a profile's collection.media
        return ["anki"]
    files = _files(path)
    names = [n.lower() for n, *_ in files]
    life = _life_kind(names)  # Sources B decide only when nothing else does
    heads, acts, gemini = _activity(names, files)
    kinds = ["chats"] if _is_chat_export(names, files, gemini, bool(life)) else []
    if any(takeout.wanted(n) for n in acts if n not in gemini):
        kinds.append("takeout")
    if any(n.endswith(".ics") for n in names):
        kinds.append("calendar")
    if not kinds and life:
        kinds.append(life)
    if not kinds and (kind := _kind_from_content(path, files, names, bool(heads))):
        kinds.append(kind)
    if anki.holds(path, top=True):  # .apkg/.colpkg files at a folder's top, beside the rest
        kinds.append("anki")
    return kinds
