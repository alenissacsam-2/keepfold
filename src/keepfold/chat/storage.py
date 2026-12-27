"""Chat history on disk: one JSONL file per chat under DIR in the private browse tree.

With history off a chat lives in memory only (`_live`) and is never written. Every write goes
through `keepfold.vault`."""

from __future__ import annotations

import json
import re
import threading
from datetime import UTC, datetime

from keepfold import chats, localstate, seams
from keepfold.vault import Vault

__all__ = [
    "DIR",
    "ID_RE",
    "MAX_TEXT",
    "TITLE",
    "_live",
    "_LIVE_LOCK",
    "_path",
    "_now",
    "new",
    "load",
    "_save",
    "_summary",
    "_SUMMARIES",
    "list",
    "delete",
    "delete_all",
]

DIR = ".keepfold/browse/chat"

ID_RE = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")  # a ULID, so a path can never leave DIR

MAX_TEXT = 4000

TITLE = 60

_live: dict[str, list] = {}  # chats of a session with history off: memory only, never written

_LIVE_LOCK = threading.Lock()  # the stream thread writes _live while the page lists chats


def _path(vault: Vault, id: str):
    if not isinstance(id, str) or not ID_RE.fullmatch(id):
        raise ValueError("not a chat id")
    return localstate.at(vault.root, f"{DIR}/{id}.jsonl")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def new() -> str:
    """A new chat id: a ULID."""
    from ulid import ULID  # lazy, as in events: its import is slow

    return str(ULID())


def load(vault: Vault, id: str) -> list:
    """The messages of chat `id` ([] for a new one); torn or odd lines are skipped."""
    p = _path(vault, id)
    if not seams.allowed(vault.root, "read"):  # a business vault: list() shows none either
        return []
    with _LIVE_LOCK:
        live = _live.get(id)
    if live is not None:
        return [*live]
    try:
        raw = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    out = []
    for line in raw.splitlines():
        try:
            m = json.loads(line)
        except ValueError:
            continue
        if (
            isinstance(m, dict)
            and m.get("role") in ("user", "assistant")
            and isinstance(m.get("text"), str)
        ):
            out.append(m)
    return out


def _save(vault: Vault, id: str, msgs: list, keep: bool) -> None:
    with _LIVE_LOCK:
        # a chat touched while history was off stays in memory for the session, even after
        # history is turned on again: writing it then would save the history-off turns
        if not keep or id in _live:
            _live[id] = msgs
            while len(_live) > 50:
                _live.pop(next(iter(_live)))
            return
    text = "".join(  # a <private> span stays in memory only
        json.dumps(
            {**m, "text": chats.drop_private(m["text"])} if isinstance(m.get("text"), str) else m,
            ensure_ascii=False,
        )
        + "\n"
        for m in msgs
    )
    with vault.lock():  # the path is resolved under the lock: a mover flips it there
        vault.write_text(_path(vault, id), text)


def _summary(id: str, msgs: list) -> dict | None:
    first = next((m["text"] for m in msgs if m["role"] == "user"), None)
    if first is None:
        return None
    return {
        "id": id,
        "title": " ".join(first.split())[:TITLE],
        "updated": msgs[-1].get("ts", ""),
        "count": len(msgs),
    }


# a chat file's summary, kept while the file is as it was (modified time and size): the Chat page
# lists every chat at each visit, and reading them all is the cost of a long history
_SUMMARIES: dict[str, tuple[int, int, dict | None]] = {}


def _file_summary(vault: Vault, id: str) -> dict | None:
    """`_summary` of the chat file `id`, read only when the file changed since the last look."""
    p = _path(vault, id)
    try:
        st = p.stat()
    except OSError:
        return None
    hit = _SUMMARIES.get(str(p))
    if hit is None or hit[:2] != (st.st_mtime_ns, st.st_size):
        hit = (st.st_mtime_ns, st.st_size, _summary(id, load(vault, id)))
        _SUMMARIES[str(p)] = hit
    return hit[2] and {**hit[2]}


def list(vault: Vault) -> list:  # shadows the builtin on purpose: chat.list
    """[{id, title (the first question cut to TITLE characters), updated, count}], newest
    first."""
    folder = localstate.at(vault.root, DIR)
    ids = (
        {p.stem for p in folder.glob("*.jsonl") if ID_RE.fullmatch(p.stem)}
        if folder.is_dir()
        else set()
    )
    with _LIVE_LOCK:
        live = set(_live)
    if not seams.allowed(vault.root, "read"):  # a business vault: `load` shows none either
        return []
    out = [
        s
        for i in ids | live
        if (s := _summary(i, load(vault, i)) if i in live else _file_summary(vault, i))
    ]
    return sorted(out, key=lambda s: (s["updated"], s["id"]), reverse=True)


def delete(vault: Vault, id: str) -> bool:
    """Delete chat `id`, its file and any memory-only copy; whether either was there."""
    p = _path(vault, id)
    with _LIVE_LOCK:
        gone = _live.pop(id, None) is not None
    return vault.remove(p) or gone


def delete_all(vault: Vault) -> int:
    """Delete every chat, memory-only ones too; how many went."""
    folder = localstate.at(vault.root, DIR)
    with _LIVE_LOCK:
        n = len(_live)
        _live.clear()
    for p in folder.glob("*.jsonl") if folder.is_dir() else ():
        if ID_RE.fullmatch(p.stem) and vault.remove(p):
            n += 1
    return n
