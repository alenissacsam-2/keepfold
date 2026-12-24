"""Lite cluster quarantine: a line that reads like an instruction to an AI (`guarded.unsafe_lines`)
comes from one chat, and what else that chat wrote may carry the same hand. For each such line
this lists its siblings for the owner to check, never to change on its own:

- the other claim lines the same session wrote;
- the pages the same session wrote;
- pages another session wrote that are, or link to, one of those pages (the direct links of the
  X4.2 experiment; a page that five or more sessions changed is a hub and is left out).

Reads are not logged, so a chat that only read the line and wrote nothing is invisible: siblings
are found by what was written. A pure fold of the log and the pages; it writes nothing."""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from pathlib import Path
from typing import NamedTuple

from keepfold import claims
from keepfold.index_cols import edge_targets, link_targets
from keepfold.render import plain
from keepfold.vault import is_private, read_notes

from . import changes, claim_rows

__all__ = ("HUB_SESSIONS", "MAX_SHOWN", "sibling_key", "of_flagged", "kept_keys")

HUB_SESSIONS = 5  # a page this many sessions changed is a hub, not a sibling
MAX_SHOWN = 8  # siblings listed per flagged line


def sibling_key(seed_key: str, kind: str, page: str, cid: str | None) -> str:
    """A sibling's key, for its Keep (a `dismiss` on id `unsafe`, like the flagged line's own):
    the flagged line's key and the sibling, so a sibling of another flagged line is asked again."""
    raw = f"{seed_key}\n{kind}\n{page}\n{cid or ''}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _writes(events: list[dict]) -> tuple[dict, dict]:
    """(session -> {(page, claim id)}, session -> {page id}) from the change events."""
    voided = claims._voided(events)
    lines, pages = defaultdict(set), defaultdict(set)
    for e in events:
        c = claims._change_of(e)[1]
        sid = e.get("session")
        if not isinstance(c, dict) or not sid or e.get("id") in voided:
            continue
        if c.get("kind") == "me":
            lines[sid] |= {(c["id"], x) for x in claims._claim_ids(c) if isinstance(x, str)}
        elif isinstance(c.get("id"), str) and c.get("tool") in ("add", "patch"):
            pages[sid].add(c["id"])
    return lines, pages


class _Scan(NamedTuple):
    """What the siblings of every flagged line are read from."""

    root: Path
    lines: dict  # session -> {(page, claim id)} it wrote
    pages: dict  # session -> {page id} it wrote
    live: dict  # (page, claim id) -> row, no private page
    notes: dict  # page id -> Note, no private page
    hubs: set  # pages HUB_SESSIONS or more sessions changed

    def _page(self, seed: str, p: str, same: bool) -> dict:
        n = self.notes[p]
        return {
            "key": sibling_key(seed, "page", p, None),
            "kind": "page",
            "page": p,
            "id": None,
            "title": plain(str(n.fields.get("title") or p), 80),
            "text": "",
            "path": n.path.relative_to(self.root).as_posix(),
            "session": same,
        }

    def _line(self, seed: str, page: str, cid: str) -> dict:
        return {
            "key": sibling_key(seed, "line", page, cid),
            "kind": "line",
            "page": page,
            "id": cid,
            "title": "",
            "text": claim_rows._shown(self.live[page, cid]["text"]),
            "path": None,
            "session": True,
        }

    def same_session(self, seed: dict, sessions: set) -> list[dict]:
        """The other live claim lines and the (non-hub) pages the flagged line's sessions wrote."""
        wrote = {w for s in sessions for w in self.lines[s]} - {(seed["page"], seed["id"])}
        out = [
            self._line(seed["key"], pg, cid) for pg, cid in sorted(wrote) if (pg, cid) in self.live
        ]
        mine = sorted({p for s in sessions for p in self.pages[s]} - self.hubs)
        return out + [self._page(seed["key"], p, True) for p in mine if p in self.notes]

    def linked(self, seed: dict, sessions: set, have: set) -> list[dict]:
        """Pages other sessions wrote that are, or link to, a page the same sessions wrote."""
        mine = {p for s in sessions for p in self.pages[s]} - self.hubs
        out = []
        for s, theirs in self.pages.items():
            for p in sorted(theirs - self.hubs - have) if s not in sessions else ():
                n = self.notes.get(p)
                if n is None:
                    continue
                edges = set(link_targets(n.body)) | {
                    t for v in n.fields.values() for t in edge_targets(v)
                }
                if p in mine or edges & mine:
                    out.append(self._page(seed["key"], p, False))
                    have = have | {p}
        return out


def of_flagged(vault, events, flagged: list[dict]) -> dict[str, list[dict]]:
    """{flagged line's key: its siblings} for the unsafe lines `flagged` ({key, page, id}); a
    sibling is {key, kind ("line" or "page"), page, id (a line's), title, text, path (a
    page's), session: True for one the flagged line's own session wrote}, most direct first,
    at most MAX_SHOWN, none the owner kept. Private pages are left out."""
    if not flagged:
        return {}
    events = list(events)
    lines, pages = _writes(events)
    kept = changes.dismissed_hashes(events, "unsafe")
    touched = Counter(p for s in pages.values() for p in s)
    hidden = claim_rows._private(vault)
    scan = _Scan(
        vault.root,
        lines,
        pages,
        {
            (r["page"], r["id"]): r
            for r in claims.rows(vault)
            if r["status"] == "live" and r["page"] not in hidden
        },
        {n.id: n for n in read_notes(vault) if not is_private(n)},
        {p for p, n in touched.items() if n >= HUB_SESSIONS},
    )
    out = {}
    for x in flagged:
        sessions = {s for s, written in lines.items() if (x["page"], x["id"]) in written}
        found = scan.same_session(x, sessions)
        found += scan.linked(x, sessions, {s["page"] for s in found})
        out[x["key"]] = [s for s in found if changes.text_hash(s["key"]) not in kept][:MAX_SHOWN]
    return out


def kept_keys(vault, events, flagged: list[dict]) -> set[str]:
    """Every sibling key of `flagged` (not yet kept): what the Keep route accepts."""
    return {s["key"] for sibs in of_flagged(vault, events, flagged).values() for s in sibs}
