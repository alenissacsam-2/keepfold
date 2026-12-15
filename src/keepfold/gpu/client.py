"""R64 T3: the parent's side of the GPU embedding child (`worker.py`). `open(preset)` applies every
D7 check and starts the child, or returns None; `Embedder` wraps it as fastembed's `embed(texts)`
and finishes a run on the CPU when the child is gone (crash, bad frame, a yield to a local LLM).
Only bulk work uses it (`semantic._capped_load`). Note text is only ever written to the child's
stdin: no log line, no file and no exception message in this module holds any (D9)."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import struct
import subprocess
import sys
import threading
import time
import weakref
from collections.abc import Callable, Iterable, Iterator
from typing import Any

import numpy as np

from keepfold import atomic
from keepfold._proc import NO_WINDOW
from keepfold.gpu import detect, worker

log = logging.getLogger(__name__)

HANDSHAKE = 120  # seconds the child gets to load the model and say hello (D9; 24 s on a busy box)
POLL = 15  # seconds between asking whether a local LLM has loaded (D8)
RECENT = 60  # a yield file touched this recently: an LLM is loading, so do not start (D8)
MAX_DIM = 65536
PRIORITY = NO_WINDOW  # D10: the child lowers itself after its hello (worker._lower)


class GpuGone(Exception):
    """The child cannot serve: its message is a type name or a fixed word, never a text."""


def _yield_file():
    return detect.gpu_dir() / "yield"


def yield_now() -> None:
    """D8: tell any GPU embedding run, in this process or another, that a local LLM is about to
    load: the run finishes on the CPU. Never raises (it sits in front of the LLM's own start)."""
    with contextlib.suppress(OSError):
        _yield_file().parent.mkdir(parents=True, exist_ok=True)
        _yield_file().touch()


def _yield_mtime() -> float:
    try:
        return _yield_file().stat().st_mtime
    except OSError:
        return 0.0


def _llm_loaded() -> bool:
    """True when the local runner holds its model now. Cannot tell: True (stay off the GPU)."""
    try:
        from keepfold import localllm

        return localllm.find_loaded() is not None
    except Exception:
        return True


def _fail(why: str) -> None:
    """D9: say why this run is on the CPU, for doctor (`last.json`); the type name only."""
    log.warning("GPU embedding not used: %s", why)
    with contextlib.suppress(OSError):
        detect.gpu_dir().mkdir(parents=True, exist_ok=True)
        atomic.replace(detect.gpu_dir() / "last.json", json.dumps({"ts": time.time(), "why": why}))


def _end(p: subprocess.Popen, lock_fd: int) -> None:
    """End the child (stdin EOF, then kill), which frees its VRAM; release the machine lock."""
    with contextlib.suppress(OSError):
        p.stdin.close()
    try:
        p.wait(3)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait(3)
    with contextlib.suppress(OSError):
        p.stdout.close()
    with contextlib.suppress(OSError):
        os.close(lock_fd)


class Client:
    """One started child. `embed(texts)` is one frame: the rows of one batch. Raises GpuGone."""

    def __init__(self, p: subprocess.Popen, lock_fd: int):
        self.p = p
        self.seen = _yield_mtime()
        self.checked = time.monotonic()
        self._fin = weakref.finalize(self, _end, p, lock_fd)  # also runs at exit

    def close(self) -> None:
        self._fin()  # runs once

    def _watch(self) -> None:
        """D8, before each batch: a touched yield file, or (every POLL s) a loaded LLM, is final."""
        if _yield_mtime() != self.seen:
            raise GpuGone("Yield")
        if time.monotonic() - self.checked >= POLL:
            self.checked = time.monotonic()
            if _llm_loaded():
                raise GpuGone("Yield")

    def _read(self, n: int) -> bytes:
        # shortcut: a pipe read has no timeout, so a hung child (not a dead one) hangs the run;
        # add a watchdog thread when that is seen
        got = self.p.stdout.read(n)
        if len(got) != n:
            raise GpuGone("ChildExited")
        return got

    def embed(self, texts: list[str]) -> np.ndarray:
        self._watch()
        try:
            self.p.stdin.write(json.dumps({"texts": texts}).encode() + b"\n")
            self.p.stdin.flush()
            n, d = struct.unpack("<II", self._read(8))
            if n != len(texts) or not 0 < d <= MAX_DIM:
                raise GpuGone("BadFrame")
            return (
                np.frombuffer(self._read(4 * n * d), dtype="<f4").reshape(n, d).astype(np.float32)
            )
        except (OSError, ValueError, struct.error) as e:  # a closed or broken pipe
            raise GpuGone(type(e).__name__) from None


class Embedder:
    """fastembed's `embed(texts, batch_size)` over a `Client`: float32 rows in order, one per text.
    The texts are already prefixed (`semantic._prefixed`). On GpuGone it ends the child, calls
    `cpu_load()` once, and serves the rest of the run on that (batch_size goes to it as given)."""

    def __init__(self, client: Client, cpu_load: Callable[[], Any]):
        self.client, self.cpu_load, self.cpu = client, cpu_load, None
        weakref.finalize(self, client.close)

    def embed(
        self, texts: str | Iterable[str], batch_size: int | None = None, **kw: Any
    ) -> Iterator[np.ndarray]:
        docs = [texts] if isinstance(texts, str) else list(texts)
        i = 0
        while self.cpu is None and i < len(docs):
            try:
                rows = self.client.embed(docs[i : i + worker.BATCH])
            except GpuGone as gone:
                self._fall_back(str(gone))
                break
            yield from rows
            i += worker.BATCH
        if self.cpu is not None and i < len(docs):
            yield from self.cpu.embed(
                docs[i:], **({} if batch_size is None else {"batch_size": batch_size}), **kw
            )

    def _fall_back(self, why: str) -> None:
        self.client.close()  # the child's VRAM goes first, then the CPU copy loads
        if why != "Yield":  # a yield is the owner's rule at work, not a fault for doctor
            _fail(why)
        self.cpu = self.cpu_load()
        if not self.cpu:
            raise RuntimeError("the CPU model did not load")

    def close(self) -> None:
        self.client.close()


def _hello(p: subprocess.Popen) -> dict:
    box: list[bytes] = []
    t = threading.Thread(target=lambda: box.append(p.stdout.readline()), daemon=True)
    t.start()
    t.join(HANDSHAKE)
    if t.is_alive():
        p.kill()  # also ends the reader thread
        raise GpuGone("HandshakeTimeout")
    try:
        hello = json.loads(box[0])
    except IndexError, ValueError:
        raise GpuGone("ChildExited" if not box or not box[0] else "BadFrame") from None
    if not isinstance(hello, dict) or hello.get("ok") is not True:
        why = hello.get("why") if isinstance(hello, dict) else None
        raise GpuGone(
            why if isinstance(why, str) and re.fullmatch(r"\w{1,60}", why) else "BadFrame"
        )
    return hello


def open(preset: str, cmd: list[str] | None = None) -> Client | None:  # noqa: A001
    """Start the GPU child for `preset`, or None: no sealed pack, the preset is not allowed
    (`gpu`, `gpu_mb`), KEEPFOLD_GPU=0, no usable GPU or free VRAM below `gpu_mb`, a local LLM
    loaded or loading, another process holds the machine lock (D7), or the child failed to start
    or to say hello in HANDSHAKE seconds (D9: last.json). `cmd` replaces the worker's command."""
    if os.environ.get("KEEPFOLD_GPU") == "0":
        return None
    from keepfold import brain_host, semantic

    spec = semantic.PRESETS.get(preset) or {}
    if not spec.get("gpu") or not spec.get("gpu_mb"):
        return None
    s = detect.state()
    if s["pack"] is None or not s["usable"] or s["free_mb"] < spec["gpu_mb"]:
        return None
    if time.time() - _yield_mtime() < RECENT or _llm_loaded():
        return None
    if (fd := brain_host._lock(detect.gpu_dir() / "lock")) is None:
        return None
    try:
        p = subprocess.Popen(
            cmd
            or [
                sys.executable,
                "-m",
                "keepfold.gpu.worker",
                preset,
                str(s["pack"]),
                str(spec["gpu_mb"]),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=PRIORITY,
        )
    except OSError as e:
        os.close(fd)
        _fail(type(e).__name__)
        return None
    c = Client(p, fd)  # owns the child and the lock from here
    try:
        hello = _hello(p)
    except GpuGone as e:
        c.close()
        _fail(str(e))
        return None
    log.info("GPU embedding: %s on onnxruntime %s", hello.get("providers"), hello.get("ort"))
    with contextlib.suppress(OSError):
        (detect.gpu_dir() / "last.json").unlink()  # doctor: the last run did not fall back
    return c
