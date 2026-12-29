"""The day keepfold_add created each page, read from the log's `add` change events. A note or
resource has no date of its own, and its file's last-write day moves whenever the file is written
again (a sync to another computer, a restore, an editor); the event, which syncs and restores with
the log, does not. Light: no keepfold.semantic. Nothing is stored in a note."""

from __future__ import annotations

import time
from collections.abc import Mapping

from keepfold import events, foldcache
from keepfold.events import EventLog
from keepfold.vault import Vault

SPEC = foldcache.Spec(
    "created.days", ("keepfold.created",), frozenset({"change", "void"}), "none", False
)
TTL = 2.0  # seconds a vault's map is reused: page_day runs per hit, a view read is ~1 ms
_LAST: dict[str, tuple[float, int, Mapping[str, str]]] = {}  # vault root -> (at, appended, map)


def _days(evs: list[dict], ctx) -> dict[str, str]:
    """page id -> the `day` of its first `add` (op create) change event that no void cancelled."""
    voided = {e.get("ref") for e in evs if e.get("kind") == "void"}
    out: dict[str, str] = {}
    for e in evs:
        payload = e.get("payload") if e.get("kind") == "change" else None
        c = payload.get("change") if isinstance(payload, dict) else None
        if (
            isinstance(c, dict)
            and (c.get("tool"), c.get("op")) == ("add", "create")
            and isinstance(c.get("id"), str)
            and e.get("day")
            and e.get("id") not in voided
        ):
            out.setdefault(c["id"], str(e["day"]))  # events come in time order: the first wins
    return out


foldcache.memo(SPEC, _days)


def days(vault: Vault) -> Mapping[str, str]:
    """id -> the local day keepfold_add created that page (pages Keepfold did not add are absent).
    Read, never change. A K memo over the log (a touch or a chat turn leaves it valid), kept for TTL
    seconds unless this process appended an event: a page that arrived with its event a moment
    ago is dated by its file for at most that long."""
    key, now, seen = str(vault.root), time.monotonic(), events.appended()
    hit = _LAST.get(key)
    if hit is None or hit[1] != seen or now - hit[0] >= TTL:
        hit = _LAST[key] = (now, seen, foldcache.get(EventLog(vault).view(), SPEC, None))
    return hit[2]
