"""The chat page: its format constants, `build`, its id and the hash of its body.

`build` turns a `Chat` summary into a `Page`: an ordinary chat keeps the user's turns (and a few
answer sentences), a coding session a short summary. Every page line is redacted once more as a
whole, and a turn cannot fake a page line (`_ESCAPE`). `_hash` is what `Ctx`-free callers (the
safety net, the fact harvest) use to tell a page the import wrote from one the owner edited.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from keepfold import chats, origin, topics
from keepfold.catalog import slugify
from keepfold.chat_import.summary import Chat, _first, _line, _when
from keepfold.chat_import.transcripts import _key
from keepfold.events import local_day

if TYPE_CHECKING:
    from keepfold.chat_import.context import Ctx

# The memory tools `keepfold import --source <name>` reads (memrec.ADAPTERS and the planned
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
    "vscode-copilot": "VS Code Copilot",
    "cursor": "Cursor",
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
    """A chat page ready to write."""

    title: str
    day: str
    body: str
    text: str  # what the category check reads
    related: list = field(default_factory=list)


@dataclass
class _Header:
    """What both page shapes open with: the app, the first and last day, the journal link."""

    label: str
    day: str
    last: str
    up: str

    @property
    def when(self) -> str:
        """The fact header line: the day, or the span of days."""
        return f"When: {self.day}" + (f" to {self.last}" if self.last > self.day else "")


def _title(text: str) -> str:
    """`text` as a one-line page title: cut at a word, never mid-word, to TITLE_CHARS."""
    line = _line(text, 400)
    if len(line) <= TITLE_CHARS:
        return line
    return line[: TITLE_CHARS - 1].rsplit(" ", 1)[0].rstrip(" ,;:.-") + "…"


def _n(xs, word: str) -> str:
    return f"{len(xs)} {word}{'s' * (len(xs) != 1)}"


def _list(xs: list[str], cap: int, total: int | None = None) -> list[str]:
    """Up to `cap` bullet lines of `xs`, then "…and N more" for the `total` (default all)."""
    total = len(xs) if total is None else total
    return [f"- {x}" for x in xs[:cap]] + ([f"- …and {total - cap} more"] if total > cap else [])


def _rel(p: str, base: str) -> str | None:
    """`p` relative to the session's folder; None for a path outside it."""
    p = p.replace("\\", "/")
    if base and p.casefold().startswith(base.casefold() + "/"):
        p = p[len(base) + 1 :]
    return None if _ABS.match(p) or p.startswith("..") else p


def _escaped(text: str) -> str:
    """`text` with a backslash before any start of line that would pass for a page line."""
    return _ESCAPE.sub(lambda m: chr(92), text)


def build(source: str, path: Path, c: Chat, ctx: Ctx) -> Page:
    """The chat page for `c` (which has at least one user turn)."""
    label = LABELS[source]
    t0 = _when(c.first) or datetime.fromtimestamp(path.stat().st_mtime, UTC)
    day = local_day(t0)
    month = day[:8] + "01"
    up = f"[[{month}]] · " if ctx.vault.path_for("journal", month).is_file() else "· "
    header = _Header(label, day, local_day(_when(c.last) or t0), up)
    if not c.coding:
        return _talk_page(c, header)
    return _coding_page(source, path, c, ctx, header)


def _talk_page(c: Chat, h: _Header) -> Page:
    """An ordinary chat: the user's kept turns, then the answers kept under their own heading."""
    kept = c.kept
    # the first turn's first line; if it holds no text (a link), the first later turn that does
    title = (
        _title(c.head)
        or next((t for _, x in kept if (t := _title(_first(x)))), "")
        or f"{h.label} chat {h.day}"
    )
    timeline = f"Timeline: {h.up}Source: {h.label} · Date: {h.day} · {MINE}"
    out = [
        f"# {title}",
        "",
        timeline + (AI_LABEL if c.answers else ""),
        "",
        h.when,
        f"Who: me and {h.label}",
        "",
    ]
    if len(kept) < c.n or c.late:
        more = f", then what I said about myself in {c.late} later ones" if c.late else ""
        out += [f"The first {len(kept) - c.late} of my {c.n} turns{more}.", ""]
    for ts, t in kept:
        if w := _when(ts):
            out.append(f"### {w.astimezone():%Y-%m-%d %H:%M}")
        out += [f"**Me:** {_escaped(t)}", ""]
    if c.answers:  # the heading ends the last turn for every reader of "My turns only"
        out += [origin.AI_HEAD, "", *(origin.AI_LINE + _escaped(x) for _, x in c.answers)]
    text = "\n".join([title, *(t for _, t in kept), *(x for _, x in c.answers)])
    return Page(title, h.day, _body(out), text)


def _project_name(source: str, path: Path, base: str) -> str:
    """The project a coding session ran in: the last folder of its working directory (a
    worktree's own folder never), else (a Gemini CLI session with no recorded folder) the folder
    of the project in ~/.gemini/tmp."""
    return (
        base.split("/.claude/worktrees/")[0].rsplit("/", 1)[-1]
        or (path.parent.parent if source == "gemini-cli" else path.parent).name
    )


def _coding_page(source: str, path: Path, c: Chat, ctx: Ctx, h: _Header) -> Page:
    """A coding session: project, dates, the user's requests, files touched and commit subjects;
    never code, diffs or tool output."""
    base = c.cwd.replace("\\", "/").rstrip("/")
    name = _project_name(source, path, base)
    title = _title(f"{name}: {c.head}" if c.head else f"Coding in {name}")
    files = [f"`{r.replace('`', '')}`" for r in (_rel(p, base) for p in c.files) if r]
    done = list(c.commits)
    pid = ctx.project(name)
    named = f"[[{pid}|{topics.alias(name)}]]" if pid else _line(name)
    span = f"on {h.day}" if h.last <= h.day else f"from {h.day} to {h.last}"
    out = [
        f"# {title}",
        "",
        f"Timeline: {h.up}Source: {h.label} · Date: {h.day}",
        "",
        h.when,
        f"Who: me and {h.label}",
        f"Where: {named}",
        "",
        f"Coding session in {named} {span}: {c.n_asked} request{'s' * (c.n_asked != 1)}, "
        f"{_n(files, 'file')} changed, {_n(done, 'commit')}.",
        "",
        "## What I asked",
        *_list(c.asked, REQUESTS, c.n_asked),
    ]
    if c.own:  # what I said about myself, for the safety net and the fact harvest
        out += ["", "## In my words"]
        for _, t in c.own:
            out += ["", f"**Me:** {t}"]
    if files:
        out += ["", "## Files touched", *_list(files, FILES)]
    if done:
        out += ["", "## Commits", *_list(done, COMMITS)]
    text = "\n".join([title, *c.asked, *done, *(t for _, t in c.own)])
    return Page(title, h.day, _body(out), text, [f"[[{pid}]]"] if pid else [])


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
    """The hash of a page body (`_core`): equal while the owner has not edited the page."""
    return hashlib.sha256(_core(body).encode("utf-8")).hexdigest()[:16]
