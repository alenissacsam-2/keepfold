"""Windows thread priority and working-set trim, used by background embedding.

Every function is a no-op on other systems. `model_memory` calls these: background work runs at
below-normal priority, and `_trim` returns freed memory to the OS once no model is held."""

from __future__ import annotations

import sys

__all__ = [
    "_trim",
    "_BELOW_NORMAL",
    "_kernel32",
    "_priority",
    "_threads",
    "_lower",
]


def _trim() -> None:
    """Empty this process's working set (Windows; nothing elsewhere). Its pages go to the
    standby list, where other programs may have them; the next call faults back only what it
    touches. Private bytes do not change: what the process still holds is in them
    (docs/benchmarks/memory.md)."""
    if sys.platform != "win32":
        return
    import ctypes

    k = ctypes.WinDLL("kernel32")  # its own instance: the argtypes below stay local
    k.GetCurrentProcess.restype = ctypes.c_void_p
    k.K32EmptyWorkingSet.argtypes = [ctypes.c_void_p]
    k.K32EmptyWorkingSet(k.GetCurrentProcess())


_BELOW_NORMAL = -1  # THREAD_PRIORITY_BELOW_NORMAL


def _kernel32():
    if sys.platform != "win32":  # callers check first; this also tells ty WinDLL exists here
        raise OSError("kernel32 is Windows only")
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32")  # its own instance: the argtypes below stay local
    H = wintypes.HANDLE
    k.GetCurrentThread.restype = k.OpenThread.restype = H
    k.CreateToolhelp32Snapshot.restype = H
    k.SetThreadPriority.argtypes = [H, ctypes.c_int]
    k.GetThreadPriority.argtypes = k.CloseHandle.argtypes = [H]
    k.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.Thread32First.argtypes = k.Thread32Next.argtypes = [H, ctypes.c_void_p]
    return k


def _priority(p: int) -> int | None:
    """Set this thread's priority (Windows); the one it had, None elsewhere."""
    if sys.platform != "win32":
        return None
    k = _kernel32()
    h = k.GetCurrentThread()
    old = k.GetThreadPriority(h)
    k.SetThreadPriority(h, p)
    return old


def _threads() -> set[int]:
    """The ids of this process's threads (Windows; empty elsewhere)."""
    if sys.platform != "win32":
        return set()
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):  # THREADENTRY32
        _fields_ = [
            ("size", wintypes.DWORD),
            ("usage", wintypes.DWORD),
            ("tid", wintypes.DWORD),
            ("pid", wintypes.DWORD),
            ("base", wintypes.LONG),
            ("delta", wintypes.LONG),
            ("flags", wintypes.DWORD),
        ]

    k = _kernel32()
    snap = k.CreateToolhelp32Snapshot(4, 0)  # TH32CS_SNAPTHREAD
    if not snap or snap == ctypes.c_void_p(-1).value:
        return set()
    out, e, pid = set(), Entry(), k.GetCurrentProcessId()
    e.size = ctypes.sizeof(Entry)
    try:
        ok = k.Thread32First(snap, ctypes.byref(e))
        while ok:
            if e.pid == pid:
                out.add(e.tid)
            ok = k.Thread32Next(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    return out


def _lower(tids) -> None:
    """Below-normal priority for these threads of this process (Windows)."""
    if not tids:
        return
    k = _kernel32()
    for t in tids:
        if h := k.OpenThread(0x0020, False, t):  # THREAD_SET_INFORMATION
            k.SetThreadPriority(h, _BELOW_NORMAL)
            k.CloseHandle(h)
