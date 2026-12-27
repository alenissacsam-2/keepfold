"""The chat side of a forget: the transcripts Keepfold keeps, chat_import's state store
(`.keepfold/chat-import.sqlite`) and the night ledger (`.keepfold/night.sqlite`). A forgotten
chat is marked in the state store so a re-import skips it. Each store is changed under the
chat-import lock."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from keepfold import localstate
from keepfold.vault import ID_RE, Vault

from . import scrub

log = logging.getLogger(__name__)

__all__ = (
    "STATE",
    "NIGHT",
    "_ledger_pages",
    "_transcripts",
    "_chat_lock",
    "_sweep_transcript",
    "_sweep_transcripts",
    "_drop_chats",
    "_drop_night",
    "_db",
    "_drop_state",
    "_scrub_state",
)


STATE = ".keepfold/chat-import.sqlite"  # chat_import.STATE (not imported: it loads a lot)
NIGHT = ".keepfold/night.sqlite"  # night.ledger.PATH


def _ledger_pages(vault: Vault) -> list[Path]:
    """The chat pages the chat_saved ledger names (archive/chats/ or resources/)."""
    from keepfold.events import EventLog

    out = []
    for e in EventLog(vault).iter_events():
        p = e.get("payload")
        if e.get("kind") == "log" and isinstance(p, dict) and p.get("kind") == "chat_saved":
            for pid in p.get("pages") or []:
                if isinstance(pid, str) and ID_RE.fullmatch(pid):
                    out += [
                        f
                        for d in vault.dirs("resource")
                        if (f := vault.root / d / f"{pid}.md").is_file()
                    ]
    return out


def _transcripts() -> list[tuple[str, Path]]:
    """(chat_import's state key, path) of every transcript Keepfold keeps: the imported exports
    and the live logs under chats.export_root(); Claude Code's own are not Keepfold's."""
    from keepfold import chats

    out = []
    for d, source in [*chats.EXPORT_DIRS.values(), (chats.LIVE, chats.LIVE)]:
        out += [
            (f"{source}:{d}/{p.stem}", p) for p in sorted((chats.export_root() / d).glob("*.jsonl"))
        ]
    return out


def _chat_lock(vault: Vault):
    return vault.job_lock(
        ".keepfold/chat-import.lock",
        10,
        "A chat import is running; try the forget again in a minute.",
    )


def _sweep_transcript(vault: Vault, p: Path, fix, needles) -> bool:
    """One transcript through `fix`, replaced. A live log is appended to meanwhile
    (chats.log_live): the read and the replace run under chats.LOG_LOCK, which the appender holds
    for its append, so no turn lands between them and none is lost. True when it held a copy."""
    from keepfold import chats

    with vault.job_lock(chats.LOG_LOCK, 10, "A chat is being logged; try the forget again."):
        if not p.is_file():
            return False
        got = scrub._lines(p, fix, needles)
        return bool(got and got[1]) and vault._atomic_write(p, got[0])


def _sweep_transcripts(
    vault: Vault, pat: re.Pattern, needles, plan: list | None = None
) -> list[str]:
    """Each copy of a text in the transcripts Keepfold keeps, replaced; their state keys. A dry
    run (`plan`) records each transcript that holds one, under no lock, and writes nothing."""

    def fix(o):
        return scrub._scrub(o, pat) if not isinstance(o, str) else pat.sub(scrub.MARK, o)

    if plan is not None:
        return [k for k, p in _transcripts() if _would_transcript(plan, p, fix, needles)]
    with _chat_lock(vault):
        return [k for k, p in _transcripts() if _sweep_transcript(vault, p, fix, needles)]


def _would_transcript(plan: list, p: Path, fix, needles) -> bool:
    """`_sweep_transcript` as a dry run: recorded when it holds a copy; True then."""
    got = scrub._lines(p, fix, needles) if p.is_file() else None
    if got and got[1]:
        scrub._would(plan, "transcripts", p, got[1])
        return True
    return False


def _drop_chats(vault: Vault, chats_: list[dict], plan: list | None = None) -> int:
    """A forgotten chat page's chats: the transcript Keepfold keeps deleted, and its state record
    replaced by a mark (no text) that makes chat_import skip that chat for good, so neither a
    later turn nor importing the export again brings it back. How many transcripts went. A dry
    run (`plan`) records the transcripts and the state, and deletes nothing."""

    n = 0
    if plan is not None:
        for p in filter(None, map(_chat_file, chats_)):
            if p.is_file():
                scrub._would(plan, "transcripts", p, 1)
                n += 1
        _drop_state(vault, [f"{c.get('source')}:{c.get('chat_id')}" for c in chats_], True, plan)
        return n
    with _chat_lock(vault):
        for p in filter(None, map(_chat_file, chats_)):
            if p.is_file():
                p.unlink()
                n += 1
    _drop_state(vault, [f"{c.get('source')}:{c.get('chat_id')}" for c in chats_], mark=True)
    return n


def _chat_file(c: dict) -> Path | None:
    """The transcript Keepfold keeps for a chat page's chat (an imported export's file), or None:
    Claude Code's own chats are not Keepfold's, and an odd id names no file."""
    from keepfold import chats

    cid = str(c.get("chat_id") or "")
    if c.get("source") == "claude-code" or not re.fullmatch(r"[\w.-]+/[\w.-]+", cid):
        return None
    return chats.export_root() / f"{cid}.jsonl"


def _drop_night(vault: Vault, items: list[str], plan: list | None = None) -> int:
    """The night ledger's rows of a forgotten page and its chats (any pass); none when the
    ledger was never made. Rows deleted; not on the receipt (ids and hashes, never text). A dry
    run (`plan`) lists the stores that may hold rows of them, without counting."""
    from keepfold.night import ledger, nli

    if plan is not None:
        for p in [*localstate.all_at(vault.root, NIGHT), vault.root / nli.PRIVATE_FILE]:
            if p.is_file():
                scrub._would(plan, "night ledger", p)  # may change: not counted
        return 0
    nli.forget(vault, items)  # Its app-only store of flags with a private page
    n, now = 0, localstate.at(vault.root, NIGHT)
    for p in localstate.all_at(vault.root, NIGHT):  # now, an old-path leftover, an orphan's
        if p == now:
            with closing(ledger.Ledger(vault)) as led:
                n += led.forget(items)
            continue
        try:  # another copy: the SQL `Ledger.forget` runs
            with closing(_db(p)) as con:
                n += sum(
                    con.execute("DELETE FROM items WHERE item = ?", (ledger.key(i),)).rowcount
                    for i in dict.fromkeys(items)
                )
        except sqlite3.Error as e:
            log.warning("forget: %s not cleaned: %s", p, e)
    return n


def _db(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(path, timeout=10, isolation_level=None)
    con.execute("PRAGMA secure_delete=ON")
    return con


def _drop_state(vault: Vault, keys: list[str], mark: bool, plan: list | None = None) -> int:
    """chat_import's records of `keys`: deleted (the swept transcript is read again from the
    start), or with `mark` replaced by {"adopted": "forgotten"}. Rows changed. A dry run (`plan`)
    counts the existing rows of `keys` and writes nothing."""
    copies = localstate.all_at(vault.root, STATE)  # now, an old-path leftover, an orphan's
    if not keys or not copies:
        return 0
    if plan is not None:
        return sum(_drop_state_in(p, keys, mark, plan) for p in copies)
    with _chat_lock(vault):
        return sum(_drop_state_in(p, keys, mark) for p in copies)


def _drop_state_in(p: Path, keys: list[str], mark: bool, plan: list | None = None) -> int:
    """`_drop_state` in one copy of the store. A dry run counts the rows of `keys` it holds (a
    mark's new rows are not counted)."""
    n = 0
    with closing(_db(p)) as con:
        if plan is not None:
            n = sum(
                con.execute("SELECT COUNT(*) FROM files WHERE key = ?", (k,)).fetchone()[0]
                for k in keys
            )
            if n:
                scrub._would(plan, "chat state", p, n)
            return n
        for k in keys:
            if mark:  # the sig stays: unchanged it is not read; changed, `adopted` skips it
                n += con.execute(
                    "UPDATE files SET data = ? WHERE key = ?",
                    (json.dumps({"adopted": "forgotten"}), k),
                ).rowcount
                n += con.execute(
                    "INSERT OR IGNORE INTO files VALUES (?, 0, 0, ?)",
                    (k, json.dumps({"adopted": "forgotten"})),
                ).rowcount
            else:
                n += con.execute("DELETE FROM files WHERE key = ?", (k,)).rowcount
    return n


def _scrub_state(vault: Vault, pat: re.Pattern, plan: list | None = None) -> int:
    """Copies left in chat_import's records (a Claude Code chat's summary): replaced. A dry run
    (`plan`) counts the records that would change, under no lock."""
    if plan is not None:
        return sum(_scrub_state_in(p, pat, plan) for p in localstate.all_at(vault.root, STATE))
    with _chat_lock(vault):  # now, an old-path leftover, an orphan's
        return sum(_scrub_state_in(p, pat) for p in localstate.all_at(vault.root, STATE))


def _scrub_state_in(p: Path, pat: re.Pattern, plan: list | None = None) -> int:
    """`_scrub_state` in one copy of the store."""
    n = 0
    with closing(_db(p)) as con:
        for key, data in con.execute("SELECT key, data FROM files").fetchall():
            try:
                rec = json.loads(data)
            except TypeError, ValueError:
                continue
            if (new := scrub._scrub(rec, pat)) != rec:
                if plan is None:
                    con.execute("UPDATE files SET data = ? WHERE key = ?", (json.dumps(new), key))
                n += 1
    if plan is not None and n:
        scrub._would(plan, "chat state", p, n)
    return n
