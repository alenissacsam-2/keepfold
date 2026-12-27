"""MemOS import adapter.

Reads a MemOS textual-memory dump and yields interchange `Record`s. Pure: no vault, no network,
no lock, no thread, no write; never raises on content (a bad unit is skipped and counted).

Shapes confirmed from MemTensor/MemOS source (`tree.py` `TreeTextMemory.dump` writes the graph
store's `export_graph` as one JSON file; its shape is `{nodes:[{id,memory,metadata}],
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

from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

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


class _Type(NamedTuple):
    """What a MemOS memory type means for the record."""

    kind: str
    hint: str
    status: str
    inference: bool
    tier: str


def _skip_reason(mtype: str, meta: dict[str, Any], status: str) -> str | None:
    """Why a node is not imported: parametric, transient, tool and deleted memories are skipped."""
    low = mtype.lower()
    if _heavy(mtype) or _heavy(meta.get("type")):
        return "parametric or activation memory"
    if low in _TRANSIENT:
        return "transient memory"
    if low in _TOOLS:
        return "tool memory"
    return "deleted" if status == "deleted" else None


def _type_fields(low: str, meta: dict[str, Any]) -> _Type:
    if low == "usermemory":
        return _Type("claim", "profile", "live", False, "normal")
    if low == "preferencememory":
        implicit = memrec.stripped(meta.get("preference_type")).lower() == "implicit"
        return _Type("claim", "preference", "held" if implicit else "live", implicit, "normal")
    if low in _PAGES or memrec.stripped(meta.get("type")).lower() in ("summary", "topic"):
        return _Type("page", "summary", "live", False, "normal")
    if low == "skillmemory":
        return _Type("playbook", "procedure", "held", False, "normal")
    if low and low != "longtermmemory":
        return _Type("claim", "other", "held", False, "private")  # unknown type fails safe
    return _Type("claim", "other", "live", False, "normal")


def _record_status(typed: str, source_status: str, merged: bool) -> str:
    """The status a type gave, moved by the node's own status and by a MERGED_TO edge."""
    if merged:
        return "past"
    if source_status == "archived":
        return "past"
    return "held" if source_status == "resolving" else typed


def _scope(meta: dict[str, Any]) -> dict[str, str]:
    fields = (("user", "user_id"), ("session", "session_id"), ("namespace", "mem_cube_id"))
    return {k: v for k, f in fields if (v := memrec.stripped(meta.get(f)))}


def _history_records(base: dict[str, Any], meta: dict[str, Any], nid: str) -> list[dict[str, Any]]:
    """One `past` record per earlier version, each ended by the next version's creation time."""
    versions = meta.get("history")
    hist = (
        [h for h in versions if isinstance(h, dict) and isinstance(h.get("memory"), str)]
        if isinstance(versions, list)
        else []
    )
    out = []
    for i, h in enumerate(hist):
        nxt = hist[i + 1].get("created_at") if i + 1 < len(hist) else meta.get("updated_at")
        rec = dict(
            base,
            source_id=f"{nid}@v{memrec.stripped(h.get('version')) or i + 1}",
            text=h["memory"],
            status="past",
            kind="claim" if base["kind"] == "page" else base["kind"],
            note="memos history version",
        )
        if nxt is not None:
            rec["valid_to"] = nxt
        out.append(rec)
    return out


def _extra(meta: dict[str, Any]) -> dict[str, Any]:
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
    return extra


def _node_id(node: dict[str, Any]) -> str:
    return memrec.stripped(node.get("id")) or (
        str(node["id"]) if isinstance(node.get("id"), int) else ""
    )


def _unit(
    node: dict[str, Any],
    pos: int,
    links: dict[str, list[dict[str, str]]],
    merged: set[str],
    rep: memrec.Report,
) -> list[tuple[int, Any]]:
    raw_meta = node.get("metadata")
    meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    for d in (node, meta):
        memrec.count_forbidden(d, rep, skip_id=True)
    nid = _node_id(node)
    mtype = memrec.stripped(meta.get("memory_type") or node.get("memory_type"))
    low = mtype.lower()
    source_status = memrec.stripped(meta.get("status")).lower()
    if reason := _skip_reason(mtype, meta, source_status):
        return [(pos, reason)]
    typed = _type_fields(low, meta)
    tags = meta.get("tags")
    base: dict[str, Any] = {
        "kind": typed.kind,
        "source_tool": TOOL,
        "scope": _scope(meta),
        "tags": [t for t in tags if isinstance(t, str)] if isinstance(tags, list) else [],
        "kind_hint": typed.hint,
        "origin": "ai",
        "title": memrec.stripped(meta.get("key")),
        "tier_hint": typed.tier,
    }
    out: list[tuple[int, Any]] = []
    if nid:
        out = [(pos, rec) for rec in _history_records(base, meta, nid)]
    raw_text = node.get("memory")
    text = raw_text if isinstance(raw_text, str) else ""
    if low == "preferencememory" and not text.strip():
        text = memrec.stripped(meta.get("preference"))
    status = _record_status(typed.status, source_status, nid in merged)
    rec = dict(
        base, source_id=nid, text=text, status=status, inference=typed.inference, note=_prov(meta)
    )
    if memrec._time(meta.get("created_at")) is not None:
        rec["source_time"], rec["time_source"] = meta["created_at"], "created"
    if nid in links:
        rec["links"] = links[nid]
    if extra := _extra(meta):
        rec["extra"] = extra
    out.append((pos, rec))
    return out


def _graph_parts(obj: Any) -> tuple[list[Any] | None, list[Any], list[str]]:
    """(nodes, edges, keys that name a parametric memory) of one decoded JSON value."""
    if isinstance(obj, list):
        return obj, [], []
    if not isinstance(obj, dict):
        return None, [], []
    nodes = next(
        (obj[k] for k in ("nodes", "memories", "results", "items") if isinstance(obj.get(k), list)),
        None,
    )
    edges = obj["edges"] if isinstance(obj.get("edges"), list) else []
    return nodes, edges, [k for k in obj if _heavy(k)]


def _edge_links(
    edges: list[Any], ids: set[str]
) -> tuple[dict[str, list[dict[str, str]]], set[str]]:
    """Per node the links of its outgoing edges, and the nodes a MERGED_TO edge replaced."""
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
        if not (a in ids and b in ids and a != b):
            continue
        if t == "MERGED_TO":
            merged.add(a)
            links.setdefault(a, []).append({"id": b, "rel": "replaced_by"})
        elif t in _LINKS and len(links.get(a, [])) < memrec.MAX_LINKS:
            links.setdefault(a, []).append({"id": b, "rel": _LINKS[t]})
    return links, merged


def _graph(obj: Any, base: int, rep: memrec.Report) -> list[tuple[int, Any]]:
    nodes, edges, heavy = _graph_parts(obj)
    items: list[tuple[int, Any]] = [(base, "parametric or activation memory") for _ in heavy]
    if nodes is None:
        return items or [(base, "unknown shape")]
    ids = {memrec.stripped(n.get("id")) for n in nodes if isinstance(n, dict)} - {""}
    links, merged = _edge_links(edges, ids)
    for i, n in enumerate(nodes, 1):
        items.extend(
            _unit(n, base + i, links, merged, rep)
            if isinstance(n, dict)
            else [(base + i, "not an object")]
        )
    return items


def _file_list(p: Path) -> list[Path]:
    """The path itself, or for a folder its .json files (no links), at most MAX_FILES."""
    if not p.is_dir():
        p.stat()  # a missing path raises OSError
        return [p]
    return sorted(
        f for f in p.iterdir() if f.suffix.lower() == ".json" and f.is_file() and not f.is_symlink()
    )[:MAX_FILES]


def _scan(path: str | Path, rep: memrec.Report) -> list[tuple[int, Any]]:
    p = Path(path)
    items: list[tuple[int, Any]] = []
    total = 0
    for f in _file_list(p):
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
            obj = memrec.decode_json(data.removeprefix(b"\xef\xbb\xbf"))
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
    """Counts per record kind plus `history_rows` (earlier versions of a memory)."""
    rep = memrec.Report()
    counts = {"claim": 0, "page": 0, "playbook": 0, "history_rows": 0}
    for rec in memrec.from_items(_scan(path, rep), rep):
        counts[rec.kind] += 1
        counts["history_rows"] += rec.note == "memos history version"
    return memrec.Manifest(
        source_tool=TOOL, adapter_version=ADAPTER_VERSION, counts=counts
    ).to_dict()
