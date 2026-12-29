"""Notes (an Obsidian vault, a Notion "Markdown & CSV" export, any folder of .md/.txt) as
`sources.Source`s. Imported notes become `resource` pages in `resources/`, since `raw/` is
never indexed or embedded: a note kept only there could not be found by find or recall. A
`Source: <app> · Date: ...` line marks the page as imported (lint skips covers); it is not a
`Timeline:` line, so recall does not down-rank it as a chat page. `sources.run` filters,
redacts, dedupes and writes the pages through the vault, at the tier the user chose.
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

from keepfold import loops, sources
from keepfold.vault import Vault, truthy

from . import files, transcript
from .files import NOTE_SUFFIXES, _day, _files
from .guides import LABELS
from .reporting import REPORT, _tier

__all__ = [
    "_NOTION_ID",
    "_FRONT",
    "_is_note",
    "_is_private",
    "_summary",
    "_aliases",
    "_clean",
    "notes_source",
    "note_item",
    "import_notes",
]


_NOTION_ID = re.compile(r" [0-9a-f]{32}(?=\.\w+$|$)")


_FRONT = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)


def _is_note(name: str) -> bool:
    parts = PurePosixPath(name.replace("\\", "/")).parts
    return name.lower().endswith(NOTE_SUFFIXES) and not any(p.startswith(".") for p in parts)


def _is_private(front: str) -> bool:
    """C4: a note is private when its frontmatter sets `private` to anything truthy (true,
    "true", yes, on, 1) or tags it `private`; frontmatter that does not parse is private too,
    as the note may have meant to be (fail closed)."""
    from ruamel.yaml import YAML, YAMLError  # keepfold.vault loads it anyway

    try:
        fm = YAML(typ="safe").load(front)
    except YAMLError, ValueError:
        return True
    if fm is None:
        return False
    if not isinstance(fm, dict):
        return True
    flag = fm.get("private")
    if truthy(flag):
        return True
    tags = fm.get("tags", fm.get("tag"))
    tags = (
        tags.replace(",", " ").split()
        if isinstance(tags, str)
        else tags
        if isinstance(tags, list)
        else []
    )
    return any(str(t).strip().lstrip("#").casefold() == "private" for t in tags)


def _summary(front: str) -> str:
    """R3-6: a note's own one-line `summary:` or `description:` from its frontmatter, else ""."""
    from ruamel.yaml import YAML, YAMLError

    try:
        fm = YAML(typ="safe").load(front)
    except YAMLError, ValueError:
        return ""
    if not isinstance(fm, dict):
        return ""
    return next((v for k in ("summary", "description") if isinstance(v := fm.get(k), str)), "")


def _aliases(front: str) -> list[str]:
    """R13d-2: a note's `aliases:` (one string or a list of strings; any other value is
    ignored), untrusted text: each stripped, one line of at most 80 characters, at most 20."""
    from ruamel.yaml import YAML, YAMLError

    try:
        fm = YAML(typ="safe").load(front)
    except YAMLError, ValueError:
        return []
    a = fm.get("aliases") if isinstance(fm, dict) else None
    a = [a] if isinstance(a, str) else a
    if not isinstance(a, list) or not all(isinstance(x, str) for x in a):
        return []
    return [
        s for x in a if (s := x.strip()) and len(s) <= 80 and not any(c in s for c in "\r\n\x85  ")
    ][:20]


def _clean(name: str) -> str:
    """A path without Notion's 32-hex page ids."""
    return "/".join(_NOTION_ID.sub("", p) for p in name.replace("\\", "/").split("/"))


def notes_source(
    path: Path, flavor: str | None = None, files: list | None = None
) -> sources.Source:
    """One item per .md/.txt note (≤ MAX_BYTES, UTF-8 text, outside hidden folders such as
    .obsidian); anything else is skipped with its reason. A note whose frontmatter marks it
    private (any truthy `private`, a `private` tag, or frontmatter that does not parse) is a
    private item. Dedupe hashes the whole text, frontmatter too; RR-18: a changed note rewrites
    its page (by its path, `From:`) when that page is as the import wrote it, else comes in as
    a new page (`sources.Source.by_origin`). A recent note's TODO: and Action: lines become
    open loops (loops.from_notes). `files`: `_files` entries already walked (a watched folder's
    changed ones)."""
    errors: list[OSError] = []
    files = _files(path, errors=errors) if files is None else files
    names = [n.replace("\\", "/") for n, *_ in files]
    flavor = flavor or (
        "obsidian"
        if any(".obsidian" in n.split("/") for n in names)
        or (Path(path).is_dir() and (Path(path) / ".obsidian").is_dir())
        else "notion"
        if any(_NOTION_ID.search(p) for n in names for p in n.split("/"))
        else "notes"
    )

    def items():
        for f in files:
            yield note_item(*f)

    return sources.Source(
        "notes",
        LABELS[flavor],
        "folder",
        items,
        prefix=flavor,
        skips=("not a note", "over 5 MB", "not UTF-8 text"),
        by_origin=True,
        capped=True,
        walk_errors=errors,
        made=loops.from_notes(),
    )


def note_item(name: str, size: int, mtime: float, read) -> sources.Item | str:
    """One `_files` entry as a note Item, or the reason it is skipped. Its key is the whole
    text, so the docs source's .md/.txt dedupe against an earlier notes import."""
    data = read() if _is_note(name) and size <= files.MAX_BYTES else b"\0"
    try:
        text = data.decode("utf-8-sig") if b"\0" not in data else None
    except UnicodeDecodeError:
        text = None
    if text is None:
        return (
            "not a note"
            if not _is_note(name)
            else "over 5 MB"
            if size > files.MAX_BYTES
            else "not UTF-8 text"
        )
    rel = _clean(name)
    fm = _FRONT.match(text)
    body = text[fm.end() :] if fm else text
    if transcript.is_transcript(name, body):  # times and filler out; the key keeps the file
        body = transcript.clean(body)
    return sources.Item(
        PurePosixPath(rel).stem,
        _day(mtime),
        body,
        rel,
        private=bool(fm and _is_private(fm.group(1))),
        key=text,
        summary=_summary(fm.group(1)) if fm else "",
        aliases=_aliases(fm.group(1)) if fm else [],
    )


def import_notes(
    vault: Vault,
    path: Path,
    flavor: str | None = None,
    dry_run: bool = False,
    private: bool = False,
    tier: str | None = None,
    caps: sources.Caps | None = None,
) -> dict:
    """`notes_source` through `sources.run`: one resource page per new note, every one private
    with `private` (or `tier` "private"). A note whose text was imported before is skipped and a
    changed one updates its page (see notes_source), so re-importing is safe. `loops` and
    `loops_over`: the open loops its TODO lines made, and those past loops.MAX_LOOPS."""
    src = notes_source(path, flavor)
    r = sources.run(vault, src, _tier(private, tier), dry_run, caps)
    return {
        "source": src.prefix,
        "new": r["imported"],
        "same": r["duplicate"],
        "skipped": sum(r["reasons"].values()),
        **{k: r[k] for k in REPORT},
        "updated": r["updated"],
        "gone": r.get("gone"),
        "loops": r.get("loops", 0),
        "loops_over": r.get("loops_over", 0),
    }
