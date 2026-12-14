"""R64 T3: the GPU embedding child, `python -m keepfold.gpu.worker PRESET PACK GPU_MB`. It loads the
preset's model on the CUDA provider from the GPU pack and answers one batch per stdin line (D11):
stdin, a JSON line `{"texts": [...]}` (already prefixed by the parent); stdout, an 8-byte header
(uint32 n, uint32 d, little-endian) then n*d float32 rows. The first stdout line is the hello,
`{"ok": true, "providers", "ort"}` or `{"ok": false, "why": <exception type name>}`. EOF on stdin
ends it, so a dead parent never leaves a child holding the GPU. Note text never reaches stderr, a
log or a file: this module prints nothing, and the parent sends its stderr to DEVNULL."""
from __future__ import annotations

import json
import os
import struct
import sys
from collections.abc import Callable
from typing import BinaryIO

import numpy as np

BATCH = 32  # the GPU batch for both presets (G0); the CPU fallback keeps the preset's own


def serve(inp: BinaryIO, out: BinaryIO, embed: Callable[..., np.ndarray], hello: dict,
          then: Callable[[], None] = lambda: None) -> None:
    """Write `hello`, call `then`, then answer each line of `inp` with `embed(texts,
    batch_size=BATCH)` until EOF. An exception ends the child with no reply (the parent reads EOF
    as a crash)."""
    out.write(json.dumps(hello).encode() + b"\n")
    out.flush()
    then()
    for line in inp:
        rows = np.ascontiguousarray(embed(json.loads(line)["texts"], batch_size=BATCH),
                                    dtype="<f4")
        out.write(struct.pack("<II", *rows.shape) + rows.tobytes())
        out.flush()


def _session(model):
    """The onnxruntime session under a fastembed or `_Light` model, else None."""
    for _ in range(4):
        if hasattr(model, "get_providers"):
            return model
        model = getattr(model, "model", None)
    return None


def start(preset: str, pack: str, gpu_mb: int) -> tuple[Callable[..., np.ndarray], dict]:
    """Load `preset` on CUDA from the pack folder `pack`: (embed(texts, batch_size) -> rows,
    hello). Raises on any failure. No `add_dll_directory` and no DLL glob: ORT loads its provider
    with the plain search order, so `preload_dlls("")` (it finds the pack's nvidia folder from
    onnxruntime's own location) does the work, and a real session proves CUDA holds the model."""
    sys.path.insert(0, pack)  # before any import of onnxruntime: the pack's copy, not the CPU wheel
    import onnxruntime as ort

    if not os.path.realpath(ort.__file__).startswith(os.path.realpath(pack)):
        raise ImportError("wrong onnxruntime")
    ort.preload_dlls(directory="")
    from keepfold import semantic
    from keepfold.gpu import pack as packmod

    cuda = ("CUDAExecutionProvider", {"device_id": 0, "gpu_mem_limit": gpu_mb * 1024 * 1024})
    got = ort.InferenceSession(packmod.IDENTITY, providers=[cuda, "CPUExecutionProvider"])
    if got.get_providers()[0] != "CUDAExecutionProvider":
        raise RuntimeError("CUDA did not load")
    semantic.PROVIDERS = [cuda, "CPUExecutionProvider"]
    model = semantic._load_model(preset)
    sess = _session(model)
    if sess is None or sess.get_providers()[0] != "CUDAExecutionProvider":
        raise RuntimeError("the model is not on CUDA")  # providers did not reach the session
    return (lambda texts, batch_size: np.asarray(list(model.embed(texts, batch_size=batch_size)),
                                                 dtype=np.float32),
            {"ok": True, "providers": sess.get_providers(), "ort": ort.__version__})


def _lower() -> None:
    """D10, only after the hello: started below normal, a busy box starved the model load past the
    handshake (14 Dec, all cores busy: hello in 1125 s below normal, 24 s at normal)."""
    if hasattr(os, "nice"):
        os.nice(10)
    elif sys.platform == "win32":
        import ctypes
        k = ctypes.windll.kernel32
        k.SetPriorityClass(k.GetCurrentProcess(), 0x00004000)  # BELOW_NORMAL_PRIORITY_CLASS


def main(argv: list[str] | None = None) -> None:
    preset, pack, gpu_mb = (argv if argv is not None else sys.argv[1:])[:3]
    out = sys.stdout.buffer
    sys.stdout = sys.stderr  # a stray print from a library must not corrupt the frames
    try:
        embed, hello = start(preset, pack, int(gpu_mb))
    except Exception as e:  # the type name only: a message could hold a path or text
        out.write(json.dumps({"ok": False, "why": type(e).__name__}).encode() + b"\n")
        out.flush()
        return
    serve(sys.stdin.buffer, out, embed, hello, then=_lower)


if __name__ == "__main__":
    main()
