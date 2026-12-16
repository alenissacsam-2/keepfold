"""MemOS import adapter (R81 T15, research §8).

Reads a MemOS textual-memory dump and yields interchange `Record`s. Pure: no vault, no network,
no lock, no thread, no write; never raises on content (a bad unit is skipped and counted).

Shapes confirmed from MemTensor/MemOS source (`tree.py` `TreeTextMemory.dump` writes the graph
store's `export_graph` as one JSON file; research §8.2 gives `{nodes:[{id,memory,metadata}],
edges:[{source,target,type}]}`): that graph dump, a bare list of items `{id,memory,metadata}`,
or an object holding such a list under `memories`, `results` or `items`. A folder is read as its
top level `*.json` files (the dump's file name comes from config, so it is not fixed).
NOT confirmed, so not supported: the server API response envelope (`/get_all`) and MemOS Cloud.

Mapping: UserMemory to a profile claim; LongTermMemory and untyped items to claims;
PreferenceMemory to a preference claim (implicit: held, inference); OuterMemory, RawFileMemory
and `type` summary/topic nodes to pages; SkillMemory to a held playbook; unknown types to a held
private claim. `history` versions become past claims. Status `deleted` is skipped (the owner's
intent), `archived` is past. Edges: PARENT and RELATE_TO become links, MERGED_TO retires the
source (past, replaced_by); FOLLOWS, INFERS and AGGREGATE_TO are derived and dropped.
Skipped and counted, never landed: working and context memory, tool schema and trajectory
memory, parametric and activation memory (weights, KV caches, including top level keys for
them). Embeddings and `confidence` are dropped. Dates are passed raw; memrec normalises them.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from keepfold import memrec

TOOL = "memos"
ADAPTER_VERSION = "1"
MAX_FILES = 100
_TRANSIENT = frozenset({"workingmemory", "context"})
_TOOLS = frozenset({"toolschemamemory", "tooltrajectorymemory"})
_HEAVY = ("parametric", "activation", "kvcache", "kv_cache", "lora", "para_mem", "act_mem")
_PAGES = frozenset({"outermemory", "rawfilememory"})
_LINKS = {"PARENT": "parent", "RELATE_TO": "relate_to"}
_DROP = frozenset(
    {
        "embedding",
        "confidence",
        "history",
        "sources",
        "key",
        "tags",
        "memory_type",
        "status",
        "created_at",
        "updated_at",
        "user_id",
        "session_id",
        "mem_cube_id",
        "preference",
        "evolve_to",
        "covered_history",
        "file_ids",
        "knowledge_material_ids",
        "visibility",
    }
)


def _heavy(x: Any) -> bool:
    low = memrec.stripped(x).lower().replace(" ", "")
    return any(h in low for h in _HEAVY)


def _prov(meta: dict[str, Any]) -> str:
    src = meta.get("sources")
    bits = []
    for s in src[:5] if isinstance(src, list) else ():
        if isinstance(s, dict):
            bits.append(
                " ".join(
                    b
                    for b in (memrec.stripped(s.get("type")), memrec.stripped(s.get("doc_path")))
                    if b
                )
            )
    bits = [b for b in bits if b]
    return ("memos sources: " + "; ".join(bits))[:1000] if bits else ""


def _unit(
    node: dict[str, Any],
    pos: int,
    links: dict[str, list[dict[str, str]]],
    merged: set[str],
    rep: memrec.Report,
) -> list[tuple[int, Any]]:
    meta = node.get("metadata") if isinstance(node.get("metadata"), dict) else {}
    for d in (node, meta):
        for k in d:
            name = k.strip().lower() if isinstance(k, str) else ""
            if name in memrec.FORBIDDEN and name != "id":
                rep.forbidden[name] += 1
    nid = memrec.stripped(node.get("id")) or (
        str(node["id"]) if isinstance(node.get("id"), int) else ""
    )
    mtype = memrec.stripped(meta.get("memory_type") or node.get("memory_type"))
    low = mtype.lower()
    status = memrec.stripped(meta.get("status")).lower()
    if _heavy(mtype) or _heavy(meta.get("type")):
        return [(pos, "parametric or activation memory")]
    if low in _TRANSIENT:
        return [(pos, "transient memory")]
    if low in _TOOLS:
        return [(pos, "tool memory")]
    if status == "deleted":
        return [(pos, "deleted")]
    kind, hint, rstatus, inf, tier = "claim", "other", "live", False, "normal"
    if low == "usermemory":
        hint = "profile"
    elif low == "preferencememory":
        hint = "preference"
        if memrec.stripped(meta.get("preference_type")).lower() == "implicit":
            rstatus, inf = "held", True
    elif low in _PAGES or memrec.stripped(meta.get("type")).lower() in ("summary", "topic"):
        kind, hint = "page", "summary"
    elif low == "skillmemory":
        kind, hint, rstatus = "playbook", "procedure", "held"
    elif low and low != "longtermmemory":
        rstatus, tier = "held", "private"  # unknown type fails safe
    if status == "archived":
        rstatus = "past"
    elif status == "resolving":
        rstatus = "held"
    if nid in merged:
        rstatus = "past"
    tags = (
        [t for t in meta.get("tags", []) if isinstance(t, str)]
        if isinstance(meta.get("tags"), list)
        else []
    )
    scope = {
        k: v
        for k, f in (("user", "user_id"), ("session", "session_id"), ("namespace", "mem_cube_id"))
        if (v := memrec.stripped(meta.get(f)))
    }
    base: dict[str, Any] = {
        "kind": kind,
        "source_tool": TOOL,
        "scope": scope,
        "tags": tags,
        "kind_hint": hint,
        "origin": "ai",
        "title": memrec.stripped(meta.get("key")),
        "tier_hint": tier,
    }
    out: list[tuple[int, Any]] = []
    hist = (
        [h for h in meta["history"] if isinstance(h, dict) and isinstance(h.get("memory"), str)]
        if isinstance(meta.get("history"), list)
        else []
    )
    for i, h in enumerate(hist):
        nxt = hist[i + 1].get("created_at") if i + 1 < len(hist) else meta.get("updated_at")
        rec = dict(
            base,
            source_id=f"{nid}@v{memrec.stripped(h.get('version')) or i + 1}",
            text=h["memory"],
            status="past",
            kind="claim" if kind == "page" else kind,
            note="memos history version",
        )
        if nxt is not None:
            rec["valid_to"] = nxt
        if nid:
            out.append((pos, rec))
    text = node.get("memory") if isinstance(node.get("memory"), str) else ""
    if low == "preferencememory" and not text.strip():
        text = memrec.stripped(meta.get("preference"))
    rec = dict(base, source_id=nid, text=text, status=rstatus, inference=inf, note=_prov(meta))
    if memrec._time(meta.get("created_at")) is not None:
        rec["source_time"], rec["time_source"] = meta["created_at"], "created"
    if nid in links:
        rec["links"] = links[nid]
    extra: dict[str, Any] = {}
    if memrec.stripped(meta.get("visibility")):
        extra["visibility"] = memrec.stripped(meta["visibility"])
    if isinstance(meta.get("updated_at"), str):
        extra["updated_at"] = meta["updated_at"]
    for k, v in meta.items():
        name = k.strip() if isinstance(k, str) else ""
        if (
            name
            and name.lower() not in memrec.FORBIDDEN | _DROP
            and isinstance(v, str | int | float | bool)
        ):
            extra[f"meta.{name}"] = v
    if extra:
        rec["extra"] = extra
    out.append((pos, rec))
    return out


def _graph(obj: Any, base: int, rep: memrec.Report) -> list[tuple[int, Any]]:
    nodes: list[Any] | None = None
    edges: list[Any] = []
    items: list[tuple[int, Any]] = []
    if isinstance(obj, list):
        nodes = obj
    elif isinstance(obj, dict):
        for key in ("nodes", "memories", "results", "items"):
            if isinstance(obj.get(key), list):
                nodes = obj[key]
                break
        if isinstance(obj.get("edges"), list):
            edges = obj["edges"]
        items = [(base, "parametric or activation memory") for k in obj if _heavy(k)]
    if nodes is None:
        return items or [(base, "unknown shape")]
    ids = {memrec.stripped(n.get("id")) for n in nodes if isinstance(n, dict)} - {""}
    links: dict[str, list[dict[str, str]]] = {}
    merged: set[str] = set()
    for e in edges:
        if not isinstance(e, dict):
            continue
        a, b, t = (
            memrec.stripped(e.get("source")),
            memrec.stripped(e.get("target")),
            memrec.stripped(e.get("type")).upper(),
        )
        if a in ids and b in ids and a != b:
            if t == "MERGED_TO":
                merged.add(a)
                links.setdefault(a, []).append({"id": b, "rel": "replaced_by"})
            elif t in _LINKS and len(links.get(a, [])) < memrec.MAX_LINKS:
                links.setdefault(a, []).append({"id": b, "rel": _LINKS[t]})
    for i, n in enumerate(nodes, 1):
        items.extend(
            _unit(n, base + i, links, merged, rep)
            if isinstance(n, dict)
            else [(base + i, "not an object")]
        )
    return items


def _scan(path: str | Path, rep: memrec.Report) -> list[tuple[int, Any]]:
    p = Path(path)
    files = [p]
    if p.is_dir():
        files = sorted(
            f
            for f in p.iterdir()
            if f.suffix.lower() == ".json" and f.is_file() and not f.is_symlink()
        )[:MAX_FILES]
    else:
        p.stat()  # a missing path raises OSError
    items: list[tuple[int, Any]] = []
    total = 0
    for f in files:
        try:
            total += f.stat().st_size
            if total > memrec.MAX_TOTAL:
                rep.truncated = True
                break
            data = f.read_bytes()
        except OSError:  # a file you cannot open is skipped, not the whole import
            if f is p:
                raise
            items.append((len(items) + 1, "unreadable"))
            continue
        try:
            obj = json.loads(
                data.removeprefix(b"\xef\xbb\xbf").decode("utf-8"),
                parse_constant=memrec.no_constant,
            )
        except UnicodeDecodeError:
            items.append((len(items) + 1, "not utf-8"))
            continue
        except ValueError, RecursionError:
            items.append((len(items) + 1, "bad json"))
            continue
        items.extend(_graph(obj, len(items), rep))
    return items


def read(path: str | Path, report: memrec.Report | None = None) -> Iterator[memrec.Record]:
    """Records of one MemOS dump. A missing path raises OSError; content never does."""
    rep = report if report is not None else memrec.Report()
    yield from memrec.from_items(_scan(path, rep), rep)


def manifest(path: str | Path) -> dict[str, Any]:
    rep = memrec.Report()
    counts = {"claim": 0, "page": 0, "playbook": 0, "history_rows": 0}
    for rec in memrec.from_items(_scan(path, rep), rep):
        counts[rec.kind] += 1
        counts["history_rows"] += rec.note == "memos history version"
    return memrec.Manifest(
        source_tool=TOOL, adapter_version=ADAPTER_VERSION, counts=counts
    ).to_dict()
