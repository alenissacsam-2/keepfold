"""Child process of tests/test_archive_safety.py: runs every archive reader on one archive and
prints {reader: [outcome, peak bytes so far]} as JSON. A fresh process, so the peak is real."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path


def _peak() -> int:
    """Peak resident memory of this process so far, in bytes."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [
                (n, ctypes.c_size_t)
                for n in ("peak", "ws", "qpp", "qp", "qnpp", "qnp", "pf", "peakpf")
            ]

        c = Counters()
        c.cb = ctypes.sizeof(c)
        k = ctypes.WinDLL("kernel32")
        k.GetCurrentProcess.restype = wintypes.HANDLE
        ps = ctypes.WinDLL("psapi")
        ps.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        ps.GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), ctypes.sizeof(c))
        return c.peak
    import resource

    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss if sys.platform == "darwin" else rss * 1024


def _readers(box: Path, arc: Path, vault_dir: Path):
    from keepfold import backup, chats, importers, mem_cogx, more_sources, sources
    from keepfold.browse import takeout
    from keepfold.vault import Vault

    vault = Vault(vault_dir)

    def run_source(kind: str):
        src = (
            importers.notes_source(arc)
            if kind == "notes"
            else importers.calendar_source(arc)
            if kind == "calendar"
            else more_sources.SOURCE_OF[kind](arc)
        )
        return sources.run(vault, src, dry_run=True)

    out = {
        "detect": lambda: importers.detect(arc),
        "chats": lambda: chats.import_export(arc, dry_run=True),
        "takeout": lambda: takeout.records(arc),
        "cogx": lambda: list(mem_cogx.read(arc)),
        "restore": lambda: backup.restore(arc, box / "restored"),
    }
    for kind in ("notes", "calendar", "sheets", "whatsapp", "docs", "highlights", "mail"):
        out[kind] = lambda kind=kind: run_source(kind)
    for kind in ("selfchat", "location", "photos", "spotify", "zotero", "anki"):
        out[kind] = lambda kind=kind: run_source(kind)
    return out


def main(arc: str, box: str) -> None:
    arc_p, box_p = Path(arc), Path(box)
    home = box_p / "home"
    home.mkdir(parents=True, exist_ok=True)
    vault_dir = box_p / "vault"
    shutil.copytree(Path(__file__).parent / "fixtures" / "vault_mini", vault_dir)
    subprocess.run(["git", "init", "-q"], cwd=vault_dir, check=True)
    from keepfold.vault import VaultError

    results = {}
    for name, call in _readers(box_p, arc_p, vault_dir).items():
        try:
            got = call()
            results[name] = [f"ok: {str(got)[:300]}", _peak()]
        except VaultError as e:
            results[name] = [f"refused: {e}", _peak()]
        except Exception as e:  # noqa: BLE001 - the probe reports every kind of failure
            results[name] = [f"error: {type(e).__name__}: {e}", _peak()]
    print("PROBE" + json.dumps(results))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
