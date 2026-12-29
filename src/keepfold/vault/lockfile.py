"""The vault lock file: its token, how a stale one is told from a live one, and `LockMixin`."""

from __future__ import annotations

import functools
import itertools
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from keepfold import vault_format
from keepfold.atomic import REPLACE_TRIES
from keepfold.pids import alive as _pid_alive  # session.py and tests use the old name

from .errors import VaultError
from .host import VaultHost

log = logging.getLogger(__package__)

__all__ = [
    "_pid_alive",
    "LOCK_STALE_S",
    "_HELD",
    "_SEQ",
    "_BORN_TOL_S",
    "_FIXED_START",
    "_etime_s",
    "_pid_started",
    "_born",
    "_holder_text",
    "LockMixin",
]


LOCK_STALE_S = 120
EMPTY_LOCK_S = 3
# lock tokens this process holds now: a lock file with this pid and another token is one it
# failed to delete (Windows refuses while another process reads it), so never a live holder
_HELD: set[str] = set()
_SEQ = itertools.count()
# a token's "born" and the holder's start time read later may differ by this much: born is
# written to the second, and ps's etime (macOS) counts whole seconds
_BORN_TOL_S = 3
# Windows creation times never move; /proc's and ps's are now-relative and shift with a clock step
_FIXED_START = os.name == "nt"


def _etime_s(out: str) -> int | None:
    """Seconds in ps's etime output, `[[dd-]hh:]mm:ss`, or None when it is not that."""
    m = re.fullmatch(r"\s*(?:(?:(\d+)-)?(\d+):)?(\d+):(\d+)\s*", out)
    if not m:
        return None
    d, h, mm, ss = (int(g or 0) for g in m.groups())
    return ((d * 24 + h) * 60 + mm) * 60 + ss


def _pid_started(pid: int) -> float | None:
    """When process `pid` started (epoch seconds), or None when that cannot be read."""
    try:
        if sys.platform == "darwin":  # no /proc: ps's elapsed time is locale-free
            from keepfold._proc import NO_WINDOW

            secs = _etime_s(
                subprocess.run(
                    ["ps", "-o", "etime=", "-p", str(pid)],
                    capture_output=True,
                    text=True,
                    timeout=2,
                    creationflags=NO_WINDOW,
                    stdin=subprocess.DEVNULL,
                ).stdout
            )
            return None if secs is None else time.time() - secs
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.restype = wintypes.HANDLE
            h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return None
            t = [wintypes.FILETIME() for _ in range(4)]
            ok = k32.GetProcessTimes(wintypes.HANDLE(h), *map(ctypes.byref, t))
            k32.CloseHandle(wintypes.HANDLE(h))
            # creation time: 100 ns ticks since 1601
            return (
                (t[0].dwHighDateTime << 32 | t[0].dwLowDateTime) / 1e7 - 11644473600 if ok else None
            )
        # field 22 of /proc/<pid>/stat: clock ticks since boot; /proc/stat btime: the boot
        ticks = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19])
        boot = next(
            float(line.split()[1])
            for line in Path("/proc/stat").read_text().splitlines()
            if line.startswith("btime ")
        )
        return boot + ticks / os.sysconf("SC_CLK_TCK")
    except (
        OSError,
        ValueError,
        IndexError,
        StopIteration,
        AttributeError,
        subprocess.SubprocessError,
    ):
        return None


@functools.cache
def _born(pid: int) -> float:
    """This process's start time for its lock tokens (keyed by pid, so a fork reads its own); 0
    when unknown."""
    return _pid_started(pid) or 0


def _holder_text(path: Path) -> str:
    """Why a lock file is held, for a person: the holder its "pid ts host born" token names, else
    just which file. shortcut: no process name (it needs more than the stdlib, and the token holds
    none); the pid and start time let Task Manager find it."""
    where = f"the lock file .keepfold/{path.name}"  # no full path: it reaches AI apps
    try:
        pid, ts, host, *rest = path.read_text(encoding="utf-8", errors="replace").split()
        started = time.strftime(
            "%Y-%m-%d %H:%M", time.localtime(float(rest[0]) or float(ts) if rest else float(ts))
        )
        who = f"process {int(pid)}" + ("" if host == socket.gethostname() else f" on {host}")
        where = f"{who} (started {started}), which holds {where}"
    except OSError, ValueError, IndexError:
        where = f"another program holds {where}"
    return (
        f"Keepfold cannot use the vault yet: {where}. Close the other Keepfold window or "
        "wait a minute, then try again. A lock left by a crash clears itself after a while."
    )


def _holder_is_gone(content: str, age: float) -> bool:
    """Is the holder named by a lock file's token `content` gone? `age`: seconds since the file
    was last written. A holder this host can see is stale when its pid is dead, or when the
    process with that pid started after the lock was written (a pid reused after a reboot).
    No readable pid, or another host's: the age decides."""
    try:
        pid_s, ts_s, *rest = content.split()  # gethostname() never holds a space
        pid, ts = int(pid_s), float(ts_s)
        born = float(rest[1]) if len(rest) > 1 else 0  # 0: an older token or unknown
    except ValueError:
        # an empty file is a holder killed between creating the lock and writing its token (the
        # write takes microseconds), so a few seconds settle it; other text waits the full time
        return age > (EMPTY_LOCK_S if not content.strip() else LOCK_STALE_S)
    age = time.time() - ts
    if rest and rest[0] != socket.gethostname():
        return age > LOCK_STALE_S
    if pid == os.getpid():
        return True  # this process's own leftover: not in _HELD (checked by the caller)
    return not _pid_alive(pid) or _live_pid_is_stale(pid, ts, born, age)


def _live_pid_is_stale(pid: int, ts: float, born: float, age: float) -> bool:
    """A live process holds `pid`: is it a later one than the one that wrote the lock at `ts`?
    Its start time unknown, a lock under 10 x LOCK_STALE_S stays (a long job's lock)."""
    started = _pid_started(pid)
    known = bool(born) and started is not None
    if known and abs(started - born) <= _BORN_TOL_S:
        return False  # the holder itself, whatever the clock did since the take
    if known and _FIXED_START:
        return True  # another start time on a fixed clock: a reused pid
    holder_is_the_writer = started <= ts + 5 if started is not None else age <= 10 * LOCK_STALE_S
    return not holder_is_the_writer  # 5 s of clock slack


class LockMixin(VaultHost):
    """The vault lock and the job locks: one lock file with a "pid ts host born" token."""

    @contextmanager
    def lock(self, timeout: float = 5.0):
        """Exclusive vault lock: .keepfold/lock (O_EXCL) holding "pid ts host". Reentrant per
        Vault."""
        if not self._tlock.acquire(timeout=timeout):
            raise VaultError(
                "vault_locked",
                "Keepfold is busy with another task here; wait a few seconds and try again.",
            )
        try:
            first = self._depth == 0
            if first:
                self._acquire_file(timeout)
            self._depth += 1
            try:
                if first:
                    self._recover()  # a crashed transaction (keepfold.vault.txn)
                yield
            finally:
                self._depth -= 1
                if self._depth == 0:
                    self._release_file()
        finally:
            self._tlock.release()

    @contextmanager
    def job_lock(self, rel: str, timeout: float, busy: str):
        """A lock file `rel` for a long job (a browse import), apart from the vault lock so
        short writes go on meanwhile: the same "pid ts host" file and stale rules (a crashed
        holder never leaves it stuck), reentrant per Vault and thread. VaultError("busy",
        `busy`) when another holder keeps it past `timeout`."""
        key = (rel, threading.get_ident())
        if key in self._jobs:
            yield
            return
        path = self.root / rel
        try:
            token = self._take(path, timeout)
        except VaultError as e:
            if e.code != "vault_locked":  # the format gate's refusal keeps its own code
                raise
            raise VaultError("busy", busy) from None
        self._jobs.add(key)
        try:
            yield
        finally:
            self._jobs.discard(key)
            self._drop(path, token)

    @property
    def _lock_path(self) -> Path:
        return self.root / ".keepfold" / "lock"

    def _acquire_file(self, timeout: float) -> None:
        self._token = self._take(self._lock_path, timeout)

    def _take(self, path: Path, timeout: float) -> str:
        # every lock passes the format gate, but for the thread migrating this Vault
        # (vault_format.migrating): per Vault and thread, so the same Vault's other threads (an
        # MCP server's tool calls) still get vault_upgrading instead of waiting on the lock
        if getattr(self, "_migrating", None) != threading.get_ident():
            vault_format.check_writable(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + timeout
        while True:
            # 3 counter digits after the ms keep tokens unique: before Python 3.13 time.time() on
            # Windows ticks every 15.6 ms, so two takes in one tick shared a token, the loser's
            # discard unmarked the holder's, and its live lock looked like a leftover to steal
            # the 4th field, born, is this process's start time. An older Keepfold
            # splits it into the host, sees another PC and applies the 120 s age rule: the same
            # as a hostname change, accepted
            token = (
                f"{os.getpid()} {time.time():.3f}{next(_SEQ) % 1000:03d} "
                f"{socket.gethostname()} {_born(os.getpid()):.0f}"
            )
            _HELD.add(token)  # before the file shows it, so no reader takes it for a leftover
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError, PermissionError:
                _HELD.discard(token)
                if self._steal_if_stale(path):
                    continue
                if time.monotonic() >= deadline:
                    raise VaultError("vault_locked", _holder_text(path)) from None
                time.sleep(0.05)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(token)
            return token

    def _steal_if_stale(self, path: Path) -> bool:
        """Delete the lock file at `path` when its holder is gone. True: try to take it again."""
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
            age = time.time() - path.stat().st_mtime
        except OSError:
            return False  # vanished or being written; retry the create
        if content in _HELD:
            return False  # this process holds it now, even if gethostname() changed since
        if not _holder_is_gone(content, age):
            return False
        # shortcut: a second stealer could race between this read and unlink; the window is
        # tiny and only opens after a crash. Upgrade to rename-then-verify if it ever bites.
        try:
            if path.read_text(encoding="utf-8", errors="replace") == content:
                path.unlink()
                log.warning("stole a stale vault lock (%s)", content)
        except OSError:
            pass
        return True

    def _release_file(self) -> None:
        self._drop(self._lock_path, self._token)

    @staticmethod
    def _drop(path: Path, token: str) -> None:
        _HELD.discard(token)  # a file left behind is now a leftover this process may steal
        for attempt in range(REPLACE_TRIES):
            try:
                if path.read_text(encoding="utf-8", errors="replace") == token:
                    path.unlink()
                return
            except FileNotFoundError:
                return
            except OSError:  # Windows: another process is reading the file; it lets go soon
                time.sleep(0.01 * (attempt + 1))
