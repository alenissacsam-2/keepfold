"""A local crash record for the two processes nobody watches, the hooks and the stdio MCP
server. `record(where, e)` appends one line to ~/.keepfold/logs/crash.log: local time, `where`,
and `secret_rules.log_where(e)` (the type and file:line, never the message, which can quote a
note). `doctor` reads it back (`recent`). Imports nothing heavy: the prime hook calls it from its
`except` blocks and its latency is the point."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

from keepfold import kfhome

MAX_BYTES = 256 * 1024  # past this, crash.log moves to crash.log.1 (one older file is kept)
DAY_S = 86400
BUSY = {"vault_locked", "busy"}  # VaultError codes of a held lock (vault.lock, job_lock)


def path() -> Path:
    return kfhome.home() / "logs" / "crash.log"


def record(where: str, e: BaseException) -> None:
    """Append one line; never raises and never waits (open, append, close, no lock: a line torn
    by a second writer costs a diagnostic, not a prompt)."""
    if getattr(e, "code", None) in BUSY:
        return  # another write held the vault lock a moment: expected, not a crash
    try:
        from keepfold import secret_rules

        line = f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {where} {secret_rules.log_where(e)}"
        p = path()
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            if p.stat().st_size > MAX_BYTES:
                os.replace(p, p.with_name(p.name + ".1"))
        except OSError:
            pass
        with p.open("a", encoding="utf-8") as f:
            f.write(line.replace("\r", " ").replace("\n", " ") + "\n")
    except Exception:  # noqa: BLE001  (the recorder must never be the crash)
        pass


def timing(line: str) -> None:
    """Append one timing line (a `secret_rules.log_safe` line) to ~/.keepfold/logs/timing.log.
    Not an error, so `recent` does not count it; never raises.
    shortcut: no rotation, lines only for prime threads past their budget (rare), upgrade to
    MAX_BYTES rotation if it ever grows."""
    try:
        p = path().with_name("timing.log")
        p.parent.mkdir(parents=True, exist_ok=True)
        one = line.replace("\r", " ").replace("\n", " ")
        with p.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} {one}\n")
    except Exception:  # noqa: BLE001  (a timing line must never be the failure)
        pass


PAGE_TYPE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")
PAGE_WHERE = re.compile(r"[\w./:@-]{1,120}")  # a file name and line: no spaces, so no sentence fits


def record_page(kind: object, where: object) -> bool:
    """The window's error boundary: one line, the error type and file:line the page names. Only a
    type and a place of that shape are written (the page could send anything, and an error
    message can quote a note), so a line that does not look like one is refused."""
    if not (isinstance(kind, str) and isinstance(where, str)):
        return False
    if not (PAGE_TYPE.fullmatch(kind) and PAGE_WHERE.fullmatch(where)):
        return False
    try:
        p = path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} window {kind} ({where})\n")
    except OSError:
        return False
    return True


def recent(days: float = 7) -> list[tuple[str, str]]:
    """The (where, error type) of every line in the last `days` days, oldest first."""
    cut, rows = time.time() - days * DAY_S, []
    for p in (path().with_name("crash.log.1"), path()):
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for ln in lines:
            try:
                ts, where, typ = ln.split(" ", 3)[:3]
                if time.mktime(time.strptime(ts, "%Y-%m-%dT%H:%M:%S")) >= cut:
                    rows.append((where, typ))
            except ValueError, OverflowError:
                continue
    return rows
