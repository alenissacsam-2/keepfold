"""Whether a process id names a live process, and what runs now. Stdlib only: the app, the vault
lock and (later) the hook's brain client ask `alive`; the hourly tidy and the local-state mover
ask `snapshot`."""

from __future__ import annotations

import os
import subprocess
import sys


def alive(pid: int) -> bool:
    if pid == os.getpid():
        return True
    if not 0 < pid < 2**31:  # 0 and -n name process groups on POSIX, Idle on Windows
        return False
    if os.name == "nt":
        # os.kill(pid, 0) would terminate the process on Windows; query it instead.
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5  # access denied: it exists
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def snapshot() -> list[tuple[int, int, str]]:
    """(pid, parent pid, text) of every process: on Windows a Toolhelp snapshot with the image
    name as the text, elsewhere `ps` with the command line. Raises OSError when it cannot be
    read."""
    if sys.platform != "win32":
        from keepfold._proc import NO_WINDOW

        r = subprocess.run(
            ["ps", "-axo", "pid=,ppid=,command="],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
        if r.returncode:
            raise OSError("ps failed")
        out = []
        for line in r.stdout.splitlines():
            pid, ppid, *text = line.split(None, 2)
            out.append((int(pid), int(ppid), text[0] if text else ""))
        return out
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

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = w.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = (w.DWORD, w.DWORD)
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = (w.HANDLE, ctypes.POINTER(Entry))
    k.CloseHandle.argtypes = (w.HANDLE,)
    snap = k.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == w.HANDLE(-1).value:
        raise OSError("no process snapshot")
    out, e = [], Entry()
    e.dwSize = ctypes.sizeof(Entry)
    ok = k.Process32FirstW(snap, ctypes.byref(e))
    while ok:
        out.append((e.th32ProcessID, e.th32ParentProcessID, e.szExeFile))
        ok = k.Process32NextW(snap, ctypes.byref(e))
    k.CloseHandle(snap)
    return out
