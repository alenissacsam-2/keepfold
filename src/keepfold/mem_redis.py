"""Redis Agent Memory import adapter.

Reads one JSON export of the Redis Agent Memory Server (open source, `V0/agent_memory_server`,
field names confirmed from `models.py` at 843d207) or of the managed Redis Agent Memory product:

- a long-term search page (`{"memories": [...], "total", "next_offset"}`), a bare list of
  memories, or JSON Lines with one memory per line;
- a working memory (`{"session_id", "messages": [...], "memories": [...]}`), a list of them, or
  `{"sessions": [working memory, ...]}`.

Mapping: a long-term memory is an `ai` claim (`episodic` gets the `episode` hint; `event_date` is
the world time, else `created_at`; `message`-type and unknown types are `held`; a missing type is
`semantic`); topics are tags, entities `entity:` tags, `pinned` the tag `pinned-in-source`;
`documentManaged` memories are skipped (import the document itself). Working memory messages
become one `chat` per session. Product keys (`memoryId`, `ownerId`, `namespaceId`, ...) are read
as aliases of the open-server names; the product's REST keys are unverified (docs show Python
names), so both spellings are accepted. Vectors, `dist`, scores, hashes, a session's `context`
and `data` are never carried. Pure: no vault, no network, no lock, no thread. Never raises on
content; a bad unit is skipped and counted.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from keepfold import memrec

TOOL = "redis"
ADAPTER_VERSION = "1"
_TYPES = ("semantic", "episodic", "message")
_SCOPE = (
    ("user", ("user_id", "ownerId", "owner_id")),
    ("session", ("session_id", "sessionId")),
    ("namespace", ("namespace", "namespaceId")),
)


def _first_set(m: dict[str, Any], *keys: str) -> Any:
    """The value of the first of `keys` that `m` sets (not None), else None."""
    return next((m[k] for k in keys if m.get(k) is not None), None)


def _scope(m: dict[str, Any]) -> dict[str, str]:
    return {k: v for k, keys in _SCOPE if (v := memrec.scalar(_first_set(m, *keys)))}


def _names(x: Any) -> list[str]:
    return [s.strip() for s in x if isinstance(s, str) and s.strip()] if isinstance(x, list) else []


def _set_times(rec: dict[str, Any], m: dict[str, Any]) -> None:
    """The creation time, then the event date, which wins as the world time."""
    created = _first_set(m, "created_at", "createdAt")
    if memrec._time(created) is not None:
        rec["source_time"], rec["time_source"] = created, "created"
    if memrec._time(m.get("event_date")) is not None:
        rec["valid_from"], rec["time_source"] = m["event_date"], "world"


def _add_mapping(extra: dict[str, Any], d: Any, prefix: str, rep: memrec.Report) -> None:
    """The scalar entries of a metadata or attributes map as `prefix.key`; forbidden keys are
    counted and dropped."""
    for k, v in d.items() if isinstance(d, dict) else ():
        name = k.strip() if isinstance(k, str) else ""
        if name.lower() in memrec.FORBIDDEN:
            rep.forbidden[name.lower()] += 1
        elif name and isinstance(v, str | int | float | bool):
            extra[f"{prefix}.{name}"] = v


def _add_extra_fields(extra: dict[str, Any], m: dict[str, Any], rep: memrec.Report) -> None:
    for k, keys in (
        ("updated_at", ("updated_at", "updatedAt")),
        ("last_accessed", ("last_accessed",)),
    ):
        v = _first_set(m, *keys)
        if isinstance(v, str | int | float) and not isinstance(v, bool):
            extra[k] = v
    if src := _names(m.get("extracted_from")):
        extra["extracted_from"] = ",".join(src)
    for field, prefix in (("metadata", "meta"), ("attributes", "attr")):
        _add_mapping(extra, m.get(field), prefix, rep)


def _memory(m: dict[str, Any], rep: memrec.Report) -> dict[str, Any] | str:
    memrec.count_forbidden(m, rep, skip_id=True)
    if _first_set(m, "documentManaged", "document_managed") is True:
        return "document managed"
    raw = _first_set(m, "memory_type", "memoryType")
    mtype = "semantic" if raw is None else raw.strip().lower() if isinstance(raw, str) else ""
    tags = _names(m.get("topics")) + [f"entity:{e}" for e in _names(m.get("entities"))]
    if m.get("pinned") is True:
        tags.append("pinned-in-source")
    rec: dict[str, Any] = {
        "kind": "claim",
        "source_tool": TOOL,
        "text": m.get("text"),
        "scope": _scope(m),
        "source_id": memrec.scalar(_first_set(m, "id", "memoryId", "memory_id")),
        "tags": tags,
        "origin": "ai",
        "kind_hint": "episode" if mtype == "episodic" else "other",
        "status": "live" if mtype in ("semantic", "episodic") else "held",
    }
    extra: dict[str, Any] = {}
    if mtype not in _TYPES:
        extra["memory_type"] = raw if isinstance(raw, str | int | float | bool) else ""
    elif mtype == "message":
        rec["note"] = "message-type memory"
    _set_times(rec, m)
    _add_extra_fields(extra, m, rep)
    if extra:
        rec["extra"] = extra
    return rec


def _chat(d: dict[str, Any]) -> dict[str, Any]:
    turns = [
        {
            "role": m.get("role"),
            "text": m.get("content"),
            **({"time": m["created_at"]} if m.get("created_at") is not None else {}),
        }
        for m in d["messages"]
        if isinstance(m, dict)
    ]
    rec: dict[str, Any] = {
        "kind": "chat",
        "source_tool": TOOL,
        "scope": _scope(d),
        "source_id": memrec.scalar(_first_set(d, "session_id", "sessionId")),
        "turns": turns,
    }
    if memrec._time(d.get("created_at")) is not None:
        rec["source_time"], rec["time_source"] = d["created_at"], "created"
    return rec


def _doc(d: Any, pos: int, rep: memrec.Report, *, top: bool = True) -> list[tuple[int, Any]]:
    """The units of one document: a sessions list, a working memory, a memory page or a memory."""
    if not isinstance(d, dict):
        return [(pos, "not an object")]
    if top and isinstance(d.get("sessions"), list) and not isinstance(d.get("messages"), list):
        return [u for s in d["sessions"] for u in _doc(s, pos, rep, top=False)] or [
            (pos, "unknown shape")
        ]
    out: list[tuple[int, Any]] = []
    if isinstance(d.get("messages"), list):
        out.append((pos, _chat(d)))
    if isinstance(d.get("memories"), list):
        out += [
            (pos, _memory(m, rep) if isinstance(m, dict) else "not an object")
            for m in d["memories"]
        ]
    if out:
        memrec.count_forbidden(d, rep)
        return out
    return [(pos, _memory(d, rep) if isinstance(d.get("text"), str) else "unknown shape")]


def _scan(path: str | Path, rep: memrec.Report) -> list[tuple[int, Any]]:
    data = memrec.read_export_bytes(path, rep)
    if data is None:
        return []
    try:
        obj: Any = memrec.decode_json(data)
    except ValueError, RecursionError:  # includes UnicodeDecodeError: not one JSON value
        return _scan_lines(data, rep)
    if isinstance(obj, list):
        return [u for i, d in enumerate(obj, 1) for u in _doc(d, i, rep)]
    return _doc(obj, 1, rep)


def _scan_lines(data: bytes, rep: memrec.Report) -> list[tuple[int, Any]]:
    return memrec.decode_lines(data, lambda doc, n: _doc(doc, n, rep))


def read(path: str | Path, report: memrec.Report | None = None) -> Iterator[memrec.Record]:
    """Records of one Redis Agent Memory export. A missing file raises OSError; content never."""
    rep = report if report is not None else memrec.Report()
    yield from memrec.from_items_with_blanks(_scan(path, rep), rep)


def manifest(path: str | Path) -> dict[str, Any]:
    """Counts per record kind of what `read` yields."""
    rep = memrec.Report()
    counts: dict[str, int] = {"claim": 0, "chat": 0}
    for rec in memrec.from_items_with_blanks(_scan(path, rep), rep):
        counts[rec.kind] = counts.get(rec.kind, 0) + 1
    return memrec.Manifest(
        source_tool=TOOL, adapter_version=ADAPTER_VERSION, counts=counts
    ).to_dict()
