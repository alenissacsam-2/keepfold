"""COGX import adapter.

Reads Cognee's COGX exchange archive (`cognee/modules/migration/cogx.py`, version 0.2, read at
`main` on 9 Dec 2026): a folder, or a zip of one, holding `manifest.json` plus `documents.jsonl`,
`episodes.jsonl`, `entities.jsonl`, `facts.jsonl`, `memories.jsonl`, `memory_blocks.jsonl` and
`nodes.jsonl` (raw graph nodes, one node object per line). Cognee itself writes only the folder;
the zip is a convenience, read member by member in memory, never extracted.

Mapping: document to `page`, episode to `chat`, entity to a summary `page` (`person` for a
person), fact to a `claim` plus a `link` record, memory to `claim`, memory block to `page`, raw
`Entity` and `Triplet` nodes like their typed twins; other raw nodes are skipped and counted.
`permissions.json` (user emails and password hashes) is never opened. Content hashes, checksums,
confidence scores, evidence confidences, embeddings and ranking weights never land.

Not confirmed against a real Cognee export (fixtures are hand-written from the source above): the
raw node `Entity.is_a` shape and which node types a real `nodes.jsonl` holds. Pure: no vault, no
network, no lock, no thread. Never raises on content; a bad unit is skipped and counted.
"""

from __future__ import annotations

import zipfile
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

from keepfold import memrec

TOOL = "cogx"
ADAPTER_VERSION = "1"
MANIFEST, PERMISSIONS = "manifest.json", "permissions.json"
# typed record files in Cognee's own read order: entities come before the facts that name them
_FILES = (
    ("documents.jsonl", "document"),
    ("episodes.jsonl", "episode"),
    ("entities.jsonl", "entity"),
    ("facts.jsonl", "fact"),
    ("memories.jsonl", "memory"),
    ("memory_blocks.jsonl", "memory_block"),
    ("nodes.jsonl", "raw_node"),
)
_NAMES = frozenset({MANIFEST, PERMISSIONS} | {f for f, _ in _FILES})
_BAD_ARCHIVE = (
    zipfile.BadZipFile,
    zlib.error,
    EOFError,
    NotImplementedError,
    RuntimeError,
    ValueError,
    OSError,
)
MAX_ENTRIES = 10_000  # zip members
MAX_NAMES = 100_000  # entity names kept to word a fact
_PERSON = frozenset({"person", "human", "user", "people"})
# Cognee ranking numbers: derived, never kept
_DROP = frozenset({"topological_rank", "importance_weight", "feedback_weight"})
_HINT = {
    "preference": "preference",
    "decision": "decision",
    "procedure": "procedure",
    "commitment": "goal",
}
Opener = Callable[[str], IO[bytes] | None]


def _strs(x: Any) -> list[str]:
    return [t for i in x if (t := memrec.scalar(i))] if isinstance(x, list) else []


def _scalars(src: Any, prefix: str, out: dict[str, Any], rep: memrec.Report) -> None:
    """Scalar entries of a metadata or attributes map as `prefix.key`; nested values drop."""
    for k, v in src.items() if isinstance(src, dict) else ():
        name = k.strip() if isinstance(k, str) else ""
        if name.lower() in memrec.FORBIDDEN:
            rep.forbidden[name.lower()] += 1
        elif (
            name
            and name.lower() not in _DROP
            and isinstance(v, str | int | float | bool)
            and len(out) < memrec.MAX_EXTRA
        ):
            out[f"{prefix}.{name}"] = v


def _when(d: dict[str, Any], key: str, val: Any, world: bool = False) -> None:
    if val is None or val == "":
        return
    d[key] = val
    if memrec._time(val) is not None and (world or "time_source" not in d):
        d["time_source"] = "world" if world else "created"


def _scope(o: dict[str, Any]) -> dict[str, str]:
    sc = o.get("scope")
    sc = sc if isinstance(sc, dict) else {}
    return {
        k: v
        for k, v in (
            ("user", memrec.scalar(sc.get("user_id"))),
            ("agent", memrec.scalar(sc.get("agent_id"))),
            ("session", memrec.scalar(sc.get("session_id")) or memrec.scalar(sc.get("run_id"))),
        )
        if v
    }


def _validity(d: dict[str, Any], o: dict[str, Any]) -> None:
    """valid_from and valid_to, the status they and a contradiction imply, and `invalidated_by`."""
    first = o.get("valid_from") if o.get("valid_from") is not None else o.get("valid_at")
    last = o.get("valid_to") if o.get("valid_to") is not None else o.get("invalid_at")
    _when(d, "valid_from", first, world=True)
    if last not in (None, ""):
        d["valid_to"] = last
    by = memrec.scalar(o.get("invalidated_by"))
    conf = o.get("confidence")
    contradicted = isinstance(conf, dict) and conf.get("outcome") == "contradicted"
    # shortcut: any validity end counts as past, even a future one; revisit on a real export
    if last not in (None, "") or by:
        d["status"] = "past"
    elif contradicted:
        d["status"] = "held"
    if by:
        d["links"] = [{"id": by, "rel": "invalidated_by"}]


def _header_extra(o: dict[str, Any], rep: memrec.Report) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    if memrec.scalar(o.get("external_system")) not in ("", "unknown"):
        extra["external_system"] = memrec.scalar(o.get("external_system"))
    og = o.get("origin")
    if isinstance(og, dict) and memrec.scalar(og.get("system")):
        extra["origin"] = f"{memrec.scalar(og.get('system'))}:{memrec.scalar(og.get('id'))}"
    _scalars(o.get("metadata"), "meta", extra, rep)
    return extra


def _header(o: dict[str, Any], rep: memrec.Report, *, default_origin: str = "ai") -> dict[str, Any]:
    """The fields every typed record shares (the COGX header), as an interchange dict."""
    memrec.count_forbidden(o, rep)
    d: dict[str, Any] = {
        "source_tool": TOOL,
        "source_id": memrec.scalar(o.get("external_id")),
        "origin": default_origin,
    }
    if isinstance(o.get("version"), int) and not isinstance(o.get("version"), bool):
        d["source_version"] = str(o["version"])
    d["scope"] = _scope(o)
    d["tags"] = _strs(o.get("tags"))
    _when(d, "source_time", o.get("created_at"))
    _validity(d, o)
    if any(
        isinstance(e, dict) and e.get("role") == "inferred"
        for e in (o["evidence"] if isinstance(o.get("evidence"), list) else [])
    ):
        d["inference"] = True
    if o.get("ai_involvement") == "none":
        d["origin"] = "human"
    d["kind_hint"] = _HINT.get(memrec.scalar(o.get("semantic_kind")), "other")
    d["extra"] = _header_extra(o, rep)
    return d


def _finish(d: dict[str, Any], tags: list[str]) -> dict[str, Any]:
    d["tags"] = d["tags"] + tags
    if any(t.lower() == "health" for t in d["tags"]):
        d["tier_hint"] = "private"
    return d


def _document(o: dict[str, Any], names: dict[str, str], rep: memrec.Report) -> Any:
    d = _header(o, rep, default_origin="unknown")
    if not isinstance(o.get("content"), str):
        return "no content"
    d.update(kind="page", text=o["content"], title=memrec.scalar(o.get("title")))
    if memrec.scalar(o.get("mime_type")):
        d["extra"]["mime_type"] = memrec.scalar(o.get("mime_type"))
    return [_finish(d, [])]


def _episode(o: dict[str, Any], names: dict[str, str], rep: memrec.Report) -> Any:
    d = _header(o, rep, default_origin="unknown")
    turns = [
        {"role": t.get("role"), "text": t.get("content"), "time": t.get("occurred_at")}
        for t in (o["turns"] if isinstance(o.get("turns"), list) else [])
        if isinstance(t, dict)
    ]
    d.update(kind="chat", title=memrec.scalar(o.get("title")), turns=turns)
    return [_finish(d, [])]


def _entity(o: dict[str, Any], names: dict[str, str], rep: memrec.Report) -> Any:
    d = _header(o, rep)
    name, eid = memrec.scalar(o.get("name")), memrec.scalar(o.get("external_id"))
    if eid and name and len(names) < MAX_NAMES:
        names[eid] = name[:200]
    desc = o.get("description")
    if not isinstance(desc, str) or not desc.strip():
        return "no description"
    etype = memrec.scalar(o.get("entity_type"))
    d.update(
        kind="person" if etype.lower() in _PERSON else "page",
        title=name,
        text=desc,
        kind_hint="summary",
    )
    if etype:
        d["category"] = etype
    _scalars(o.get("attributes"), "attr", d["extra"], rep)
    return [_finish(d, [f"alias:{a}" for a in _strs(o.get("aliases"))])]


def _fact(o: dict[str, Any], names: dict[str, str], rep: memrec.Report) -> Any:
    d = _header(o, rep)
    a, p, b = (
        memrec.scalar(o.get("subject_ref")),
        memrec.scalar(o.get("predicate")),
        memrec.scalar(o.get("object_ref")),
    )
    text = (
        o.get("fact_text")
        if isinstance(o.get("fact_text"), str) and o["fact_text"].strip()
        else f"{names.get(a, a)} {p} {names.get(b, b)}"
        if p and a and b
        else ""
    )
    if not text:
        return "no text"
    d.update(
        kind="playbook" if memrec.scalar(o.get("semantic_kind")) == "procedure" else "claim",
        text=text,
    )
    out = [_finish(d, [])]
    if a and b and p:  # the edge itself, for a writer that keeps relations
        out.append(
            {
                "kind": "link",
                "source_tool": TOOL,
                "source_id": f"{a}->{b}",
                "text": f"{names.get(a, a)} {p} {names.get(b, b)}",
                "origin": "ai",
                "links": [{"id": b, "rel": p}],
                "extra": {"fact": memrec.scalar(o.get("external_id"))},
            }
        )
    return out


def _memory(o: dict[str, Any], names: dict[str, str], rep: memrec.Report) -> Any:
    d = _header(o, rep)
    cats = _strs(o.get("categories"))
    d.update(
        kind="playbook" if memrec.scalar(o.get("semantic_kind")) == "procedure" else "claim",
        text=o["content"] if isinstance(o.get("content"), str) else "",
    )
    if cats:
        d["category"] = cats[0]
    return [_finish(d, cats)]


def _block(o: dict[str, Any], names: dict[str, str], rep: memrec.Report) -> Any:
    d = _header(o, rep)
    label = memrec.scalar(o.get("label"))
    d.update(
        kind="page",
        title=label,
        text=o["value"] if isinstance(o.get("value"), str) else "",
        kind_hint="profile" if label.lower() == "human" else "other",
    )
    if isinstance(o.get("limit"), int) and not isinstance(o.get("limit"), bool):
        d["extra"]["limit"] = o["limit"]
    return [_finish(d, [])]


def _raw_entity(d: dict[str, Any], props: dict[str, Any], nid: str, names: dict[str, str]) -> Any:
    """A raw `Entity` node: a summary page, or a person; the name is kept to word facts."""
    name, desc = memrec.scalar(props.get("name")), props.get("description")
    if nid and name and len(names) < MAX_NAMES:
        names[nid] = name[:200]
    if not isinstance(desc, str) or not desc.strip():
        return "no description"
    isa = props.get("is_a")
    etype = memrec.scalar(isa.get("name") if isinstance(isa, dict) else isa)
    d.update(
        kind="person" if etype.lower() in _PERSON else "page",
        title=name,
        text=desc,
        kind_hint="summary",
    )
    if etype:
        d["category"] = etype
    return [_finish(d, [])]


def _raw(o: dict[str, Any], names: dict[str, str], rep: memrec.Report) -> Any:
    props = (
        o["properties"]
        if o.get("kind") == "raw_node" and isinstance(o.get("properties"), dict)
        else o
    )
    memrec.count_forbidden(props, rep, skip_id=True)
    typ, nid = memrec.scalar(props.get("type")), memrec.scalar(props.get("id"))
    if typ == "DocumentChunk":
        return "chunk dropped"
    if typ not in ("Entity", "Triplet"):
        return "node type not mapped"
    d: dict[str, Any] = {
        "source_tool": TOOL,
        "source_id": nid,
        "origin": "ai",
        "tags": _strs(props.get("belongs_to_set")),
        "extra": {},
    }
    if isinstance(props.get("version"), int) and not isinstance(props.get("version"), bool):
        d["source_version"] = str(props["version"])
    _when(d, "source_time", props.get("created_at"))
    if typ == "Triplet":
        d.update(kind="claim", text=props.get("text") if isinstance(props.get("text"), str) else "")
        return [_finish(d, [])]
    return _raw_entity(d, props, nid, names)


_MAP = {
    "document": _document,
    "episode": _episode,
    "entity": _entity,
    "fact": _fact,
    "memory": _memory,
    "memory_block": _block,
    "raw_node": _raw,
}


def _manifest_info(op: Opener) -> dict[str, Any]:
    fh = op(MANIFEST)
    if fh is None:
        return {}
    try:
        with fh:
            raw = fh.read(memrec.MAX_MANIFEST + 1)
        obj = memrec.decode_json(raw) if len(raw) <= memrec.MAX_MANIFEST else None
    except (
        OSError,
        ValueError,
        RecursionError,
        EOFError,
        zlib.error,
        RuntimeError,
        zipfile.BadZipFile,
    ):
        return {}
    if not isinstance(obj, dict):
        return {}
    exp = obj.get("exported_at")
    return {
        "version": memrec.scalar(obj.get("cogx_version")),
        "exported_at": memrec._time(exp) if isinstance(exp, str | int | float) else None,
    }


def _newer_version(info: dict[str, Any]) -> bool:
    """True when the manifest's major version is above 0 (Cognee refuses a newer major too)."""
    try:
        return int(str(info.get("version", "0")).split(".")[0]) > 0
    except ValueError:
        return False  # an odd version string: read on, tolerantly


@dataclass
class _Walk:
    """The state of one pass over the typed files: item positions, entity names, bytes left."""

    rep: memrec.Report
    names: dict[str, str] = field(default_factory=dict)
    pos: int = 0
    left: int = field(default_factory=lambda: memrec.MAX_TOTAL)  # read at call time
    cut: bool = False

    def say(self, item: Any) -> tuple[int, Any]:
        """One item at the next position."""
        self.pos += 1
        return self.pos, item

    def file(self, fh: IO[bytes], fname: str, ftype: str) -> Iterator[tuple[int, Any]]:
        cut: list[bool] = []
        for n, raw in enumerate(memrec._file_lines(fh, memrec.MAX_LINE, self.left, cut), 1):
            yield from self.line(raw, n, fname, ftype)
        self.left -= fh.tell()  # every byte read, a swallowed long line's too
        self.cut = bool(cut)

    def line(self, raw: bytes | None, n: int, fname: str, ftype: str) -> Iterator[tuple[int, Any]]:
        if raw is None or len(raw) > memrec.MAX_LINE:
            yield self.say(f"{fname}: line too long")
            return
        raw = raw.removesuffix(b"\r")
        raw = raw.removeprefix(b"\xef\xbb\xbf") if n == 1 else raw
        if not raw.strip():
            self.rep.lines += 1
            self.rep.blank += 1
            return
        self.pos += 1
        for item in self.items(raw, fname, ftype):
            yield self.pos, item

    def items(self, raw: bytes, fname: str, ftype: str) -> list[Any]:
        """The items of one JSON line: the mapped records, or the reason it is skipped."""
        try:
            o = memrec.decode_json(raw)
        except UnicodeDecodeError:
            return [f"{fname}: not utf-8"]
        except ValueError, RecursionError:
            return [f"{fname}: bad json"]
        if not isinstance(o, dict):
            return [f"{fname}: not an object"]
        kind = o.get("kind", ftype) if ftype != "raw_node" else ftype
        if not isinstance(kind, str) or kind not in _MAP:
            self.rep.unknown_kinds[memrec._str(kind, 64)] += 1
            return ["unknown kind"]
        res = _MAP[kind](o, self.names, self.rep)
        return [f"{fname}: {res}"] if isinstance(res, str) else res


def _walk(
    op: Opener, pre: list[str], rep: memrec.Report, info: dict[str, Any]
) -> Iterator[tuple[int, Any]]:
    w = _Walk(rep)
    for why in pre:
        yield w.say(why)
    info.update(_manifest_info(op))
    if _newer_version(info):
        yield w.pos + 1, "newer cogx version"
        return
    for fname, ftype in _FILES:
        fh = op(fname)
        if fh is None:
            continue
        try:
            with fh:
                yield from w.file(fh, fname, ftype)
                if w.cut:
                    rep.truncated = True
                    return
        except _BAD_ARCHIVE:
            yield w.say(f"{fname}: unreadable")
    if (fh := op(PERMISSIONS)) is not None:
        fh.close()
        yield w.pos + 1, "permissions.json is never read"


def _dir_opener(d: Path) -> tuple[Opener, list[str]]:
    def op(name: str) -> IO[bytes] | None:
        f = d / name
        return f.open("rb") if f.is_file() and not f.is_symlink() else None

    return op, ["link not followed" for n in sorted(_NAMES) if (d / n).is_symlink()]


def _zip_opener(zf: zipfile.ZipFile) -> tuple[Opener, list[str]]:
    found: dict[str, zipfile.ZipInfo] = {}
    pre: list[str] = []
    for info in zf.infolist():
        parts = [x for x in info.filename.replace("\\", "/").split("/") if x]
        if info.filename.startswith(("/", "\\")) or ".." in parts or (parts and ":" in parts[0]):
            pre.append("unsafe path in archive")
        elif info.is_dir():
            continue
        elif (info.external_attr >> 16) & 0o170000 == 0o120000:
            pre.append("link in archive")
        elif len(parts) <= 2 and parts and parts[-1] in _NAMES:
            if parts[-1] in found:
                pre.append("duplicate member")
            else:
                found[parts[-1]] = info
    return (lambda name: zf.open(found[name]) if name in found else None), pre


def _items(p: Path, rep: memrec.Report, info: dict[str, Any]) -> Iterator[tuple[int, Any]]:
    if p.is_dir():
        op, pre = _dir_opener(p)
        yield from _walk(op, pre, rep, info)
        return
    if p.stat().st_size > memrec.MAX_TOTAL:
        rep.truncated = True
        return
    try:
        with zipfile.ZipFile(p) as zf:
            if len(zf.infolist()) > MAX_ENTRIES:
                rep.truncated = True
                return
            op, pre = _zip_opener(zf)
            yield from _walk(op, pre, rep, info)
    except _BAD_ARCHIVE:
        yield 1, "not a cogx archive"


def read(path: str | Path, report: memrec.Report | None = None) -> Iterator[memrec.Record]:
    """Records of one COGX archive (folder or zip). A missing path raises OSError; content
    never does."""
    rep = report if report is not None else memrec.Report()
    yield from memrec.from_items(_items(Path(path), rep, {}), rep)


def manifest(path: str | Path) -> dict[str, Any]:
    """Counts per record kind, with the archive's COGX version and export time."""
    rep, info = memrec.Report(), {}
    counts: dict[str, int] = {}
    for rec in memrec.from_items(_items(Path(path), rep, info), rep):
        counts[rec.kind] = counts.get(rec.kind, 0) + 1
    return memrec.Manifest(
        source_tool=TOOL,
        tool_version=memrec.scalar(info.get("version")),
        exported_at=info.get("exported_at"),
        adapter_version=ADAPTER_VERSION,
        counts=counts,
    ).to_dict()
