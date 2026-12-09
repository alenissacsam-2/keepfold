"""Rerun kit (S04): `python -m memlife` dispatch, `verify`, and key redaction."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from memlife import __main__ as entry
from memlife import run, verify

DATA = Path(__file__).resolve().parents[1] / "data"
FAKE_KEY = "sk-memlife-FAKE-0123456789abcdefXYZ"
KEY_VARS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "MEMLIFE_API_KEY")


def test_dispatch_and_usage(capsys):
    assert entry.main([]) == 2
    assert entry.main(["nope"]) == 2
    assert entry.main(["verify"]) == 0
    assert "ok v1/dev" in capsys.readouterr().out


def test_verify_rejects_tampered_data(tmp_path, capsys):
    root = tmp_path / "data"
    shutil.copytree(DATA / "v1", root / "v1")
    assert verify.main(["--data", str(root)]) == 0
    f = root / "v1" / "dev" / "en-1.json"
    f.write_bytes(f.read_bytes() + b" ")
    assert verify.main(["--data", str(root)]) == 1
    assert "en-1.json sha256" in capsys.readouterr().err


def test_verify_results_header(tmp_path, capsys):
    h = json.loads((DATA / "v1" / "dev" / "MANIFEST.json").read_text())["dataset_hash"]
    sup = {"type": "support", "system": "x", "system_version": "1", "adapter_version": "1"}
    good = tmp_path / "good.jsonl"
    good.write_text(json.dumps({**sup, "dataset_hash": h}) + "\n", encoding="utf-8")
    assert verify.main([str(good), "--data", str(DATA)]) == 0
    bad = tmp_path / "bad.jsonl"
    bad.write_text(json.dumps({**sup, "dataset_hash": "0" * 64}) + "\n", encoding="utf-8")
    assert verify.main([str(bad), "--data", str(DATA)]) == 1
    assert "matches no split" in capsys.readouterr().err
    nosup = tmp_path / "nosup.jsonl"
    nosup.write_text(json.dumps({**sup, "type": "result", "dataset_hash": h}) + "\n")
    assert verify.main([str(nosup), "--data", str(DATA)]) == 1


def test_run_never_writes_an_api_key(tmp_path, monkeypatch, capfd):
    """Generic: scan every file a run leaves under the temp tree, plus stdout and stderr."""
    for v in KEY_VARS:
        monkeypatch.setenv(v, FAKE_KEY)
    for v in ("TMP", "TEMP", "TMPDIR"):
        monkeypatch.setenv(v, str(tmp_path))
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    out = tmp_path / "out" / "r.jsonl"
    assert (
        run.main(
            [
                "--system",
                "keepfold",
                "--worlds",
                "en-1",
                "--runs",
                "1",
                "--ingests",
                "1",
                "--out",
                str(out),
            ]
        )
        == 0
    )
    cap = capfd.readouterr()
    assert FAKE_KEY not in cap.out + cap.err
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert out in files
    leaked = [p for p in files if FAKE_KEY.encode() in p.read_bytes()]
    assert not leaked, leaked
