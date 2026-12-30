"""What NVIDIA GPU this machine has, read from `nvidia-smi`. Only `state` starts a process,
never an import; any failure reads as "no NVIDIA GPU found"."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from keepfold import kfhome
from keepfold._proc import NO_WINDOW

MIN_DRIVER = 580
NONE = "no NVIDIA GPU found"
QUERY = "--query-gpu=name,driver_version,memory.total,memory.free"


def gpu_dir() -> Path:
    return kfhome.home() / "gpu"


def _exe() -> str | None:
    if found := shutil.which("nvidia-smi"):
        return found
    root = os.environ.get("SystemRoot")
    p = Path(root) / "System32" / "nvidia-smi.exe" if root else None
    return str(p) if p and p.is_file() else None


def _read(run) -> tuple[str, str, int, int] | None:
    if not (exe := _exe()):
        return None
    try:
        got = run(
            [exe, QUERY, "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
        if got.returncode:
            return None
        name, driver, total, free = (x.strip() for x in got.stdout.splitlines()[0].split(","))
        int(driver.split(".")[0])
        return name, driver, int(total), int(free)
    except OSError, subprocess.SubprocessError, ValueError, IndexError:
        return None


def last_failure() -> str | None:
    """`why` of the last GPU run that fell back to the CPU (`last.json`), else None."""
    try:
        return str(json.loads((gpu_dir() / "last.json").read_text(encoding="utf-8"))["why"])
    except OSError, ValueError, KeyError, TypeError:
        return None


def state(run=subprocess.run) -> dict:
    """name, driver, vram_mb, free_mb, pack (a sealed `ort-*` folder or None), usable, why."""
    packs = [d for d in sorted(gpu_dir().glob("ort-*")) if (d / ".complete").is_file()]
    out = {
        "name": None,
        "driver": None,
        "vram_mb": 0,
        "free_mb": 0,
        "pack": packs[0] if packs else None,
        "usable": False,
        "why": NONE,
    }
    if got := _read(run):
        out.update(name=got[0], driver=got[1], vram_mb=got[2], free_mb=got[3])
        major = int(got[1].split(".")[0])
        out.update(
            usable=major >= MIN_DRIVER,
            why="" if major >= MIN_DRIVER else f"driver {got[1]} is below {MIN_DRIVER}",
        )
    return out
