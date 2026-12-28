"""Which event lines this device has not settled (sent, received or old): the lines past each
event file's mark, in the file's own append order, never by `ts`.

A device's clock can run hours behind its newest event (a skewed clock, a restored copy), so a new
event may be stamped before any `ts` cursor and a `ts` cursor would never send it. A mark is
`[size, id of the last event line]`. The file is read again only when its size changed, and what
follows that id is new; a file that was rewritten (undo, a forget sweep, a sync tool) and lost the
id is read whole, which at worst repeats events the others already have (they add by id). Redaction
keeps the ids, so a sweep that only scrubs text sends nothing.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

from keepfold.vault import Vault


def _ids(data: bytes) -> Iterator[str]:
    """The event ids of the whole lines of `data`, newest first (a torn last line is left)."""
    for line in reversed(data[: data.rfind(b"\n") + 1].splitlines()):
        try:
            eid = json.loads(line)["id"]
        except ValueError, KeyError, TypeError:
            continue
        if isinstance(eid, str):
            yield eid


def _one(path: Path, old: list | None) -> tuple[list[str], list | None]:
    """(ids of the lines of one file past its mark `old`, its mark now). Unchanged or unreadable
    (looked at again next round): no ids and the old mark."""
    try:
        if old and old[0] == path.stat().st_size:
            return [], old
        data = path.read_bytes()
    except OSError:
        return [], old
    ids = list(_ids(data))
    seen = old[1] if old else None
    return (ids[: ids.index(seen)] if seen in ids else ids), [len(data), ids[0] if ids else seen]


def read(vault: Vault, marks: dict | None) -> tuple[set[str], dict]:
    """(ids of the event lines past `marks`, the marks after them). `marks` None: every line is
    new. Read before the log itself, so an event appended meanwhile is seen by the next round."""
    base = vault.root / "events"
    fresh: set[str] = set()
    out: dict[str, list] = {}
    for path in sorted(base.glob("*/*/*.jsonl")):
        rel = path.relative_to(base).as_posix()
        new, mark = _one(path, (marks or {}).get(rel))
        fresh.update(new)
        if mark:
            out[rel] = mark
    return fresh, out
