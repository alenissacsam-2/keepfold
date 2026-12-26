"""Child process of test_mail_scale: imports one .mbox as a dry run and prints the peak memory,
the seconds and the counts as one JSON line. Arguments: the .mbox, then a vault folder."""

import json
import sys
import time
from pathlib import Path

from keepfold import sources
from keepfold.life_sources import mail_source
from keepfold.vault import Vault


def peak_bytes() -> int:
    """The most memory this process has held."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                *[(f"more{i}", ctypes.c_size_t) for i in range(7)],
            ]

        got = Counters()
        got.cb = ctypes.sizeof(got)
        kernel, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(got), got.cb)
        return got.PeakWorkingSetSize
    if sys.platform.startswith("linux"):
        # not ru_maxrss: a child started by vfork (subprocess does) takes its parent's peak at
        # exec, so under pytest it read the test worker's 1.1 GB; VmHWM is this process's own
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return int(line.split()[1]) * 1024  # kilobytes
    import resource

    kilo = 1 if sys.platform == "darwin" else 1024  # macOS reports bytes, Linux kilobytes
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * kilo


if __name__ == "__main__":
    start = time.perf_counter()
    report = sources.run(
        Vault(Path(sys.argv[2])), mail_source(Path(sys.argv[1])), sources.Audience.LOCAL, True
    )
    print(
        json.dumps(
            {
                "peak_mb": peak_bytes() / 2**20,
                "seconds": time.perf_counter() - start,
                "read": report["read"],
                "items": report["items"],
            }
        )
    )
