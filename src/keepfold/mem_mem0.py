"""Mem0 import adapter (R81 T7, research §2.2 to §2.5).

Reads one Mem0 export and yields interchange `Record`s: a Platform page (`results`), an OSS
`Memory.get_all` dump (a bare list), JSON Lines, and optional history rows. Pure: no vault, no
network, no lock, no thread, no write. Never raises on content; a bad unit is skipped and counted.

Embeddings, scores, hashes and entity relations are never carried over. Source ids go into
`source_id` only. Dates are passed on raw and normalised by memrec.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

from keepfold import memrec

TOOL = "mem0"
ADAPTER_VERSION = "1"
_BLANK = object()  # a blank JSONL line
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


def _no_constant(name: str) -> Any:
    raise ValueError(name)  # NaN and Infinity are not JSON


def _sid(x: Any) -> str:
    """A source id: a non-empty string, or an integer as text; anything else is empty."""
    if isinstance(x, int) and not isinstance(x, bool):
        return str(x)
    return x.strip() if isinstance(x, str) else ""


def _str(x: Any) -> str:
    return x.strip() if isinstance(x, str) else ""


def _deleted(x: Any) -> bool:
    return x is True or (type(x) is int and x == 1)


def _hint(category: str) -> str | None:
    c = category.lower()
    if c in _PROFILE:
        return "profile"
    return "preference" if c in _PREFERENCE else "other"


def _count_forbidden(obj: dict[Any, Any], rep: memrec.Report, *, skip_id: bool) -> None:
    for k in obj:
        name = k.strip().lower() if isinstance(k, str) else ""
        if name in memrec.FORBIDDEN and not (skip_id and name == "id"):
            rep.forbidden[name] += 1


def _rows(m: dict[str, Any], hist: dict[str, list[Any]], mid: str) -> list[dict[str, Any]]:
    own = m.get("history")
    rows = [r for r in own if isinstance(r, dict)] if isinstance(own, list) else []
    return rows + [r for r in hist.get(mid, []) if isinstance(r, dict)] if mid else rows


def _history_index(top: Any) -> dict[str, list[Any]]:
    """Top level history, as a list of rows with `memory_id` or as an object of id to rows."""
    out: dict[str, list[Any]] = {}
    if isinstance(top, list):
        for r in top:
            if isinstance(r, dict) and (mid := _sid(r.get("memory_id"))):
                out.setdefault(mid, []).append(r)
    elif isinstance(top, dict):
        for k, v in top.items():
            if isinstance(k, str) and k.strip() and isinstance(v, list):
                out.setdefault(k.strip(), []).extend(v)
    return out


def _unit(
    m: dict[str, Any],
    pos: int,
    hist: dict[str, list[Any]],
    by_id: dict[str, Any],
    sup: dict[str, str],
    rep: memrec.Report,
) -> list[tuple[int, Any]]:
    """The records of one memory: its UPDATE history rows (oldest first), then itself."""
    _count_forbidden(m, rep, skip_id=True)
    mid = _sid(m.get("id"))
    user, agent = _str(m.get("user_id")), _str(m.get("agent_id"))
    scope = {k: v for k, f in _SCOPE if (v := _str(m.get(f)))}
    cats = (
        [c.strip() for c in m["categories"] if isinstance(c, str) and c.strip()]
        if isinstance(m.get("categories"), list)
        else []
    )
    tags = cats + ([f"app:{_str(m.get('app_id'))}"] if _str(m.get("app_id")) else [])
    kind, hint = "claim", _hint(cats[0]) if cats else None
    if m.get("memory_type") == "procedural_memory" or (agent and not user):
        kind, hint = "playbook", "procedure"
    tier = "private" if any(c.lower() == "health" for c in cats) else "normal"
    rows = _rows(m, hist, mid)
    deleted = _deleted(m.get("is_deleted")) or any(
        str(r.get("event")).strip().upper() == "DELETE" for r in rows
    )
    replaced = _sid(m.get("replaced_by"))
    replaced = "" if replaced == mid else replaced
    life = _str(m.get("lifecycle_state")).lower()
    past = life in ("superseded", "merged") or bool(replaced)
    actor = _str(m.get("actor_id"))
    held = _str(m.get("role")).lower() == "assistant" or (bool(actor) and actor != user)
    status = "deleted" if deleted else "past" if past else "held" if held else "live"

    base: dict[str, Any] = {
        "kind": kind,
        "source_tool": TOOL,
        "scope": scope,
        "tags": tags,
        "kind_hint": hint or "other",
        "origin": "ai",
        "tier_hint": tier,
    }
    if cats:
        base["category"] = cats[0]
    out: list[tuple[int, Any]] = []
    updates = [
        (i, r)
        for i, r in enumerate(rows, 1)
        if str(r.get("event")).strip().upper() == "UPDATE"
        and isinstance(r.get("old_memory"), str)
        and r["old_memory"].strip()
    ]

    def when(r: dict[str, Any]) -> Any:
        # real history rows keep the memory's own created_at; the change time is updated_at
        return r.get("updated_at") if r.get("updated_at") is not None else r.get("created_at")

    updates.sort(key=lambda ir: (when(ir[1]) if isinstance(when(ir[1]), str) else "", ir[0]))
    for i, r in updates:
        rec = dict(
            base,
            source_id=f"{mid}@h{_sid(r.get('id')) or i}",
            text=r["old_memory"],
            status="past",
            note="mem0 history row",
        )
        if when(r) is not None:
            rec["valid_to"] = when(r)
        if mid:
            out.append((pos, rec))

    text = m["memory"] if isinstance(m.get("memory"), str) else m.get("data")
    rec = dict(base, source_id=mid, status=status)
    if isinstance(text, str):
        rec["text"] = text
    created = m.get("created_at")
    if memrec._time(created) is not None:
        rec["source_time"], rec["time_source"] = created, "created"
    if memrec._time(m.get("timestamp")) is not None:
        rec["valid_from"], rec["time_source"] = m["timestamp"], "world"
    if m.get("expiration_date") is not None:
        rec["expires"] = m["expiration_date"]
    if m.get("synthesized") is True:
        rec["inference"] = True
    if mid in sup:
        rec["supersedes"] = sup[mid]
    if status == "past":
        newer = by_id.get(replaced) if replaced else None
        end = newer.get("created_at") if isinstance(newer, dict) else None
        if end is None:
            end = m.get("updated_at")
        if end is not None:
            rec["valid_to"] = end
        if replaced:
            rec["links"] = [{"id": replaced, "rel": "replaced_by"}]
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
    if extra:
        rec["extra"] = extra
    out.append((pos, rec))
    return out


def _decode(raw: bytes) -> Any:
    return json.loads(raw.decode("utf-8"), parse_constant=_no_constant)


def _scan(path: str | Path, rep: memrec.Report) -> _Scan:
    p = Path(path)
    if p.stat().st_size > memrec.MAX_TOTAL:
        rep.truncated = True
        return _Scan("oss", None, [])
    data = p.read_bytes().removeprefix(b"\xef\xbb\xbf")
    version, exported_at, hist = "oss", None, {}
    try:
        obj: Any = _decode(data)
    except ValueError, RecursionError:  # includes UnicodeDecodeError: not one JSON value
        return _Scan(version, None, _scan_lines(data, rep))
    mems: list[Any] | None = None
    if isinstance(obj, list):
        mems = obj
    elif isinstance(obj, dict):
        for key in ("results", "memories"):
            if isinstance(obj.get(key), list):
                mems, version = obj[key], "platform"
                exported_at = (
                    memrec._time(obj.get("exported_at"))
                    if isinstance(obj.get("exported_at"), str)
                    else None
                )
                hist = _history_index(obj.get("history"))
                break
        else:
            if isinstance(obj.get("memory"), str) or isinstance(obj.get("data"), str):
                mems = [obj]  # one memory object on a single line
    if mems is None:
        return _Scan(version, None, [(1, "unknown shape")])
    by_id: dict[str, Any] = {}
    sup: dict[str, str] = {}
    for m in mems:
        if isinstance(m, dict):
            mid = _sid(m.get("id"))
            if mid:
                by_id.setdefault(mid, m)
                new = _sid(m.get("replaced_by"))
                if new and new != mid:
                    sup.setdefault(new, mid)
    items: list[tuple[int, Any]] = []
    for pos, m in enumerate(mems, 1):
        if isinstance(m, dict):
            items.extend(_unit(m, pos, hist, by_id, sup, rep))
        else:
            items.append((pos, "not an object"))
    return _Scan(version, exported_at, items)


def _scan_lines(data: bytes, rep: memrec.Report) -> list[tuple[int, Any]]:
    """JSON Lines: one memory per line; a bad or blank line keeps its line number."""
    lines = data.split(b"\n")
    if lines and not lines[-1]:
        lines.pop()
    parsed: list[tuple[int, Any]] = []
    by_id: dict[str, Any] = {}
    sup: dict[str, str] = {}
    for n, raw in enumerate(lines, 1):
        raw = raw.removesuffix(b"\r")
        if not raw.strip():
            parsed.append((n, _BLANK))
        elif len(raw) > memrec.MAX_LINE:
            parsed.append((n, "line too long"))
        else:
            try:
                m = _decode(raw)
            except UnicodeDecodeError:
                parsed.append((n, "not utf-8"))
                continue
            except ValueError, RecursionError:
                parsed.append((n, "bad json"))
                continue
            parsed.append((n, m if isinstance(m, dict) else "not an object"))
            if isinstance(m, dict) and (mid := _sid(m.get("id"))):
                by_id.setdefault(mid, m)
                new = _sid(m.get("replaced_by"))
                if new and new != mid:
                    sup.setdefault(new, mid)
    items: list[tuple[int, Any]] = []
    for n, m in parsed:
        items.extend(_unit(m, n, {}, by_id, sup, rep) if isinstance(m, dict) else [(n, m)])
    return items


def _from_items(items: list[tuple[int, Any]], rep: memrec.Report) -> Iterator[memrec.Record]:
    """memrec.from_items, plus the blank JSONL lines, which it has no word for."""
    kept = [(n, x) for n, x in items if x is not _BLANK]
    rep.lines += len(items) - len(kept)
    rep.blank += len(items) - len(kept)
    yield from memrec.from_items(kept, rep)


def read(path: str | Path, report: memrec.Report | None = None) -> Iterator[memrec.Record]:
    """Records of one Mem0 export. A missing file raises OSError; content never does."""
    rep = report if report is not None else memrec.Report()
    yield from _from_items(_scan(path, rep).items, rep)


def manifest(path: str | Path) -> dict[str, Any]:
    rep = memrec.Report()
    scan = _scan(path, rep)
    counts = {"claim": 0, "playbook": 0, "history_rows": 0}
    for rec in _from_items(scan.items, rep):
        counts[rec.kind] = counts.get(rec.kind, 0) + 1
        counts["history_rows"] += rec.note == "mem0 history row"
    return memrec.Manifest(
        source_tool=TOOL,
        tool_version=scan.version,
        exported_at=scan.exported_at,
        adapter_version=ADAPTER_VERSION,
        counts=counts,
    ).to_dict()
