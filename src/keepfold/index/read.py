"""`read`: one page within the read cap, wrapped as untrusted data."""

from __future__ import annotations

import json
from typing import NamedTuple

from keepfold import seams
from keepfold.index_cols import plain as _plain
from keepfold.vault import VaultError, _section

from . import consts
from .consts import (
    TRUNCATED,
)
from .host import ReadHost
from .reading import _offset, _rest
from .untrusted import _wrap


class _ReadMixin(ReadHost):
    """Reading one page, or a window of it."""

    # ---- read -------------------------------------------------------------

    def _resolve(self, id: str) -> str:
        """`id` itself, or the catalog's match for it; `unknown_id` with suggestions when none."""
        if id in self._notes:
            return id
        if id.startswith("me/") and id[3:] in self._notes:  # prime and keepfold_patch say me/<page>
            return id[3:]
        kinds = ("domain", "area", "concept")
        try:
            r = self.catalog.resolve(id, kinds)
            if r in self._notes:
                return r
        except VaultError:
            pass
        raise VaultError(
            "unknown_id",
            f"No note '{id}'; check the id with find.",
            [s for s in self.catalog.suggest(id, kinds) if s in self._notes],
        )

    def _visible(self, ids: list[str]) -> list[str]:
        """`ids` without the pages no result may name."""
        private = self._private
        return [i for i in ids if i not in private]

    def linked_mistakes(self, id: str) -> list[str]:
        """Ids the note's `mistakes:` names, then mistake notes whose `concepts:` name it."""
        if not seams.allowed(self.vault.root, "read"):
            return []
        self._fresh()
        mistakes = self._visible(self._edge_dsts(id, "mistakes"))
        return mistakes + [
            m
            for m in self._visible(self._edge_srcs(id, "concepts", "mistake"))
            if m not in mistakes
        ]

    def _parent(self, id: str) -> str | None:
        """The page's frontmatter `parent`, else its catalog entry's."""
        row = self._q("SELECT parent FROM pages WHERE id = ?", (id,))
        if row and row[0][0] is not None:
            return row[0][0] or None
        entry = getattr(self.catalog, "entries", {}).get(id)
        return entry.parent if entry else None

    def read(
        self,
        id: str,
        sections: list[str] | None = None,
        at: int | str | None = None,
        window: int | None = None,
        drop=None,
    ) -> dict:
        """A note within READ_CAP_CHARS. `at` (an offset in the body, or a heading) and
        `window` (characters) read a part of it. A read cut short ends with the rest's
        headings and gives `next_at`, the offset to read on from (not for `sections`). `drop`
        (body -> body) takes lines out first, so offsets, windows and sections see the rest."""
        if not seams.allowed(self.vault.root, "read"):  # as a missing page, with no suggestions
            raise VaultError("unknown_id", f"No note '{id}'; check the id with find.")
        self._fresh()
        id = self._resolve(str(id))
        n = self._notes[id]
        body = drop(n["body"]) if drop else n["body"]
        end = len(body.rstrip())
        if sections:
            if at is not None or window is not None:
                raise VaultError("invalid_argument", "Pass sections, or at/window, not both.")
            lo, text = None, _sections_text(body, sections)  # lo: where the shown text starts
        else:
            lo, text = _window_text(body, at, window, end)
        # shown first, so the cap never cuts it; a later window of the page goes without
        has_summary = n["fields"].get("summary") and at is None
        head = f"Summary: {n['fields']['summary']}\n\n" if has_summary else ""
        result = self._read_result(id, n)
        return _fit_to_cap(result, text, _Reading(id, head, body, lo, end))

    def _read_result(self, id: str, n: dict) -> dict:
        """The answer of a read, but for its text: the page's fields and its neighbours."""
        parent = self._parent(id)
        mistakes = self.linked_mistakes(id)
        st = self.states.get(id)
        next_due = getattr(st, "next_due", None)
        return {
            "id": id,
            "kind": n["kind"],
            "title": n["title"],
            "state": self._state(id) if n["kind"] == "concept" else None,
            "fields": {k: v for k, v in n["fields"].items() if not k.startswith("keepfold_")},
            "text": "",
            "neighbours": {
                "parent": parent if parent not in self._private else None,
                "requires": self._visible(self._edge_dsts(id, "requires")),
                "required_by": self._visible(self._edge_srcs(id, "requires", "concept")),
                "mistakes": mistakes,
                "problems": self._visible(self._edge_srcs(id, "concepts", "problem")),
            },
            "open_mistakes": [str(m) for m in getattr(st, "open_mistakes", None) or []],
            "next_refresh": _plain(next_due) if next_due is not None else None,
        }


class _Reading(NamedTuple):
    """What a read's text is cut from: the page `id`, its `head` (the summary line), the `body`,
    where the shown text starts in it (`lo`; None for sections) and where its text ends."""

    id: str
    head: str
    body: str
    lo: int | None
    end: int


def _sections_text(body: str, sections: list[str]) -> str:
    lines = body.splitlines(keepends=True)
    parts = []
    for h in sections:
        start, stop = _section(lines, h)
        parts.append("".join(lines[start - 1 : stop]).rstrip())
    return "\n\n".join(parts)


def _window_text(body: str, at, window, end: int) -> tuple[int, str]:
    """(where the text starts, the text) of the body from `at`, within `window` characters."""
    lo = _offset(body, at) if at is not None else len(body) - len(body.lstrip())
    hi = end
    if window is not None:
        try:
            size = max(consts.WINDOW_MIN, min(consts.READ_CAP_CHARS, int(window)))
        except TypeError, ValueError:
            raise VaultError("invalid_argument", "window must be a number of characters.") from None
        if lo + size < end:  # end at a line end when one is in the window's second half
            nl = body.rfind("\n", lo + size // 2, lo + size)
            hi = nl + 1 if nl > 0 else lo + size  # the newline too: next_at starts a line
    return lo, body[lo:hi]


def _show(result: dict, shown: str, cut: bool, rd: _Reading) -> int:
    """Set the result's text and `next_at`; returns the JSON size over the cap."""
    lo = rd.lo
    nxt = None if lo is None or not (cut or lo + len(shown) < rd.end) else lo + len(shown)
    rest = _rest(rd.body, nxt) if nxt is not None else TRUNCATED if cut else ""
    result["text"] = _wrap(rd.id, rd.head + shown.rstrip() + rest)
    result.pop("next_at", None)
    if nxt is not None:
        result["next_at"] = nxt
    return len(json.dumps(result, ensure_ascii=False)) - consts.READ_CAP_CHARS


def _fit_to_cap(result: dict, text: str, rd: _Reading) -> dict:
    """Trim `text` until the whole answer fits READ_CAP_CHARS, and set it in `result`."""
    over = _show(result, text, False, rd)
    while over > 0 and text:
        # JSON escapes make the size non-linear in the cut, so trim until it fits, at a
        # line end when one is in the kept half (the next read starts on a whole line);
        # halved while far over, since escapes make `over` count more than the text holds
        text = text[
            : len(text) // 2 if over > len(text) // 2 else max(0, len(text) - over - len(TRUNCATED))
        ]
        nl = text.rfind("\n")
        text = text[: nl + 1] if nl > len(text) // 2 else text
        over = _show(result, text, True, rd)
    return result
