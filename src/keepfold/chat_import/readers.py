"""Readers that turn a transcript's lines into a `Chat`.

`read` streams a transcript from the byte offset a previous pass reached and hands each JSON line
to the reader of its source: Claude Code's own format (also the claude.ai exports and the live
Chat-tab logs), Codex rollouts, Copilot CLI events. A Gemini CLI session and a VS Code Copilot
Chat one are replayed whole, since their records can rewrite earlier ones. Each reader skips any
record type it does not know, and keeps no tool input or output beyond the paths written and
the commit subjects.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
from collections.abc import Callable
from pathlib import Path

from keepfold import chats
from keepfold.chat_import import vscode
from keepfold.chat_import.summary import PATHS, SUBJECTS, Chat, _line
from keepfold.skill_use import NAME_RE, is_plumbing

MAX_LINE = 4 << 20  # a longer JSON line (a tool's output) is skipped unparsed
HEAD = 64 << 10  # the first line's first bytes, hashed: a change means a new file
CODING = {"Edit", "MultiEdit", "Write", "NotebookEdit", "Bash"}
AGENT_DEFAULT = "general-purpose"  # what an Agent call without a subagent_type runs
_COMMIT = re.compile(r"\bgit\b[^\n;&|]*?\bcommit\b")
_MSG = re.compile(
    r"""\s(?:-[a-zA-Z]*m|--message)(?:=|\s+)"""
    r"""(?:"((?:[^"\\]|\\.)*)"|'([^']*)'|([^\s;&|]+))"""
)
# Codex puts its own context in user-role messages: a whole message in one tag
# (<environment_context>, <user_instructions>, <turn_aborted>...) or AGENTS.md's text (openai/codex
# codex-rs/core/src/context/contextual_user_message.rs)
_CODEX_CONTEXT = re.compile(
    r"\A\s*(?:<([\w-]+)\b[^>]*>.*</\1>\s*\Z|# AGENTS\.md instructions\b)", re.DOTALL
)
_PATCH_FILE = re.compile(
    r"^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$", re.MULTILINE
)


def _lines(f):
    """(line, offset after it) of each line from f's position. A line over MAX_LINE comes back
    as b"" without being kept in memory; an unterminated last line only when it is whole JSON
    (else it is still being written and is read next time)."""
    off = f.tell()
    while b := f.readline(MAX_LINE):
        if b.endswith(b"\n"):
            off += len(b)
            yield b, off
        elif len(b) < MAX_LINE:  # the end of the file, no newline
            try:
                json.loads(b)
            except ValueError:
                return
            yield b, off + len(b)
            return
        else:
            off += len(b)
            while (b := f.readline(MAX_LINE)) and not b.endswith(b"\n"):
                off += len(b)
            off += len(b)
            yield b"", off


def _resume(prev: dict, head: str, size: int) -> tuple[Chat, int]:
    """The summary and byte offset to read on from: `prev`'s when its first line is unchanged and
    its offset is inside the file, else an empty summary from the start."""
    off = prev.get("offset")
    if (
        prev.get("head") == head
        and isinstance(off, int)
        and 0 < off <= size
        and isinstance(prev.get("chat"), dict)
    ):
        try:
            return Chat.load(prev["chat"]), off
        except TypeError, ValueError:
            pass
    return Chat(), 0


def read(
    path: Path,
    prev: dict | None = None,
    pace: Callable[[], None] = lambda: None,
    source: str = "claude-code",
) -> tuple[Chat, dict]:
    """Stream a transcript from where `prev` (its STATE record) stopped, on top of prev's
    summary; from the start when there is none, or the file shrank or its first line changed.
    Keeps the user's turns (sidechain, meta and compaction-summary lines dropped) and, from
    coding tool calls, the paths written and commit subjects; tool inputs and outputs never.
    Each line goes to `source`'s reader (_READERS; Claude Code's and the exports' format by
    default); a Gemini CLI session is replayed whole (_gemini). Returns the summary and the new
    record."""
    if source == "gemini-cli":
        return _gemini(path, pace), {}
    if source == "vscode-copilot":  # a session file is replayed whole, as Gemini CLI's is
        return vscode.read(path, pace), {}
    if "subagents" in path.parts:  # a sub-agent's own transcript: the parent's Agent call counts
        return Chat(), {}
    add = _READERS.get(source, _add)
    with path.open("rb") as f:
        head = hashlib.sha1(f.readline(HEAD)).hexdigest()[:16]
        c, off = _resume(prev or {}, head, os.fstat(f.fileno()).st_size)
        f.seek(off)
        for b, off in _lines(f):  # noqa: B007 (the last offset is the record's)
            pace()
            if b:
                try:
                    d = json.loads(b.decode("utf-8", "replace"))
                except ValueError:
                    continue
                add(c, d)
    return c, {"offset": off, "head": head, "chat": c.dump()}


# ---- Claude Code and the exports -----------------------------------------------------------------


def _user_words(d: dict) -> str:
    """The user's words on a `user` line, or "" for a tool result (it comes back as a user line:
    `toolUseResult`, never the user's words), a compaction summary or an interruption notice."""
    if d.get("isCompactSummary") or "toolUseResult" in d:
        return ""
    text = chats._text(d)
    return "" if text.startswith("[Request interrupted") else text


def _tool_calls(d: dict) -> list[dict]:
    """The tool calls in an assistant line's content blocks."""
    msg = d.get("message")
    content = msg.get("content") if isinstance(msg, dict) else None
    if not isinstance(content, list):
        return []
    return [
        b
        for b in content
        if isinstance(b, dict) and b.get("type") == "tool_use" and isinstance(b.get("name"), str)
    ]


def _add(c: Chat, d) -> None:
    """One Claude Code transcript line (also an export or live-log line)."""
    if not isinstance(d, dict) or d.get("isSidechain"):
        return
    kind, ts = d.get("type"), str(d.get("timestamp") or "")
    if not c.cwd and isinstance(d.get("cwd"), str):
        c.cwd = d["cwd"][:1000]
    if kind == "user" and (words := _user_words(d)):
        c.turn(ts, words)
    elif kind == "assistant" and (text := chats._text(d)):
        c.reply(ts, text)
    if kind in ("user", "assistant") and ts:
        c.last = ts
    if kind == "assistant":
        for block in _tool_calls(d):
            _note_call(c, block)


def _note_call(c: Chat, b: dict) -> None:
    """A tool call: a coding one goes to `_tool`, a skill, agent or MCP one to `Chat.use`."""
    if b["name"] in CODING:
        _tool(c, b)
    elif name := _used_name(b):
        c.use(name)


def _used_name(b: dict) -> str | None:
    """`skill:<name>`, `agent:<type>` or `mcp:<server>` for a Skill, Agent (Task before Claude
    Code renamed it) or MCP tool call, else None. Only that one name field of the input is
    read, never its text or arguments; plumbing (Keepfold's own tools, the app's) is None."""
    name, inp = b["name"], b.get("input") if isinstance(b.get("input"), dict) else {}
    if name == "Skill":
        used = f"skill:{inp.get('skill')}"
    elif name in ("Agent", "Task"):
        kind = inp.get("subagent_type")
        used = f"agent:{kind if isinstance(kind, str) and kind else AGENT_DEFAULT}"
    elif name.startswith("mcp__") and (server := name.split("__")[1:2]):
        used = f"mcp:{server[0]}"
    else:
        return None
    return used if NAME_RE.fullmatch(used) and not is_plumbing(used) else None


def _tool(c: Chat, b: dict) -> None:
    """A coding tool call: the file it wrote and the commit subjects of a shell command."""
    c.coding = True
    c.answers = []  # a coding session keeps no AI answers
    inp = b.get("input") if isinstance(b.get("input"), dict) else {}
    p = inp.get("file_path") or inp.get("notebook_path")
    # shortcut: past PATHS files (SUBJECTS commits) the count stops; raise them if pages say so
    if isinstance(p, str) and p and len(c.files) < PATHS:
        c.files.setdefault(p[:1000], None)
    if b.get("name") == "Bash" and isinstance(inp.get("command"), str):
        for s in commits(inp["command"]):
            if (s := _line(s)) and len(c.commits) < SUBJECTS:
                c.commits.setdefault(s, None)


def _edited(c: Chat, path) -> None:
    """A file a tool wrote, summarised as _tool does."""
    if isinstance(path, str) and path:
        _tool(c, {"name": "Edit", "input": {"file_path": path}})


def _ran(c: Chat, cmd) -> None:
    """A shell command a tool ran (a list is an argv), summarised as _tool does."""
    if isinstance(cmd, list):
        cmd = " ".join(x for x in cmd if isinstance(x, str))
    _tool(c, {"name": "Bash", "input": {"command": cmd if isinstance(cmd, str) else ""}})


def commits(cmd: str) -> list[str]:
    """The subject of each `git commit -m` in a shell command (a heredoc's first line too)."""
    out = []
    for m in _COMMIT.finditer(cmd):
        if not (g := _MSG.search(cmd, m.end())):
            continue
        text = g[1].replace('\\"', '"') if g[1] is not None else g[2] if g[2] is not None else g[3]
        if text.lstrip().startswith("$(cat"):
            text = text.split("\n", 1)[1] if "\n" in text else ""
        if first := next((ln.strip() for ln in text.splitlines() if ln.strip()), ""):
            out.append(first)
    return out


# ---- other coding agents' sessions ---------------------------------------------------------------
# Each reader takes one parsed record and skips a type it does not know. Formats as their
# open-source code defines them; fixtures are hand-written from it, never copied from a session.


def _codex_text(p: dict, block_type: str, *, drop_context: bool = False) -> str:
    """The text blocks of a Codex message payload that are `block_type`, joined; with
    `drop_context`, not the ones that hold Codex's own context (_CODEX_CONTEXT)."""
    return "\n".join(
        b["text"]
        for b in p["content"]
        if isinstance(b, dict)
        and b.get("type") == block_type
        and isinstance(b.get("text"), str)
        and not (drop_context and _CODEX_CONTEXT.match(b["text"]))
    ).strip()


def _codex_message(c: Chat, p: dict, ts: str) -> None:
    """A Codex user or assistant message: the user's turn, or the assistant's reply."""
    if ts:
        c.last = ts
    if not isinstance(p.get("content"), list):
        return
    if p["role"] == "user":
        if text := _codex_text(p, "input_text", drop_context=True):
            c.turn(ts, text)
    elif text := _codex_text(p, "output_text"):
        c.reply(ts, text)


def _codex_arguments(p: dict, call_type: str):
    """The arguments of a Codex tool call payload: a string, a dict, or None."""
    if call_type == "function_call":
        try:
            return json.loads(p.get("arguments") or "")
        except TypeError, ValueError:
            return None
    return p.get("action") if call_type == "local_shell_call" else p.get("input")


def _codex_call(c: Chat, p: dict, call_type: str) -> None:
    """A Codex tool call: the files an apply_patch wrote, or the shell command it ran."""
    args = _codex_arguments(p, call_type)
    patch = args if isinstance(args, str) else args.get("input") if isinstance(args, dict) else None
    if isinstance(patch, str) and "*** Begin Patch" in patch:
        for f in _PATCH_FILE.findall(patch):
            _edited(c, f.strip())
    elif isinstance(args, dict) and (cmd := args.get("command") or args.get("cmd")):
        _ran(c, cmd)


def _codex_meta(c: Chat, p: dict) -> None:
    """session_meta and turn_context: the folder, and whether this is a sub-agent's or an
    internal session."""
    src = p.get("source")
    c.sub = c.sub or isinstance(src, dict) and ("subagent" in src or "internal" in src)
    if not c.cwd and isinstance(p.get("cwd"), str):
        c.cwd = p["cwd"][:1000]


def _add_codex(c: Chat, d) -> None:
    """One Codex rollout line {timestamp, type, payload} (openai/codex codex-rs/history/src/
    rollout_payload.rs RolloutItemWire, codex-rs/protocol/src/models.rs ResponseItem): the cwd
    from session_meta and turn_context, the user's messages and the shell and apply_patch
    calls. A sub-agent's or internal session (session_meta source) is never a page."""
    p = d.get("payload") if isinstance(d, dict) else None
    if not isinstance(p, dict) or c.sub:
        return
    kind, ts = d.get("type"), str(d.get("timestamp") or "")
    if kind in ("session_meta", "turn_context"):
        _codex_meta(c, p)
    elif kind == "response_item":
        t = p.get("type")
        if t == "message" and p.get("role") in ("user", "assistant"):
            _codex_message(c, p, ts)
        elif t in ("function_call", "custom_tool_call", "local_shell_call"):
            _codex_call(c, p, t)


def _copilot_start(c: Chat, x: dict, ts: str) -> None:
    """session.start and session.resume: the folder the session runs in."""
    ctx = x.get("context")
    if not c.cwd and isinstance(ctx, dict) and isinstance(ctx.get("cwd"), str):
        c.cwd = ctx["cwd"][:1000]


def _copilot_user(c: Chat, x: dict, ts: str) -> None:
    """user.message: the user's turn, unless an agent wrote it."""
    if (
        isinstance(x.get("content"), str)
        and not x.get("agentAuthored")
        and not x.get("isAutopilotContinuation")
    ):
        c.turn(ts, x["content"])


def _copilot_assistant(c: Chat, x: dict, ts: str) -> None:
    """assistant.message: the reply, when it has text."""
    if isinstance(x.get("content"), str) and x["content"].strip():
        c.reply(ts, x["content"])


def _copilot_edits(c: Chat, x: dict, ts: str) -> None:
    """tool.execution_complete: the files the tool edited."""
    if isinstance(x.get("fileEdits"), list):
        for e in x["fileEdits"]:
            _edited(c, e.get("path") if isinstance(e, dict) else None)


def _copilot_shell(c: Chat, x: dict, ts: str) -> None:
    """tool.execution_start of a shell tool: the command it ran."""
    if isinstance(info := x.get("shellToolInfo"), dict):
        args = x.get("arguments")
        has_command = isinstance(args, dict) and isinstance(args.get("command"), str)
        _ran(c, args.get("command") if has_command else info.get("displayCommand"))


_COPILOT_EVENTS = {
    "session.start": _copilot_start,
    "session.resume": _copilot_start,
    "user.message": _copilot_user,
    "assistant.message": _copilot_assistant,
    "tool.execution_complete": _copilot_edits,
    "tool.execution_start": _copilot_shell,
}


def _add_copilot(c: Chat, d) -> None:
    """One Copilot CLI events.jsonl line {id, parentId, timestamp, type, data, agentId?,
    checkpoint?} (the session events of microsoft/copilot-sdk nodejs/src/generated/
    session-events.ts, https://github.com/microsoft/copilot-sdk): the cwd from session.start
    and session.resume, the user's messages, the files tools edited and the shell commands.
    A sub-agent's event, a replayed checkpoint and a message an agent wrote are skipped."""
    if (
        not isinstance(d, dict)
        or d.get("agentId")
        or d.get("checkpoint")
        or not isinstance(x := d.get("data"), dict)
    ):
        return
    kind, ts = d.get("type"), str(d.get("timestamp") or "")
    if isinstance(kind, str) and (handle := _COPILOT_EVENTS.get(kind)):
        handle(c, x, ts)
    if kind in ("user.message", "assistant.message") and ts:
        c.last = ts


_READERS = {"codex": _add_codex, "copilot-cli": _add_copilot}


# ---- Gemini CLI ----------------------------------------------------------------------------------


def _parts(x) -> str:
    """The text of a Gemini PartListUnion: a string, a part {text} or a list of them."""
    if isinstance(x, str):
        return x
    if isinstance(x, dict):
        return x["text"] if isinstance(x.get("text"), str) else ""
    return "\n".join(_parts(p) for p in x) if isinstance(x, list) else ""


class _GeminiSession:
    """A Gemini CLI session as its records leave it, as chatRecordingService.ts loads it: the
    messages by id, each [type, timestamp, user text, [(tool, args)]], and the metadata."""

    def __init__(self) -> None:
        self.msgs: dict[str, list] = {}
        self.meta: dict = {}

    def message(self, m) -> None:
        """A message record; one with the same id replaces it in place."""
        if not isinstance(m, dict) or not isinstance(m.get("id"), str):
            return
        kind = m.get("type")
        if kind == "user":
            text = _parts(m.get("displayContent") or m.get("content"))
        else:
            text = _parts(m.get("content")) if kind == "gemini" else ""
        calls = []
        if kind == "gemini" and isinstance(m.get("toolCalls"), list):
            calls = [
                (t.get("name"), t.get("args"))
                for t in m["toolCalls"]
                if isinstance(t, dict) and isinstance(t.get("args"), dict)
            ]
        self.msgs[m["id"]] = [kind, str(m.get("timestamp") or ""), text, calls]

    def record(self, r) -> None:
        """One line of a .jsonl session: a message, a `$rewindTo`, `$patch` or `$set` record, or
        metadata. Any other record is skipped."""
        if not isinstance(r, dict):
            return
        if isinstance(r.get("$rewindTo"), str):
            self._rewind(r["$rewindTo"])
        elif isinstance(p := r.get("$patch"), dict):
            self._patch(p)
        elif isinstance(r.get("$set"), dict):
            self._set(r["$set"])
        elif isinstance(r.get("id"), str):
            self.message(r)
        elif isinstance(r.get("sessionId"), str):
            self.meta.update(r)

    def _rewind(self, to: str) -> None:
        """Drop message `to` and the ones after it (all of them for an unknown id)."""
        ids = list(self.msgs)
        cut = ids.index(to) if to in ids else 0
        self.msgs = {i: self.msgs[i] for i in ids[:cut]}

    def _patch(self, p: dict) -> None:
        """`$patch`: new content for user messages, ids removed, and the order of some ids."""
        updates = p.get("updates") if isinstance(p.get("updates"), list) else []
        for u in [p, *updates]:
            m = self.msgs.get(u.get("id")) if isinstance(u, dict) else None
            if m and m[0] == "user" and u.get("content") is not None:
                m[2] = _parts(u["content"])
        for i in p.get("removeIds") if isinstance(p.get("removeIds"), list) else []:
            if isinstance(i, str):
                self.msgs.pop(i, None)
        if isinstance(p.get("orderIds"), list):
            last = [i for i in p["orderIds"] if isinstance(i, str) and i in self.msgs]
            rest = [i for i in self.msgs if i not in last]
            self.msgs = {i: self.msgs[i] for i in [*rest, *last]}

    def _set(self, state: dict) -> None:
        """`$set`: metadata, and (a legacy full state) a new `messages` list."""
        self.meta.update({k: v for k, v in state.items() if k != "messages"})
        if isinstance(state.get("messages"), list):
            self.msgs = {}
            for m in state["messages"]:
                self.message(m)

    def load_json(self, path: Path) -> None:
        """A legacy .json ConversationRecord; a broken file is an empty chat, as a broken
        transcript is."""
        try:
            data = json.loads(path.read_bytes().decode("utf-8", "replace"))
        except ValueError:
            return
        if isinstance(data, dict):
            self.meta.update({k: v for k, v in data.items() if k != "messages"})
            for m in data.get("messages") if isinstance(data.get("messages"), list) else []:
                self.message(m)

    def load_jsonl(self, path: Path, pace: Callable[[], None]) -> None:
        """A .jsonl session, record by record."""
        with path.open("rb") as f:
            for b, _ in _lines(f):
                pace()
                try:
                    self.record(json.loads(b.decode("utf-8", "replace")) if b else None)
                except ValueError:
                    continue


def _gemini_tools(c: Chat, calls: list) -> None:
    """The files and shell commands of a message's tool calls (names and parameters:
    packages/core/src/tools/definitions/base-declarations.ts)."""
    for name, args in calls:
        if name in ("write_file", "replace"):
            _edited(c, args.get("file_path"))
        elif name == "run_shell_command":
            _ran(c, args.get("command"))


def _gemini(path: Path, pace: Callable[[], None]) -> Chat:
    """A Gemini CLI session replayed whole, as chatRecordingService.ts loads it: a message
    record (one with the same id replaces it in place), `$rewindTo` (that message and the ones
    after it dropped; all of them for an unknown id), `$patch` (content, removeIds, orderIds),
    `$set` (a legacy full `messages` list), metadata; or a legacy .json ConversationRecord.
    Records can rewrite earlier ones, so nothing is carried between passes. A message keeps
    only its type, time, the user's text (displayContent, else content) and the tool calls."""
    session = _GeminiSession()
    if path.suffix == ".json":
        session.load_json(path)
    else:
        session.load_jsonl(path, pace)
    c = Chat()
    if session.meta.get("kind") == "subagent":
        return c
    # the project folder Gemini CLI records beside its chats (config/projectRegistry.ts)
    with contextlib.suppress(OSError, UnicodeError):
        c.cwd = (path.parent.parent / ".project_root").read_text(encoding="utf-8").strip()[:1000]
    for kind, ts, text, calls in session.msgs.values():
        if kind == "user" and text.strip():
            c.turn(ts, text)
        elif kind == "gemini" and text.strip():
            c.reply(ts, text)
        if kind in ("user", "gemini") and ts:
            c.last = ts
        _gemini_tools(c, calls)
    return c
