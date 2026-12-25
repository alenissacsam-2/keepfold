"""The reader of VS Code's GitHub Copilot Chat sessions.

A session is one file under workspaceStorage/<hash>/chatSessions: a JSON document
({version, sessionId, creationDate, requests: [...]}), or the JSONL change log newer VS Code
writes (an initial snapshot, then set, push and delete entries; microsoft/vscode
src/vs/workbench/contrib/chat/common/model/chatModel.ts ISerializableChatData3 and
objectMutationLog.ts). The format moves between versions, so a file is read defensively: a
request of a shape this reader does not know is skipped, a file that is no session at all raises
`Unrecognised` (the pass counts it). Only the user's messages and the text of the replies are
kept, never tool calls, edits, attachments or file contents.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote, urlparse

from keepfold.chat_import.summary import Chat

SET, PUSH, DELETE = 1, 2, 3  # the mutation log's entry kinds; 0 is the initial snapshot
HIDDEN = ("isHidden", "hiddenFromTranscript", "requestHiddenFromTranscript", "isSystemInitiated")


class Unrecognised(ValueError):
    """The file is not a Copilot Chat session this reader understands."""


def iso(ms) -> str:
    """An epoch-milliseconds stamp as an ISO time; "" for anything else."""
    if isinstance(ms, bool) or not isinstance(ms, int | float) or not 0 < ms < 4e12:
        return ""
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _apply(root, entry):
    """The log's state after one entry; an entry that does not fit the state is skipped."""
    kind, path, value = entry.get("kind"), entry.get("k"), entry.get("v")
    if kind == 0:
        return value
    if kind not in (SET, PUSH, DELETE) or not isinstance(path, list):
        return root
    try:
        if not path:  # the root itself
            return value if kind == SET else root
        parent = root
        for key in path[:-1]:
            parent = parent[key]
        if kind == SET:
            parent[path[-1]] = value
        elif kind == DELETE:
            del parent[path[-1]]
        else:
            items = parent[path[-1]]
            if isinstance(entry.get("i"), int):
                del items[entry["i"] :]
            items.extend(value if isinstance(value, list) else [])
    except KeyError, IndexError, TypeError:
        pass
    return root


def _session(path: Path, pace: Callable[[], None]) -> dict:
    """The session document in `path`: the JSON file, or the JSONL log replayed."""
    if path.suffix == ".json":
        data = json.loads(path.read_bytes().decode("utf-8", "replace"))
    else:
        data = None
        with path.open("rb") as f:
            for raw in f:
                pace()
                try:
                    entry = json.loads(raw)
                except ValueError:
                    continue  # a torn last line, or noise
                if isinstance(entry, dict):
                    data = _apply(data, entry)
    if not isinstance(data, dict) or not isinstance(data.get("requests"), list):
        raise Unrecognised(path.name)
    return data


def _user_text(request: dict) -> str:
    """The text the user typed: `message` is a string (old sessions) or {text, parts}."""
    msg = request.get("message")
    text = msg.get("text") if isinstance(msg, dict) else msg
    return text if isinstance(text, str) else ""


def _reply_text(request: dict) -> str:
    """The markdown of a reply: `markdownContent` parts and plain {value} ones; its other parts
    (tool calls, references, edits, thinking) are dropped."""
    out = []
    parts = request.get("response")
    for part in parts if isinstance(parts, list) else []:
        if not isinstance(part, dict):
            continue
        if part.get("kind") == "markdownContent":
            part = part.get("content")
        elif part.get("kind") is not None:
            continue
        if isinstance(part, dict) and isinstance(part.get("value"), str):
            out.append(part["value"])
    return "".join(out)


def folder(path: Path) -> str:
    """The folder the workspace of a session file is: workspaceStorage/<hash>/workspace.json
    names it as a file: URI; "" for a remote or missing one."""
    try:
        uri = json.loads((path.parent.parent / "workspace.json").read_bytes()).get("folder")
        url = urlparse(uri)
    except OSError, ValueError, AttributeError:
        return ""
    if url.scheme != "file":
        return ""
    where = unquote(url.path)
    return where[1:] if len(where) > 2 and where[0] == "/" and where[2] == ":" else where


def read(path: Path, pace: Callable[[], None] = lambda: None) -> Chat:
    """A Copilot Chat session as a Chat: the user's messages, the replies, the workspace
    folder. Raises `Unrecognised` for a file that is no session."""
    try:
        data = _session(path, pace)
    except Unrecognised:
        raise
    except ValueError:  # not JSON
        raise Unrecognised(path.name) from None
    where = data.get("workingDirectory")
    c = Chat(cwd=(where if isinstance(where, str) and where else folder(path))[:1000])
    started = iso(data.get("creationDate"))
    for r in data["requests"]:
        if not isinstance(r, dict) or any(r.get(k) for k in HIDDEN):
            continue
        ts = iso(r.get("timestamp")) or started
        if text := _user_text(r).strip():
            c.turn(ts, text)
            c.last = ts or c.last
            if reply := _reply_text(r).strip():
                c.reply(ts, reply)
    return c
