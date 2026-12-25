"""Set a page's topics: its `related` hubs, its `Topics:` line and the hubs' conversation lines.

In: a page id and the hub ids it should have. Out: whether anything changed. Private pages and hub
pages are refused; every write goes through `keepfold.vault`."""

from __future__ import annotations

from keepfold.index import _edge_targets, _target
from keepfold.vault import (
    HEADING_RE,
    Vault,
    VaultError,
    _dump_fm,
    _load_fm,
    _newline,
    _split,
    _to_yaml,
    is_private,
)

from .consts import CONV, MAX_HUBS, TOPIC_KINDS, WATCHED
from .page_facts import _links, conv_line, page_date, page_source
from .page_text import _find, _parts, _set_section, _topics_line

__all__ = (
    "_hub_page",
    "page_kind",
    "_page_change",
    "_hub_add",
    "_hub_drop",
    "place",
)


def _hub_page(vault: Vault, id: str):
    """The public hub note `id`, else None."""
    try:
        n = vault.read("note", id)
    except VaultError:
        return None
    tags = n.fields.get("tags")
    return n if isinstance(tags, list) and "topic" in tags and not is_private(n) else None


def page_kind(vault: Vault, id: str) -> str:
    """Which kind of page the id is (resource, note, track or concept)."""
    for k in TOPIC_KINDS:
        if vault.path_for(k, id).is_file():
            return k
    raise VaultError("unknown_id", f"No page '{id}'; check the id with find.")


def _page_change(old: list[str], hubs: list[str]):
    line = "Topics: " + " · ".join(f"[[{h}]]" for h in hubs) if hubs else None

    def change(text: str) -> str:
        parts = _split(text)
        if parts is None:
            raise VaultError("invalid_argument", "The page has no frontmatter.")
        head, fm, close, body = parts
        nl = _newline(text)
        if old != hubs:
            data = _load_fm(fm)
            cur = data.get("related")
            items = list(cur) if isinstance(cur, list) else [cur] if cur else []
            keep = [str(x) for x in items if _target(x) not in old]
            data["related"] = _to_yaml(keep + [f"[[{h}]]" for h in hubs])
            fm = _dump_fm(data, nl)
        return head + fm + close + _topics_line(body, line, nl)

    return change


def _hub_add(id: str, line: str):
    def change(text: str) -> str:
        prefix, body = _parts(text)
        nl = _newline(text)
        lines = body.splitlines(keepends=True)
        sec = _find(lines, CONV[::-1])
        if sec is None:
            kids = _find(lines, ("Sub-topics", "Subtopics"))
            return prefix + _set_section(
                body, CONV[1] if kids else CONV[0], [line], nl, before=(WATCHED,)
            )
        s, e = sec
        if any(_links(ln, id) for ln in lines[s:e]):
            return text
        at = next((j + 1 for j in range(e - 1, s - 1, -1) if lines[j].strip()), s)
        if at and not lines[at - 1].endswith("\n"):
            lines[at - 1] += nl
        lines.insert(at, line + nl)
        if at + 1 < len(lines) and HEADING_RE.match(lines[at + 1].rstrip("\r\n")):
            lines.insert(at + 1, nl)
        return prefix + "".join(lines)

    return change


def _hub_drop(id: str):
    def change(text: str) -> str:
        prefix, body = _parts(text)
        lines = body.splitlines(keepends=True)
        sec = _find(lines, CONV[::-1])
        if sec is None:
            return text
        s, e = sec
        return prefix + "".join(
            ln for k, ln in enumerate(lines) if not (s <= k < e and _links(ln, id))
        )

    return change


def place(vault: Vault, page_id: str, hubs: list[str], kind: str | None = None) -> bool:
    """Set a resource's or note's topics to `hubs` (0 to MAX_HUBS hub ids): the hub ids in
    `related` (other ids kept) and the body `Topics:` line (under `Timeline:`, else the first
    heading); the page's line is added to each new hub's conversation section and dropped from
    hubs it left. Returns whether anything changed. Private pages and hubs are refused."""
    hubs = list(dict.fromkeys(str(h).strip() for h in hubs if str(h).strip()))
    if len(hubs) > MAX_HUBS:
        raise VaultError("invalid_argument", f"A page takes at most {MAX_HUBS} topics.")
    with vault.transaction():
        kind = kind or page_kind(vault, page_id)
        if kind not in TOPIC_KINDS:
            raise VaultError(
                "invalid_argument", "Only resources, notes, tracks and concepts take topics."
            )
        note = vault.read(kind, page_id)
        if is_private(note):
            raise VaultError(
                "invalid_argument",
                "A private page is never filed under a topic: hub pages list their pages.",
            )
        tags = note.fields.get("tags")
        if isinstance(tags, list) and "topic" in tags:
            raise VaultError(
                "invalid_argument",
                f"'{page_id}' is a topic hub; its parent is the first hub in its related list.",
            )
        bad = [h for h in hubs if _hub_page(vault, h) is None]
        if bad:
            raise VaultError(
                "invalid_argument",
                f"Not topic hubs: {', '.join(bad)}; use hub ids (notes tagged topic).",
            )
        old = [
            t
            for t in dict.fromkeys(_edge_targets(note.fields.get("related") or []))
            if _hub_page(vault, t) is not None
        ]
        changed = vault._mutate(note.path, _page_change(old, hubs))
        line = conv_line(
            page_id,
            str(note.fields.get("title") or page_id),
            page_date(page_id, note.fields, note.body),
            page_source(note.body),
        )
        for h in hubs:
            changed |= vault._mutate(vault.path_for("note", h), _hub_add(page_id, line))
        for h in old:
            if h not in hubs:
                changed |= vault._mutate(vault.path_for("note", h), _hub_drop(page_id))
    return changed
