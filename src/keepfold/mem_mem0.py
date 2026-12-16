"""Mem0 import adapter (R81 T7, research §2.2 to §2.5).

Reads one Mem0 export and yields interchange `Record`s: a Platform page (`results`), an OSS
`Memory.get_all` dump (a bare list), JSON Lines, and optional history rows. Pure: no vault, no
network, no lock, no thread, no write. Never raises on content; a bad unit is skipped and counted.

Embeddings, scores, hashes and entity relations are never carried over. Source ids go into
`source_id` only. Dates are passed on raw and normalised by memrec.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, NamedTuple

from keepfold import memrec

TOOL = "mem0"
ADAPTER_VERSION = "1"
_PROFILE = frozenset({"personal_details", "family", "professional_details", "milestones", "health"})
_PREFERENCE = frozenset(
    {"user_preferences", "food", "music", "sports", "travel", "hobbies", "fashion", "entertainment"}
)
# Mem0 payload keys that never reach a record or its extra (derived or store specific)
_DROP = frozenset(
    {"hash", "text_lemmatized", "structured_attributes", "score", "embedding", "relations"}
)
_SCOPE = (
    ("user", "user_id"),
    ("agent", "agent_id"),
    ("session", "run_id"),
    ("org", "org_id"),
    ("project", "project_id"),
)


class _Scan(NamedTuple):
    version: str  # "platform" or "oss"
    exported_at: str | None
    items: list[tuple[int, Any]]  # (position, dict | skip reason | _BLANK)


def _deleted(x: Any) -> bool:
    return x is True or (type(x) is int and x == 1)


def _hint(category: str) -> str | None:
    c = category.lower()
    if c in _PROFILE:
        return "profile"
    return "preference" if c in _PREFERENCE else "other"


def _rows(m: dict[str, Any], hist: dict[str, list[Any]], mid: str) -> list[dict[str, Any]]:
    own = m.get("history")
    rows = [r for r in own if isinstance(r, dict)] if isinstance(own, list) else []
    return rows + [r for r in hist.get(mid, []) if isinstance(r, dict)] if mid else rows


def _history_index(top: Any) -> dict[str, list[Any]]:
    """Top level history, as a list of rows with `memory_id` or as an object of id to rows."""
    out: dict[str, list[Any]] = {}
    if isinstance(top, list):
        for r in top:
            if isinstance(r, dict) and (mid := memrec.scalar(r.get("memory_id"))):
                out.setdefault(mid, []).append(r)
    elif isinstance(top, dict):
        for k, v in top.items():
            if isinstance(k, str) and k.strip() and isinstance(v, list):
                out.setdefault(k.strip(), []).extend(v)
    return out


def _categories(m: dict[str, Any]) -> list[str]:
    cats = m.get("categories")
    return (
        [c.strip() for c in cats if isinstance(c, str) and c.strip()]
        if isinstance(cats, list)
        else []
    )


def _is_playbook(m: dict[str, Any]) -> bool:
    user, agent = memrec.stripped(m.get("user_id")), memrec.stripped(m.get("agent_id"))
    return m.get("memory_type") == "procedural_memory" or bool(agent and not user)


def _base_fields(m: dict[str, Any], cats: list[str]) -> dict[str, Any]:
    """The fields a memory and each of its history rows share."""
    app = memrec.stripped(m.get("app_id"))
    kind, hint = ("playbook", "procedure") if _is_playbook(m) else ("claim", None)
    if hint is None and cats:
        hint = _hint(cats[0])
    base: dict[str, Any] = {
        "kind": kind,
        "source_tool": TOOL,
        "scope": {k: v for k, f in _SCOPE if (v := memrec.stripped(m.get(f)))},
        "tags": cats + ([f"app:{app}"] if app else []),
        "kind_hint": hint or "other",
        "origin": "ai",
        "tier_hint": "private" if any(c.lower() == "health" for c in cats) else "normal",
    }
    if cats:
        base["category"] = cats[0]
    return base


def _is_event(row: dict[str, Any], name: str) -> bool:
    return str(row.get("event")).strip().upper() == name


def _status(m: dict[str, Any], rows: list[dict[str, Any]], replaced: str) -> str:
    """deleted, past, held or live; `replaced` is the id of the memory that took its place."""
    if _deleted(m.get("is_deleted")) or any(_is_event(r, "DELETE") for r in rows):
        return "deleted"
    if memrec.stripped(m.get("lifecycle_state")).lower() in ("superseded", "merged") or replaced:
        return "past"
    user, actor = memrec.stripped(m.get("user_id")), memrec.stripped(m.get("actor_id"))
    assistant = memrec.stripped(m.get("role")).lower() == "assistant"
    return "held" if assistant or (actor and actor != user) else "live"


def _row_time(row: dict[str, Any]) -> Any:
    # real history rows keep the memory's own created_at; the change time is updated_at
    return row.get("updated_at") if row.get("updated_at") is not None else row.get("created_at")


def _history_records(
    base: dict[str, Any], rows: list[dict[str, Any]], mid: str
) -> list[dict[str, Any]]:
    """One `past` record per UPDATE row that kept the old text, oldest change first."""
    updates = [
        (i, r)
        for i, r in enumerate(rows, 1)
        if _is_event(r, "UPDATE")
        and isinstance(r.get("old_memory"), str)
        and r["old_memory"].strip()
    ]
    updates.sort(key=lambda ir: (t if isinstance(t := _row_time(ir[1]), str) else "", ir[0]))
    out = []
    for i, r in updates:
        rec = dict(
            base,
            source_id=f"{mid}@h{memrec.scalar(r.get('id')) or i}",
            text=r["old_memory"],
            status="past",
            note="mem0 history row",
        )
        if _row_time(r) is not None:
            rec["valid_to"] = _row_time(r)
        out.append(rec)
    return out


def _extra(m: dict[str, Any], rep: memrec.Report) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    if isinstance(m.get("updated_at"), str | int | float | bool):
        extra["updated_at"] = m["updated_at"]
    meta = m.get("metadata")
    for k, v in meta.items() if isinstance(meta, dict) else ():
        name = k.strip() if isinstance(k, str) else ""
        if name.lower() in memrec.FORBIDDEN:
            rep.forbidden[name.lower()] += 1
        elif name and name.lower() not in _DROP and isinstance(v, str | int | float | bool):
            extra[f"meta.{name}"] = v
    return extra


def _set_past_end(
    rec: dict[str, Any], m: dict[str, Any], replaced: str, by_id: dict[str, Any]
) -> None:
    """A superseded memory ends when its replacement was created, else when it was updated."""
    newer = by_id.get(replaced) if replaced else None
    end = newer.get("created_at") if isinstance(newer, dict) else None
    if end is None:
        end = m.get("updated_at")
    if end is not None:
        rec["valid_to"] = end
    if replaced:
        rec["links"] = [{"id": replaced, "rel": "replaced_by"}]


def _memory_record(
    m: dict[str, Any],
    base: dict[str, Any],
    mid: str,
    status: str,
    replaced: str,
    *,
    sup: dict[str, str],
    by_id: dict[str, Any],
    rep: memrec.Report,
) -> dict[str, Any]:
    rec = dict(base, source_id=mid, status=status)
    text = m["memory"] if isinstance(m.get("memory"), str) else m.get("data")
    if isinstance(text, str):
        rec["text"] = text
    if memrec._time(m.get("created_at")) is not None:
        rec["source_time"], rec["time_source"] = m["created_at"], "created"
    if memrec._time(m.get("timestamp")) is not None:
        rec["valid_from"], rec["time_source"] = m["timestamp"], "world"
    if m.get("expiration_date") is not None:
        rec["expires"] = m["expiration_date"]
    if m.get("synthesized") is True:
        rec["inference"] = True
    if mid in sup:
        rec["supersedes"] = sup[mid]
    if status == "past":
        _set_past_end(rec, m, replaced, by_id)
    if extra := _extra(m, rep):
        rec["extra"] = extra
    return rec


def _unit(
    m: dict[str, Any],
    pos: int,
    hist: dict[str, list[Any]],
    by_id: dict[str, Any],
    sup: dict[str, str],
    rep: memrec.Report,
) -> list[tuple[int, Any]]:
    """The records of one memory: its UPDATE history rows (oldest first), then itself."""
    memrec.count_forbidden(m, rep, skip_id=True)
    mid = memrec.scalar(m.get("id"))
    rows = _rows(m, hist, mid)
    replaced = memrec.scalar(m.get("replaced_by"))
    replaced = "" if replaced == mid else replaced
    status = _status(m, rows, replaced)
    base = _base_fields(m, _categories(m))
    rec = _memory_record(m, base, mid, status, replaced, sup=sup, by_id=by_id, rep=rep)
    past = [(pos, r) for r in _history_records(base, rows, mid)] if mid else []
    return [*past, (pos, rec)]


def _replacements(docs: Iterable[Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """The memories by id, and for each memory the id of the one it replaced."""
    by_id: dict[str, Any] = {}
    sup: dict[str, str] = {}
    for m in docs:
        if isinstance(m, dict) and (mid := memrec.scalar(m.get("id"))):
            by_id.setdefault(mid, m)
            new = memrec.scalar(m.get("replaced_by"))
            if new and new != mid:
                sup.setdefault(new, mid)
    return by_id, sup


def _platform_page(
    obj: dict[str, Any],
) -> tuple[list[Any], str | None, dict[str, list[Any]]] | None:
    """A Platform export's memories, its `exported_at` and its history; None for another dict."""
    for key in ("results", "memories"):
        if isinstance(obj.get(key), list):
            exported = obj.get("exported_at")
            return (
                obj[key],
                memrec._time(exported) if isinstance(exported, str) else None,
                _history_index(obj.get("history")),
            )
    return None


def _scan(path: str | Path, rep: memrec.Report) -> _Scan:
    data = memrec.read_export_bytes(path, rep)
    if data is None:
        return _Scan("oss", None, [])
    try:
        obj: Any = memrec.decode_json(data)
    except ValueError, RecursionError:  # includes UnicodeDecodeError: not one JSON value
        return _Scan("oss", None, _scan_lines(data, rep))
    version, exported_at, hist = "oss", None, {}
    mems: list[Any] | None = None
    if isinstance(obj, list):
        mems = obj
    elif isinstance(obj, dict):
        if page := _platform_page(obj):
            mems, exported_at, hist = page
            version = "platform"
        elif isinstance(obj.get("memory"), str) or isinstance(obj.get("data"), str):
            mems = [obj]  # one memory object on a single line
    if mems is None:
        return _Scan(version, None, [(1, "unknown shape")])
    by_id, sup = _replacements(mems)
    items: list[tuple[int, Any]] = []
    for pos, m in enumerate(mems, 1):
        if isinstance(m, dict):
            items.extend(_unit(m, pos, hist, by_id, sup, rep))
        else:
            items.append((pos, "not an object"))
    return _Scan(version, exported_at, items)


def _object_item(doc: Any, n: int) -> list[tuple[int, Any]]:
    return [(n, doc if isinstance(doc, dict) else "not an object")]


def _scan_lines(data: bytes, rep: memrec.Report) -> list[tuple[int, Any]]:
    """JSON Lines: one memory per line; a bad or blank line keeps its line number."""
    parsed = memrec.decode_lines(data, _object_item)
    by_id, sup = _replacements(m for _, m in parsed)
    items: list[tuple[int, Any]] = []
    for n, m in parsed:
        items.extend(_unit(m, n, {}, by_id, sup, rep) if isinstance(m, dict) else [(n, m)])
    return items


def read(path: str | Path, report: memrec.Report | None = None) -> Iterator[memrec.Record]:
    """Records of one Mem0 export. A missing file raises OSError; content never does."""
    rep = report if report is not None else memrec.Report()
    yield from memrec.from_items_with_blanks(_scan(path, rep).items, rep)


def manifest(path: str | Path) -> dict[str, Any]:
    rep = memrec.Report()
    scan = _scan(path, rep)
    counts = {"claim": 0, "playbook": 0, "history_rows": 0}
    for rec in memrec.from_items_with_blanks(scan.items, rep):
        counts[rec.kind] = counts.get(rec.kind, 0) + 1
        counts["history_rows"] += rec.note == "mem0 history row"
    return memrec.Manifest(
        source_tool=TOOL,
        tool_version=scan.version,
        exported_at=scan.exported_at,
        adapter_version=ADAPTER_VERSION,
        counts=counts,
    ).to_dict()
