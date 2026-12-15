"""Redis Agent Memory import adapter (R81 T16, research §9.2 to §9.5).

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

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from keepfold import memrec

TOOL = "redis"
ADAPTER_VERSION = "1"
_BLANK = object()  # a blank JSONL line
_TYPES = ("semantic", "episodic", "message")
_SCOPE = (
    ("user", ("user_id", "ownerId", "owner_id")),
    ("session", ("session_id", "sessionId")),
    ("namespace", ("namespace", "namespaceId")),
)


def _no_constant(name: str) -> Any:
    raise ValueError(name)  # NaN and Infinity are not JSON


def _g(m: dict[str, Any], *keys: str) -> Any:
    return next((m[k] for k in keys if m.get(k) is not None), None)


def _sid(x: Any) -> str:
    if isinstance(x, int) and not isinstance(x, bool):
        return str(x)
    return x.strip() if isinstance(x, str) else ""


def _scope(m: dict[str, Any]) -> dict[str, str]:
    return {k: v for k, keys in _SCOPE if (v := _sid(_g(m, *keys)))}


def _count_forbidden(obj: dict[Any, Any], rep: memrec.Report, *, skip_id: bool = False) -> None:
    for k in obj:
        name = k.strip().lower() if isinstance(k, str) else ""
        if name in memrec.FORBIDDEN and not (skip_id and name == "id"):
            rep.forbidden[name] += 1


def _names(x: Any) -> list[str]:
    return [s.strip() for s in x if isinstance(s, str) and s.strip()] if isinstance(x, list) else []


def _memory(m: dict[str, Any], rep: memrec.Report) -> dict[str, Any] | str:
    _count_forbidden(m, rep, skip_id=True)
    if _g(m, "documentManaged", "document_managed") is True:
        return "document managed"
    raw = _g(m, "memory_type", "memoryType")
    mtype = "semantic" if raw is None else raw.strip().lower() if isinstance(raw, str) else ""
    tags = _names(m.get("topics")) + [f"entity:{e}" for e in _names(m.get("entities"))]
    if m.get("pinned") is True:
        tags.append("pinned-in-source")
    rec: dict[str, Any] = {
        "kind": "claim",
        "source_tool": TOOL,
        "text": m.get("text"),
        "scope": _scope(m),
        "source_id": _sid(_g(m, "id", "memoryId", "memory_id")),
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
    created = _g(m, "created_at", "createdAt")
    if memrec._time(created) is not None:
        rec["source_time"], rec["time_source"] = created, "created"
    if memrec._time(m.get("event_date")) is not None:
        rec["valid_from"], rec["time_source"] = m["event_date"], "world"
    for k, keys in (
        ("updated_at", ("updated_at", "updatedAt")),
        ("last_accessed", ("last_accessed",)),
    ):
        v = _g(m, *keys)
        if isinstance(v, str | int | float) and not isinstance(v, bool):
            extra[k] = v
    if src := _names(m.get("extracted_from")):
        extra["extracted_from"] = ",".join(src)
    for field, prefix in (("metadata", "meta"), ("attributes", "attr")):
        d = m.get(field)
        for k, v in d.items() if isinstance(d, dict) else ():
            name = k.strip() if isinstance(k, str) else ""
            if name.lower() in memrec.FORBIDDEN:
                rep.forbidden[name.lower()] += 1
            elif name and isinstance(v, str | int | float | bool):
                extra[f"{prefix}.{name}"] = v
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
        "source_id": _sid(_g(d, "session_id", "sessionId")),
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
        _count_forbidden(d, rep)
        return out
    return [(pos, _memory(d, rep) if isinstance(d.get("text"), str) else "unknown shape")]


def _decode(raw: bytes) -> Any:
    return json.loads(raw.decode("utf-8"), parse_constant=_no_constant)


def _scan(path: str | Path, rep: memrec.Report) -> list[tuple[int, Any]]:
    p = Path(path)
    if p.stat().st_size > memrec.MAX_TOTAL:
        rep.truncated = True
        return []
    data = p.read_bytes().removeprefix(b"\xef\xbb\xbf")
    try:
        obj: Any = _decode(data)
    except ValueError, RecursionError:  # includes UnicodeDecodeError: not one JSON value
        return _scan_lines(data, rep)
    if isinstance(obj, list):
        return [u for i, d in enumerate(obj, 1) for u in _doc(d, i, rep)]
    return _doc(obj, 1, rep)


def _scan_lines(data: bytes, rep: memrec.Report) -> list[tuple[int, Any]]:
    lines = data.split(b"\n")
    if lines and not lines[-1]:
        lines.pop()
    out: list[tuple[int, Any]] = []
    for n, raw in enumerate(lines, 1):
        raw = raw.removesuffix(b"\r")
        if not raw.strip():
            out.append((n, _BLANK))
        elif len(raw) > memrec.MAX_LINE:
            out.append((n, "line too long"))
        else:
            try:
                out.extend(_doc(_decode(raw), n, rep))
            except UnicodeDecodeError:
                out.append((n, "not utf-8"))
            except ValueError, RecursionError:
                out.append((n, "bad json"))
    return out


def _from_items(items: list[tuple[int, Any]], rep: memrec.Report) -> Iterator[memrec.Record]:
    kept = [(n, x) for n, x in items if x is not _BLANK]
    rep.lines += len(items) - len(kept)
    rep.blank += len(items) - len(kept)
    yield from memrec.from_items(kept, rep)


def read(path: str | Path, report: memrec.Report | None = None) -> Iterator[memrec.Record]:
    """Records of one Redis Agent Memory export. A missing file raises OSError; content never."""
    rep = report if report is not None else memrec.Report()
    yield from _from_items(_scan(path, rep), rep)


def manifest(path: str | Path) -> dict[str, Any]:
    rep = memrec.Report()
    counts: dict[str, int] = {"claim": 0, "chat": 0}
    for rec in _from_items(_scan(path, rep), rep):
        counts[rec.kind] = counts.get(rec.kind, 0) + 1
    return memrec.Manifest(
        source_tool=TOOL, adapter_version=ADAPTER_VERSION, counts=counts
    ).to_dict()
