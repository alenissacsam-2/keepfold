"""The chat page: its format constants, `build`, its id and the hash of its body."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from keepfold import (
    chats,
    origin,
    topics,
)
from keepfold.catalog import slugify
from keepfold.chat_import.summary import Chat, _line, _when
from keepfold.chat_import.transcripts import _key
from keepfold.events import local_day

if TYPE_CHECKING:
    from keepfold.chat_import.context import Ctx


# R81: the memory tools `keepfold import --source <name>` reads (memrec.ADAPTERS and the planned
# ones), so no adapter ever edits this file. They are not chat apps: topics.CHATS leaves them out.
MEMORY_TOOLS = {
    "supermemory": "Supermemory",
    "mem0": "Mem0",
    "zep": "Zep",
    "paste": "Pasted memory",
    "mempalace": "MemPalace",
    "cogx": "CogX",
    "letta": "Letta",
    "basicmem": "Basic Memory",
    "langmem": "LangMem",
    "memobase": "Memobase",
    "memos": "MemOS",
    "redis": "Redis",
    "agentcore": "AgentCore",
    "vertex": "Vertex Memory Bank",
    "foundry": "Azure Foundry",
}


LABELS = {
    "claude-code": "Claude Code",
    "claude-chat": "Claude",
    "chatgpt": "ChatGPT",
    "gemini": "Gemini",
    "perplexity": "Perplexity",
    chats.LIVE: "Claude",
    "codex": "Codex",
    "gemini-cli": "Gemini CLI",
    "copilot-cli": "Copilot CLI",
    "hermes": "Hermes",
    **MEMORY_TOOLS,
}


AGENTS = ("claude-code", "codex", "gemini-cli", "copilot-cli")  # coding agents' own sessions


MINE = "My turns only"  # on the Timeline line: harvest.user_turns ends a turn at `### `


AI_LABEL = " · AI answers"  # after MINE on a page that has the `### AI answers` block


REQUESTS, FILES, COMMITS, TITLE_CHARS = 12, 30, 20, 80


_ESCAPE = re.compile(r"^(?=#|Timeline: |Topics: |\*\*Me:\*\*)", re.MULTILINE)  # no fake page lines


_ABS = re.compile(r"^(?:/|~|[A-Za-z]:/)")


_ME = re.compile(r"^\*\*Me:\*\*(.*)$", re.MULTILINE)


_SOURCE = re.compile(r"Source: ([^·\r\n]+?)\s*(?:·|$)")


_DATE = re.compile(r"Date: (\d{4}-\d{2}-\d{2})")


@dataclass
class Page:
    title: str
    day: str
    body: str
    text: str  # what the category check reads
    related: list = field(default_factory=list)


def _n(xs, word: str) -> str:
    return f"{len(xs)} {word}{'s' * (len(xs) != 1)}"


def _list(xs: list[str], cap: int, total: int | None = None) -> list[str]:
    total = len(xs) if total is None else total
    return [f"- {x}" for x in xs[:cap]] + ([f"- …and {total - cap} more"] if total > cap else [])


def _rel(p: str, base: str) -> str | None:
    """`p` relative to the session's folder; None for a path outside it."""
    p = p.replace("\\", "/")
    if base and p.casefold().startswith(base.casefold() + "/"):
        p = p[len(base) + 1 :]
    return None if _ABS.match(p) or p.startswith("..") else p


def build(source: str, path: Path, c: Chat, ctx: Ctx) -> Page:
    """The chat page for `c` (which has at least one user turn)."""
    label = LABELS[source]
    t0 = _when(c.first) or datetime.fromtimestamp(path.stat().st_mtime, UTC)
    day = local_day(t0)
    month = day[:8] + "01"
    up = f"[[{month}]] · " if ctx.vault.path_for("journal", month).is_file() else "· "
    first, kept = c.head, c.kept
    last = local_day(_when(c.last) or t0)
    when = f"When: {day}" + (f" to {last}" if last > day else "")  # R3-6: the fact header
    if not c.coding:
        title = _line(first, TITLE_CHARS) or f"{label} chat {day}"
        out = [
            f"# {title}",
            "",
            f"Timeline: {up}Source: {label} · Date: {day} · {MINE}"
            + (AI_LABEL if c.answers else ""),
            "",
            when,
            f"Who: me and {label}",
            "",
        ]
        if len(kept) < c.n or c.late:
            more = f", then what I said about myself in {c.late} later ones" if c.late else ""
            out += [f"The first {len(kept) - c.late} of my {c.n} turns{more}.", ""]
        for ts, t in kept:
            if w := _when(ts):
                out.append(f"### {w.astimezone():%Y-%m-%d %H:%M}")
            out += [f"**Me:** {_ESCAPE.sub(lambda m: chr(92), t)}", ""]
        if c.answers:  # the heading ends the last turn for every reader of "My turns only"
            out += [
                origin.AI_HEAD,
                "",
                *(origin.AI_LINE + _ESCAPE.sub(lambda m: chr(92), x) for _, x in c.answers),
            ]
        return Page(
            title,
            day,
            _body(out),
            "\n".join([title, *(t for _, t in kept), *(x for _, x in c.answers)]),
        )
    base = c.cwd.replace("\\", "/").rstrip("/")
    # a Gemini CLI session with no recorded folder: its project's folder in ~/.gemini/tmp
    name = (
        base.split("/.claude/worktrees/")[0].rsplit("/", 1)[-1]
        or (path.parent.parent if source == "gemini-cli" else path.parent).name
    )
    title = _line(f"{name}: {first}" if first else f"Coding in {name}", TITLE_CHARS)
    asked = c.asked
    files = [f"`{r.replace('`', '')}`" for r in (_rel(p, base) for p in c.files) if r]
    done = list(c.commits)
    pid = ctx.project(name)
    named = f"[[{pid}|{topics.alias(name)}]]" if pid else _line(name)
    span = f"on {day}" if last <= day else f"from {day} to {last}"
    out = [
        f"# {title}",
        "",
        f"Timeline: {up}Source: {label} · Date: {day}",
        "",
        when,
        f"Who: me and {label}",
        f"Where: {named}",
        "",
        f"Coding session in {named} {span}: {c.n_asked} request{'s' * (c.n_asked != 1)}, "
        f"{_n(files, 'file')} changed, {_n(done, 'commit')}.",
        "",
        "## What I asked",
        *_list(asked, REQUESTS, c.n_asked),
    ]
    if c.own:  # D2 L4: what I said about myself, for the safety net and the fact harvest
        out += ["", "## In my words"]
        for _, t in c.own:
            out += ["", f"**Me:** {t}"]
    if files:
        out += ["", "## Files touched", *_list(files, FILES)]
    if done:
        out += ["", "## Commits", *_list(done, COMMITS)]
    return Page(
        title,
        day,
        _body(out),
        "\n".join([title, *asked, *done, *(t for _, t in c.own)]),
        [f"[[{pid}]]"] if pid else [],
    )


def _body(lines: list[str]) -> str:
    """The page body, redacted once more as a whole, ending in one newline."""
    return chats.redact("\n".join(lines)).rstrip("\n") + "\n"


def page_id(source: str, path: Path, page: Page) -> str:
    """Stable for a transcript: its first turn's day and title, and a hash of its id."""
    h = hashlib.sha1(_key(source, path).encode("utf-8")).hexdigest()[:6]
    slug = slugify(page.title)[:40].rstrip("-")
    return "-".join(x for x in ("chat", page.day, slug, h) if x)


def _core(body: str) -> str:
    """A page body as hashed: no `Topics:` line (topics.place adds it), LF line ends."""
    body = body.replace("\r\n", "\n")
    return topics._topics_line(body, None, "\n")


def _hash(body: str) -> str:
    return hashlib.sha256(_core(body).encode("utf-8")).hexdigest()[:16]
