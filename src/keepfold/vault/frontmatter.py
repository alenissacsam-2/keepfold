"""Front matter: split a page into fence, YAML and body, load and dump the YAML, find a section."""

from __future__ import annotations

import io
import json
import re
import threading

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

from .errors import invalid
from .schema import HEADING_RE

__all__ = [
    "_yaml",
    "_split",
    "_newline",
    "_FLAT",
    "_flat_fm",
    "_LOADER",
    "_load",
    "_load_fm",
    "OWN_PARSE_ERRORS",
    "parse_error",
    "_dump_fm",
    "_to_yaml",
    "_section",
]


def _yaml() -> YAML:
    y = YAML(typ="rt")
    y.preserve_quotes = True
    y.width = 1_000_000  # never wrap
    return y


def _split(text: str) -> tuple[str, str, str, str] | None:
    """Split into (open fence, frontmatter, close fence, body), or None without frontmatter."""
    m = re.match(r"\ufeff?---[ \t]*(\r?\n)", text)  # an optional BOM stays in the open fence
    if not m:
        return None
    close = re.compile(r"^---[ \t]*(\r?\n|\Z)", re.MULTILINE).search(text, m.end())
    if not close:
        raise ValueError("frontmatter fence is not closed")
    return text[: m.end()], text[m.end() : close.start()], close.group(0), text[close.end() :]


def _newline(text: str) -> str:
    return "\r\n" if text.split("\n", 1)[0].endswith("\r") else "\n"


_FLAT = re.compile(r'([A-Za-z_][\w-]*): ("(?:[^"\\]|\\.)*"|-?(?:0|[1-9][0-9]*)|true|false)')


def _flat_fm(fm: str) -> CommentedMap | None:
    """Flat `key: "json string" | int | true | false` lines (generated pages, sites._fm) read
    without ruamel, which took ~5 ms a page (minutes for 20k site pages), to the values
    and types ruamel gives them; None for anything else."""
    out = CommentedMap()
    for line in fm.splitlines():
        m = _FLAT.fullmatch(line)
        if not m or m[1] in out:
            return None
        v = m[2]
        if v[0] == '"':
            try:
                out[m[1]] = DoubleQuotedScalarString(json.loads(v))
            except ValueError:  # an escape JSON lacks, such as \x41: ruamel reads it
                return None
        else:
            out[m[1]] = v == "true" if v in ("true", "false") else int(v)
    return out


# one loader per thread (a YAML is not thread-safe): building one per load (it scans ruamel's
# plug-in folder) was ~a quarter of a frontmatter's parse. Loads only; dumps build their own.
_LOADER = threading.local()


def _load(fm: str):
    y, _LOADER.y = getattr(_LOADER, "y", None) or _yaml(), None  # a load that raises drops it
    data = y.load(fm)
    y.doc_infos.clear()  # each load appends one; read only during that load
    _LOADER.y = y
    return data


def _load_fm(fm: str) -> CommentedMap:
    if (flat := _flat_fm(fm)) is not None:
        return flat
    data = _load(fm) if fm.strip() else CommentedMap()
    if data is None:
        return CommentedMap()
    if not isinstance(data, CommentedMap):
        raise ValueError("frontmatter is not a mapping")
    return data


OWN_PARSE_ERRORS = ("frontmatter fence is not closed", "frontmatter is not a mapping")


def parse_error(e: BaseException, skip: int = 1) -> str:
    """A parse error as its class and 1-based file line only, for logs and MCP errors: ruamel's
    text quotes the offending line, which may be private. `skip`: the lines before the YAML (a
    page's front matter starts after its `---` fence)."""
    mark = getattr(e, "problem_mark", None) or getattr(e, "context_mark", None)
    line = getattr(mark, "line", None)
    if str(e) in OWN_PARSE_ERRORS:  # _split/_load_fm's own words, which hold no note text
        return str(e)
    return type(e).__name__ + (f" at line {line + 1 + skip}" if line is not None else "")


def _dump_fm(data: CommentedMap, nl: str) -> str:
    buf = io.StringIO()
    _yaml().dump(data, buf)
    out = buf.getvalue()
    return out.replace("\n", nl) if nl != "\n" else out


def _to_yaml(value):
    """Plain Python values to the vault format: quoted strings, flow-style lists and maps."""
    if isinstance(value, str):
        return DoubleQuotedScalarString(value)
    if isinstance(value, (list, tuple)):
        seq = CommentedSeq(_to_yaml(v) for v in value)
        seq.fa.set_flow_style()
        return seq
    if isinstance(value, dict):
        m = CommentedMap((_to_yaml(k), _to_yaml(v)) for k, v in value.items())
        m.fa.set_flow_style()
        return m
    return value


def _section(lines: list[str], heading: str) -> tuple[int, int]:
    """Return [start, end) line indexes of the section under `heading` (text without #s)."""
    want = heading.lstrip("#").strip()
    for i, line in enumerate(lines):
        m = HEADING_RE.match(line.rstrip("\r\n"))
        if m and m.group(2) == want:
            level = len(m.group(1))
            for j in range(i + 1, len(lines)):
                n = HEADING_RE.match(lines[j].rstrip("\r\n"))
                if n and len(n.group(1)) <= level:
                    return i + 1, j
            return i + 1, len(lines)
    have = [m.group(2)[:40] for ln in lines if (m := HEADING_RE.match(ln.rstrip("\r\n")))]
    raise invalid(
        f"Heading '{want}' is not in the note; use an existing heading"
        + (f": {', '.join(repr(h) for h in have[:8])}." if have else ".")
        + " (target = the section heading; for check_item, text = the item.)"
    )
