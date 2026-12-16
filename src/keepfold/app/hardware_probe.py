"""This computer's graphics and memory size, as the Setup wizard shows it. Read once and kept:
the machine does not change while the app runs. `keepfold.app.wizard` re-exports every name."""

from __future__ import annotations

import ctypes
import functools
import os
import platform
import re
import sys
from pathlib import Path

from keepfold import ai_apps
from keepfold.i18n import t

__all__ = [
    "_vram_gb",
    "_ram_gb",
    "_amd_vram_gb",
    "hardware",
    "hardware_label",
]


def _vram_gb() -> float | None:
    """The largest NVIDIA GPU's memory, from nvidia-smi; None without one."""
    if ai_apps._which("nvidia-smi") is None:
        return None
    ok, out = ai_apps._run(
        ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"], timeout=10
    )
    mib = [float(x) for x in out.split() if x.replace(".", "", 1).isdigit()] if ok else []
    return round(max(mib) / 1024, 1) if mib else None


def _ram_gb() -> float | None:
    """Total memory in GB, or None when the OS does not say."""
    try:
        if sys.platform == "win32":

            class Mem(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    *(
                        (n, ctypes.c_ulonglong)
                        for n in (
                            "ullAvailPhys",
                            "ullTotalPageFile",
                            "ullAvailPageFile",
                            "ullTotalVirtual",
                            "ullAvailVirtual",
                            "ullAvailExtendedVirtual",
                        )
                    ),
                ]

            m = Mem()
            m.dwLength = ctypes.sizeof(Mem)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return None
            return round(m.ullTotalPhys / 2**30, 1)
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30, 1)
    except AttributeError, OSError, ValueError:
        return None


def _amd_vram_gb(drm: Path = Path("/sys/class/drm")) -> float | None:
    """The largest AMD GPU's memory, from the amdgpu driver's sysfs file (bytes); None
    without one, or when it is under 2 GB (an APU's carve-out of RAM: the RAM rule fits it)."""
    sizes = []
    for f in drm.glob("card*/device/mem_info_vram_total"):
        try:
            sizes.append(int(f.read_text().strip()))
        except OSError, ValueError:
            continue
    return round(max(sizes) / 2**30, 1) if sizes and max(sizes) >= 2 * 2**30 else None


@functools.cache  # nvidia-smi or a RAM query: the machine does not change while the app runs
def hardware() -> dict:
    """This computer's model memory: NVIDIA, Apple unified, AMD, else RAM. English label; see
    `hardware_label`."""
    if (gb := _vram_gb()) is not None:
        return {"kind": "gpu", "gb": gb, "label": f"{gb:g} GB of graphics memory (NVIDIA)"}
    # Apple Silicon's GPU uses the RAM itself (unified memory)
    if sys.platform == "darwin" and platform.machine() == "arm64" and (gb := _ram_gb()):
        return {"kind": "gpu", "gb": gb, "label": f"{gb:g} GB of unified memory (Apple Silicon)"}
    if sys.platform.startswith("linux") and (gb := _amd_vram_gb()) is not None:
        return {"kind": "gpu", "gb": gb, "label": f"{gb:g} GB of graphics memory (AMD)"}
    gb = _ram_gb()
    none = (
        "no NVIDIA graphics card found" if sys.platform == "win32" else "no graphics memory found"
    )
    return {
        "kind": "ram",
        "gb": gb,
        "label": f"{gb:g} GB of memory ({none})" if gb else "memory size unknown",
    }


def hardware_label(label: str) -> str:
    """`hardware()["label"]` (English, cached) in the app's language."""
    m = re.fullmatch(r"([\d.]+) GB of (.*)", label)
    gb, rest = (m[1], m[2]) if m else ("", label)
    words = {
        "graphics memory (NVIDIA)": lambda: t("{gb} GB of graphics memory (NVIDIA)", gb=gb),
        "unified memory (Apple Silicon)": lambda: t(
            "{gb} GB of unified memory (Apple Silicon)", gb=gb
        ),
        "graphics memory (AMD)": lambda: t("{gb} GB of graphics memory (AMD)", gb=gb),
        "memory (no NVIDIA graphics card found)": lambda: t(
            "{gb} GB of memory (no NVIDIA graphics card found)", gb=gb
        ),
        "memory (no graphics memory found)": lambda: t(
            "{gb} GB of memory (no graphics memory found)", gb=gb
        ),
    }
    if rest in words and m:
        return words[rest]()
    return t("memory size unknown") if label == "memory size unknown" else label
