"""Pending concepts: a concept filed with no body and no cited source stays out of prime, paths
and the "not started" counts until it is taught, graded or confirmed by the user.

A pure fold over the concept pages and the events: nothing is stored, so a body written, a
source cited or a lesson logged lifts it at once. Imports nothing from the catalog, the levels
or the planner, so each of them may import it.
"""

from __future__ import annotations

from collections.abc import Iterable

from keepfold.events import live

AUTO_SOURCES = frozenset({"safety_net", "imported", "night"})  # a model's guess is no lesson
SOURCE_FIELDS = ("source", "sources", "url")  # a cited source, on the concept page itself
TEMPLATE = ("## notes",)  # the heading a new concept page starts with


def evidence(events) -> set[str]:
    """Concept ids with a live event a person or a chat caused: asked, graded, taught, remapped
    or repaired. A guess by the safety net, an import or the night pass, a touch and the
    creation of the concept itself are no evidence."""
    out: set[str] = set()
    for e in live(events):
        if e.get("source") in AUTO_SOURCES:
            continue
        obj = str(e.get("object") or "")
        if obj.startswith("concept:"):
            out.add(obj.partition(":")[2])
        payload = e.get("payload")
        change = payload.get("change") if isinstance(payload, dict) else None
        if isinstance(change, dict) and change.get("op") != "create":
            out.add(str(change.get("id")))
    return out


def bare(title: str, fields, body: str) -> bool:
    """Has the page nothing of its own: a body past its heading and `## Notes`, a summary or a
    cited source?"""
    if any(fields.get(k) for k in ("summary", *SOURCE_FIELDS)):
        return False
    lines = (ln.strip().casefold() for ln in body.splitlines())
    return all(not ln or ln == f"# {title}".casefold() or ln in TEMPLATE for ln in lines)


def pending_ids(notes: Iterable, events) -> set[str]:
    """The ids of the bare concept `notes` (parsed pages) that no `evidence` lifts."""
    seen = evidence(events)
    return {n.id for n in notes if n.id not in seen and bare(_title(n), n.fields, n.body)}


def _title(note) -> str:
    return str(note.fields.get("title") or note.id)


def drop_pending(hits: list[dict], notes: dict, events) -> list[dict]:
    """`hits` (search rows) without the pending concepts. `notes`: the index's pages by id."""
    bare_ids = {h["id"] for h in hits if h.get("kind") == "concept" and _row_bare(notes, h["id"])}
    if not bare_ids:
        return hits
    lifted = evidence(events)
    return [h for h in hits if h["id"] not in bare_ids or h["id"] in lifted]


def _row_bare(notes: dict, id: str) -> bool:
    row = notes.get(id)
    return row is not None and bare(row["title"], row["fields"], row["body"])
