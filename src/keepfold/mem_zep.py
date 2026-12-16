"""The Zep and Graphiti import adapter (R81 T8): one JSON object (or a dump folder) holding
`nodes`, `edges`, `episodes` and `threads`, to interchange `Record`s.

Pure: it opens no vault, no network and no lock, starts nothing and writes nothing. Every field is
untrusted. Text goes into the record as is; `memrec.from_items` does the cleaning.

A fact edge whose source is the user (a node labelled User, or the `user_node_uuid`) is an `ai`
claim; an invalidated one is `past`. Any other entity becomes one `page` (its summary, then its
facts), never a claim: a personal vault holds lines about the user only. A message episode is not
parsed for roles; the messages of one group become one held page. A thread is a chat. Embeddings
and scores are never read.

Unverified: the user rule (label "User" or `user_node_uuid`) was written from Graphiti's classes
and Zep's docs, not from a real export (T22 checks it).

Shortcut: the whole input is parsed and held before the first record (a fact edge needs its node,
a contradiction needs all edges). The size is bounded by `memrec.MAX_TOTAL`.
"""

from __future__ import annotations

import json
import stat
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterator
from itertools import islice
from pathlib import Path
from typing import Any

from keepfold import memrec

TOOL = "zep"
_FILES = ("episodes", "threads", "nodes", "edges")  # the fixed read order
_ALIASES = {
    "nodes": ("nodes", "entities"),
    "edges": ("edges", "facts"),
    "episodes": ("episodes",),
    "threads": ("threads",),
}
_META = ("user_id", "graph_id", "user_node_uuid")
_DROP = frozenset(
    {"embedding", "name_embedding", "fact_embedding", "score", "similarity", "vector"}
)
MAX_TEXT = 200_000  # one page; memrec caps no text, the writer's PAGE_CHARS is the same
_ROLES = {"user": "user", "human": "user", "assistant": "assistant", "ai": "assistant"}

Items = list[tuple[int, dict[str, Any] | str]]  # (position in its list, a dict or a skip reason)


# ---- small readers: each takes anything and never raises ----


def _first_s(*xs: Any) -> str:
    return next((s for x in xs if (s := memrec.short(x))), "")


def _list(x: Any) -> list[Any]:
    return x if isinstance(x, list) else []


def _text(x: Any) -> str:
    """A string field as is; a JSON episode may hold an object, which becomes its JSON text."""
    if isinstance(x, str):
        return x
    if isinstance(x, dict | list):
        try:
            return json.dumps(x, ensure_ascii=False)
        except ValueError, TypeError, RecursionError:
            return ""
    return ""


def _key(x: Any) -> str | None:
    """A time as a string that sorts and compares right (a bare date is midnight), or None."""
    t = memrec._time(x)
    return t if t is None or len(t) > 10 else t + "T00:00:00Z"


def _when(x: Any) -> str | int | float | None:
    """A time field that is set (a string, a number), else None."""
    ok = isinstance(x, str | int | float) and not isinstance(x, bool)
    return x if ok and x != "" else None


def _day(x: Any) -> str:
    return (memrec._time(x) or "")[:10]


def _scope(meta: dict[str, str], o: dict[str, Any]) -> dict[str, str]:
    user = meta.get("user_id", "")
    gid = memrec.short(o.get("group_id"))
    ns = meta.get("graph_id", "") or (gid if gid != user else "")
    return {k: v for k, v in (("user", user), ("namespace", ns)) if v}


def _times(o: dict[str, Any]) -> dict[str, Any]:
    if memrec._time(o.get("valid_at")) is not None:
        return {"valid_from": o["valid_at"], "time_source": "world"}
    if memrec._time(o.get("created_at")) is not None:
        return {"valid_from": o["created_at"], "time_source": "created"}
    return {}


def _labels(node: dict[str, Any]) -> list[str]:
    return [
        s
        for x in _list(node.get("labels"))[: memrec.MAX_TAGS * 4]
        if (s := memrec.short(x, 128).lower())
    ]


def _sid(prefix: str, uuid: str) -> str:
    return f"{prefix}{uuid}" if uuid else ""


# ---- the units ----


def _claim(e: dict[str, Any], meta: dict[str, str]) -> dict[str, Any]:
    """A fact edge whose source is the user."""
    d: dict[str, Any] = {
        "kind": "claim",
        "source_tool": TOOL,
        "source_id": memrec.short(e.get("uuid")),
        "text": e["fact"],
        "origin": "ai",
        "scope": _scope(meta, e),
        **_times(e),
        "extra": {
            k: s
            for k, v in (
                ("created_at", e.get("created_at")),
                ("expired_at", e.get("expired_at")),
                ("relation", e.get("name")),
            )
            if (s := memrec.short(v))
        },
    }
    if (inv := _when(e.get("invalid_at"))) is not None:
        d["status"], d["valid_to"] = "past", inv
    if links := [
        {"id": "zep-" + u, "rel": "from"}
        for x in _list(e.get("episodes"))[: memrec.MAX_LINKS]
        if (u := memrec.short(x))
    ]:
        d["links"] = links
    return d


def _fact_line(e: dict[str, Any]) -> str:
    """One line of an entity page: the fact, with its day from when it began or ended."""
    line = "- " + " ".join(e["fact"].split())
    if _when(e.get("invalid_at")) is not None:
        return line + (f" (until {day})" if (day := _day(e.get("invalid_at"))) else "")
    return line + (f" (since {day})" if (day := _day(e.get("valid_at"))) else "")


def _attrs(node: dict[str, Any], rep: memrec.Report) -> dict[str, str]:
    """Short scalar attributes as `attr.<key>`; embeddings, scores, credentials and any key with
    "token" or "key" in it are counted and dropped."""
    out: dict[str, str] = {}
    for k, v in islice(memrec.as_dict(node.get("attributes")).items(), memrec.MAX_EXTRA * 4):
        name = memrec.short(k, 64)
        low = name.lower()
        if not name:
            continue
        if low in _DROP or low in memrec.FORBIDDEN or "token" in low or "key" in low:
            rep.forbidden[low] += 1
        elif (
            isinstance(v, str | int | float | bool)
            and len(str(v)) <= memrec.MAX_EXTRA_VALUE
            and len(out) < memrec.MAX_EXTRA
        ):
            out["attr." + name] = str(v)
    return out


def _entity(
    node: dict[str, Any], lines: list[str], meta: dict[str, str], rep: memrec.Report
) -> dict[str, Any] | str:
    summary = node.get("summary")
    summary = summary if isinstance(summary, str) and summary.strip() else ""
    if not summary and not lines:
        return "no summary or facts"
    return {
        "kind": "page",
        "source_tool": TOOL,
        "source_id": _sid("zep-", memrec.short(node.get("uuid"))),
        "title": memrec.short(node.get("name")),
        "text": "\n".join([*([summary] if summary else []), *lines])[:MAX_TEXT],
        "kind_hint": "summary",
        "origin": "ai",
        "tags": [t for t in _labels(node) if t != "entity"],
        "scope": _scope(meta, node),
        "extra": _attrs(node, rep),
    }


def _episode(e: dict[str, Any], meta: dict[str, str]) -> dict[str, Any]:
    """A text or json episode: a page, its content kept raw."""
    return {
        "kind": "page",
        "source_tool": TOOL,
        "source_id": _sid("zep-", memrec.short(e.get("uuid"))),
        "title": memrec.short(e.get("name")) or "Zep episode",
        "text": _text(e.get("content")),
        "kind_hint": "episode",
        "origin": "unknown",
        "scope": _scope(meta, e),
        **_times(e),
        "extra": {
            k: s
            for k, v in (("source_description", e.get("source_description")),)
            if (s := memrec.short(v, memrec.MAX_EXTRA_VALUE))
        },
    }


def _thread(t: dict[str, Any], meta: dict[str, str]) -> dict[str, Any] | str:
    tid = _first_s(t.get("thread_id"), t.get("uuid"), t.get("id"))
    turns = []
    for m in _list(t.get("messages")):
        if isinstance(m, dict) and isinstance(m.get("content"), str) and m["content"].strip():
            # Zep's `role` may be a speaker name ("Asha"); take whichever field is a known role
            role = next(
                (
                    r
                    for x in (m.get("role_type"), m.get("role"))
                    if (r := memrec.short(x).lower()) in _ROLES
                ),
                "",
            )
            turn = {"role": _ROLES.get(role, "other"), "text": m["content"]}
            if m.get("created_at") is not None:
                turn["time"] = m["created_at"]
            turns.append(turn)
    if not turns:
        return "empty thread"
    return {
        "kind": "chat",
        "source_tool": TOOL,
        "source_id": _sid("zep-thread-", tid),
        "title": f"Zep thread {tid}" if tid else "Zep thread",
        "turns": turns,
        "scope": _scope(meta, {}),
    }


# ---- the four lists ----


class _MessageGroups:
    """Message episodes by group: each group becomes one page, at the slot of its first episode."""

    def __init__(self) -> None:
        self.lines: dict[str, list[tuple[bool, str, int, str]]] = {}  # per group: sort key + line
        self.first: dict[str, tuple[int, int]] = {}  # per group: its slot in `out` and position

    def add(self, out: Items, n: int, e: dict[str, Any], line: str) -> None:
        gid = memrec.short(e.get("group_id"))
        if gid in self.first:
            out.append((n, "grouped"))
        else:
            self.first[gid] = (len(out), n)
            out.append((n, ""))  # the group's page goes here
        at, group = _key(e.get("valid_at")), self.lines.setdefault(gid, [])
        group.append((at is None, at or "", len(group), line))

    def fill(self, out: Items, meta: dict[str, str]) -> None:
        for gid, group in self.lines.items():
            slot, n = self.first[gid]
            out[slot] = (n, _group_page(gid, group, meta))


def _group_page(
    gid: str, group: list[tuple[bool, str, int, str]], meta: dict[str, str]
) -> dict[str, Any]:
    """One held page of a group's message lines, dated lines first; never parsed for roles."""
    return {
        "kind": "page",
        "source_tool": TOOL,
        "source_id": "zep-messages-" + (gid or "ungrouped"),
        "title": f"Zep messages {gid}".strip(),
        "kind_hint": "episode",
        "status": "held",
        "inference": True,
        "origin": "ai",
        "scope": _scope(meta, {"group_id": gid}),
        "text": "\n".join(x[3] for x in sorted(group))[:MAX_TEXT],
    }


def _episodes(raw: Items, threads: bool, meta: dict[str, str]) -> Items:
    """Text and json episodes are pages. Message episodes are one held page per group (never
    parsed for roles), or skipped when threads carry the same messages."""
    out: Items = []
    groups = _MessageGroups()
    for n, e in raw:
        source = memrec.short(e.get("source")).lower() if isinstance(e, dict) else ""
        if isinstance(e, str):
            out.append((n, e))
        elif source in ("text", "json"):
            out.append((n, _episode(e, meta)))
        elif source != "message":
            out.append((n, "unknown episode source"))
        elif threads:
            out.append((n, "message episode (thread present)"))
        elif not (line := " ".join(_text(e.get("content")).split())):
            out.append((n, "no text"))
        else:
            groups.add(out, n, e, line)
    groups.fill(out, meta)
    return out


def _threads(raw: Items, meta: dict[str, str]) -> Items:
    return [(n, t if isinstance(t, str) else _thread(t, meta)) for n, t in raw]


def _supersede(groups: dict[tuple[str, str, str], list[int]], out: Items) -> None:
    """Same source, target and relation: a newer fact that begins when an older one ended gets
    `supersedes`. One index per group and a bisect, so 100k edges stay linear."""
    for members in groups.values():
        if len(members) < 2:
            continue
        ends = sorted(
            (k, i)
            for i in members
            if (k := _key(memrec.as_dict(out[i][1]).get("valid_to"))) is not None
        )
        keys = [k for k, _ in ends]
        for i in members:
            d = memrec.as_dict(out[i][1])
            at = _ended_before(i, d, keys, ends)
            if at is not None and (old := memrec.as_dict(out[at][1]).get("source_id")):
                d["supersedes"] = old


def _ended_before(
    i: int, d: dict[str, Any], keys: list[str], ends: list[tuple[str, int]]
) -> int | None:
    """The index of the fact that ended last before fact `i` began (not `i` itself), if any."""
    start = _key(d.get("valid_from")) if d.get("time_source") == "world" else None
    at = bisect_right(keys, start) - 1 if start is not None else -1
    if at >= 0 and ends[at][1] == i:
        at -= 1
    return ends[at][1] if at >= 0 else None


def _edges(
    raw: Items,
    index: dict[str, tuple[dict[str, Any], str]],
    meta: dict[str, str],
    folded: dict[str, list[str]],
) -> Items:
    """Fact edges from the user are claims; those from another entity fill `folded` (its page
    lines) and are skipped here as "in page"."""
    out: Items = []
    groups: dict[tuple[str, str, str], list[int]] = {}
    size: Counter[str] = Counter()
    for n, e in raw:
        if isinstance(e, str):
            out.append((n, e))
            continue
        src = memrec.short(e.get("source_node_uuid"))
        if not (isinstance(e.get("fact"), str) and e["fact"].strip()):
            out.append((n, "structural edge"))
        elif src not in index:
            out.append((n, "dangling edge"))
        elif index[src][1] == "community":
            out.append((n, "community edge"))
        elif index[src][1] == "user":
            groups.setdefault(
                (src, memrec.short(e.get("target_node_uuid")), memrec.short(e.get("name"))), []
            ).append(len(out))
            out.append((n, _claim(e, meta)))
        else:
            if size[src] < MAX_TEXT:
                line = _fact_line(e)
                folded.setdefault(src, []).append(line)
                size[src] += len(line) + 1
            out.append((n, "in page"))
    _supersede(groups, out)
    return out


def _nodes(
    raw: Items,
    index: dict[str, tuple[dict[str, Any], str]],
    meta: dict[str, str],
    folded: dict[str, list[str]],
    rep: memrec.Report,
) -> Items:
    out: Items = []
    for n, node in raw:
        if isinstance(node, str):
            out.append((n, node))
            continue
        uuid = memrec.short(node.get("uuid"))
        if uuid and index[uuid][0] is not node:  # the first node with a uuid is the one
            out.append((n, "duplicate node"))
            continue
        role = index[uuid][1] if uuid else _role(node, meta)
        out.append(
            (
                n,
                "user entity"
                if role == "user"
                else "community"
                if role == "community"
                else _entity(node, folded.get(uuid, []), meta, rep),
            )
        )
    return out


def _role(node: dict[str, Any], meta: dict[str, str]) -> str:
    labels, user = _labels(node), meta.get("user_node_uuid", "")
    if "user" in labels or (user and memrec.short(node.get("uuid")) == user):
        return "user"
    return "community" if "community" in labels else "entity"


def _assemble(meta: dict[str, str], lists: dict[str, Items], rep: memrec.Report) -> Items:
    """Episodes, then threads, then nodes, then edges: a fixed order."""
    nodes = lists.get("nodes", [])
    index: dict[str, tuple[dict[str, Any], str]] = {}
    for _, node in nodes:
        if isinstance(node, dict) and (u := memrec.short(node.get("uuid"))) and u not in index:
            index[u] = (node, _role(node, meta))
    folded: dict[str, list[str]] = {}
    edges = _edges(lists.get("edges", []), index, meta, folded)  # fills `folded` for the nodes
    return (
        _episodes(lists.get("episodes", []), bool(lists.get("threads")), meta)
        + _threads(lists.get("threads", []), meta)
        + _nodes(nodes, index, meta, folded, rep)
        + edges
    )


# ---- reading the input ----


def _items(xs: list[Any]) -> Items:
    return [(i, x if isinstance(x, dict) else "not an object") for i, x in enumerate(xs, 1)]


def _lists(obj: Any) -> dict[str, Items] | None:
    """The lists of one object, under their names or aliases; None when it holds none."""
    if not isinstance(obj, dict):
        return None
    out: dict[str, Items] = {}
    for name in _FILES:
        for key in _ALIASES[name]:
            if isinstance(obj.get(key), list):
                out[name] = _items(obj[key])
                break
    return out or None


def _meta(obj: Any) -> dict[str, str]:
    return {k: memrec.short(memrec.as_dict(obj).get(k)) for k in _META}


def _parse(p: Path) -> tuple[Any, str]:
    """The decoded JSON of a file and "", or None and why it did not decode."""
    try:
        return json.loads(p.read_bytes().decode("utf-8-sig"), parse_constant=memrec.no_constant), ""
    except UnicodeDecodeError:
        return None, "not utf-8"
    except ValueError, RecursionError:
        return None, "bad json"


def _page(p: Path, rep: memrec.Report) -> tuple[dict[str, str], dict[str, Items]]:
    st = p.stat()
    if not stat.S_ISREG(st.st_mode):  # a FIFO or device would block or never end
        return {}, {"episodes": [(1, "not a regular file")]}
    if st.st_size > memrec.MAX_TOTAL:
        rep.truncated = True
        return {}, {}
    obj, bad = _parse(p)
    if bad:
        return {}, {"episodes": [(1, bad)]}
    lists = _lists(obj)
    return (_meta(obj), lists) if lists is not None else ({}, {"episodes": [(1, "unknown shape")]})


def _stat_files(p: Path) -> tuple[dict[str, tuple[Path, int]], dict[str, Items]]:
    """The regular files of a dump folder with their sizes; a non-regular one is noted as a skip."""
    found: dict[str, tuple[Path, int]] = {}
    lists: dict[str, Items] = {}
    for name in (*_FILES, "meta"):
        f = p / f"{name}.json"
        try:
            st = f.lstat()
        except OSError:
            continue  # a missing file is fine
        if stat.S_ISREG(st.st_mode):
            found[name] = (f, st.st_size)
        elif name != "meta":
            lists[name] = [(1, "not a regular file")]
    return found, lists


def _read_list(name: str, f: Path) -> Items:
    obj, bad = _parse(f)
    got = None if bad else _lists({name: obj} if isinstance(obj, list) else obj)
    if bad or not got or name not in got:
        return [(1, bad or "unknown shape")]
    return got[name]


def _folder(p: Path, rep: memrec.Report) -> tuple[dict[str, str], dict[str, Items]]:
    """Up to five files, never a symlink and never outside the folder; one byte budget over
    all of them (`memrec.MAX_TOTAL`)."""
    found, lists = _stat_files(p)
    if sum(size for _, size in found.values()) > memrec.MAX_TOTAL:
        rep.truncated = True
        return {}, {}
    meta: dict[str, str] = {}
    for name, (f, size) in found.items():
        if name == "meta":  # a broken or huge meta.json is just absent
            obj, bad = _parse(f) if size <= memrec.MAX_MANIFEST else (None, "huge")
            meta = {} if bad else _meta(obj)
        else:
            lists[name] = _read_list(name, f)
    return meta, lists


def _load(path: str | Path, rep: memrec.Report) -> tuple[str, Items]:
    p = Path(path)
    meta, lists = _folder(p, rep) if p.is_dir() else _page(p, rep)
    seen = bool(lists.get("threads")) or bool(meta.get("user_id") or meta.get("graph_id"))
    return ("zep" if seen else "graphiti"), _assemble(meta, lists, rep)


def read(path: str | Path, report: memrec.Report | None = None) -> Iterator[memrec.Record]:
    """Records from one JSON object or a dump folder. Never raises on content; a missing file
    raises OSError, as any open does."""
    rep = report if report is not None else memrec.Report()
    yield from memrec.from_items(_load(path, rep)[1], rep)


def manifest(path: str | Path) -> dict[str, Any]:
    """Counts per kind, plus `past` (invalidated facts), `structural` (edges with no fact) and
    `community` (skipped)."""
    rep = memrec.Report()
    version, items = _load(path, rep)
    recs = list(memrec.from_items(items, rep))
    counts = dict(Counter(r.kind for r in recs))
    counts["past"] = sum(r.status == "past" for r in recs)
    counts["structural"] = rep.reasons["structural edge"]
    counts["community"] = rep.reasons["community"]
    return memrec.Manifest(
        source_tool=TOOL, tool_version=version, exported_at=None, adapter_version="1", counts=counts
    ).to_dict()
