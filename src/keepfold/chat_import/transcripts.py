"""Which transcripts exist, what was seen of each (STATE) and the pacing of a pass.

Transcripts are append-only, and some are tens of MB. STATE (SQLite under `.keepfold/`, a
git-ignored cache) keeps per transcript its (mtime, size), the byte offset read so far, a hash of
its first line and the bounded running summary (`Chat`): a pass with nothing new only lists and
stats files (`pending`), a grown transcript is read from its offset only, and one that shrank or
whose first line changed is read again from the start. Newest transcripts go first; work runs in
short slices (SLICE_S) with a rest between them (`Pace`) so the app stays responsive.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from keepfold import (
    chats,
    localstate,
    quarantine,
    taint,
)
from keepfold.vault import (
    Vault,
)

STATE, LOCK = ".keepfold/chat-import.sqlite", ".keepfold/chat-import.lock"
SLICE_S, REST_S = 0.2, 0.02  # work at most this long, then rest this long
# an import someone starts from the CLI (everything=False) is a bulk load: its chats older than
# CAP_DAYS and its one-turn chats are left out, so years of history do not flood the brain;
# library callers (the app, benchmarks, tests) keep everything
CAP_DAYS = 365
EXPORTED = frozenset(label for _, label in chats.EXPORT_DIRS.values())
# the sources that are off until the owner turns each on (`app.chat_import_sources: {vscode: true}`
# in config.yaml, `keepfold import-chats --enable-source vscode`): the transcript source -> its name
OPT_IN = {"vscode-copilot": "vscode", "cursor": "cursor"}


class _Stop(Exception):
    """The pass was cancelled (`Pace` raises it once `cancelled()`)."""


class Pace:
    """Call it often: past SLICE_S of work it rests REST_S (the app's threads get the GIL) and
    raises _Stop once `cancelled()`."""

    def __init__(self, cancelled: Callable[[], bool] | None = None):
        self.cancelled, self.t = cancelled, time.perf_counter()

    def __call__(self) -> None:
        if time.perf_counter() - self.t >= SLICE_S:
            time.sleep(REST_S)
            if self.cancelled is not None and self.cancelled():
                raise _Stop
            self.t = time.perf_counter()


def opted_in() -> set[str]:
    """The OPT_IN sources (their transcript names) the owner turned on; none while the config
    cannot be read (`taint.config_error`: the privacy choices fail closed)."""
    cfg, err = taint._read()
    app = cfg.get("app")
    on = app.get("chat_import_sources") if isinstance(app, dict) else None
    if err or not isinstance(on, dict):
        return set()
    return {source for source, name in OPT_IN.items() if on.get(name) is True}


def set_opt_in(names: list[str], on: bool) -> None:
    """Turn the OPT_IN sources `names` on or off in config.yaml, keeping every other setting."""

    def merge(cfg: dict) -> dict:
        app = cfg.get("app") if isinstance(cfg.get("app"), dict) else {}
        sources = app.get("chat_import_sources")
        sources = dict(sources) if isinstance(sources, dict) else {}
        sources.update(dict.fromkeys(names, on))
        return {"app": {**app, "chat_import_sources": sources}}

    taint.write_config(merge)


def _transcripts():
    """(source, path) of every Claude Code transcript (Cowork's run Claude Code too), Codex,
    Gemini CLI, Copilot CLI and VS Code Copilot Chat session, Cursor database (many chats to a
    file; these two only once turned on, `OPT_IN`), imported export conversation and live-logged
    chat."""
    allowed = opted_in()
    yield from (("claude-code", p) for p in chats.root().glob("*/*.jsonl"))
    yield from (("claude-code", p) for p in chats.cowork_files())
    yield from (("codex", p) for p in chats.codex_files())
    yield from (("gemini-cli", p) for p in chats.gemini_files())
    yield from (("copilot-cli", p) for p in chats.copilot_files())
    if "vscode-copilot" in allowed:
        yield from (("vscode-copilot", p) for p in chats.vscode_files())
    if "cursor" in allowed:
        yield from (("cursor", p) for p in chats.cursor_dbs())
    for d, s in [*chats.EXPORT_DIRS.values(), (chats.LIVE, chats.LIVE)]:
        yield from ((s, p) for p in (chats.export_root() / d).glob("*.jsonl"))


def _key(source: str, p: Path) -> str:
    """The key of a transcript in STATE."""
    return f"{source}:{chats._cid(p)}"


class State:
    """STATE: per transcript key, its (mtime_ns, size) when handled and a JSON record (offset,
    head, chat). WAL with synchronous=NORMAL: a commit per transcript costs no fsync, and a lost
    one only means that transcript is read again. A damaged one (quick_check at the first open
    in a process) is moved aside (keepfold.quarantine) and started again: the next pass reads
    every transcript from its start, the event log's chat_saved ledger still knows each page
    written (kept, edited or deleted ones stay so) and a forgotten chat's ledger page is
    "[forgotten]", which never makes a page; only the time to read them again is lost."""

    def __init__(self, vault: Vault):
        p = localstate.at(vault.root, STATE)
        try:
            self._open(vault, p)
        except sqlite3.DatabaseError as e:  # a damaged cache starts over; a locked one waits
            if not quarantine.torn(e) or not quarantine.heal(
                p, e, "every chat is read again from its start", vault
            ):
                raise
            self._open(vault, p)

    def _open(self, vault: Vault, p: Path) -> None:
        self.db = localstate.connect(vault.root, STATE, timeout=10, check_same_thread=False)
        try:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS files (key TEXT PRIMARY KEY, "
                "mtime_ns INTEGER, size INTEGER, data TEXT)"
            )
            quarantine.check(self.db, p, "files", ["key", "mtime_ns", "size", "data"])
        except BaseException:
            self.db.close()
            raise

    def close(self) -> None:
        """Close the database."""
        self.db.close()

    def sigs(self) -> dict:
        """key -> (mtime_ns, size) of every transcript handled."""
        return {k: (m, s) for k, m, s in self.db.execute("SELECT key, mtime_ns, size FROM files")}

    def get(self, key: str) -> dict:
        """The record kept for `key` ({} for none, or one that does not read)."""
        row = self.db.execute("SELECT data FROM files WHERE key = ?", (key,)).fetchone()
        try:
            d = json.loads(row[0]) if row else {}
        except TypeError, ValueError:
            return {}
        return d if isinstance(d, dict) else {}

    def put(self, key: str, sig: tuple, record: dict) -> None:
        """Keep `record` for `key` at `sig`, (mtime_ns, size)."""
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?)",
                (key, sig[0], sig[1], json.dumps(record, separators=(",", ":"))),
            )


def _too_old(source: str, age_s: float, everything: bool) -> bool:
    """Whether an exported chat last updated `age_s` seconds ago is left out by the cap."""
    return not everything and source in EXPORTED and age_s > CAP_DAYS * 86_400


def pending(
    vault: Vault, now: float | None = None, sigs: dict | None = None, everything: bool = True
) -> list:
    """(source, path, (mtime_ns, size)) of each transcript to look at, newest first: not
    handled at this (mtime, size) and not touched in the last chats.LIVE_SECONDS. An exported
    chat not updated for CAP_DAYS is left out when not `everything`. A directory listing and
    stats only."""
    if sigs is None:
        with closing(State(vault)) as st:
            sigs = st.sigs()
    now = time.time() if now is None else now
    out = []
    for source, p in _transcripts():
        try:
            s = p.stat()
        except OSError:
            continue
        sig = (s.st_mtime_ns, s.st_size)
        if (
            now - s.st_mtime >= chats.LIVE_SECONDS
            and sigs.get(_key(source, p)) != sig
            and not _too_old(source, now - s.st_mtime, everything)
        ):
            out.append((source, p, sig))
    return sorted(out, key=lambda x: x[2][0], reverse=True)


def estimate(vault: Vault, now: float | None = None) -> dict:
    """What a pass would do: {"waiting": chats to look at, "older": exported chats the age cap
    leaves out of them}. Stats only, so it is cheap to show first."""
    with closing(State(vault)) as st:
        sigs = st.sigs()
    every, capped = pending(vault, now, sigs), pending(vault, now, sigs, False)
    return {"waiting": len(capped), "older": len(every) - len(capped)}
