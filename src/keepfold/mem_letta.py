"""Letta import adapter (R81 T11, research §4): an Agent File (`.af`, JSON) or a MemFS memory
repository (a folder of Markdown files) to interchange `Record`s.

Pure: no vault, no network, no lock, no thread, no subprocess, no write. Never raises on content
(a missing path raises OSError); a bad unit is skipped and counted. Everything read is untrusted.

Agent File (confirmed against the sample `agents/@letta-ai/evie/evie.af` in letta-ai/agent-file):
top-level `agents[]`, `blocks[]` (`id`, `label`, `value`, `description`, `limit`, `read_only`),
`agents[].block_ids` and `agents[].memory_blocks`, `agents[].messages[]` (`role`, `content` as text
or a list of `{type: "text", text}` parts, `created_at`, `group_id`), `created_at`.
- A block labelled `human` (or starting with `human` or `user`) is about the user: one `claim`
  per non-empty line, hint `profile`, origin `ai` (an agent wrote it).
- The agent's own blocks (label with `persona`, `guardrail` or `rules`) never become a fact about
  the user: each lands as one held `page` (a guess waiting for review), never a claim.
- Every other block, `about_me` included (in the sample it describes the agent's community, not
  the user), is one `page` titled `Letta block: <label>`; description goes to `note`, `limit` and
  `read_only` to `extra`.
- Messages: one `chat` per agent with its `user` and `assistant` text turns; system and tool
  messages, empty text and group runs (`group_id` set) are left out.
- Never read: `tools` (source code), `mcp_servers`, `secrets`, `tool_exec_environment_variables`,
  `llm_config`, `system`. Forbidden keys found on agents, blocks, messages and tools are counted.
- Not supported (not in the sample, shape unconfirmed): `skills[]`, `files[]`, `sources[]`
  entries and archival passages (the format has none).

MemFS (letta-ai/letta-code `memory-format.ts` and `memory.ts`; only the frontmatter keys `label`
and `description` are confirmed): every `.md` file is read, the folder name `.git` is not.
`skills/*.md` become `playbook`s; any other file goes through the block rules above, with its
`label` (else its file name) as the label. A file in a folder that holds a `MEMORY.md` links to it.
Links, non-Markdown files and anything past the caps are skipped and never followed.
The path of the layout (`system/` or top level) is not verified and does not matter here.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any

from keepfold import memrec

TOOL = "letta"
ADAPTER_VERSION = "1"
MAX_TEXT = 200_000  # one page; the writer's PAGE_CHARS is the same
MAX_FILES = 5000
MAX_DEPTH = 8
MAX_LINES = 1000  # claim lines of one block
_OWN = ("persona", "guardrail", "rules")
Items = list[tuple[int, dict[str, Any] | str]]


def _no_constant(name: str) -> Any:
    raise ValueError(name)  # NaN and Infinity are not JSON


def _s(x: Any) -> str:
    if isinstance(x, int) and not isinstance(x, bool):
        return str(x)
    return x.strip() if isinstance(x, str) else ""


def _count(obj: Any, rep: memrec.Report, *, skip_id: bool = True) -> None:
    for k in obj if isinstance(obj, dict) else ():
        name = k.strip().lower() if isinstance(k, str) else ""
        if name in memrec.FORBIDDEN and not (skip_id and name == "id"):
            rep.forbidden[name] += 1


def _kind(label: str) -> str:
    low = label.lower()
    if low.startswith(("human", "user")):
        return "user"
    return "own" if any(w in low for w in _OWN) else "other"


def _lines(value: str) -> list[str]:
    out = [ln.strip().lstrip("-*•").strip() for ln in value.splitlines()]
    return [ln for ln in out if ln][:MAX_LINES]


def _block(
    label: str,
    value: Any,
    sid: str,
    base: dict[str, Any],
    pos: int,
    items: Items,
    *,
    desc: Any = None,
    extra: dict[str, Any] | None = None,
    links: list[dict[str, str]] | None = None,
) -> None:
    """One named text slot to its records, appended to `items`."""
    label = label or "unnamed"
    if not isinstance(value, str) or not value.strip():
        items.append((pos, "no text"))
        return
    base = dict(
        base, source_id=sid, category=label, origin="ai", **({"extra": extra} if extra else {})
    )
    note = _s(desc)
    if note:
        base["note"] = note
    kind = _kind(label)
    if kind == "user":
        lines = _lines(value)
        if not lines:
            items.append((pos, "no text"))
        for i, ln in enumerate(lines, 1):
            items.append(
                (
                    pos,
                    dict(
                        base,
                        kind="claim",
                        kind_hint="profile",
                        text=ln[:MAX_TEXT],
                        source_id=f"{sid}#{i}",
                    ),
                )
            )
        return
    rec = dict(
        base,
        kind="page",
        title=f"Letta block: {label}"[: memrec.MAX_FIELD],
        text=value[:MAX_TEXT],
        status="held" if kind == "own" else "live",
    )
    if len(value) > MAX_TEXT:
        rec["note"] = (rec.get("note", "") + " (text cut at 200000 characters)").strip()
    if links:
        rec["links"] = links
    items.append((pos, rec))


def _content(c: Any) -> str:
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(
            p["text"]
            for p in c
            if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str)
        )
    return ""


def _chat(
    agent: dict[str, Any], aid: str, scope: dict[str, str], pos: int, rep: memrec.Report
) -> tuple[int, dict[str, Any]] | None:
    msgs = agent.get("messages")
    if not isinstance(msgs, list):
        return None
    turns: list[dict[str, str]] = []
    for m in msgs:
        if not isinstance(m, dict):
            continue
        _count(m, rep)
        role = _s(m.get("role")).lower()
        text = _content(m.get("content"))
        if role in ("user", "assistant") and text.strip() and not m.get("group_id"):
            t = {"role": role, "text": text}
            if m.get("created_at") is not None:
                t["time"] = m["created_at"]
            turns.append(t)
    rec: dict[str, Any] = {
        "kind": "chat",
        "source_tool": TOOL,
        "source_id": aid,
        "scope": scope,
        "turns": turns,
        "origin": "human",
        "title": _s(agent.get("name")),
    }
    if turns and "time" in turns[0] and memrec._time(turns[0]["time"]) is not None:
        rec["source_time"], rec["time_source"] = turns[0]["time"], "created"
    return pos, rec


def _scan_af(obj: Any, rep: memrec.Report) -> tuple[Items, str | None]:
    if not isinstance(obj, dict) or not (
        isinstance(obj.get("agents"), list) or isinstance(obj.get("blocks"), list)
    ):
        return [(1, "unknown shape")], None
    exported = memrec._time(obj.get("created_at"))
    for t in obj.get("tools") if isinstance(obj.get("tools"), list) else ():
        _count(t, rep, skip_id=False)
    top = (
        [b for b in obj.get("blocks", []) if isinstance(b, dict)]
        if isinstance(obj.get("blocks"), list)
        else []
    )
    by_id = {i: b for b in top if (i := _s(b.get("id")))}
    items: Items = []
    seen: set[str] = set()
    pos = 0

    def emit(b: dict[str, Any], scope: dict[str, str]) -> None:
        nonlocal pos
        pos += 1
        _count(b, rep)
        bid = _s(b.get("id"))
        if bid and bid in seen:
            return
        if bid:
            seen.add(bid)
        extra = {
            k: b[k]
            for k in ("limit", "read_only")
            if isinstance(b.get(k), int | bool) and b.get(k) is not None
        }
        base: dict[str, Any] = {"source_tool": TOOL, "scope": scope}
        if memrec._time(b.get("created_at")) is not None:
            base["source_time"], base["time_source"] = b["created_at"], "created"
        _block(
            _s(b.get("label")),
            b.get("value"),
            bid or _s(b.get("label")),
            base,
            pos,
            items,
            desc=b.get("description"),
            extra={k: str(v) for k, v in extra.items()},
        )

    agents = obj.get("agents") if isinstance(obj.get("agents"), list) else []
    for n, a in enumerate(agents, 1):
        if not isinstance(a, dict):
            pos += 1
            items.append((pos, "not an object"))
            continue
        _count(a, rep)
        aid = _s(a.get("id")) or f"agent{n}"
        scope = {"agent": aid[: memrec.MAX_FIELD]}
        own = (
            [b for b in a.get("memory_blocks", []) if isinstance(b, dict)]
            if isinstance(a.get("memory_blocks"), list)
            else []
        )
        ids = a.get("block_ids") if isinstance(a.get("block_ids"), list) else []
        refs = [by_id[i] for i in (_s(x) for x in ids) if i in by_id]
        for b in own + refs:
            emit(b, scope)
        pos += 1
        if (c := _chat(a, aid, scope, pos, rep)) is not None:
            items.append(c)
    for b in top:
        if _s(b.get("id")) not in seen or not _s(b.get("id")):
            emit(b, {})
    return items, exported


def _walk(root: Path, rep: memrec.Report) -> tuple[Items, bool]:
    """MemFS folder to items. Sorted, bounded, never follows a link or leaves the root."""
    files: list[tuple[PurePosixPath, Path]] = []
    stack: list[tuple[Path, PurePosixPath, int]] = [(root, PurePosixPath(), 0)]
    while stack and len(files) < MAX_FILES:
        d, rel, depth = stack.pop()
        try:
            with os.scandir(d) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_symlink() or e.is_junction():
                    continue
                if e.is_dir(follow_symlinks=False):
                    if e.name != ".git" and depth < MAX_DEPTH:
                        stack.append((Path(e.path), rel / e.name, depth + 1))
                elif e.is_file(follow_symlinks=False) and e.name.lower().endswith(".md"):
                    files.append((rel / e.name, Path(e.path)))
            except OSError:
                continue
    files.sort(key=lambda f: f[0].as_posix())
    files = files[:MAX_FILES]
    indexes = {f[0].parent for f in files if f[0].name == "MEMORY.md"}
    items: Items = []
    total = 0
    for pos, (rel, p) in enumerate(files, 1):
        try:
            size = p.stat().st_size
            total += size
            if total > memrec.MAX_TOTAL:
                return items, True
            if size > MAX_TEXT * 4:
                items.append((pos, "too long"))
                continue
            raw = p.read_bytes()
        except OSError:
            items.append((pos, "unreadable"))
            continue
        try:
            text = raw.decode("utf-8").removeprefix("﻿")
        except UnicodeDecodeError:
            items.append((pos, "not utf-8"))
            continue
        meta, body = _frontmatter(text)
        sid = rel.as_posix()
        if rel.parts[0] == "skills":
            title = meta.get("label") or rel.stem
            items.append(
                (
                    pos,
                    {
                        "kind": "playbook",
                        "kind_hint": "procedure",
                        "origin": "ai",
                        "source_tool": TOOL,
                        "source_id": sid,
                        "title": title,
                        "text": body[:MAX_TEXT],
                        "note": meta.get("description", ""),
                    },
                )
                if body.strip()
                else (pos, "no text")
            )
            continue
        links = []
        if rel.name != "MEMORY.md" and rel.parent in indexes:
            links = [{"id": (rel.parent / "MEMORY.md").as_posix(), "rel": "parent"}]
        _block(
            meta.get("label") or rel.stem,
            body,
            sid,
            {"source_tool": TOOL},
            pos,
            items,
            desc=meta.get("description"),
            links=links,
        )
    return items, False


def _frontmatter(text: str) -> tuple[dict[str, str], str]:
    """`label` and `description` of a `---` block of plain `key: value` lines, and the body."""
    if not text.startswith("---"):
        return {}, text
    lines = text.split("\n")
    for end in range(1, min(len(lines), 50)):
        if lines[end].rstrip() == "---":
            meta = {}
            for ln in lines[1:end]:
                k, sep, v = ln.partition(":")
                if sep and k.strip() in ("label", "description"):
                    meta[k.strip()] = v.strip().strip("\"'")
            return meta, "\n".join(lines[end + 1 :])
    return {}, text


def _scan(path: str | Path, rep: memrec.Report) -> tuple[Items, str, str | None]:
    p = Path(path)
    if p.is_dir():
        items, cut = _walk(p, rep)
        rep.truncated = rep.truncated or cut
        return items, "memfs", None
    if p.stat().st_size > memrec.MAX_TOTAL:
        rep.truncated = True
        return [], "af", None
    try:
        obj = json.loads(
            p.read_bytes().removeprefix(b"\xef\xbb\xbf").decode("utf-8"),
            parse_constant=_no_constant,
        )
    except UnicodeDecodeError:
        return [(1, "not utf-8")], "af", None
    except ValueError, RecursionError:
        return [(1, "bad json")], "af", None
    items, exported = _scan_af(obj, rep)
    return items, "af", exported


def read(path: str | Path, report: memrec.Report | None = None) -> Iterator[memrec.Record]:
    """Records of one Agent File or MemFS folder. A missing path raises OSError."""
    rep = report if report is not None else memrec.Report()
    yield from memrec.from_items(_scan(path, rep)[0], rep)


def manifest(path: str | Path) -> dict[str, Any]:
    rep = memrec.Report()
    items, version, exported = _scan(path, rep)
    counts: dict[str, int] = {}
    for rec in memrec.from_items(items, rep):
        counts[rec.kind] = counts.get(rec.kind, 0) + 1
    return memrec.Manifest(
        source_tool=TOOL,
        tool_version=version,
        exported_at=exported,
        adapter_version=ADAPTER_VERSION,
        counts=counts,
    ).to_dict()
