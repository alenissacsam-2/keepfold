"""The memory interchange record and its tolerant reader.

An adapter reads one export from another memory tool and yields `Record`s; `memwrite`
lands them in a vault. This module is the frozen middle: the record, `time_source`, the
`manifest.json`, `read` and `ADAPTERS`. It opens no vault, no network and no lock.

Everything in a record is untrusted input. The reader never raises on a bad line: it skips the
line, counts it in the `Report` with its line number and goes on. It drops the Keepfold-stamped
fields (`id`, `ts`, `day`, `source`, `predicted_p`, `grader.client`) and the things a record may
never hold (embeddings, scores, ranking weights, credentials, tokens, tool code), at the top
level and inside `extra`, and counts them. Unknown top-level scalars go to `extra`.

`time_source` says what the record's dates mean: `world` (the source's own valid-from),
`created` (the tool's created time), `filed` (when the tool stored it) or `none`. The writer
stamps `(since DAY)` only for `world` and `created`, so the reader never guesses it: a record
with no `time_source` is `none`.

Unknown enum values fail safe: status becomes `held`, tier_hint `private`, the rest the
neutral default. All times are normalised to `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM:SSZ` (UTC).

For `memwrite`: `text` and `turns` are not the only untrusted text. `title`, `note`, `category`,
`tags`, `scope` values and `extra` values reach the vault too, so the writer's masking
(sources.scrub, idmask in ee) must cover every one of them.
"""

from __future__ import annotations

import json
import re
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, NamedTuple

SCHEMA = 1
KINDS = ("claim", "page", "chat", "playbook", "person", "link")
KIND_HINTS = (
    "profile",
    "preference",
    "goal",
    "decision",
    "procedure",
    "summary",
    "episode",
    "other",
)
STATUSES = ("live", "past", "deleted", "held")
ORIGINS = ("ai", "human", "unknown")
TIME_SOURCES = ("world", "created", "filed", "none")
TIERS = ("normal", "private")
SCOPE_KEYS = ("user", "agent", "session", "namespace", "org", "project")
# keys no record may carry: Keepfold stamps its own, and the rest never belongs in a vault
FORBIDDEN = frozenset(
    {
        "id",
        "ts",
        "day",
        "source",
        "predicted_p",
        "grader",
        "grader.client",
        "embedding",
        "embeddings",
        "vector",
        "vectors",
        "score",
        "scores",
        "weight",
        "weights",
        "rank",
        "ranking",
        "credential",
        "credentials",
        "token",
        "tokens",
        "api_key",
        "apikey",
        "password",
        "secret",
        "tool_code",
    }
)

# One adapter per name: `keepfold.mem_<name>` holds `read(path)` and `manifest(path)`.
# Add one line per adapter; a plain tuple so the writer and the team import can walk it.
ADAPTERS: tuple[str, ...] = (
    "mem0",
    "paste",
    "supermemory",
    "zep",
    "mempalace",
    "basicmem",
    "cogx",
    "letta",
    "langmem",
    "memobase",
    "memos",
    "redis",
)

MAX_LINE = 8 * 1024 * 1024  # one JSON line; a longer one is skipped, never held whole
MAX_TOTAL = (
    2 * 1024**3
)  # same as importers.MAX_STREAM; not imported (`memwrite` imports this module)
MAX_FIELD = 512  # a short string field: ids, titles, tags, scope values
MAX_EXTRA_VALUE = 200
MAX_EXTRA = 32
MAX_TAGS = 64
MAX_LINKS = 1000
MAX_SKIPS = 1000  # skipped lines listed with their number; the count itself is exact
MAX_MANIFEST = 1024 * 1024
RECORDS, MANIFEST = "records.jsonl", "manifest.json"

_BAD = re.compile("[\x00\ud800-\udfff]")  # NUL and lone surrogates (a vault file must encode)


class Turn(NamedTuple):
    """One turn of a chat."""

    role: str
    text: str
    time: str | None = None


class Link(NamedTuple):
    """A link to another record of the same source."""

    id: str  # source id of the other record
    rel: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class Record:
    """One memory, page, chat, playbook, person or link read from another tool."""

    v: int = SCHEMA
    kind: str
    source_tool: str = ""
    source_id: str = ""
    source_version: str = ""
    scope: dict[str, str] = field(default_factory=dict)
    text: str = ""
    title: str = ""
    turns: tuple[Turn, ...] = ()
    kind_hint: str = "other"
    category: str = ""
    tags: tuple[str, ...] = ()
    valid_from: str | None = None
    valid_to: str | None = None
    source_time: str | None = None
    expires: str | None = None
    time_source: str = "none"
    status: str = "live"
    supersedes: str = ""
    links: tuple[Link, ...] = ()
    origin: str = "unknown"
    inference: bool = False
    tier_hint: str = "normal"
    extra: dict[str, str] = field(default_factory=dict)
    note: str = ""


@dataclass(slots=True)
class Report:
    """What one read saw. `lines == blank + yielded + skipped` always; final after the generator
    is exhausted."""

    lines: int = 0
    blank: int = 0
    yielded: int = 0
    skipped: int = 0
    skips: list[tuple[int, str]] = field(default_factory=list)  # (line number, reason), capped
    reasons: Counter[str] = field(default_factory=Counter)
    unknown_kinds: Counter[str] = field(default_factory=Counter)
    forbidden: Counter[str] = field(default_factory=Counter)  # dropped keys, by name
    newer_v: int = 0  # records from a schema newer than SCHEMA (known fields still read)
    bad_times: int = 0  # time fields that did not parse (left empty)
    truncated: bool = False  # MAX_TOTAL reached; the rest of the file was not read

    def skip(self, n: int, reason: str) -> None:
        self.skipped += 1
        self.reasons[reason] += 1
        if len(self.skips) < MAX_SKIPS:
            self.skips.append((n, reason))


@dataclass(frozen=True, slots=True)
class Manifest:
    """What an export says about itself (`manifest.json`), plus the counts an adapter adds."""

    source_tool: str = ""
    tool_version: str = ""
    exported_at: str | None = None
    adapter_version: str = ""
    counts: dict[str, int] = field(default_factory=dict)
    v: int = SCHEMA

    def to_dict(self) -> dict[str, Any]:
        return {
            "v": self.v,
            "source_tool": self.source_tool,
            "tool_version": self.tool_version,
            "exported_at": self.exported_at,
            "adapter_version": self.adapter_version,
            "counts": dict(self.counts),
        }


# ---- field readers: each takes anything and returns a clean value, never raises ----


def _str(x: Any, cap: int = MAX_FIELD) -> str:
    if isinstance(x, int) and not isinstance(x, bool):
        x = str(x)
    return _BAD.sub("�", x).strip()[:cap] if isinstance(x, str) else ""


def _text(x: Any) -> str:
    return _BAD.sub("�", x) if isinstance(x, str) else ""


def _pick(x: Any, allowed: tuple[str, ...], default: str) -> str:
    s = x.strip().lower() if isinstance(x, str) else ""
    return s if s in allowed else default


def _time(x: Any) -> str | None:
    """A date, an ISO datetime or an epoch number (seconds, or milliseconds from 1e11) to
    `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM:SSZ`; None when it does not parse."""
    try:
        if isinstance(x, bool):
            return None
        if isinstance(x, int | float):
            d = datetime.fromtimestamp(x / 1000 if abs(x) >= 1e11 else x, UTC)
        elif isinstance(x, str):
            s = x.strip()
            if len(s) == 10:
                return date.fromisoformat(s).isoformat()
            d = datetime.fromisoformat(s)
            d = d.astimezone(UTC) if d.tzinfo else d.replace(tzinfo=UTC)
        else:
            return None
        return d.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except ValueError, OverflowError, OSError:
        return None


def _tags(x: Any) -> tuple[str, ...]:
    if not isinstance(x, list):
        return ()
    seen = dict.fromkeys(t for t in (_str(i, 128) for i in x[: MAX_TAGS * 4]) if t)
    return tuple(list(seen)[:MAX_TAGS])


def _scope(x: Any) -> dict[str, str]:
    if not isinstance(x, dict):
        return {}
    return {k: v for k in SCOPE_KEYS if (v := _str(x.get(k)))}


def _turns(x: Any, report: Report) -> tuple[Turn, ...]:
    out = []
    for t in x if isinstance(x, list) else ():
        if isinstance(t, dict) and (text := _text(t.get("text"))).strip():
            when = _time(t.get("time")) if t.get("time") is not None else None
            report.bad_times += t.get("time") is not None and when is None
            out.append(Turn(_str(t.get("role"), 32).lower() or "unknown", text, when))
    return tuple(out)


def _links(x: Any) -> tuple[Link, ...]:
    out = []
    for item in x[:MAX_LINKS] if isinstance(x, list) else ():
        rel = _str(item.get("rel"), 64) if isinstance(item, dict) else ""
        if i := _str(item.get("id") if isinstance(item, dict) else item):
            out.append(Link(i, rel))
    return tuple(out)


def _extra(obj: dict[str, Any], report: Report) -> dict[str, str]:
    """The `extra` map plus every unknown top-level scalar. Forbidden keys are counted and
    dropped, nested values are dropped, and the explicit `extra` wins over a top-level key."""
    out: dict[str, str] = {}
    given = obj.get("extra")
    top = [(k, v) for k, v in obj.items() if k not in _KNOWN]  # forbidden ones: see _record
    for inside, items in (
        (True, list(given.items()) if isinstance(given, dict) else []),
        (False, top),
    ):
        for k, v in items:
            name = _str(k, 64)
            if name.lower() in FORBIDDEN:
                report.forbidden[name.lower()] += inside
            elif name and isinstance(v, str | int | float | bool) and len(out) < MAX_EXTRA:
                out.setdefault(name, _str(str(v), MAX_EXTRA_VALUE))
    return out


_KNOWN = frozenset(f for f in Record.__dataclass_fields__ if f != "extra") | {"extra"}


def _read_kind(obj: dict[str, Any], report: Report) -> tuple[str | None, str]:
    """(the record kind, "") of one line, or (None, why it is skipped)."""
    kind = obj.get("kind")
    if not isinstance(kind, str) or not kind.strip():
        return None, "no kind"
    kind = kind.strip().lower()
    if kind not in KINDS:
        report.unknown_kinds[_str(kind, 64)] += 1
        return None, "unknown kind"
    return kind, ""


def _missing_body(kind: str, text: str, turns: tuple[Turn, ...], links: tuple[Link, ...]) -> str:
    """Why a record has nothing to keep (a chat needs turns, a link needs links), or ""."""
    if kind == "chat":
        return "" if turns else "no turns"
    if kind == "link":
        return "" if links else "no links"
    return "" if text.strip() else "no text"


def _times(obj: dict[str, Any], report: Report) -> dict[str, str | None]:
    """The four time fields normalised; each one that is set but does not parse is counted."""
    times = {f: obj.get(f) for f in ("valid_from", "valid_to", "source_time", "expires")}
    clean = {f: _time(t) if t is not None else None for f, t in times.items()}
    report.bad_times += sum(times[f] is not None and clean[f] is None for f in times)
    return clean


def _record(obj: dict[str, Any], report: Report) -> Record | str:
    """One decoded line to a Record, or the reason it is skipped."""
    count_forbidden(obj, report)
    v = obj.get("v", SCHEMA)
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        return "bad v"
    kind, why = _read_kind(obj, report)
    if kind is None:
        return why
    text, turns, links = (
        _text(obj.get("text")),
        _turns(obj.get("turns"), report),
        _links(obj.get("links")),
    )
    if why := _missing_body(kind, text, turns, links):
        return why
    clean = _times(obj, report)
    status = "live" if obj.get("status") is None else _pick(obj["status"], STATUSES, "held")
    report.newer_v += v > SCHEMA
    return Record(
        v=v,
        kind=kind,
        source_tool=_str(obj.get("source_tool")),
        source_id=_str(obj.get("source_id")),
        source_version=_str(obj.get("source_version")),
        scope=_scope(obj.get("scope")),
        text=text,
        title=_str(obj.get("title")),
        turns=turns,
        kind_hint=_pick(obj.get("kind_hint"), KIND_HINTS, "other"),
        category=_str(obj.get("category")),
        tags=_tags(obj.get("tags")),
        **clean,
        time_source=_pick(obj.get("time_source"), TIME_SOURCES, "none"),
        status=status,
        supersedes=_str(obj.get("supersedes")),
        links=links,
        origin=_pick(obj.get("origin"), ORIGINS, "unknown"),
        inference=obj.get("inference") is True,
        tier_hint="normal"
        if obj.get("tier_hint") is None
        else _pick(obj["tier_hint"], TIERS, "private"),
        extra=_extra(obj, report),
        note=_str(obj.get("note"), 1000),
    )


def no_constant(name: str) -> Any:
    """`parse_constant` hook for `json.loads`: NaN and Infinity are not JSON, so reject them."""
    raise ValueError(name)


def decode_json(raw: bytes) -> Any:
    """One JSON document from UTF-8 bytes, strict: raises on bad UTF-8, bad JSON, NaN, Infinity."""
    return json.loads(raw.decode("utf-8"), parse_constant=no_constant)


def stripped(x: Any) -> str:
    """A string field stripped; anything that is not a string gives ''."""
    return x.strip() if isinstance(x, str) else ""


def scalar(x: Any) -> str:
    """Like `stripped`, and an integer (not a bool) as its digits: a source id may be either."""
    if isinstance(x, int) and not isinstance(x, bool):
        return str(x)
    return stripped(x)


def short(x: Any, cap: int = MAX_FIELD) -> str:
    """`scalar`, cut to `cap` characters."""
    return scalar(x)[:cap]


def as_dict(x: Any) -> dict[str, Any]:
    """`x` when it is a dict, else an empty one."""
    return x if isinstance(x, dict) else {}


def count_forbidden(obj: dict[Any, Any], rep: Report, *, skip_id: bool = False) -> None:
    """Count (in `rep.forbidden`, by lowercase name) each key of `obj` a record may never hold.
    `skip_id` leaves `id` alone for a source whose own id field is read, not dropped."""
    for k in obj:
        name = k.strip().lower() if isinstance(k, str) else ""
        if name in FORBIDDEN and not (skip_id and name == "id"):
            rep.forbidden[name] += 1


_BLANK = object()  # a blank JSONL line, between `decode_lines` and `from_items_with_blanks`
_BOM = b"\xef\xbb\xbf"


def read_export_bytes(path: str | Path, rep: Report) -> bytes | None:
    """The bytes of a one-file export without a leading BOM; None (and `rep.truncated`) when the
    file is over `MAX_TOTAL`. A missing file raises OSError, as any open does."""
    p = Path(path)
    if p.stat().st_size > MAX_TOTAL:
        rep.truncated = True
        return None
    return p.read_bytes().removeprefix(_BOM)


def decode_lines(
    data: bytes, on_doc: Callable[[Any, int], list[tuple[int, Any]]]
) -> list[tuple[int, Any]]:
    """Items from JSON Lines for `from_items_with_blanks`: `on_doc(document, line number)` gives
    the items of each good line; a blank, over-long, non-UTF-8 or bad line becomes one item that
    keeps its line number."""
    lines = data.split(b"\n")
    if lines and not lines[-1]:
        lines.pop()
    out: list[tuple[int, Any]] = []
    for n, raw in enumerate(lines, 1):
        raw = raw.removesuffix(b"\r")
        if not raw.strip():
            out.append((n, _BLANK))
        elif len(raw) > MAX_LINE:
            out.append((n, "line too long"))
        else:
            out.extend(line_items(raw, n, on_doc))
    return out


def line_items(
    raw: bytes, n: int, on_doc: Callable[[Any, int], list[tuple[int, Any]]]
) -> list[tuple[int, Any]]:
    """The items of one JSON line: `on_doc(document, n)`, or one item that says why it is bad."""
    try:
        doc = decode_json(raw)
    except UnicodeDecodeError:
        return [(n, "not utf-8")]
    except ValueError, RecursionError:
        return [(n, "bad json")]
    return on_doc(doc, n)


def object_item(doc: Any, n: int) -> list[tuple[int, Any]]:
    """The `line_items` callback of a source whose lines are plain objects: the dict itself, or
    the reason a line holding any other JSON value is skipped."""
    return [(n, doc if isinstance(doc, dict) else "not an object")]


def from_items_with_blanks(items: list[tuple[int, Any]], rep: Report) -> Iterator[Record]:
    """`from_items`, plus the blank JSONL lines of `decode_lines`, which it has no word for."""
    kept = [(n, x) for n, x in items if x is not _BLANK]
    rep.lines += len(items) - len(kept)
    rep.blank += len(items) - len(kept)
    yield from from_items(kept, rep)


Items = list[tuple[int, dict[str, Any] | str]]  # (position in the source, a dict or a skip reason)


def time_key(x: Any) -> str | None:
    """A time as a string that sorts and compares right (a bare date is midnight), or None."""
    t = _time(x)
    return t if t is None or len(t) > 10 else t + "T00:00:00Z"


def time_field(x: Any) -> str | int | float | None:
    """A time field that is set (a string, a number), else None."""
    ok = isinstance(x, str | int | float) and not isinstance(x, bool)
    return x if ok and x != "" else None


def day_of(x: Any) -> str:
    """The `YYYY-MM-DD` of a time, or '' when it does not parse."""
    return (_time(x) or "")[:10]


def supersede_by_time(chains: Iterable[list[int]], out: Items) -> None:
    """Each chain lists the positions in `out` of records about the same thing. A newer record
    that begins (world time) when an older one ended gets `supersedes`: that older record's
    source id. One index per chain and a bisect, so 100k records stay linear."""
    for members in chains:
        if len(members) < 2:
            continue
        ends = sorted(
            (k, i)
            for i in members
            if (k := time_key(as_dict(out[i][1]).get("valid_to"))) is not None
        )
        keys = [k for k, _ in ends]
        for i in members:
            d = as_dict(out[i][1])
            at = _ended_before(i, d, keys, ends)
            if at is not None and (old := as_dict(out[at][1]).get("source_id")):
                d["supersedes"] = old


def _ended_before(
    i: int, d: dict[str, Any], keys: list[str], ends: list[tuple[str, int]]
) -> int | None:
    """The position of the record that ended last before record `i` began (not `i`), if any."""
    start = time_key(d.get("valid_from")) if d.get("time_source") == "world" else None
    at = bisect_right(keys, start) - 1 if start is not None else -1
    if at >= 0 and ends[at][1] == i:
        at -= 1
    return ends[at][1] if at >= 0 else None


def _line_result(raw: bytes | None, n: int, rep: Report, max_line: int) -> Record | str | None:
    """One JSONL line: its Record, the reason it is skipped, or None for a blank line."""
    if raw is not None:
        raw = raw.removesuffix(b"\r")
    if raw is None or len(raw) > max_line:
        return "line too long"
    if n == 1:
        raw = raw.removeprefix(_BOM)
    if not raw.strip():
        return None
    try:
        obj = decode_json(raw)
    except UnicodeDecodeError:
        return "not utf-8"
    except ValueError, RecursionError:  # a bad line, or nested past the parser's depth
        return "bad json"
    return _record(obj, rep) if isinstance(obj, dict) else "not an object"


def read_lines(
    lines: Iterable[bytes | None],
    report: Report | None = None,
    *,
    max_line: int = MAX_LINE,
    max_total: int = MAX_TOTAL,
) -> Iterator[Record]:
    """Records from JSONL lines (bytes, no newline; None stands for a line too long to hold).
    Never raises on content. Blank lines are counted, every other line is yielded or skipped."""
    rep = report if report is not None else Report()
    total = 0
    for n, raw in enumerate(lines, 1):
        total += len(raw or b"") + 1
        if total > max_total:
            rep.truncated = True
            return
        rep.lines += 1
        got = _line_result(raw, n, rep, max_line)
        if got is None:
            rep.blank += 1
        elif isinstance(got, str):
            rep.skip(n, got)
        else:
            rep.yielded += 1
            yield got


def from_items(
    items: Iterable[tuple[int, dict[str, Any] | str]], report: Report | None = None
) -> Iterator[Record]:
    """Records from an adapter's mapped items: (its position in the source, an interchange dict)
    or (position, the reason the adapter skips it, such as "forgotten"). Each item counts once,
    so `lines == blank + yielded + skipped` holds and the adapter's own skips reach the receipt
    with their source position. The dicts go through the same cleaning as a records.jsonl line."""
    rep = report if report is not None else Report()
    for n, item in items:
        rep.lines += 1
        rec = (
            item
            if isinstance(item, str)
            else _record(item, rep)
            if isinstance(item, dict)
            else "not an object"
        )
        if isinstance(rec, str):
            rep.skip(n, rec)
        else:
            rep.yielded += 1
            yield rec


def read_bytes(data: bytes, report: Report | None = None, **caps: int) -> Iterator[Record]:
    """Records from the whole content of a records.jsonl."""
    return read_lines(data.split(b"\n"), report, **caps)


def _file_lines(fh: Any, max_line: int, max_total: int, cut: list[bool]) -> Iterator[bytes | None]:
    """The lines of a file; a line over `max_line` is swallowed unheld and yields None. Every
    byte read counts, swallowed ones too: past `max_total` it stops and sets `cut`."""
    read = 0
    while b := fh.readline(max_line + 2):
        read += len(b)
        if len(b) == max_line + 2 and not b.endswith(b"\n"):  # too long: swallow the rest
            while b and not b.endswith(b"\n") and read <= max_total:
                b = fh.readline(1 << 20)
                read += len(b)
            if read <= max_total:
                yield None
        elif read <= max_total:
            yield b.removesuffix(b"\n")
        if read > max_total:
            cut.append(True)
            return


def read(path: str | Path, report: Report | None = None, **caps: int) -> Iterator[Record]:
    """Records from a records.jsonl, or from the folder that holds one. A line is read at most
    `max_line` bytes at a time, and reading stops at `max_total` bytes (`report.truncated`), so
    a hostile file never sits in memory whole nor keeps the reader busy. A missing file raises,
    as any open does."""
    p = Path(path)
    p = p / RECORDS if p.is_dir() else p
    rep, cut = report if report is not None else Report(), []
    with p.open("rb") as fh:
        yield from read_lines(
            _file_lines(fh, caps.get("max_line", MAX_LINE), caps.get("max_total", MAX_TOTAL), cut),
            rep,
            **caps,
        )
    rep.truncated = rep.truncated or bool(cut)


# ---- writing, and the manifest ----


_TEXT_FIELDS = (  # written when not empty
    "source_tool",
    "source_id",
    "source_version",
    "text",
    "title",
    "category",
    "supersedes",
    "note",
    "valid_from",
    "valid_to",
    "source_time",
    "expires",
)
_DEFAULTS = (
    ("kind_hint", "other"),
    ("status", "live"),
    ("origin", "unknown"),
    ("tier_hint", "normal"),
)


def _nested_fields(rec: Record) -> dict[str, Any]:
    """The collection fields of a record that are set, as plain JSON values."""
    d: dict[str, Any] = {}
    if rec.scope:
        d["scope"] = dict(rec.scope)
    if rec.turns:
        d["turns"] = [
            {"role": t.role, "text": t.text, **({"time": t.time} if t.time else {})}
            for t in rec.turns
        ]
    if rec.tags:
        d["tags"] = list(rec.tags)
    if rec.links:
        d["links"] = [{"id": i.id, "rel": i.rel} if i.rel else {"id": i.id} for i in rec.links]
    if rec.inference:
        d["inference"] = True
    if rec.extra:
        d["extra"] = dict(rec.extra)
    return d


def to_dict(rec: Record) -> dict[str, Any]:
    """The JSON shape of a record: only what is set, so `read` of it gives the record back."""
    d: dict[str, Any] = {"v": rec.v, "kind": rec.kind, "time_source": rec.time_source}
    for f in _TEXT_FIELDS:
        if getattr(rec, f):
            d[f] = getattr(rec, f)
    for f, default in _DEFAULTS:
        if getattr(rec, f) != default:
            d[f] = getattr(rec, f)
    return d | _nested_fields(rec)


def dumps(rec: Record) -> str:
    """One record as a compact JSON line."""
    return json.dumps(to_dict(rec), ensure_ascii=False, separators=(",", ":"))


def read_manifest(path: str | Path) -> Manifest:
    """A manifest.json (or the folder holding it), tolerant: a missing, huge or broken file
    gives an empty Manifest. Never raises."""
    p = Path(path)
    p = p / MANIFEST if p.is_dir() else p
    try:
        if p.stat().st_size > MAX_MANIFEST:
            return Manifest()
        obj = decode_json(p.read_bytes())
    except OSError, ValueError, RecursionError:
        return Manifest()
    if not isinstance(obj, dict):
        return Manifest()
    counts = obj.get("counts")
    return Manifest(
        source_tool=_str(obj.get("source_tool")),
        tool_version=_str(obj.get("tool_version")),
        exported_at=_time(obj.get("exported_at")),
        adapter_version=_str(obj.get("adapter_version")),
        counts={
            _str(k, 64): c
            for k, c in list(counts.items())[:MAX_EXTRA]
            if isinstance(counts, dict)
            and _str(k, 64)
            and isinstance(c, int)
            and not isinstance(c, bool)
            and c >= 0
        }
        if isinstance(counts, dict)
        else {},
    )
