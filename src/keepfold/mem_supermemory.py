"""The Supermemory import adapter (R81 T6a): a dump folder, a v5 list page, a graph page or a bare
list of memories, to interchange `Record`s.

Pure: it opens no vault, no network and no lock, starts nothing and writes nothing. Every field is
untrusted. Text goes into the record as is; `memrec.from_items` does the cleaning. A memory made
by an engine is `origin` "ai". A forgotten memory is skipped (forgetting is the owner's intent).
A version chain (`parentMemoryId`, `updatesMemoryId`, `nextVersionId`, `rootMemoryId`) gives one
live line and the older ones as `past`. Embeddings, scores, and any key with "token" or "key" in
its name are dropped and counted, never kept.

Shortcut: the whole input is parsed and held before the first record (a chain needs all of it).
The size is bounded by `memrec.MAX_TOTAL`; stream in two passes if that ever hurts.
"""

from __future__ import annotations

import bisect
import json
import stat
from collections import Counter
from collections.abc import Iterator
from itertools import islice
from pathlib import Path
from typing import Any

from keepfold import memrec

TOOL = "supermemory"
_NAMES = ("documents", "memories", "edges")  # the fixed read order of a dump folder
_DROP = frozenset({"embedding", "embeddings", "score", "similarity", "vector"})
_STAMPED = frozenset({"id", "ts", "day", "source", "predicted_p", "grader", "grader.client"})
_SECRETS = memrec.FORBIDDEN - _STAMPED  # in `metadata` a key like "source" is fine: it is prefixed
_RELATIONS = ("extends", "derives")  # "updates" is the chain, handled by the version fields
_MEMORY_KEYS = frozenset(
    {
        "id",
        "memory",
        "content",
        "metadata",
        "isStatic",
        "isInference",
        "isLatest",
        "isForgotten",
        "forgotten",
        "version",
        "parentMemoryId",
        "rootMemoryId",
        "updatesMemoryId",
        "nextVersionId",
        "system",
        "createdAt",
        "updatedAt",
        "forgetAfter",
        "temporalEventStartMs",
        "spaceContainerTag",
        "containerTag",
        "containerTags",
        "namespace",
        "userId",
        "customId",
        "relations",
        "memoryRelations",
    }
)
_DOC_KEYS = frozenset(
    {
        "id",
        "title",
        "content",
        "summary",
        "url",
        "status",
        "source",
        "system",
        "createdAt",
        "metadata",
        "spaceContainerTag",
        "containerTag",
        "containerTags",
        "namespace",
        "userId",
    }
)

Items = memrec.Items


# ---- small readers: each takes anything and never raises ----


def _first_s(*xs: Any) -> str:
    return next((s for x in xs if (s := memrec.short(x))), "")


def _first(*xs: Any) -> Any:
    return next((x for x in xs if x is not None and x != ""), None)


def _text(*xs: Any) -> str:
    return next((x for x in xs if isinstance(x, str) and x.strip()), "")


def _list(x: Any) -> list[Any]:
    return x if isinstance(x, list) else []


def _head(x: Any) -> Any:
    return x[0] if isinstance(x, list) and x else x if isinstance(x, str) else None


def _scope(obj: dict[str, Any], *user_keys: str) -> dict[str, str]:
    ns = _first_s(
        obj.get("spaceContainerTag"),
        obj.get("containerTag"),
        *_list(obj.get("containerTags"))[:8],
        obj.get("namespace"),
    )
    user = _first_s(*(obj.get(k) for k in user_keys))
    return {k: v for k, v in (("namespace", ns), ("user", user)) if v}


def _created(m: dict[str, Any]) -> Any:
    return _first(memrec.as_dict(m.get("system")).get("createdAt"), m.get("createdAt"))


def _updated(m: dict[str, Any]) -> Any:
    return _first(memrec.as_dict(m.get("system")).get("updatedAt"), m.get("updatedAt"))


def _scalar_extras(
    src: dict[str, Any],
    prefix: str,
    skip: frozenset[str],
    secret: frozenset[str],
    *,
    out: dict[str, str],
    rep: memrec.Report,
) -> None:
    for k, v in src.items():
        name = memrec.short(k, 64)
        low = name.lower()
        if k in skip or not low:
            continue
        if low in _DROP or low in secret or "token" in low or "key" in low:
            rep.forbidden[low] += 1
        elif isinstance(v, str | int | float | bool) and len(out) < memrec.MAX_EXTRA:
            out.setdefault(prefix + name, v if isinstance(v, str) else str(v))


def _extra(
    obj: dict[str, Any],
    used: frozenset[str],
    meta: dict[str, Any],
    rep: memrec.Report,
    seed: dict[str, str] | None = None,
) -> dict[str, str]:
    """Unknown top-level scalars and `metadata` scalars (as `meta.<key>`) to `extra`. Embeddings,
    scores, credentials and any key with "token" or "key" in it are counted and dropped."""
    out = dict(seed or {})
    _scalar_extras(obj, "", used, memrec.FORBIDDEN, out=out, rep=rep)
    _scalar_extras(
        meta, "meta.", frozenset({"temporalContext", "forgetAfter"}), _SECRETS, out=out, rep=rep
    )
    return out


def _links(*xs: Any) -> list[dict[str, str]]:
    """`extends` and `derives` relations from a map {other id: relation} or a list of
    {id, relation} objects."""
    out: list[dict[str, str]] = []
    for x in xs:
        if isinstance(x, dict):
            pairs = [(k, v) for k, v in islice(x.items(), memrec.MAX_LINKS)]
        else:
            pairs = [
                (
                    _first_s(i.get("id"), i.get("targetId"), i.get("memoryId"), i.get("target")),
                    _first_s(i.get("relation"), i.get("type")),
                )
                for i in _list(x)[: memrec.MAX_LINKS]
                if isinstance(i, dict)
            ]
        for other, rel in pairs:
            link = {"id": memrec.short(other), "rel": memrec.short(rel, 64).lower()}
            if link["id"] and link["rel"] in _RELATIONS and link not in out:
                out.append(link)
    return out


# ---- the three kinds of unit ----


def _world_date(m: dict[str, Any], temporal: dict[str, Any]) -> Any:
    """The first date that parses; a world date beats the tool's created time."""
    candidates = (
        temporal.get("documentDate"),
        _head(temporal.get("eventDate")),
        m.get("temporalEventStartMs"),
    )
    return next((c for c in candidates if memrec._time(c) is not None), None)


def _memory(m: dict[str, Any], rep: memrec.Report) -> dict[str, Any] | str:
    """One memory to an interchange dict, or the reason to skip it. The chain fields (status,
    supersedes, valid_to) are added later, once the whole input is known."""
    if m.get("isForgotten") is True or m.get("forgotten") is True:
        return "forgotten"
    text = _text(m.get("memory"), m.get("content"))
    if not text:
        return "no text"
    meta, tc = (
        memrec.as_dict(m.get("metadata")),
        memrec.as_dict(memrec.as_dict(m.get("metadata")).get("temporalContext")),
    )
    created = _created(m)
    world = _world_date(m, tc)
    d: dict[str, Any] = {
        "kind": "claim",
        "source_tool": TOOL,
        "source_id": memrec.short(m.get("id")),
        "text": text,
        "origin": "ai",
        "valid_from": world,
        "source_time": created,
        "time_source": "world"
        if world is not None
        else "created"
        if memrec._time(created) is not None
        else "none",
        "expires": _first(m.get("forgetAfter"), meta.get("forgetAfter")),
        "scope": _scope(m, "userId", "customId"),
        "extra": _extra(m, _MEMORY_KEYS, meta, rep),
    }
    version = m.get("version")
    if isinstance(version, int) and not isinstance(version, bool):
        d["source_version"] = str(version)
    if m.get("isStatic") is True:
        d["kind_hint"] = "profile"
    if m.get("isInference") is True:
        d["inference"] = True
    if links := _links(m.get("relations"), m.get("memoryRelations")):
        d["links"] = links
    return d


def _document(doc: dict[str, Any], rep: memrec.Report) -> dict[str, Any] | str:
    text = _text(doc.get("content"), doc.get("summary"))
    if not text:
        return "no text"
    system, meta = memrec.as_dict(doc.get("system")), memrec.as_dict(doc.get("metadata"))
    created = _created(doc)
    seed = {
        k: v
        for k, v in (
            ("url", doc.get("url")),
            ("status", _first(doc.get("status"), system.get("status"))),
        )
        if isinstance(v, str | int | float | bool) and v != ""
    }
    by = (memrec.short(doc.get("source")) + " " + memrec.short(doc.get("type"))).lower()
    agent = "agent" in by or any(w in by.split() for w in ("ai", "mcp", "assistant", "llm"))
    return {
        "kind": "page",
        "source_tool": TOOL,
        "source_id": memrec.short(doc.get("id")),
        "title": doc.get("title"),
        "text": text,
        "source_time": created,
        "time_source": "created" if memrec._time(created) is not None else "none",
        "origin": "ai" if agent else "unknown",
        "scope": _scope(doc, "userId"),
        "extra": _extra(doc, _DOC_KEYS, meta, rep, {k: str(v) for k, v in seed.items()}),
    }


def _direct_preds(ms: list[dict[str, Any]], ids: dict[str, int]) -> dict[int, int]:
    """The version each memory names as the one it updates, or that names it as its next."""
    pred: dict[int, int] = {}
    for i, m in enumerate(ms):
        for f in ("updatesMemoryId", "parentMemoryId"):
            j = ids.get(memrec.short(m.get(f)))
            if j is not None and j != i:
                pred[i] = j
                break
    for i, m in enumerate(ms):  # an older version that names its newer one
        j = ids.get(memrec.short(m.get("nextVersionId")))
        if j is not None and j != i:
            pred.setdefault(j, i)
    return pred


def _root_versions(
    ms: list[dict[str, Any]],
) -> tuple[dict[int, int], dict[str, list[tuple[int, int]]]]:
    """Each memory's version number, and per chain root its (version, index) pairs, sorted."""
    vers: dict[int, int] = {}
    groups: dict[str, list[int]] = {}
    for i, m in enumerate(ms):
        root, ver = memrec.short(m.get("rootMemoryId")), m.get("version")
        if not isinstance(ver, int) or isinstance(ver, bool):
            ver = None if root else 1  # the root itself is version 1 when it says nothing
        if (sid := memrec.short(m.get("id"))) and ver is not None:
            vers[i] = ver
            groups.setdefault(root or sid, []).append(i)
    return vers, {r: sorted((vers[j], j) for j in g) for r, g in groups.items()}  # once per root


def _chain(ms: list[dict[str, Any]]) -> tuple[dict[int, int], dict[int, int]]:
    """For each memory index: the index of the version it replaced (`pred`) and of its first
    newer version (`succ`). Ids that are not in the input, and a memory pointing at itself, are
    ignored. A cycle gives every member a newer version, so none stays live."""
    ids: dict[str, int] = {}
    for i, m in enumerate(ms):
        if sid := memrec.short(m.get("id")):
            ids.setdefault(sid, i)
    pred = _direct_preds(ms, ids)
    # versions that only name the chain's root: the next lower version of the same root
    vers, ordered = _root_versions(ms)
    for i, m in enumerate(ms):
        root = memrec.short(m.get("rootMemoryId"))
        if i not in pred and root and i in vers:
            k = bisect.bisect_left(ordered[root], (vers[i], -1)) - 1  # last lower (version, index)
            if k >= 0:
                pred[i] = ordered[root][k][1]
    succ: dict[int, int] = {}
    for i, j in sorted(pred.items()):
        succ.setdefault(j, i)
    return pred, succ


def _set_chain_fields(
    d: dict[str, Any],
    m: dict[str, Any],
    i: int,
    *,
    ms: list[dict[str, Any]],
    pred: dict[int, int],
    succ: dict[int, int],
) -> None:
    """supersedes, status and valid_to of memory `i`, from the version chain of all of them."""
    if i in pred:
        d["supersedes"] = memrec.short(ms[pred[i]].get("id"))
    if i in succ or m.get("isLatest") is False:
        d["status"] = "past"
        d["valid_to"] = _first(_created(ms[succ[i]]) if i in succ else None, _updated(m))
    elif m.get("isInference") is True:
        d["status"] = "held"


def _memories(raw: Items, rep: memrec.Report) -> Items:
    ms = [m for _, m in raw if isinstance(m, dict)]
    pred, succ = _chain(ms)
    out: Items = []
    i = -1
    for n, m in raw:
        if isinstance(m, str):
            out.append((n, m))
            continue
        i += 1
        d = _memory(m, rep)
        if isinstance(d, dict):
            _set_chain_fields(d, m, i, ms=ms, pred=pred, succ=succ)
        out.append((n, d))
    return out


def _edge(e: dict[str, Any], known: dict[str, dict[str, Any]]) -> dict[str, Any] | str:
    """One edge as a link record, or the reason it is skipped; extends and derives from a claim
    also become a link on it."""
    a = _first_s(e.get("source"), e.get("from"), e.get("sourceId"), e.get("fromId"))
    b = _first_s(e.get("target"), e.get("to"), e.get("targetId"), e.get("toId"))
    rel = _first_s(e.get("relation"), e.get("type"))[:64].lower() or "related"
    if rel == "updates":
        return "chain edge"
    if a not in known or b not in known:
        return "dangling edge"
    link = {"id": b, "rel": rel}
    if rel in _RELATIONS and known[a]["kind"] == "claim":
        links = known[a].setdefault("links", [])
        if len(links) < memrec.MAX_LINKS and link not in links:  # memrec reads at most this
            links.append(link)
    return {
        "kind": "link",
        "source_tool": TOOL,
        "source_id": f"{a}->{b}",
        "text": f"{a} {rel} {b}",
        "links": [link],
        "origin": "ai",
    }


def _edges(raw: Items, known: dict[str, dict[str, Any]]) -> Items:
    """An edge is a link record when both ends are known; extends and derives from a memory
    also become a link on it. An "updates" edge is the chain, already read from the memories."""
    return [(n, e if isinstance(e, str) else _edge(e, known)) for n, e in raw]


def _assemble(docs: Items, mems: Items, edges: Items, rep: memrec.Report) -> Items:
    """Documents first, then memories, then edges: a fixed order."""
    d_items: Items = [(n, x if isinstance(x, str) else _document(x, rep)) for n, x in docs]
    m_items = _memories(mems, rep)
    known: dict[str, dict[str, Any]] = {}
    for _, x in d_items + m_items:
        if isinstance(x, dict) and x["source_id"]:
            known.setdefault(x["source_id"], x)
    return d_items + m_items + _edges(edges, known)


# ---- reading the input ----


def _items(xs: Any) -> Items:
    return [(i, x if isinstance(x, dict) else "not an object") for i, x in enumerate(xs, 1)]


def _jsonl(p: Path, rep: memrec.Report, budget: int) -> Items:
    """One object per line; the line number is the position. A blank line is counted here."""
    out: Items = []
    cut: list[bool] = []
    with p.open("rb") as fh:
        for n, raw in enumerate(memrec._file_lines(fh, memrec.MAX_LINE, budget, cut), 1):
            if raw is None:
                out.append((n, "line too long"))
                continue
            raw = raw.removesuffix(b"\r")
            if n == 1:
                raw = raw.removeprefix(b"\xef\xbb\xbf")
            if raw.strip():
                out += memrec.line_items(raw, n, memrec.object_item)
            else:
                rep.lines += 1
                rep.blank += 1
    rep.truncated = rep.truncated or bool(cut)
    return out


def _folder(p: Path, rep: memrec.Report) -> tuple[str, list[Items]]:
    """Up to three files, never a symlink and never outside the folder; the total size over all
    of them is bounded by MAX_TOTAL."""
    found: dict[str, tuple[Path, int]] = {}
    out: dict[str, Items] = {name: [] for name in _NAMES}
    for name in _NAMES:
        f = p / f"{name}.jsonl"
        try:
            st = f.lstat()
        except OSError:
            continue  # a missing file is fine
        if stat.S_ISREG(st.st_mode):
            found[name] = (f, st.st_size)
        else:
            out[name] = [(1, "not a regular file")]
    if sum(size for _, size in found.values()) > memrec.MAX_TOTAL:
        rep.truncated = True
        return "dump", [[], [], []]
    used = 0
    for name, (f, size) in found.items():
        out[name] = _jsonl(f, rep, memrec.MAX_TOTAL - used)
        used += size
    return "dump", [out[name] for name in _NAMES]


def _node(node: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """A graph node: its kind ("memory", "document" or "") and its fields, from the node and
    from `node["data"]` (the node wins)."""
    own = {k: v for k, v in node.items() if k not in ("data", "type")}
    flat = {**memrec.as_dict(node.get("data")), **own}
    kind = memrec.short(node.get("type")).lower()
    if kind not in ("memory", "document"):
        kind = (
            "memory"
            if "memory" in flat
            else "document"
            if ("content" in flat or "url" in flat)
            else ""
        )
    return kind, flat


def _graph_page(nodes: list[Any], edges: Any) -> list[Items]:
    """A graph page: each node is a memory or a document by its type or by its fields."""
    docs: Items = []
    mems: Items = []
    for n, node in _items(nodes):
        if isinstance(node, str):
            mems.append((n, node))
            continue
        kind, flat = _node(node)
        (mems if kind == "memory" else docs).append((n, flat) if kind else (n, "unknown node"))
    return [docs, mems, _items(_list(edges))]


def _shape(obj: Any) -> tuple[str, list[Items]]:
    """(page shape, [documents, memories, edges]) of one decoded page."""
    if isinstance(obj, list):
        return "v5", [[], _items(obj), []]
    if isinstance(obj, dict) and isinstance(obj.get("nodes"), list):
        return "graph", _graph_page(obj["nodes"], obj.get("edges"))
    if isinstance(obj, dict) and (
        isinstance(obj.get("memories"), list) or isinstance(obj.get("documents"), list)
    ):
        return "v5", [
            _items(_list(obj.get("documents"))),
            _items(_list(obj.get("memories"))),
            _items(_list(obj.get("edges"))),
        ]
    return "", [[(1, "unknown shape")], [], []]


def _page(p: Path, rep: memrec.Report) -> tuple[str, list[Items]]:
    if p.stat().st_size > memrec.MAX_TOTAL:
        rep.truncated = True
        return "", [[], [], []]
    if p.suffix.lower() == ".jsonl":  # one dump file given alone
        items = _jsonl(p, rep, memrec.MAX_TOTAL)
        which = _NAMES.index(p.stem.lower()) if p.stem.lower() in _NAMES else 1
        return "dump", [items if i == which else [] for i in range(3)]
    try:
        obj = json.loads(p.read_bytes().decode("utf-8-sig"), parse_constant=memrec.no_constant)
    except UnicodeDecodeError:
        return "", [[(1, "not utf-8")], [], []]
    except ValueError, RecursionError:
        return "", [[(1, "bad json")], [], []]
    return _shape(obj)


def _load(path: str | Path, rep: memrec.Report) -> tuple[str, Items]:
    p = Path(path)
    shape, (docs, mems, edges) = _folder(p, rep) if p.is_dir() else _page(p, rep)
    return shape, _assemble(docs, mems, edges, rep)


def read(path: str | Path, report: memrec.Report | None = None) -> Iterator[memrec.Record]:
    """Records from a dump folder, a v5 list page, a graph page or a bare list of memories. Never
    raises on content; a missing file raises OSError, as any open does."""
    rep = report if report is not None else memrec.Report()
    yield from memrec.from_items(_load(path, rep)[1], rep)


def manifest(path: str | Path) -> dict[str, Any]:
    """Counts per kind, plus `forgotten` (skipped) and `past` (older versions)."""
    rep = memrec.Report()
    shape, items = _load(path, rep)
    recs = list(memrec.from_items(items, rep))
    counts = dict(Counter(r.kind for r in recs))
    counts["forgotten"] = rep.reasons["forgotten"]
    counts["past"] = sum(r.status == "past" for r in recs)
    return memrec.Manifest(
        source_tool=TOOL, tool_version=shape, exported_at=None, adapter_version="1", counts=counts
    ).to_dict()
