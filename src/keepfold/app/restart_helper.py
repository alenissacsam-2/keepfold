"""The Setup wizard's Restart helper (Windows): after the owner says yes, end an AI app's
processes and open it again from the Start menu. `keepfold.app.wizard` re-exports every name."""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time

from keepfold import ai_apps
from keepfold.app import actions

__all__ = [
    "RESTART",
    "RESTART_WAIT_S",
    "CLOSE_ASK_S",
    "_PS",
    "_image_paths",
    "_apps_running",
    "running",
    "_wait",
    "restart",
]


# The AI apps it restarts: (Start menu name, folders their program runs from). Claude Code's own
# claude.exe runs from ~/.local/bin, never from these, so a terminal chat is never ended.
RESTART = {
    "claude-desktop": ("Claude", ("\\AnthropicClaude\\", "\\WindowsApps\\Claude_")),
    "cursor": ("Cursor", ("\\Programs\\cursor\\",)),
    "vscode": ("Visual Studio Code", ("\\Microsoft VS Code\\",)),
}
RESTART_WAIT_S = 15
CLOSE_ASK_S = 5  # how long an app asked to close gets before it is ended
_PS = ["powershell", "-NoProfile", "-NonInteractive", "-Command"]


def _image_paths() -> list[tuple[int, str]]:
    """(pid, full exe path) of each process this user may query (Windows): Win32 calls, never
    a program, since a page load asks it. Raises OSError when there is no list."""
    from ctypes import wintypes as w

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.K32EnumProcesses.argtypes = (ctypes.POINTER(w.DWORD), w.DWORD, ctypes.POINTER(w.DWORD))
    k.OpenProcess.restype = w.HANDLE
    k.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    k.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD))
    k.CloseHandle.argtypes = (w.HANDLE,)
    n, got = 2048, w.DWORD()
    while True:  # a full array may have cut the list short: ask again with a bigger one
        pids = (w.DWORD * n)()
        if not k.K32EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(got)):
            raise OSError("no process list")
        if got.value < ctypes.sizeof(pids):
            break
        n *= 2
    out, buf = [], ctypes.create_unicode_buffer(1024)
    for pid in pids[: got.value // ctypes.sizeof(w.DWORD)]:
        if not (h := k.OpenProcess(0x1000, False, pid)):  # PROCESS_QUERY_LIMITED_INFORMATION
            continue
        size = w.DWORD(len(buf))
        if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            out.append((pid, buf.value))
        k.CloseHandle(h)
    return out


def _apps_running() -> list[tuple[int, str]]:
    """(pid, RESTART id) of each process running from a RESTART folder (by path: the Claude
    Code CLI is a claude.exe too); [] off Windows or when the list cannot be read."""
    if sys.platform != "win32":
        return []
    try:
        procs = _image_paths()
    except OSError:
        return []

    def app(path: str) -> str | None:
        p = path.casefold()
        return next(
            (i for i, (_, fs) in RESTART.items() if any(f.casefold() in p for f in fs)), None
        )

    return [(pid, a) for pid, path in procs if (a := app(path))]


def running(ids) -> list[str]:
    """Which of these apps run now: the Restart helper's rows."""
    procs = _apps_running() if ids else []
    return [i for i in ids if any(a == i for _, a in procs)]


def _wait(id: str, up: bool, secs: float | None = None) -> bool:
    """Wait until app `id` runs (`up`) or has closed, for `secs`; False on timeout."""
    deadline = time.monotonic() + (RESTART_WAIT_S if secs is None else secs)
    while (id in running([id])) != up:
        if time.monotonic() > deadline:
            return False
        time.sleep(0.5)
    return True


def restart(job, id: str) -> dict:
    """The Restart helper, after the user said yes: end the app's processes, then open it again
    from the Start menu (shell:AppsFolder), and check it runs."""
    if id not in RESTART or sys.platform != "win32":
        raise ValueError("Keepfold can restart Claude Desktop, Cursor and VS Code on Windows.")
    name = RESTART[id][0]
    if pids := [p for p, a in _apps_running() if a == id]:
        job.say(f"closing {name}")
        which = [x for p in pids for x in ("/PID", str(p))]
        # asked first, so an editor can keep unsaved work; forced only if it is still open (an
        # app that closes to the tray, as Claude Desktop does)
        ai_apps._run(["taskkill", "/T", *which], timeout=30)
        if not _wait(id, False, CLOSE_ASK_S):
            ai_apps._run(["taskkill", "/T", "/F", *which], timeout=30)
        if not _wait(id, False):
            return {
                "ok": False,
                "lines": [f"{name} did not close. Quit it yourself, then open it again."],
            }
    ok, out = ai_apps._run(
        [*_PS, f"(Get-StartApps | Where-Object Name -eq '{name}' | Select-Object -First 1).AppID"],
        timeout=30,
    )
    app = out.strip().splitlines()[-1].strip() if ok and out.strip() else ""
    if not app:
        return {"ok": False, "lines": [f"{name} is closed. Open it again from the Start menu."]}
    job.say(f"opening {name}")
    from keepfold._proc import NO_WINDOW

    try:
        actions._popen(
            ["explorer.exe", f"shell:AppsFolder\\{app}"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=NO_WINDOW,
        )
    except OSError as e:
        return {
            "ok": False,
            "lines": [
                f"{name} is closed and did not open again ({e}). Open it from the Start menu."
            ],
        }
    if not _wait(id, True):
        return {"ok": False, "lines": [f"{name} did not open again. Open it from the Start menu."]}
    return {"ok": True, "lines": [f"{name} restarted."]}
