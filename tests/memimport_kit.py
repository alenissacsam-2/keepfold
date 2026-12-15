"""Shared helpers for the memory-import adapter property suite (R81 T21)."""

from __future__ import annotations

import copy
import importlib
import json
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any

from hypothesis import strategies as st

FIXTURES = Path(__file__).parent / "fixtures" / "memimport"


def adapter(name: str) -> ModuleType:
    return importlib.import_module(f"keepfold.mem_{name}")


def fixtures(name: str) -> list[Path]:
    """Input fixtures of one adapter: files and folders, not goldens or READMEs."""
    d = FIXTURES / name
    return sorted(
        p
        for p in d.iterdir()
        if not p.name.endswith(".records.jsonl") and p.name.lower() != "readme.md"
    )


def parse(path: Path) -> Any:
    """A fixture as JSON, as a list of JSON lines, or as text; None for a folder."""
    if path.is_dir():
        return None
    try:
        raw = path.read_text("utf-8")
    except UnicodeDecodeError:  # a binary fixture (a SQLite file)
        return None
    try:
        return json.loads(raw)
    except ValueError:
        pass
    try:
        return [json.loads(ln) for ln in raw.splitlines() if ln.strip()]
    except ValueError:
        return raw


def dump(obj: Any, as_lines: bool) -> bytes:
    # json.dumps escapes lone surrogates (ensure_ascii), so the bytes stay valid UTF-8
    s = "\n".join(json.dumps(o) for o in obj) if as_lines else json.dumps(obj)
    return s.encode("utf-8")


ODD = st.sampled_from(["\ud800", "\x00", "‮‏", "x" * 5000, "", " ", "\n", "\U0001f4a5", "﻿"])
WRONG = st.one_of(
    st.integers(),
    st.floats(allow_nan=False, allow_infinity=False),
    st.booleans(),
    st.none(),
    ODD,
    st.lists(st.integers(), max_size=2),
    st.dictionaries(st.text(max_size=3), st.integers(), max_size=2),
)


def _paths(obj: Any, prefix: tuple = ()) -> list[tuple]:
    if isinstance(obj, dict):
        return [prefix] + [p for k, v in obj.items() for p in _paths(v, prefix + (k,))]
    if isinstance(obj, list):
        return [prefix] + [p for i, v in enumerate(obj) for p in _paths(v, prefix + (i,))]
    return [prefix]


def _get(obj: Any, path: tuple) -> Any:
    for k in path:
        obj = obj[k]
    return obj


def _nest(depth: int) -> Any:
    o: Any = 1
    for _ in range(depth):
        o = [o]
    return o


@st.composite
def mutated(draw: st.DrawFn, doc: Any) -> Any:
    """doc with 1-4 edits at random nodes: drop a key, swap in a wrong type or odd string,
    duplicate a list element (duplicate ids), or splice in deep nesting."""
    doc = copy.deepcopy(doc)
    for _ in range(draw(st.integers(1, 4))):
        paths = [p for p in _paths(doc) if p]  # not the root
        if not paths:
            return doc
        path = draw(st.sampled_from(paths))
        parent, key = _get(doc, path[:-1]), path[-1]
        op = draw(st.sampled_from(["drop", "wrong", "odd", "dup", "deep"]))
        if op == "drop":
            del parent[key]
        elif op == "dup" and isinstance(parent, list):
            parent.insert(key, copy.deepcopy(parent[key]))
        elif op == "deep":
            parent[key] = _nest(draw(st.sampled_from([50, 300])))
        elif op == "odd" and isinstance(_get(doc, path), str):
            parent[key] = _get(doc, path) + draw(ODD)
        else:
            parent[key] = draw(WRONG)
    return doc


def _byte_edits(raw: bytes) -> st.SearchStrategy[bytes]:
    """raw with 1 to 8 bytes overwritten at drawn positions."""

    def over(edits: list[tuple[int, int]]) -> bytes:
        out = bytearray(raw)
        for pos, val in edits:
            out[pos] = val
        return bytes(out)

    return st.lists(
        st.tuples(st.integers(0, len(raw) - 1), st.integers(0, 255)), min_size=1, max_size=8
    ).map(over)


def binary_bytes(raw: bytes) -> st.SearchStrategy[bytes]:
    """A binary fixture as it is, with a few bytes overwritten, cut short, or random bytes."""
    if not raw:
        return st.binary(max_size=200)
    return st.one_of(
        st.just(raw),
        _byte_edits(raw),
        st.integers(0, len(raw)).map(lambda n: raw[:n]),
        st.binary(max_size=200),
    )


def mutated_bytes(path: Path) -> st.SearchStrategy[bytes]:
    """Bytes of a mutated fixture (JSON, JSON lines, text or binary), or random bytes for a
    folder."""
    doc = parse(path)
    if doc is None and path.is_file():
        return binary_bytes(path.read_bytes())
    if isinstance(doc, str):
        return st.tuples(st.integers(0, len(doc)), st.text(max_size=40) | ODD).map(
            lambda t: (doc[: t[0]] + t[1] + doc[t[0] :]).encode("utf-8", "replace")
        )
    if doc is None:
        return st.binary(max_size=200)
    lines = isinstance(doc, list) and path.suffix == ".jsonl"
    return mutated(doc).map(lambda d: dump(d, lines))


# ---- cases: what one example puts on disk (a file with its own suffix, or a folder) ----


def _junk_line() -> st.SearchStrategy[bytes]:
    return st.sampled_from([b"", b"\n{not json", b"\n[1,2", b"\n\xff\xfe", b"\n{}", b"\nnull"])


def mutated_case(path: Path) -> st.SearchStrategy[tuple[str, Any]]:
    """("file", (suffix, bytes)) or ("dir", {name: bytes}); a folder's files are mutated
    one by one, line-wise, so the read path still parses mostly well-formed JSONL."""
    if path.is_dir():
        files = sorted(f for f in path.iterdir() if f.is_file())
        per = [
            st.one_of(
                st.just(f.read_bytes()),
                st.tuples(mutated_bytes(f), _junk_line()).map(lambda t: t[0] + t[1]),
            )
            for f in files
        ]
        return st.tuples(*per).map(
            lambda bs: ("dir", {f.name: b for f, b in zip(files, bs, strict=True)})
        )
    return mutated_bytes(path).map(lambda b: ("file", (path.suffix, b)))


@contextmanager
def materialize(case: tuple[str, Any]) -> Iterator[Path]:
    """The case written fresh to a temp file (keeping its suffix) or folder; yields its path."""
    kind, payload = case
    with tempfile.TemporaryDirectory(prefix="memprop-") as d:
        if kind == "file":
            p = Path(d) / f"in{payload[0]}"
            p.write_bytes(payload[1])
        else:
            p = Path(d) / "dump"
            p.mkdir()
            for name, b in payload.items():
                (p / name).write_bytes(b)
        yield p
