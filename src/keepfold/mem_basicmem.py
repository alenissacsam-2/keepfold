"""Basic Memory import adapter.

Reads a folder of Basic Memory Markdown notes (or one note file) and yields interchange
`Record`s. The folder is the source of truth; the SQLite index is derived and never read. Format
facts come from the project's NOTE-FORMAT.md (AGPL-3.0: the format is read, no code is copied).

- a note is a `page` (title from frontmatter, else the first `# ` heading, else the file name;
  the body is kept whole, observations and relations included);
- an observation `- [category] text #tag (context)` is a `claim` with that category; `#tags`
  become tags, the `(context)` stays in the text; `- [ ]` and `- [x]` task boxes are not;
- a relation `- relation_type [[Target]]` (a bare `- [[Target]]` is `links_to`) is a `link`
  record and an entry in the page's `links`; a target that names a note in the folder (by title,
  file name or permalink) resolves to that note's source id, any other stays the target text.
  A `[[link]]` inside prose is not read as a relation (the page body keeps it).

Frontmatter is parsed by hand as flat `key: value` lines, `[a, b]` lists and `- item` lists:
nested maps are ignored and no YAML is ever loaded (shortcut: upgrade only if a real folder
needs nested keys). Dates: only `created` is read (`source_time`, `time_source` created); file
modified times are not used, they change on copy. Origin: Basic Memory does not mark AI-written
notes, so a note is `unknown` unless a `source`/`author`/`created_by`/`generator`/`agent` key
names an AI tool, then `ai`. Dotted folders (`.git`, `.obsidian`, `.basic-memory`) and non-`.md`
files are ignored. Symlinks, junctions, over-deep folders, over-large files and files past the
count and byte caps are skipped and counted. Pure: no vault, network, lock, thread or write.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from keepfold import memrec

TOOL = "basicmem"
ADAPTER_VERSION = "1"
MAX_DEPTH = 8
MAX_FILES = 20000
MAX_NOTE = 1024 * 1024
_FM_LINES = 200
_HINT = {
    "preference": "preference",
    "preferences": "preference",
    "decision": "decision",
    "goal": "goal",
    "goals": "goal",
}
_AI = re.compile(
    r"\b(claude|gpt|chatgpt|gemini|copilot|llm|assistant|openai|anthropic|ai)\b", re.IGNORECASE
)
_ORIGIN_KEYS = ("source", "author", "created_by", "generator", "agent")
_KEY = re.compile(r"^([A-Za-z0-9_.-]{1,64})\s*:\s*(.*)$")
_OBS = re.compile(r"^\s{0,8}[-*+]\s+\[([^\[\]\n]{1,64})\]\s+(\S.*)$")
_REL = re.compile(
    r"^\s{0,8}[-*+]\s+(?:([A-Za-z][\w -]{0,62}?)\s+)?"
    r"\[\[([^\[\]\n|]{1,256})(?:\|[^\]\n]*)?\]\](.*)$"
)
_TAG = re.compile(r"(?:^|\s)#(\w[\w/-]*)")
_FENCE = re.compile(r"^\s{0,3}(```|~~~)")
_HEADING = re.compile(r"^#\s+(\S.*)$")


class _Note:
    __slots__ = ("body", "fm", "title")

    def __init__(self, fm: dict[str, Any], body: str, stem: str) -> None:
        self.fm, self.body = fm, body
        heading = next(
            (m.group(1) for ln in body.split("\n", 50)[:50] if (m := _HEADING.match(ln))), ""
        )
        self.title = str(fm.get("title") or "").strip() or heading.strip() or stem


def _unquote(v: str) -> str:
    v = v.strip()
    return v[1:-1] if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'" else v


def _frontmatter_end(lines: list[str]) -> int:
    """The line of the closing `---` (or `...`) within the first lines, else 0."""
    return next(
        (i for i in range(1, min(len(lines), _FM_LINES)) if lines[i].strip() in ("---", "...")), 0
    )


def _frontmatter_value(v: str) -> list[str] | str:
    """`[a, b]` is a list, an empty value starts a `- item` list, anything else is text."""
    if v.startswith("[") and v.endswith("]"):
        return [_unquote(x) for x in v[1:-1].split(",") if x.strip()]
    return _unquote(v) if v else []


def _frontmatter_keys(lines: list[str]) -> dict[str, Any]:
    """The flat `key: value`, `key: [a, b]` and `key:` + `- item` lines; nested maps are ignored."""
    fm: dict[str, Any] = {}
    key = ""
    for ln in lines:
        if (m := _KEY.match(ln)) and not ln[:1].isspace():
            key = m.group(1).lower()
            fm[key] = _frontmatter_value(m.group(2).strip())
        elif key and isinstance(fm.get(key), list) and ln.strip().startswith("- "):
            fm[key].append(_unquote(ln.strip()[2:]))
        if len(fm) >= 100:
            break
    return fm


def _frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """(flat frontmatter, body). No closing `---` within the first lines: no frontmatter."""
    lines = text.split("\n")
    if lines[0].strip() != "---" or not (end := _frontmatter_end(lines)):
        return {}, text
    return _frontmatter_keys(lines[1:end]), "\n".join(lines[end + 1 :]).strip()


class _State:
    def __init__(self) -> None:
        self.total = self.files = 0
        self.cut = False


Found = tuple[str, Path | None, str]  # (relative path, file or None, skip reason)


def _admit(p: Path, rel: str, size: int, st: _State) -> Found | None:
    """Count one note against the file and byte caps; None once the byte cap is reached."""
    if st.files >= MAX_FILES:
        return rel, None, "too many files"
    if st.total + size > memrec.MAX_TOTAL:
        st.cut = True
        return None
    st.files += 1
    st.total += size
    return (rel, None, "file too large") if size > MAX_NOTE else (rel, p, "")


def _walk_dir(d: Path, rel: str, depth: int, st: _State) -> Iterator[Found]:
    try:
        entries = sorted(os.scandir(d), key=lambda e: e.name)
    except OSError:  # a folder you cannot open is skipped, not the whole import
        yield rel.rstrip("/") or d.name, None, "unreadable"
        return
    for e in entries:
        if not (e.name.startswith(".") or st.cut):
            yield from _walk_entry(e, f"{rel}{e.name}", depth, st)


def _walk_entry(e: os.DirEntry[str], r: str, depth: int, st: _State) -> Iterator[Found]:
    if e.is_symlink() or e.is_junction():
        yield r, None, "link"
    elif e.is_dir(follow_symlinks=False):
        if depth >= MAX_DEPTH:
            yield r, None, "too deep"
        else:
            yield from _walk_dir(Path(e.path), r + "/", depth + 1, st)
    elif (
        e.is_file(follow_symlinks=False)
        and e.name.lower().endswith(".md")
        and (x := _admit(Path(e.path), r, e.stat(follow_symlinks=False).st_size, st))
    ):
        yield x


def _walk(path: Path, st: _State) -> Iterator[Found]:
    """(relative path, file or None, skip reason), in sorted order, within the caps."""
    if path.is_dir():
        yield from _walk_dir(path, "", 0, st)
    elif x := _admit(path, path.name, path.stat().st_size, st):  # a missing path raises here
        yield x


def _load(p: Path) -> _Note | str:
    try:
        text = p.read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        return "not utf-8"
    except OSError:
        return "unreadable"
    fm, body = _frontmatter(text.removeprefix("﻿").replace("\r\n", "\n"))
    return _Note(fm, body, p.stem)


def _origin(fm: dict[str, Any]) -> str:
    return "ai" if any(_AI.search(memrec.stripped(fm.get(k))) for k in _ORIGIN_KEYS) else "unknown"


def _index(path: Path, st: _State) -> tuple[dict[str, str], dict[str, str]]:
    """Pass 1: source id per file, and lower-cased title, file name and permalink to source id."""
    ids: dict[str, str] = {}
    names: dict[str, str] = {}
    used: set[str] = set()
    for rel, p, _ in _walk(path, st):
        if p is None or isinstance(note := _load(p), str):
            continue
        perm = memrec.stripped(note.fm.get("permalink"))
        nid = perm if perm and perm not in used else rel[:-3]
        used.add(nid)
        ids[rel] = nid
        for k in (note.title, p.stem, perm):
            if k:
                names.setdefault(k.lower(), nid)
    return ids, names


def _items(path: Path, rep: memrec.Report) -> Iterator[tuple[int, Any]]:
    project = path.name if path.is_dir() else ""
    ids, names = _index(path, _State())
    st = _State()
    for n, (rel, p, why) in enumerate(_walk(path, st), 1):
        if p is None:
            yield n, why
        elif isinstance(note := _load(p), str):
            yield n, note
        elif not note.body.strip():
            yield n, "no text"
        else:
            yield from _note(rel, note, ids.get(rel, rel), n, names=names, project=project, rep=rep)
    rep.truncated = st.cut


def _page_tags(fm: dict[str, Any]) -> list[str]:
    raw = (
        fm["tags"]
        if isinstance(fm.get("tags"), list)
        else memrec.stripped(fm.get("tags")).split(",")
    )
    return [t.lstrip("#") for t in raw if t.strip()]


def _page_extra(fm: dict[str, Any], rel: str) -> dict[str, Any]:
    extra = {"type": memrec.stripped(fm.get("type")) or "note", "path": rel}
    if memrec.stripped(fm.get("permalink")):
        extra["permalink"] = memrec.stripped(fm["permalink"])
    for k, v in fm.items():
        if (
            k not in ("title", "tags", "type", "permalink", "created")
            and k not in memrec.FORBIDDEN
            and isinstance(v, str)
            and v
        ):
            extra[f"meta.{k}"] = v
    return extra


def _observation(
    m: re.Match[str], base: dict[str, Any], note: _Note, nid: str, n: int
) -> dict[str, Any]:
    """An observation line as a claim; `n` numbers it among the note's observations."""
    cat = m.group(1).strip()
    return dict(
        base,
        kind="claim",
        text=" ".join(_TAG.sub("", m.group(2)).split()),
        category=cat,
        tags=list(dict.fromkeys(_TAG.findall(m.group(2)))),
        source_id=f"{nid}#o{n}",
        title=note.title,
        kind_hint=_HINT.get(cat.lower(), "other"),
    )


def _body_lines(
    note: _Note, base: dict[str, Any], nid: str, names: dict[str, str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The observations and relations of a note body; fenced code is not read."""
    obs: list[dict[str, Any]] = []
    rels: list[dict[str, Any]] = []
    fenced = False
    for ln in note.body.split("\n"):
        if _FENCE.match(ln):
            fenced = not fenced
        elif fenced:
            continue
        elif (m := _OBS.match(ln)) and m.group(1).strip().lower() not in ("", "x"):
            obs.append(_observation(m, base, note, nid, len(obs) + 1))
        elif m := _REL.match(ln):
            kind = "_".join((m.group(1) or "links_to").lower().split())  # not `rel`: the note path
            tgt = m.group(2).strip()
            rels.append({"id": names.get(tgt.lower(), tgt), "rel": kind, "_t": tgt})
    return obs, rels


def _note(
    rel: str,
    note: _Note,
    nid: str,
    n: int,
    *,
    names: dict[str, str],
    project: str,
    rep: memrec.Report,
) -> Iterator[tuple[int, Any]]:
    fm = note.fm
    memrec.count_forbidden(fm, rep)
    base: dict[str, Any] = {
        "source_tool": TOOL,
        "origin": _origin(fm),
        "scope": {"project": project} if project else {},
    }
    if memrec._time(fm.get("created")) is not None:
        base["source_time"], base["time_source"] = fm["created"], "created"
    extra = _page_extra(fm, rel)
    obs, rels = _body_lines(note, base, nid, names)
    yield (
        n,
        dict(
            base,
            kind="page",
            text=note.body,
            title=note.title,
            tags=_page_tags(fm),
            source_id=nid,
            extra=extra,
            links=[{"id": r["id"], "rel": r["rel"]} for r in rels],
        ),
    )
    for r in obs:
        yield n, dict(r, extra={"type": extra["type"], "path": rel})
    for i, r in enumerate(rels, 1):
        yield (
            n,
            dict(
                base,
                kind="link",
                source_id=f"{nid}#r{i}",
                text=f"{note.title} {r['rel']} {r['_t']}",
                links=[{"id": r["id"], "rel": r["rel"]}],
            ),
        )


def read(path: str | Path, report: memrec.Report | None = None) -> Iterator[memrec.Record]:
    """Records of one Basic Memory folder or note. A missing path raises OSError; content never
    does."""
    rep = report if report is not None else memrec.Report()
    yield from memrec.from_items(_items(Path(path), rep), rep)


def manifest(path: str | Path) -> dict[str, Any]:
    """Counts per record kind of what `read` yields."""
    counts: dict[str, int] = {}
    for rec in read(path):
        counts[rec.kind] = counts.get(rec.kind, 0) + 1
    return memrec.Manifest(
        source_tool=TOOL, adapter_version=ADAPTER_VERSION, counts=counts
    ).to_dict()
