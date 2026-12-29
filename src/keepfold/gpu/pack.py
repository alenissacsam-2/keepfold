"""The optional GPU pack, onnxruntime-gpu plus NVIDIA's CUDA 13 and cuDNN wheels, installed
into its own folder under ~/.keepfold/gpu (never into Keepfold's env: the CPU wheel and the GPU
wheel are the same module). Only `keepfold model download --gpu` calls `install`."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

from keepfold._proc import NO_WINDOW
from keepfold.gpu import detect

REQUIREMENTS = Path(__file__).with_name("requirements-cuda.txt")
MARKER = ".complete"
SEAL_TIMEOUT = 180

# A one-node Identity model: a real session on it proves a provider loaded (the worker too).
IDENTITY = (
    b'\x08\x08\x12\x00:7\n\x10\n\x01x\x12\x01y"\x08Identity\x12\x01gZ\x0f\n\x01x\x12\n'
    b"\n\x08\x08\x01\x12\x04\n\x02\x08\x01b\x0f\n\x01y\x12\n\n\x08\x08\x01\x12\x04\n\x02"
    b"\x08\x01B\x04\n\x00\x10\r"
)

# A child that imports the pack the way the worker will: onnxruntime from the pack folder itself,
# then `preload_dlls("")`, which loads the pack's own nvidia DLLs (the provider DLL is loaded with
# the plain search order, so `os.add_dll_directory` never reaches its cuBLAS dependencies). A CUDA
# provider name in `get_available_providers` proves nothing, so the seal opens a real session on a
# one-node Identity model and checks that CUDA holds it.
SEAL = r"""
import os, sys
pack = sys.argv[1]
sys.path.insert(0, pack)
import onnxruntime as ort
assert os.path.realpath(ort.__file__).startswith(os.path.realpath(pack)), "wrong onnxruntime"
ort.preload_dlls(directory="")
IDENTITY = (@IDENTITY@)
got = ort.InferenceSession(IDENTITY, providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
assert got.get_providers()[0] == "CUDAExecutionProvider", "CUDA did not load (see the lines above)"
print(ort.__version__)
""".replace("@IDENTITY@", repr(IDENTITY))


def ort_version() -> str:
    """The onnxruntime-gpu pin of requirements-cuda.txt."""
    m = re.search(
        r"^onnxruntime-gpu==(\S+)", REQUIREMENTS.read_text(encoding="utf-8"), re.MULTILINE
    )
    assert m, "requirements-cuda.txt has no onnxruntime-gpu pin"
    return m[1]


def folder() -> Path:
    return detect.gpu_dir() / f"ort-{ort_version()}"


def installed() -> bool:
    return (folder() / MARKER).is_file()


def _uv() -> tuple[str | None, Path | None]:
    from keepfold import update

    d = update.install_dir()
    uv = str(d / "uv.exe") if d and (d / "uv.exe").is_file() else shutil.which("uv")
    return uv, d


def refusal(run=subprocess.run) -> str | None:
    """A plain sentence for why the pack cannot be installed here, else None."""
    if sys.platform == "darwin":
        return "The GPU pack is for NVIDIA graphics cards on Windows and Linux; this Mac has none."
    if platform.machine().lower() in ("arm64", "aarch64"):
        return "The GPU pack is for x86-64 computers; this ARM computer is not supported."
    if getattr(sys, "frozen", False) and sys.platform != "win32":
        return "The GPU pack needs the uv install of Keepfold; this app cannot run it."
    s = detect.state(run)
    if s["name"] is None:
        return (
            "No NVIDIA graphics card was found (nvidia-smi did not answer), so there is "
            "nothing to speed up."
        )
    if not s["usable"]:
        return (
            f"The NVIDIA driver is too old for the GPU pack ({s['why']}). Update the driver "
            "from nvidia.com, then run this again."
        )
    if _uv()[0] is None:
        return (
            "uv is not on PATH, so the GPU pack cannot be installed. Install uv, then run this "
            "again."
        )
    return None


def _env(d: Path | None, target: Path) -> dict[str, str]:
    env = dict(os.environ, UV_NATIVE_TLS="1")
    if "UV_CACHE_DIR" not in env and d:  # a user's own choice (say a roomier drive) wins
        env["UV_CACHE_DIR"] = str(d / "cache")
    if os.name != "nt":
        libs = [str(p) for p in target.glob("nvidia/*/lib")]
        # no empty entry: a trailing separator would put the current folder on the search path
        old = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = os.pathsep.join(p for p in [*libs, old] if p)
    return env


def install_command(uv: str, target: Path, constraints: bool) -> list[str]:
    cmd = [
        uv,
        "pip",
        "install",
        "--python",
        sys.executable,
        "--target",
        str(target),
        "--no-deps",
        "--require-hashes",
        "-r",
        str(REQUIREMENTS),
    ]
    return cmd + ["-c", "constraints.txt"] if constraints else cmd


def install(say=print, run=subprocess.run) -> None:
    """Install into `folder()`, seal it with a child that imports it, write the marker. Any
    failure removes the half-installed folder and raises."""
    if installed():
        say("the GPU pack is already installed")
        return
    if why := refusal(run):
        raise RuntimeError(why)
    uv, d = _uv()
    target = folder()
    shutil.rmtree(target, ignore_errors=True)  # a half-installed leftover
    constraints = bool(d and (d / "constraints.txt").is_file())
    # the installer's pins, relative and run in `d`: uv splits a -c path on spaces (uv#22290)
    cwd = str(d) if constraints else None
    try:
        say(
            f"installing onnxruntime {ort_version()} and NVIDIA's CUDA libraries (about 1.2 GB) ..."
        )
        run(
            install_command(uv, target, constraints),
            check=True,
            env=_env(d, target),
            cwd=cwd,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
        say("checking the pack ...")
        got = run(
            [sys.executable, "-c", SEAL, str(target)],
            capture_output=True,
            text=True,
            timeout=SEAL_TIMEOUT,
            env=_env(d, target),
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
        )
        if got.returncode:
            tail = (got.stderr or "").strip().splitlines()[-1:] or ["no reason given"]
            raise RuntimeError(f"the pack did not load ({tail[0][:200]})")
        (target / MARKER).write_text(ort_version() + "\n", encoding="utf-8")
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise


def remove() -> bool:
    """Delete every pack folder; True when there was one."""
    gone = False
    for p in detect.gpu_dir().glob("ort-*"):
        shutil.rmtree(p)
        gone = True
    return gone
