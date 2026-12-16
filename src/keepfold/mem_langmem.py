"""LangMem and LangGraph Store import adapter.

There is no official export, so we read a generic JSONL dump of Store items: one object per line,
`{"namespace": [...], "key": "...", "value": {...}, "created_at": ..., "updated_at": ...}`
(`namespace` is the tuple as a list; a dotted string, the Store's `prefix`, is kept as is).
The developer who owns the database makes the dump, with about three lines:

    import json
    for ns in store.list_namespaces():  # `store` is your own Store, opened as in your app
        for i in store.search(ns, limit=100000): print(json.dumps(i.dict()))

Run it as `python dump.py > items.jsonl`. `Item.dict()` (langgraph `store/base`, confirmed on
GitHub) gives namespace as a list, key, value and ISO times; a search item adds `score`, which
we drop and count.

`value` is read by shape, never by schema (the developer picks it): LangMem's
`{"kind": "Memory", "content": {"content": "..."}}` and flat `{"content"|"text"|"memory": "..."}`
become `claim`s; `Triple {subject, predicate, object}` a claim "subject predicate object";
`Episode {observation, thoughts, action, result}` a held `playbook` (an agent lesson, never a fact
about the user); a `*Profile` kind one `profile` claim per non-empty string field; any other
value becomes one held `page` of its scalar fields. Remaining scalar fields of `value` go to
`extra` as `value.<name>`. The namespace joined by dots is `scope.namespace`; `created_at` is
`source_time` (`time_source` created); `updated_at` goes to `extra`. All origins are `ai`.

Not confirmed or not done: no keyword guessing of profile/preference/goal (hint stays `other`,
except profiles); no link records (a Triple object is text, not a record id); a template-looking
namespace part (`{user_id}`) is tagged `unrendered-namespace`. Embeddings and scores are never
read. Pure: no vault, no network, no lock, no thread. Never raises on content.
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import partial
from pathlib import Path
from typing import Any

from keepfold import memrec

TOOL = "langmem"
ADAPTER_VERSION = "1"
_TEXT_KEYS = ("content", "text", "memory")
_EPISODE = ("observation", "thoughts", "action", "result")
_TRIPLE = ("subject", "predicate", "object")


Parts = list[tuple[str, dict[str, Any]]]  # (id suffix, record fields) per record of one value


def _profile_parts(body: dict[str, Any]) -> tuple[Parts, set[str]]:
    """One profile claim per non-empty string field."""
    fields = [(k, v) for k, v in body.items() if memrec.stripped(v)]
    parts: Parts = [
        (f"#{k}"[:64], {"kind": "claim", "kind_hint": "profile", "text": f"{k}: {v.strip()}"})
        for k, v in fields
    ]
    return parts, {k for k, _ in fields}


def _triple_part(body: dict[str, Any]) -> tuple[Parts, set[str]] | None:
    if not all(memrec.stripped(body.get(k)) for k in _TRIPLE):
        return None
    text = " ".join(body[k].strip() for k in _TRIPLE)
    return [("", {"kind": "claim", "text": text})], set(_TRIPLE)


def _episode_part(body: dict[str, Any]) -> tuple[Parts, set[str]] | None:
    """An agent lesson, held: never a fact about the user."""
    if not memrec.stripped(body.get("observation")):
        return None
    lines = [f"{k}: {body[k].strip()}" for k in _EPISODE if memrec.stripped(body.get(k))]
    fields = {
        "kind": "playbook",
        "kind_hint": "episode",
        "status": "held",
        "text": "\n".join(lines),
    }
    return [("", fields)], set(_EPISODE)


def _text_part(body: dict[str, Any]) -> tuple[Parts, set[str]] | None:
    key = next((k for k in _TEXT_KEYS if memrec.stripped(body.get(k))), None)
    if key is None:
        return None
    return [("", {"kind": "claim", "text": body[key].strip()})], {key}


def _page_part(body: dict[str, Any]) -> tuple[Parts, set[str]] | None:
    """Any other value: one held page of its non-empty scalar fields."""
    flat = [
        (k, v)
        for k, v in body.items()
        if isinstance(k, str)
        and isinstance(v, str | int | float)
        and not isinstance(v, bool)
        and str(v).strip()
        and k.strip().lower() not in memrec.FORBIDDEN
    ]
    if not flat:
        return None
    text = "\n".join(f"{k}: {str(v).strip()}" for k, v in flat)
    return [("", {"kind": "page", "status": "held", "text": text})], {k for k, _ in flat}


def _shape_parts(body: dict[str, Any], kind: str) -> tuple[Parts, set[str]]:
    """The records of one value body by its shape, and the fields they used."""
    if "profile" in kind.lower():
        return _profile_parts(body)
    for build in (_triple_part, _episode_part, _text_part, _page_part):
        if got := build(body):
            return got
    return [], set()


def _parts(value: dict[str, Any]) -> tuple[Parts, dict[str, Any]]:
    """(id suffix, record fields) per record of one value, and the unused scalar fields."""
    kind = value["kind"].strip() if isinstance(value.get("kind"), str) else ""
    wrapped = bool(kind) and "content" in value
    body: Any = value["content"] if wrapped else value
    if isinstance(body, str):
        body = {"content": body}
    if not isinstance(body, dict):
        body = {}
    rest = {k: v for k, v in value.items() if k not in ("kind", "content")} if wrapped else {}
    parts, used = _shape_parts(body, kind)
    left = {
        k: v
        for k, v in {**rest, **{k: v for k, v in body.items() if k not in used}}.items()
        if isinstance(k, str)
    }
    if kind:
        left["kind"] = kind
    return parts, left


def _namespace_segments(ns: Any) -> list[str]:
    """The non-empty parts of a namespace: a list, or one dotted string kept as is."""
    segs = [memrec.stripped(x) for x in ns] if isinstance(ns, list) else [memrec.stripped(ns)]
    return [x for x in segs if x]


def _item_base(obj: dict[str, Any], segs: list[str], prefix: str) -> dict[str, Any]:
    base: dict[str, Any] = {
        "source_tool": TOOL,
        "origin": "ai",
        "scope": {"namespace": prefix} if prefix else {},
    }
    if any(x.startswith("{") and x.endswith("}") for x in segs):
        base["tags"] = ["unrendered-namespace"]
    if memrec._time(obj.get("created_at")) is not None:
        base["source_time"], base["time_source"] = obj["created_at"], "created"
    return base


def _item_extra(obj: dict[str, Any], left: dict[str, Any], rep: memrec.Report) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    updated = obj.get("updated_at")
    if isinstance(updated, str | int | float) and updated != obj.get("created_at"):
        extra["updated_at"] = updated
    for k, v in left.items():
        name = k.strip()
        if name.lower() in memrec.FORBIDDEN:
            rep.forbidden[name.lower()] += 1
        elif name and isinstance(v, str | int | float | bool):
            extra[f"value.{name}"] = v
    return extra


def _item(obj: dict[str, Any], n: int, rep: memrec.Report) -> list[tuple[int, Any]]:
    memrec.count_forbidden(obj, rep)
    value = obj.get("value")
    if not isinstance(value, dict):
        return [(n, "no value")]
    memrec.count_forbidden(value, rep)
    segs = _namespace_segments(obj.get("namespace"))
    prefix = ".".join(segs)
    key = memrec.stripped(obj.get("key")) or (
        str(obj["key"]) if type(obj.get("key")) is int else ""
    )
    base = _item_base(obj, segs, prefix)
    parts, left = _parts(value)
    extra = _item_extra(obj, left, rep)
    if not parts:
        return [(n, "no text")]
    sid = f"{prefix}/{key}" if prefix else key
    return [
        (n, dict(base, source_id=sid + suffix, extra=extra, **fields)) for suffix, fields in parts
    ]


def _doc_items(doc: Any, n: int, rep: memrec.Report) -> list[tuple[int, Any]]:
    return _item(doc, n, rep) if isinstance(doc, dict) else [(n, "not an object")]


def _items(path: str | Path, rep: memrec.Report) -> Iterator[tuple[int, Any] | None]:
    """(position, mapped dict or skip reason) per record; None stands for a blank line."""
    p = Path(path)
    if p.stat().st_size > memrec.MAX_TOTAL:
        rep.truncated = True
        return
    cut: list[bool] = []
    on_doc = partial(_doc_items, rep=rep)
    with p.open("rb") as fh:
        for n, raw in enumerate(memrec._file_lines(fh, memrec.MAX_LINE, memrec.MAX_TOTAL, cut), 1):
            if raw is None:
                yield n, "line too long"
                continue
            raw = raw.removesuffix(b"\r")
            if n == 1:
                raw = raw.removeprefix(b"\xef\xbb\xbf")
            if raw.strip():
                yield from memrec.line_items(raw, n, on_doc)
            else:
                yield None
    rep.truncated = rep.truncated or bool(cut)


def read(path: str | Path, report: memrec.Report | None = None) -> Iterator[memrec.Record]:
    """Records of one Store dump. A missing file raises OSError; content never does."""
    rep = report if report is not None else memrec.Report()
    for it in _items(path, rep):
        if it is None:
            rep.lines += 1
            rep.blank += 1
        else:
            yield from memrec.from_items([it], rep)


def manifest(path: str | Path) -> dict[str, Any]:
    """Counts per record kind of what `read` yields."""
    counts: dict[str, int] = {}
    for rec in read(path):
        counts[rec.kind] = counts.get(rec.kind, 0) + 1
    return memrec.Manifest(
        source_tool=TOOL, adapter_version=ADAPTER_VERSION, counts=counts
    ).to_dict()
