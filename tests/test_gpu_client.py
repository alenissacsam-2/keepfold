"""R64 T3: the GPU embedding child and its client. CPU fakes only: the child is a Python process
running `worker.serve` with a numpy fake embedder. No GPU, no pack, no model, no download."""

from __future__ import annotations

import io
import json
import logging
import struct
import subprocess
import sys
import time

import numpy as np
import pytest
from typer.testing import CliRunner

from keepfold import brain_host, cli, semantic
from keepfold.gpu import client, detect, worker

SECRET = "SECRET-NOTE-TEXT-7731"

# the fake child: a row of (len, 1, 0.5) per text, in the frames' order; MODE picks a misbehaviour
CHILD = r"""
import json, struct, sys, time
import numpy as np
from keepfold.gpu import worker
mode = sys.argv[1]
if mode == "hello-fail":
    sys.stdout.buffer.write(b'{"ok": false, "why": "ImportError"}\n'); sys.exit(0)
if mode == "silent":
    time.sleep(60)
calls = []
def embed(texts, batch_size):
    assert batch_size == worker.BATCH
    calls.append(1)
    if mode == "die-after-first" and len(calls) == 2:
        sys.exit(3)
    if mode == "bad-frame":
        sys.stdout.buffer.write(struct.pack("<II", 1, 3) + bytes(12)); sys.stdout.buffer.flush()
    return np.array([[len(t), 1.0, 0.5] for t in texts], dtype=np.float32)
worker.serve(sys.stdin.buffer, sys.stdout.buffer, embed,
             {"ok": True, "providers": ["FakeExecutionProvider"], "ort": "0"})
"""


def child(mode: str = "ok") -> list[str]:
    return [sys.executable, "-c", CHILD, mode]


class FakeCpu:
    """Today's capped CPU load: rows of (len, 2, 0)."""

    def __init__(self):
        self.loads = 0
        self.batch_sizes: list[object] = []

    def load(self):
        self.loads += 1
        return self

    def embed(self, texts, batch_size=None, **kw):
        self.batch_sizes.append(batch_size)
        for t in texts:
            yield np.array([len(t), 2.0, 0.0], dtype=np.float32)


@pytest.fixture(autouse=True)
def _gpu(monkeypatch, tmp_path):
    """A usable machine: sealed pack, enough VRAM, preset fast allowed, no LLM, no yield file."""
    monkeypatch.delenv("KEEPFOLD_GPU", raising=False)
    monkeypatch.setattr(
        detect,
        "state",
        lambda *a, **k: {
            "name": "Fake GPU",
            "driver": "610.62",
            "vram_mb": 6000,
            "free_mb": 5000,
            "pack": tmp_path / "ort-x",
            "usable": True,
            "why": "",
        },
    )
    monkeypatch.setitem(semantic.PRESETS["fast"], "gpu", True)
    monkeypatch.setitem(semantic.PRESETS["fast"], "gpu_mb", 800)
    monkeypatch.setattr(client, "_llm_loaded", lambda: False)
    monkeypatch.setattr(client, "HANDSHAKE", 30)
    # below-normal starves a child while other work holds every core: this machine, a test run
    monkeypatch.setattr(client, "PRIORITY", client.NO_WINDOW)


def last() -> dict | None:
    p = detect.gpu_dir() / "last.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def lock_free() -> bool:
    fd = brain_host._lock(detect.gpu_dir() / "lock")
    if fd is None:
        return False
    import os

    os.close(fd)
    return True


# ---- the worker's frames ---------------------------------------------------------------------


def test_serve_writes_hello_then_one_frame_per_line_and_ends_at_eof():
    seen = []

    def embed(texts, batch_size):
        seen.append((texts, batch_size))
        return np.arange(len(texts) * 3, dtype=np.float64).reshape(len(texts), 3)  # not float32

    inp = io.BytesIO(b'{"texts": ["a", "b"]}\n{"texts": ["\\u00e9"]}\n')
    out = io.BytesIO()
    worker.serve(inp, out, embed, {"ok": True})
    hello, rest = out.getvalue().split(b"\n", 1)
    assert json.loads(hello) == {"ok": True}
    assert struct.unpack("<II", rest[:8]) == (2, 3)
    assert np.frombuffer(rest[8:32], dtype="<f4").tolist() == [0, 1, 2, 3, 4, 5]
    assert struct.unpack("<II", rest[32:40]) == (1, 3) and len(rest) == 40 + 12
    assert seen == [(["a", "b"], 32), (["é"], 32)]


def test_serve_lowers_priority_only_after_the_hello():
    out, seen = io.BytesIO(), []
    worker.serve(
        io.BytesIO(b""),
        out,
        lambda *a, **k: None,
        {"ok": True},
        then=lambda: seen.append(out.getvalue()),
    )
    assert seen == [b'{"ok": true}\n']  # a busy box starved a below-normal load past the handshake


def test_start_refuses_an_onnxruntime_that_is_not_the_packs(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "path", list(sys.path))  # start() puts the pack folder first
    with pytest.raises(ImportError):
        worker.start("fast", str(tmp_path), 800)


def test_main_reports_a_failed_start_as_a_type_name_only(monkeypatch):
    monkeypatch.setattr(
        worker, "start", lambda *a: (_ for _ in ()).throw(RuntimeError(f"cannot read {SECRET}"))
    )
    out = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", type("S", (), {"buffer": out})())
    worker.main(["fast", "pack", "800"])
    assert json.loads(out.getvalue()) == {"ok": False, "why": "RuntimeError"}


# ---- open: the D7 checks ---------------------------------------------------------------------


def test_open_applies_every_check_and_starts_nothing(monkeypatch):
    def no_start(*a, **k):
        raise AssertionError("the child was started")

    monkeypatch.setattr(client.subprocess, "Popen", no_start)
    ok = dict(detect.state())

    def state(**over):
        monkeypatch.setattr(detect, "state", lambda *a, **k: ok | over)

    assert client.open("nope") is None  # not a preset
    monkeypatch.setitem(semantic.PRESETS["fast"], "gpu", False)
    assert client.open("fast") is None  # not on the allow list
    monkeypatch.setitem(semantic.PRESETS["fast"], "gpu", True)
    for over in ({"pack": None}, {"usable": False}, {"free_mb": 799}):
        state(**over)
        assert client.open("fast", cmd=child()) is None, over
    state()
    monkeypatch.setenv("KEEPFOLD_GPU", "0")
    assert client.open("fast", cmd=child()) is None
    monkeypatch.delenv("KEEPFOLD_GPU")
    monkeypatch.setattr(client, "_llm_loaded", lambda: True)
    assert client.open("fast", cmd=child()) is None  # a local LLM holds its model
    monkeypatch.setattr(client, "_llm_loaded", lambda: False)
    client.yield_now()
    assert client.open("fast", cmd=child()) is None  # one is loading right now
    assert last() is None  # none of these is a failure for doctor


def test_open_is_none_while_another_process_holds_the_machine_lock():
    fd = brain_host._lock(detect.gpu_dir() / "lock")
    assert fd is not None
    try:
        assert client.open("fast", cmd=child()) is None
    finally:
        import os

        os.close(fd)
    c = client.open("fast", cmd=child())
    assert c is not None
    c.close()


# ---- the round trip and the fallbacks --------------------------------------------------------


def test_rows_round_trip_in_order_as_float32_and_close_frees_everything():
    c = client.open("fast", cmd=child())
    assert c is not None and not lock_free()
    texts = ["x" * n for n in range(1, 71)]  # 70 texts: frames of 32, 32, 6
    e = client.Embedder(c, lambda: pytest.fail("the CPU must not load"))
    rows = list(e.embed(texts, batch_size=8))
    assert [r.dtype for r in rows] == [np.float32] * 70
    assert [int(r[0]) for r in rows] == list(range(1, 71))
    assert rows[0].tolist() == [1.0, 1.0, 0.5]
    assert list(e.embed([])) == [] and [r[0] for r in e.embed("abc")] == [3.0]
    e.close()
    e.close()  # idempotent
    assert c.p.poll() is not None and lock_free()
    assert last() is None


def test_the_hello_failure_is_none_with_last_json():
    assert client.open("fast", cmd=child("hello-fail")) is None
    got = last()
    assert got["why"] == "ImportError" and got["ts"] > 0
    assert lock_free()


def test_a_silent_child_times_out_and_is_killed(monkeypatch):
    monkeypatch.setattr(client, "HANDSHAKE", 0.5)
    assert client.open("fast", cmd=child("silent")) is None
    assert last()["why"] == "HandshakeTimeout" and lock_free()


def test_an_unstartable_command_is_none(monkeypatch):
    def refuse(*a, **k):
        raise FileNotFoundError(SECRET)

    monkeypatch.setattr(client.subprocess, "Popen", refuse)
    assert client.open("fast") is None
    assert last()["why"] == "FileNotFoundError" and lock_free()


def test_a_killed_child_hands_the_rest_to_the_cpu_once():
    cpu = FakeCpu()
    e = client.Embedder(client.open("fast", cmd=child("die-after-first")), cpu.load)
    texts = ["y" * n for n in range(1, 71)]
    rows = list(e.embed(texts, batch_size=8))
    assert [int(r[0]) for r in rows] == list(range(1, 71))  # one row per text, in order
    assert [r[1] for r in rows] == [1.0] * 32 + [2.0] * 38  # GPU's first batch, then CPU
    assert cpu.loads == 1 and cpu.batch_sizes == [8]  # the CPU got the caller's batch_size
    assert last()["why"] in ("ChildExited", "BrokenPipeError", "OSError")
    assert [r[1] for r in e.embed(["z"])] == [2.0] and cpu.loads == 1  # the rest of the run
    assert lock_free()


def test_a_bad_frame_falls_back():
    cpu = FakeCpu()
    e = client.Embedder(client.open("fast", cmd=child("bad-frame")), cpu.load)
    rows = list(e.embed(["a", "bb", "ccc"]))
    assert [r[1] for r in rows] == [2.0] * 3 and last()["why"] == "BadFrame"
    e.close()


def test_a_loaded_llm_between_batches_yields_to_the_cpu(monkeypatch):
    cpu = FakeCpu()
    monkeypatch.setattr(client, "POLL", 0)
    e = client.Embedder(client.open("fast", cmd=child()), cpu.load)
    answers = iter([False, True])  # the second batch finds a model loaded
    monkeypatch.setattr(client, "_llm_loaded", lambda: next(answers))
    rows = list(e.embed(["w"] * 70, batch_size=4))
    assert [r[1] for r in rows] == [1.0] * 32 + [2.0] * 38 and cpu.loads == 1
    assert last() is None  # a yield is the owner's rule, not a fault
    assert e.client.p.poll() is not None and lock_free()  # the child's VRAM is free


def test_the_yield_file_touched_during_the_run_yields():
    cpu = FakeCpu()
    e = client.Embedder(client.open("fast", cmd=child()), cpu.load)
    gen = e.embed(["v"] * 70)
    first = [next(gen) for _ in range(32)]
    assert {r[1] for r in first} == {1.0}
    client.yield_now()  # `keepfold llm start` or ensure_lmstudio, here or in another process
    rest = list(gen)
    assert [r[1] for r in rest] == [2.0] * 38 and cpu.loads == 1 and last() is None


def test_yield_now_makes_the_gpu_folder_and_touches_the_file():
    f = detect.gpu_dir() / "yield"
    assert not f.exists()
    client.yield_now()
    t = f.stat().st_mtime
    time.sleep(0.02)
    client.yield_now()
    assert f.stat().st_mtime > t


def test_a_clean_start_clears_an_old_failure():
    (detect.gpu_dir()).mkdir(parents=True)
    (detect.gpu_dir() / "last.json").write_text('{"ts": 1, "why": "x"}', encoding="utf-8")
    c = client.open("fast", cmd=child())
    assert c is not None and last() is None
    c.close()


def test_no_note_text_reaches_a_log_a_file_or_stderr(caplog, capfd):
    caplog.set_level(logging.DEBUG)
    cpu = FakeCpu()
    e = client.Embedder(client.open("fast", cmd=child("die-after-first")), cpu.load)
    list(e.embed([f"{SECRET} {i}" for i in range(70)]))
    for f in detect.gpu_dir().iterdir():
        assert SECRET not in f.read_text(encoding="utf-8", errors="ignore")
    assert SECRET not in caplog.text and SECRET not in capfd.readouterr().err


def test_a_cpu_load_that_fails_is_an_error_not_silence():
    e = client.Embedder(client.open("fast", cmd=child("die-after-first")), lambda: False)
    with pytest.raises(RuntimeError):
        list(e.embed(["q"] * 70))


# ---- the yield calls in front of an LLM start ------------------------------------------------


def test_llm_start_touches_the_yield_file_first(monkeypatch):
    from keepfold.app import wizard

    seen = []
    monkeypatch.setattr(
        wizard,
        "start",
        lambda r: (
            seen.append((detect.gpu_dir() / "yield").is_file()),
            {"ok": True, "state": "running", "lines": []},
        )[1],
    )
    assert CliRunner().invoke(cli.app, ["llm", "start", "--runner", "ollama"]).exit_code == 0
    assert seen == [True]


def test_the_worker_module_is_runnable_as_a_script(tmp_path):
    got = subprocess.run(
        [sys.executable, "-m", "keepfold.gpu.worker", "fast", str(tmp_path), "800"],
        input=b"",
        capture_output=True,
        timeout=120,
    )
    assert json.loads(got.stdout)["ok"] is False  # no pack: the hello says so, with a type name
