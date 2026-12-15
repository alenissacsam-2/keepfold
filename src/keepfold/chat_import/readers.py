"""Readers that turn a transcript's lines into a `Chat`: Claude Code and the claude.ai exports,
Codex, Gemini CLI and Copilot CLI."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable
from pathlib import Path

from keepfold import (
    chats,
)
from keepfold.chat_import.summary import PATHS, SUBJECTS, Chat, _line

MAX_LINE = 4 << 20  # a longer JSON line (a tool's output) is skipped unparsed


HEAD = 64 << 10  # the first line's first bytes, hashed: a change means a new file


CODING = {"Edit", "MultiEdit", "Write", "NotebookEdit", "Bash"}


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
    add = _READERS.get(source, _add)
    prev = prev or {}
    with path.open("rb") as f:
        head = hashlib.sha1(f.readline(HEAD)).hexdigest()[:16]
        off = prev.get("offset")
        c = None
        if (
            prev.get("head") == head
            and isinstance(off, int)
            and 0 < off <= os.fstat(f.fileno()).st_size
            and isinstance(prev.get("chat"), dict)
        ):
            try:
                c = Chat.load(prev["chat"])
            except TypeError, ValueError:
                c = None
        if c is None:
            c, off = Chat(), 0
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


def _add(c: Chat, d) -> None:
    if not isinstance(d, dict) or d.get("isSidechain"):
        return
    kind, ts = d.get("type"), str(d.get("timestamp") or "")
    if not c.cwd and isinstance(d.get("cwd"), str):
        c.cwd = d["cwd"][:1000]
    # a tool's result comes back as a user line (`toolUseResult`): never the user's words
    if (
        kind == "user"
        and not d.get("isCompactSummary")
        and "toolUseResult" not in d
        and (t := chats._text(d))
        and not t.startswith("[Request interrupted")
    ):
        c.turn(ts, t)
    elif kind == "assistant" and (t := chats._text(d)):
        c.reply(ts, t)
    if kind in ("user", "assistant") and ts:
        c.last = ts
    msg = d.get("message")
    if kind == "assistant" and isinstance(msg, dict) and isinstance(msg.get("content"), list):
        for b in msg["content"]:
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in CODING:
                _tool(c, b)


def _tool(c: Chat, b: dict) -> None:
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
        src = p.get("source")
        c.sub = c.sub or isinstance(src, dict) and ("subagent" in src or "internal" in src)
        if not c.cwd and isinstance(p.get("cwd"), str):
            c.cwd = p["cwd"][:1000]
        return
    if kind != "response_item":
        return
    t = p.get("type")
    if t == "message" and p.get("role") in ("user", "assistant"):
        if ts:
            c.last = ts
        if p["role"] == "user" and isinstance(p.get("content"), list):
            text = "\n".join(
                b["text"]
                for b in p["content"]
                if isinstance(b, dict)
                and b.get("type") == "input_text"
                and isinstance(b.get("text"), str)
                and not _CODEX_CONTEXT.match(b["text"])
            ).strip()
            if text:
                c.turn(ts, text)
        elif p["role"] == "assistant" and isinstance(p.get("content"), list):
            text = "\n".join(
                b["text"]
                for b in p["content"]
                if isinstance(b, dict)
                and b.get("type") == "output_text"
                and isinstance(b.get("text"), str)
            ).strip()
            if text:
                c.reply(ts, text)
    elif t in ("function_call", "custom_tool_call", "local_shell_call"):
        args = p.get("action") if t == "local_shell_call" else p.get("input")
        if t == "function_call":
            try:
                args = json.loads(p.get("arguments") or "")
            except TypeError, ValueError:
                args = None
        patch = (
            args if isinstance(args, str) else args.get("input") if isinstance(args, dict) else None
        )
        if isinstance(patch, str) and "*** Begin Patch" in patch:
            for f in _PATCH_FILE.findall(patch):
                _edited(c, f.strip())
        elif isinstance(args, dict) and (cmd := args.get("command") or args.get("cmd")):
            _ran(c, cmd)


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
    if kind in ("session.start", "session.resume"):
        ctx = x.get("context")
        if not c.cwd and isinstance(ctx, dict) and isinstance(ctx.get("cwd"), str):
            c.cwd = ctx["cwd"][:1000]
    elif (
        kind == "user.message"
        and isinstance(x.get("content"), str)
        and not x.get("agentAuthored")
        and not x.get("isAutopilotContinuation")
    ):
        c.turn(ts, x["content"])
    elif kind == "assistant.message" and isinstance(x.get("content"), str) and x["content"].strip():
        c.reply(ts, x["content"])
    elif kind == "tool.execution_complete" and isinstance(x.get("fileEdits"), list):
        for e in x["fileEdits"]:
            _edited(c, e.get("path") if isinstance(e, dict) else None)
    elif kind == "tool.execution_start" and isinstance(info := x.get("shellToolInfo"), dict):
        args = x.get("arguments")
        _ran(
            c,
            args.get("command")
            if isinstance(args, dict) and isinstance(args.get("command"), str)
            else info.get("displayCommand"),
        )
    if kind in ("user.message", "assistant.message") and ts:
        c.last = ts


_READERS = {"codex": _add_codex, "copilot-cli": _add_copilot}


def _parts(x) -> str:
    """The text of a Gemini PartListUnion: a string, a part {text} or a list of them."""
    if isinstance(x, str):
        return x
    if isinstance(x, dict):
        return x["text"] if isinstance(x.get("text"), str) else ""
    return "\n".join(_parts(p) for p in x) if isinstance(x, list) else ""


def _gemini(path: Path, pace: Callable[[], None]) -> Chat:
    """A Gemini CLI session replayed whole, as chatRecordingService.ts loads it: a message
    record (one with the same id replaces it in place), `$rewindTo` (that message and the ones
    after it dropped; all of them for an unknown id), `$patch` (content, removeIds, orderIds),
    `$set` (a legacy full `messages` list), metadata; or a legacy .json ConversationRecord.
    Records can rewrite earlier ones, so nothing is carried between passes. A message keeps
    only its type, time, the user's text (displayContent, else content) and the tool calls."""
    msgs: dict[str, list] = {}  # id -> [type, timestamp, user text, [(tool, args)]]
    meta: dict = {}

    def message(m) -> None:
        if not isinstance(m, dict) or not isinstance(m.get("id"), str):
            return
        kind = m.get("type")
        text = (
            _parts(m.get("displayContent") or m.get("content"))
            if kind == "user"
            else _parts(m.get("content"))
            if kind == "gemini"
            else ""
        )
        calls = (
            [
                (t.get("name"), t.get("args"))
                for t in m.get("toolCalls") or []
                if isinstance(t, dict) and isinstance(t.get("args"), dict)
            ]
            if kind == "gemini" and isinstance(m.get("toolCalls"), list)
            else []
        )
        msgs[m["id"]] = [kind, str(m.get("timestamp") or ""), text, calls]

    def record(r) -> None:
        nonlocal msgs
        if not isinstance(r, dict):
            return
        if isinstance(r.get("$rewindTo"), str):
            ids = list(msgs)
            cut = ids.index(r["$rewindTo"]) if r["$rewindTo"] in ids else 0
            msgs = {i: msgs[i] for i in ids[:cut]}
        elif isinstance(p := r.get("$patch"), dict):
            for u in [p, *(p.get("updates") if isinstance(p.get("updates"), list) else [])]:
                m = msgs.get(u.get("id")) if isinstance(u, dict) else None
                if m and m[0] == "user" and u.get("content") is not None:
                    m[2] = _parts(u["content"])
            for i in p.get("removeIds") if isinstance(p.get("removeIds"), list) else []:
                if isinstance(i, str):
                    msgs.pop(i, None)
            if isinstance(p.get("orderIds"), list):
                last = [i for i in p["orderIds"] if isinstance(i, str) and i in msgs]
                msgs = {i: msgs[i] for i in [*(i for i in msgs if i not in last), *last]}
        elif isinstance(r.get("$set"), dict):
            meta.update({k: v for k, v in r["$set"].items() if k != "messages"})
            if isinstance(r["$set"].get("messages"), list):
                msgs = {}
                for m in r["$set"]["messages"]:
                    message(m)
        elif isinstance(r.get("id"), str):
            message(r)
        elif isinstance(r.get("sessionId"), str):
            meta.update(r)

    if path.suffix == ".json":
        try:
            data = json.loads(path.read_bytes().decode("utf-8", "replace"))
        except ValueError:  # a broken file is an empty chat, as a broken transcript is
            data = None
        if isinstance(data, dict):
            meta.update({k: v for k, v in data.items() if k != "messages"})
            for m in data.get("messages") if isinstance(data.get("messages"), list) else []:
                message(m)
    else:
        with path.open("rb") as f:
            for b, _ in _lines(f):
                pace()
                try:
                    record(json.loads(b.decode("utf-8", "replace")) if b else None)
                except ValueError:
                    continue
    c = Chat()
    if meta.get("kind") == "subagent":
        return c
    try:  # the project folder Gemini CLI records beside its chats (config/projectRegistry.ts)
        c.cwd = (path.parent.parent / ".project_root").read_text(encoding="utf-8").strip()[:1000]
    except OSError, UnicodeError:
        pass
    for kind, ts, text, calls in msgs.values():
        if kind == "user" and text.strip():
            c.turn(ts, text)
        elif kind == "gemini" and text.strip():
            c.reply(ts, text)
        if kind in ("user", "gemini") and ts:
            c.last = ts
        # tool names and parameters: packages/core/src/tools/definitions/base-declarations.ts
        for name, args in calls:
            if name in ("write_file", "replace"):
                _edited(c, args.get("file_path"))
            elif name == "run_shell_command":
                _ran(c, args.get("command"))
    return c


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
