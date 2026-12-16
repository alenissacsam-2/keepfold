"""Passages for a turn: pages the learner picked with "#", pages a "my <relation>" question
adds, and `passage`, which reads one passage and keeps private text locked unless unlocked."""

from __future__ import annotations

import builtins
import re
from datetime import date

from keepfold import ask, askfile, chat_study, render, semantic
from keepfold import query as qparse
from keepfold.vault import PRIVATE_BROWSE_DIR, Vault, VaultError

from . import day_digest, turn_context

__all__ = [
    "PAGES_READ",
    "_HEADING",
    "RELATIVES",
    "_MY",
    "relatives",
    "PICK",
    "PICKED",
    "_may_read",
    "pick_list",
    "picked_pages",
    "_page_passages",
    "_clean",
    "LOCKED_PASSAGE",
    "passage",
    "_inert",
]

PAGES_READ = 4  # pages of an inventory, schedule or decisions answer the model reads

_HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)

RELATIVES = 3  # names one "my <relation>" may add to the search

_MY = re.compile(r"\bmy\s+\w", re.IGNORECASE)


def relatives(vault: Vault, text: str) -> list[str]:
    """Names of the people pages whose `relation` field `text` names as "my <relation>" ("my
    sister", "my study-partner"), for the search: the question rarely holds the name itself.
    Public people pages only: the index never holds a private one, and none is read here."""
    if not _MY.search(text):
        return []
    with day_digest._INDEX_LOCK:
        people = sorted(
            (n["title"], str(n["fields"].get("relation") or ""))
            for n in day_digest._index(vault)._notes.values()
            if n["kind"] == "person"
        )
    out = []
    for title, rel in people:
        tag = re.escape(rel).replace(r"\-", r"[\s-]")
        if (
            rel
            and re.search(rf"\bmy\s+{tag}s?\b", text, re.IGNORECASE)
            and (name := chat_study._title(title))
            and name not in out
        ):
            out.append(name)
    return out[:RELATIVES]


PICK = 8  # UX-B: rows of the "#" list

PICKED = 3  # pages one message may carry


def _may_read(idx, i: str, paths: dict, sources: dict) -> bool:
    """UX-B: may Chat read page `i` under its switches `sources` now? The one rule for "#",
    the list and the send: the switch `passage` asks (`ask._switch`) must be on; a private
    page (left out of `idx._notes`) only under `private`. An id the index lacks: never."""
    if i not in paths:
        return False
    if i in idx._private:
        return bool(sources.get("private"))
    if (n := idx._notes.get(i)) is None:
        return False
    rel = idx._rel(paths[i])
    kind = "browse" if rel.startswith("browse/") else "chat" if semantic.is_chat(n) else "note"
    return bool(sources.get(ask._switch({"path": rel, "kind": kind})))


def pick_list(vault: Vault, q: str, sources: dict, today: date | None = None) -> list[dict]:
    """UX-B: the "#" list, [{id, title, kind}] of at most PICK pages Chat may read
    (`_may_read`): those whose title or aliases hold every word of `q` (the index's
    `title_matches`), or with no words the most recently changed. The shared index holds no
    private page, so none is offered. A date, an order or a service in `q` (keepfold.query)
    keeps to the pages dated in that range (`ask._note_day`) that name the service, then
    earliest or latest first; its other words are matched."""
    from keepfold.index import fts_query

    qq = qparse.parse(q, today or turn_context._today())
    words = "" if qq.bare else qq.topic
    with day_digest._INDEX_LOCK:
        idx = day_digest._index(vault, day_digest.FRESH)
        paths = {i: p for p, i in idx._ids.items()}
        # with a filter, every match is a candidate: the range is applied before the cut
        ids = (
            idx.title_matches(words, None, 10 * PICK if not qq.understood else len(paths))
            if fts_query(words)
            else (idx._ids[p] for p in sorted(idx._ids, key=lambda p: idx._stats[p], reverse=True))
        )
        out = _pickable(vault, idx, ids, sources=sources, paths=paths, qq=qq)
    return [{k: v for k, v in p.items() if k != "day"} for p in qq.order(out)[:PICK]]


def _pickable(vault: Vault, idx, ids, *, sources: dict, paths: dict, qq) -> list[dict]:
    """The candidates `ids` Chat may read that `qq`'s date range and service keep, as
    {id, title, kind, day}; stops at PICK unless `qq` sorts them."""
    out = []
    for i in ids:
        if i not in idx._notes or not _may_read(idx, i, paths, sources):
            continue
        n = idx._notes[i]
        day = ask._note_day(vault, i, n, paths[i]) if qq.understood else ""
        if not (qq.keeps(day) and qq.mentions(f"{n['title']}\n{n['body']}")):
            continue
        out.append(
            {"id": i, "title": chat_study._title(n["title"]) or i, "kind": n["kind"], "day": day}
        )
        if len(out) == PICK and not qq.sort:
            break
    return out


def picked_pages(vault: Vault, ids, sources: dict) -> list[dict]:
    """UX-B: the pages picked with "#" (at most PICKED ids) as passages led like an attached
    file's (`_page_passages`, up to askfile.CHUNK_MAX characters each); an id Chat may not
    read now (`_may_read`) is dropped before any page is read."""
    ids = (
        [*dict.fromkeys(i for i in ids if isinstance(i, str))][:PICKED]
        if isinstance(ids, builtins.list)
        else []
    )  # chat.list shadows the builtin
    if not ids:
        return []
    with day_digest._INDEX_LOCK:
        idx = day_digest._index(vault)
        paths = {i: p for p, i in idx._ids.items()}
        ok = [i for i in ids if _may_read(idx, i, paths, sources)]
    return _page_passages(vault, ok, askfile.CHUNK_MAX)


def _page_passages(vault: Vault, ids: list, cap: int = ask.PASSAGE) -> list[dict]:
    """The start of each page in `ids` (up to `cap` characters) as a passage
    (`ask._passages`' shape), for a compare's top pages and the pages picked with "#". The
    callers named them under Chat's switches, so a private one (only there under `private`)
    is read as `ask.private_pages` reads it."""
    with day_digest._INDEX_LOCK:
        idx = day_digest._index(vault)
        paths = {i: p for p, i in idx._ids.items()}
        private = set(idx._private)
    out = []
    for i in dict.fromkeys(ids):
        if i not in paths or (n := ask._page(vault, paths[i], i)) is None:
            continue
        p = ask._note(
            vault,
            i,
            n,
            paths[i].relative_to(vault.root).as_posix(),
            semantic._chunk_text(n, 0)[:cap],
            "chat" if semantic.is_chat(n) else "note",
            **({"private": True} if i in private else {}),
        )
        p["at"], p["len"] = ask._span(p.pop("_body"), p["text"], p["title"])
        out.append(p)
    return out


def _clean(text: str) -> str:
    """Untrusted page text, line by line, without links, images, URLs or HTML."""
    return "\n".join(render.plain(ln, 10_000) for ln in text.splitlines()).strip()


LOCKED_PASSAGE = "Something in your private notes matches. Unlock to see it."


def passage(vault: Vault, path, at, size, sources: dict, unlocked: bool = False) -> dict:
    """The passage an answer cited (`ask._passages`' path, at and len): {path, title, kind,
    heading (the last heading above it, "" at the top), text}, at most ask.PASSAGE characters
    from `at` of the page's body, links and images stripped. Under Chat's switches of now, as an
    answer reads (`ask._switch`): a page whose switch is off, a private one with `private` off,
    raises PermissionError, never shows. A path outside the vault or not a page: ValueError."""
    _check_path(path)
    try:
        at, size = max(0, int(at)), int(size)
    except TypeError, ValueError:
        raise ValueError("at and len must be whole numbers.") from None
    size = min(size, ask.PASSAGE) if size > 0 else ask.PASSAGE
    n, private = _read_page(vault, path)
    kind = "browse" if path.startswith("browse/") else "chat" if semantic.is_chat(n) else "note"
    if not sources.get(ask._switch({"path": path, "kind": kind, "private": private})):
        raise PermissionError("That page is under a source switch that is off in Chat now.")
    if (private or path.startswith(PRIVATE_BROWSE_DIR + "/")) and not unlocked:
        # the Hello lock (`unlocked`) gates a private page's text; the model read it anyway
        return {
            "path": path,
            "title": "",
            "kind": kind,
            "heading": "",
            "text": LOCKED_PASSAGE,
            "locked": True,
        }
    body = n["body"]
    heads = [m for m in _HEADING.finditer(body) if m.start() <= at]
    return {
        "path": path,
        "title": chat_study._title(n["title"]),
        "kind": kind,
        "heading": chat_study._title(heads[-1][1]) if heads else "",
        "text": _clean(body[at : at + size]),
    }


def _check_path(path) -> None:
    """Only a vault-relative page path (`.md`, no backslash, no `..`) passes; else ValueError."""
    if (
        not isinstance(path, str)
        or not path.endswith(".md")
        or "\\" in path
        or path.startswith("/")
        or ".." in path.split("/")
    ):
        raise ValueError("Not a page of this vault.")


def _read_page(vault: Vault, path: str) -> tuple[dict, bool]:
    """(the page's note, whether it is private) for a checked `path`: from the shared index, else
    read from the file (a private page, a browse page the private search reads). ValueError
    when the page is outside the vault or gone."""
    from keepfold.browse import vectors

    try:
        full = vault._contained(path)
    except VaultError as e:
        raise ValueError(str(e)) from None
    with day_digest._INDEX_LOCK:
        idx = day_digest._index(vault)
        id_ = idx._ids.get(full)
        private = id_ in idx._private
        n = idx._notes.get(id_) if id_ is not None and not private else None
    if id_ is not None and n is None:
        n = ask._page(vault, full, id_)
    if path.startswith("browse/") and n is None:  # a browse page the private search reads
        try:
            title, body = vectors._body(full.read_bytes().decode("utf-8", "replace"))
        except OSError:
            raise ValueError("That page is gone.") from None
        n = {"title": title or full.stem, "body": body, "kind": "browse"}
    if n is None:
        raise ValueError("That page is gone.")
    return n, private


def _inert(text: str) -> str:
    """An attached file's passage shown as an answer: untrusted text (`_clean`) whose brackets,
    stars and backticks never become citations or markup in the app's renderer."""
    return _clean(text).translate({ord("["): "(", ord("]"): ")", ord("*"): None, ord("`"): "'"})
