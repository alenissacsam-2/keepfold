"""Programs: the ones running from the install folder (listed from the Windows process snapshot,
ended only after the user agrees, or when they are Keepfold's own idle brain daemons), and the
ones the setup starts (uv, keepfold.exe, the app) with their output said to the log.
"""

from __future__ import annotations

import collections
import json
import os
import subprocess
import sys
from contextlib import suppress
from pathlib import Path

import app_exe
import setup_errors
from setup_locations import old_install
from setup_names import DETACHED, NO_WINDOW, SetupError


def _kernel32():
    import ctypes
    from ctypes import wintypes as w

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = w.HANDLE
    k.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    k.CreateToolhelp32Snapshot.restype = w.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = (w.DWORD, w.DWORD)
    k.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
    k.TerminateProcess.argtypes = (w.HANDLE, ctypes.c_uint)
    k.CloseHandle.argtypes = (w.HANDLE,)
    k.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, w.PDWORD)
    return k


def wait_pid(pid: int, *, timeout: float = 60) -> None:
    """Wait for process `pid` to exit; one that is already gone is fine."""
    k = _kernel32()
    h = k.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if h:
        k.WaitForSingleObject(h, int(timeout * 1000))
        k.CloseHandle(h)


def _snapshot() -> list[tuple[int, int]]:
    """(pid, parent pid) of every process."""
    import ctypes
    from ctypes import wintypes as w

    class Entry(ctypes.Structure):  # PROCESSENTRY32W
        _fields_ = [
            ("dwSize", w.DWORD),
            ("cntUsage", w.DWORD),
            ("th32ProcessID", w.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", w.DWORD),
            ("cntThreads", w.DWORD),
            ("th32ParentProcessID", w.DWORD),
            ("pcPriClassBase", w.LONG),
            ("dwFlags", w.DWORD),
            ("szExeFile", w.WCHAR * 260),
        ]

    k = _kernel32()
    snap = k.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == w.HANDLE(-1).value:
        return []
    pids, e = [], Entry()
    e.dwSize = ctypes.sizeof(Entry)
    ok = k.Process32FirstW(snap, ctypes.byref(e))
    while ok:
        pids.append((e.th32ProcessID, e.th32ParentProcessID))
        ok = k.Process32NextW(snap, ctypes.byref(e))
    k.CloseHandle(snap)
    return pids


def parents() -> dict[int, int]:
    """pid -> parent pid (the window counts keepfold.exe's python.exe with it)."""
    return dict(_snapshot()) if sys.platform == "win32" else {}


def processes() -> list[tuple[int, str]]:
    """(pid, image path) of every process whose path this user may read."""
    import ctypes
    from ctypes import wintypes as w

    k = _kernel32()
    out = []
    for pid, _ in _snapshot():
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            continue
        buf, n = ctypes.create_unicode_buffer(32768), w.DWORD(32768)
        if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            out.append((pid, buf.value))
        k.CloseHandle(h)
    return out


def in_use(d: Path, procs: list[tuple[int, str]] | None = None) -> list[tuple[int, str]]:
    """Running programs from inside `d` (they lock its files), never this setup itself: a
    one-file exe runs as two processes, the second a child of the first."""
    if procs is None:
        procs = processes() if sys.platform == "win32" else []
    root = os.path.join(os.path.normcase(str(d.resolve())), "")
    me = {os.getpid(), os.getppid()}
    return [
        (pid, path)
        for pid, path in procs
        if pid not in me and os.path.normcase(path).startswith(root)
    ]


def in_use_all(d: Path) -> list[tuple[int, str]]:
    """`in_use` of `d` and of an old Cortex install in another folder (it is replaced too)."""
    old = old_install()
    return in_use(d) + (in_use(old) if old is not None and old != d else [])


def folders(d: Path) -> list[Path]:
    """`d` and an old Cortex install's folder: where `terminate` may end a program."""
    old = old_install()
    return [d] + ([old] if old is not None and old != d else [])


def terminate(pids: list[int], *dirs: Path) -> None:
    """End `pids`; with `dirs`, only a process still running from inside one of them: the list
    is from before the Close dialog, and a pid freed meanwhile may now belong to another
    program."""
    import ctypes
    from ctypes import wintypes as w

    k = _kernel32()
    roots = tuple(os.path.join(os.path.normcase(str(d.resolve())), "") for d in dirs)
    for pid in pids:
        # SYNCHRONIZE | PROCESS_TERMINATE | PROCESS_QUERY_LIMITED_INFORMATION
        h = k.OpenProcess(0x00101001, False, pid)
        if not h:
            continue
        buf, n = ctypes.create_unicode_buffer(32768), w.DWORD(32768)
        same = not roots or (
            k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
            and os.path.normcase(buf.value).startswith(roots)
        )
        if same:
            k.TerminateProcess(h, 1)
            k.WaitForSingleObject(h, 5000)
        k.CloseHandle(h)


def brain_pids() -> set[int]:
    """pids in the discovery files of Keepfold's own brain daemons (~/.keepfold/brains/*.json,
    read only); an unreadable or odd file is skipped, never an error."""
    out = set()
    for js in (Path.home() / ".keepfold" / "brains").glob("*.json"):
        with suppress(OSError, ValueError, KeyError, TypeError):
            out.add(int(json.loads(js.read_text(encoding="utf-8"))["pid"]))
    return out


def end_brains(busy: list[tuple[int, str]], again, *dirs: Path) -> list[tuple[int, str]]:
    """When every busy program is a brain daemon (it idles 20 minutes after any AI use and is
    ours), end them and return `again()`, what still runs; else return `busy` untouched: a
    connected AI app would just start another brain. A brain's venv python.exe launcher (its
    parent, another image) goes with it; the spawner, the same image, does not. Safe: Windows
    drops the brain's lock with it, vault writes are temp file + os.replace, the fold cache is
    only a cache."""
    brains = brain_pids() & {pid for pid, _ in busy}
    if not brains:
        return busy
    path, parent, mine = dict(busy), parents(), set(brains)
    for pid in brains:
        up = parent.get(pid)
        if up in path and os.path.normcase(path[up]) != os.path.normcase(path[pid]):
            mine.add(up)
    if mine != set(path):
        return busy
    terminate(sorted(mine), *dirs)
    return again()


def in_use_text(procs: list[tuple[int, str]]) -> str:
    n = len(procs)
    return (
        f"Keepfold is in use by {n} program{'s' * (n != 1)} (the Keepfold connection of AI "
        "apps such as Claude, or the browsing receiver)."
    )


def run(args: list, env: dict, say, cwd: Path | None = None) -> None:
    say("running: " + subprocess.list2cmdline([str(a) for a in args]))
    p = subprocess.Popen(
        [str(a) for a in args],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        env=env,
        cwd=cwd,
        creationflags=NO_WINDOW,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    error = ""  # the tool's own reason, shown before any advice
    tail: collections.deque = collections.deque(maxlen=40)  # what the plain cause is read from
    for line in p.stdout:
        say(line.rstrip())
        tail.append(line)
        if line.lower().startswith("error:"):
            error = line.strip()
    if p.wait():
        why = setup_errors.cause("".join(tail))
        raise SetupError(
            f"{error + ' ' if error else ''}{Path(str(args[0])).name} stopped "
            f"with exit code {p.returncode}." + (f" {why}" if why else "")
        )


def child_env() -> dict:
    # the app must not inherit PyInstaller's temp-folder variables (they vanish when we exit)
    return {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}


def start_app(d: Path) -> None:
    subprocess.Popen(
        [str(app_exe.path(d)), *app_exe.ENTRY], env=child_env(), creationflags=DETACHED
    )
