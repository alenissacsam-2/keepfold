"""R60 D8: the history of the typed frontmatter edges (parent, related, covers ...; never the body
`mentions`), as events. The night pass `edges` diffs the index's current typed edges of open pages
against the fold of the edges events already logged, and logs the difference as `log` events of
payload kind `edges`, `BATCH` items an event: {"op": "add" | "drop", "src", "dst", "type"}.

`edges_as_of(events, day)` is the pure fold over those events: the links Keepfold knew on `day`.
It answers for edges the night saw, never for edges older than the first run (its first events
carry `baseline: True`: "known since this day, start unknown", as R07 reads an unstamped line),
and never while the night flag is off. Ranking does not use it. Nothing here is stored beside the
events, and no id, day, ts or source is stamped here (EventLog and night.record do that).

The baseline is the first complete logging of the current edges. Each of its batches carries
`baseline`, and the last one `done`; a tick cut short by its deadline resumes from the diff."""

from __future__ import annotations

import time
from collections.abc import Iterable

from keepfold.night import record
from keepfold.vault import ID_RE

PASS, LABEL, KIND = "edges", "Link history", "edges"
BATCH = record.BATCH
Edge = tuple[str, str, str]  # (src, dst, type)


def _edge(it) -> tuple[str, Edge] | None:
    """(op, edge) of one logged item, or None when it is malformed or names a forgotten page
    (forget swept its id to a mark, which is no id)."""
    if not isinstance(it, dict) or it.get("op") not in ("add", "drop"):
        return None
    s, d, t = it.get("src"), it.get("dst"), it.get("type")
    ok = (
        isinstance(s, str)
        and isinstance(d, str)
        and isinstance(t, str)
        and t
        and ID_RE.fullmatch(s)
        and ID_RE.fullmatch(d)
    )
    return (it["op"], (s, d, t)) if ok else None


def _edges_events(events: Iterable[dict]) -> tuple[list[dict], set]:
    """(the edges events in the log's order, the ids that a `void` cancels)."""
    evs = list(events)
    voided = {e.get("ref") for e in evs if e.get("kind") == "void"}
    return [
        e
        for e in evs
        if e.get("kind") == "log"
        and isinstance(p := e.get("payload"), dict)
        and p.get("kind") == KIND
    ], voided


def _fold(evs: list[dict], voided: set, day: str | None = None) -> set[Edge]:
    out: set[Edge] = set()
    live = (
        e
        for e in evs
        if e.get("id") not in voided and (day is None or (e.get("day") or "~") <= day)
    )
    for e in sorted(live, key=lambda e: (e.get("ts") or "", e.get("id") or "")):
        items = e["payload"].get("items")
        for it in items if isinstance(items, list) else ():
            if (got := _edge(it)) is not None:
                out.add(got[1]) if got[0] == "add" else out.discard(got[1])
    return out


def edges_as_of(events: Iterable[dict], day: str) -> set[Edge]:
    """The typed edges (src, dst, type) the live edges events had logged by the end of `day`
    ("YYYY-MM-DD"): adds and drops folded in time order; a voided event never counts."""
    return _fold(*_edges_events(events), day)


def current(index) -> set[Edge]:
    """The typed (non-`mentions`) edges of the index's open pages, to a page that is there and
    open. So no edge to a private, hidden, forgotten or never-made page is logged: its id stays
    out of the events (`nodes` holds open pages only)."""
    return set(index.typed_edges())


def diff(old: set[Edge], new: set[Edge]) -> tuple[list[Edge], list[Edge]]:
    """(added, dropped) going from `old` to `new`, each sorted."""
    return sorted(new - old), sorted(old - new)


def run(app, until: float, now=None) -> dict:
    """One night tick: log the difference between the current typed edges and the logged ones,
    a batch at a time, until `until` (a `time.monotonic()` deadline). Counts only: `added` and
    `dropped` edges logged, `left` not yet logged (the next tick resumes, as the diff is folded
    again). `now`: for tests."""
    from keepfold.catalog import Catalog
    from keepfold.events import EventLog
    from keepfold.index import Index
    from keepfold.vault import Vault

    vault = Vault(app.root)
    idx = Index(vault, Catalog.load(vault))
    try:
        new = current(idx)
    finally:
        idx.close()
    log = EventLog(vault)  # one for every batch: a new one reads every event's key afresh
    evs, voided = _edges_events(log.iter_events())
    added, dropped = diff(_fold(evs, voided), new)
    todo = [{"op": "drop", "src": s, "dst": d, "type": t} for s, d, t in dropped] + [
        {"op": "add", "src": s, "dst": d, "type": t} for s, d, t in added
    ]
    baseline = not any(e["payload"].get("done") for e in evs if e.get("id") not in voided)
    out = {"added": 0, "dropped": 0, "left": len(todo)}
    # an empty baseline is still closed (one empty event), so later edges are dated adds
    for b, i in enumerate(range(0, max(len(todo), baseline), BATCH)):
        if time.monotonic() >= until:
            break
        chunk = todo[i : i + BATCH]
        extra = (
            {"baseline": True, **({"done": True} if i + BATCH >= len(todo) else {})}
            if baseline
            else None
        )
        # the key holds a running count, so an edge added, dropped and added again is three events
        key = record.event_key(
            PASS,
            [
                str(len(evs) + b),
                *(f"{it['op']}|{it['src']}|{it['dst']}|{it['type']}" for it in chunk),
            ],
        )
        record.log_items(vault, PASS, KIND, chunk, key=key, extra=extra, now=now, log=log)
        out["dropped"] += sum(it["op"] == "drop" for it in chunk)
        out["added"] += sum(it["op"] == "add" for it in chunk)
        out["left"] -= len(chunk)
    return out
