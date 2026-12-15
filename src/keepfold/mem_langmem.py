"""LangMem and LangGraph Store import adapter (R81 T13, research §6).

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

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from keepfold import memrec

TOOL = "langmem"
ADAPTER_VERSION = "1"
_TEXT_KEYS = ("content", "text", "memory")
_EPISODE = ("observation", "thoughts", "action", "result")
_TRIPLE = ("subject", "predicate", "object")


def _no_constant(name: str) -> Any:
    raise ValueError(name)  # NaN and Infinity are not JSON


def _s(x: Any) -> str:
    return x.strip() if isinstance(x, str) else ""


def _forbidden(obj: dict[Any, Any], rep: memrec.Report) -> None:
    for k in obj:
        if isinstance(k, str) and k.strip().lower() in memrec.FORBIDDEN:
            rep.forbidden[k.strip().lower()] += 1


def _parts(value: dict[str, Any]) -> tuple[list[tuple[str, dict[str, Any]]], dict[str, Any]]:
    """(id suffix, record fields) per record of one value, and the unused scalar fields."""
    kind = value["kind"].strip() if isinstance(value.get("kind"), str) else ""
    wrapped = bool(kind) and "content" in value
    body: Any = value["content"] if wrapped else value
    if isinstance(body, str):
        body = {"content": body}
    if not isinstance(body, dict):
        body = {}
    rest = {k: v for k, v in value.items() if k not in ("kind", "content")} if wrapped else {}
    parts: list[tuple[str, dict[str, Any]]] = []
    used: set[str] = set()
    if "profile" in kind.lower():
        for k, v in body.items():
            if _s(v):
                parts.append(
                    (
                        f"#{k}"[:64],
                        {"kind": "claim", "kind_hint": "profile", "text": f"{k}: {v.strip()}"},
                    )
                )
                used.add(k)
    elif all(_s(body.get(k)) for k in _TRIPLE):
        used.update(_TRIPLE)
        parts.append(("", {"kind": "claim", "text": " ".join(body[k].strip() for k in _TRIPLE)}))
    elif _s(body.get("observation")):
        lines = [f"{k}: {body[k].strip()}" for k in _EPISODE if _s(body.get(k))]
        used.update(_EPISODE)
        parts.append(
            (
                "",
                {
                    "kind": "playbook",
                    "kind_hint": "episode",
                    "status": "held",
                    "text": "\n".join(lines),
                },
            )
        )
    elif key := next((k for k in _TEXT_KEYS if _s(body.get(k))), None):
        used.add(key)
        parts.append(("", {"kind": "claim", "text": body[key].strip()}))
    else:
        flat = [
            (k, v)
            for k, v in body.items()
            if isinstance(k, str)
            and isinstance(v, str | int | float)
            and not isinstance(v, bool)
            and str(v).strip()
            and k.strip().lower() not in memrec.FORBIDDEN
        ]
        if flat:
            used.update(k for k, _ in flat)
            parts.append(
                (
                    "",
                    {
                        "kind": "page",
                        "status": "held",
                        "text": "\n".join(f"{k}: {str(v).strip()}" for k, v in flat),
                    },
                )
            )
    left = {
        k: v
        for k, v in {**rest, **{k: v for k, v in body.items() if k not in used}}.items()
        if isinstance(k, str)
    }
    if kind:
        left["kind"] = kind
    return parts, left


def _item(obj: dict[str, Any], n: int, rep: memrec.Report) -> list[tuple[int, Any]]:
    _forbidden(obj, rep)
    value = obj.get("value")
    if not isinstance(value, dict):
        return [(n, "no value")]
    _forbidden(value, rep)
    ns = obj.get("namespace")
    segs = [_s(x) for x in ns] if isinstance(ns, list) else [_s(ns)] if _s(ns) else []
    segs = [x for x in segs if x]
    prefix = ".".join(segs)
    key = _s(obj.get("key")) or (str(obj["key"]) if type(obj.get("key")) is int else "")
    base: dict[str, Any] = {
        "source_tool": TOOL,
        "origin": "ai",
        "scope": {"namespace": prefix} if prefix else {},
    }
    if any(x.startswith("{") and x.endswith("}") for x in segs):
        base["tags"] = ["unrendered-namespace"]
    if memrec._time(obj.get("created_at")) is not None:
        base["source_time"], base["time_source"] = obj["created_at"], "created"
    parts, left = _parts(value)
    extra: dict[str, Any] = {}
    if isinstance(obj.get("updated_at"), str | int | float) and obj.get("updated_at") != obj.get(
        "created_at"
    ):
        extra["updated_at"] = obj["updated_at"]
    for k, v in left.items():
        name = k.strip()
        if name.lower() in memrec.FORBIDDEN:
            rep.forbidden[name.lower()] += 1
        elif name and isinstance(v, str | int | float | bool):
            extra[f"value.{name}"] = v
    if not parts:
        return [(n, "no text")]
    sid = f"{prefix}/{key}" if prefix else key
    return [
        (n, dict(base, source_id=sid + suffix, extra=extra, **fields)) for suffix, fields in parts
    ]


def _items(path: str | Path, rep: memrec.Report) -> Iterator[tuple[int, Any] | None]:
    """(position, mapped dict or skip reason) per record; None stands for a blank line."""
    p = Path(path)
    if p.stat().st_size > memrec.MAX_TOTAL:
        rep.truncated = True
        return
    cut: list[bool] = []
    with p.open("rb") as fh:
        for n, raw in enumerate(memrec._file_lines(fh, memrec.MAX_LINE, memrec.MAX_TOTAL, cut), 1):
            if raw is None:
                yield n, "line too long"
                continue
            raw = raw.removesuffix(b"\r")
            if n == 1:
                raw = raw.removeprefix(b"\xef\xbb\xbf")
            if not raw.strip():
                yield None
                continue
            try:
                obj = json.loads(raw.decode("utf-8"), parse_constant=_no_constant)
            except UnicodeDecodeError:
                yield n, "not utf-8"
                continue
            except ValueError, RecursionError:
                yield n, "bad json"
                continue
            if isinstance(obj, dict):
                yield from _item(obj, n, rep)
            else:
                yield n, "not an object"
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
    counts: dict[str, int] = {}
    for rec in read(path):
        counts[rec.kind] = counts.get(rec.kind, 0) + 1
    return memrec.Manifest(
        source_tool=TOOL, adapter_version=ADAPTER_VERSION, counts=counts
    ).to_dict()
