"""What the night's tidy-up cards share (night.consolidate: merge notes, night.hubs: file pages
under topics): the room they have left, and what Create does for each.

`room` is the cap: at most MAX_NIGHT cards a day, at most the open cards the review limits
allow (night.extract.caps), none while the producer is paused, and none while BACKLOG or more
cards already wait in Review (the circuit breaker: a backlog the owner has not cleared is not
fed). `create` is the click (night.proposals.answer): a merge writes one new note and keeps the
originals, a hub card files its pages under their hubs; both are one session `keepfold undo` can
take back, and neither is ever written before the owner's click."""

from __future__ import annotations

from datetime import datetime

from keepfold import topics
from keepfold.events import EventLog
from keepfold.planner.paths import PLACEMENT
from keepfold.vault import VaultError

PASS = "tidyups"  # the registered pass (night.passes) and its ledger name
PRODUCER = "night_tidy"
MAX_NIGHT = 3  # tidy cards a Keepfold day
BACKLOG = 30  # cards waiting in Review at which the pass stops proposing


def room(vault, now: datetime | None = None) -> int:
    """How many more tidy cards may be proposed now (the module docstring)."""
    from keepfold.night import cards, extract, proposals

    events = list(EventLog(vault).iter_events())
    if len(proposals.pending(vault, events, now)) + len(cards.pending(events, now)) >= BACKLOG:
        return 0
    c = extract.caps(PRODUCER, events, vault, now)
    return 0 if c["paused"] else max(0, min(MAX_NIGHT - c["proposals"], c["open_max"] - c["open"]))


def create(core, item: dict) -> dict:
    """Create's work for a tidy card `item` (night.proposals.pending's), through `core`: the new
    note's `{id}` for a merge, `{id, filed}` for a hub card, or `{error, message}`."""
    if item["type"] == "merge_notes":
        out = core.keepfold_add(
            "note", item["name"], fields={"related": item["sources"]}, force=True
        )
        if "error" not in out:  # the merged lines go under the new note's Notes heading
            core.vault.append_to_section("note", out["id"], "Notes", item["merged"].rstrip("\n"))
        return out
    if item["type"] == "move_plan":  # a placement-path track that links the project
        return core.keepfold_add(
            "track",
            item["name"],
            fields={"path": PLACEMENT, "summary": f"Moved from [[{item['project']}]]."},
            force=True,
        )
    return _file_pages(core, item["rows"])


def _file_pages(core, rows: dict) -> dict:
    """File each page of `rows` ({page: hub}) under its hub; a page that is gone or already
    filed is skipped. The error of the first failure when nothing was filed."""
    done, failed = [], ""
    for page, hub in sorted(rows.items()):
        try:
            kind = topics.page_kind(core.vault, page)
            if topics.place(core.vault, page, [hub], kind):
                done.append(page)
                core.sessions.note(
                    "patched",
                    change={
                        "tool": "patch",
                        "id": page,
                        "kind": kind,
                        "op": "set_topics",
                        "target": hub,
                    },
                )
        except VaultError as e:
            failed = failed or str(e)
    if failed and not done:
        return {"error": "invalid_argument", "message": failed}
    return {"id": done[0] if done else None, "filed": len(done)}
