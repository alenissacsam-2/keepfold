"""G11: the search model download is pinned by revision and sha256; no network, tiny files."""

import hashlib
import json

import pytest
from typer.testing import CliRunner

from keepfold import semantic
from keepfold.cli import app
from keepfold.vault import VaultError


@pytest.fixture
def pinned(tmp_path, monkeypatch):
    """The fast preset pinned to two tiny files; a fake downloader writes them."""
    monkeypatch.setattr(semantic, "models_dir", lambda: tmp_path / "models")
    good = {"a.bin": b"alpha", "b.json": b"{}"}
    spec = dict(
        semantic.PRESETS["fast"],
        revision="r" * 40,
        sha256={k: hashlib.sha256(v).hexdigest() for k, v in good.items()},
    )
    monkeypatch.setitem(semantic.PRESETS, "fast", spec)
    snap = tmp_path / "models" / semantic._folder(spec["hf"]) / "snapshots" / spec["revision"]
    state = {"data": dict(good)}

    def fetch(repo, revision, files):
        assert repo == spec["hf"] and revision == spec["revision"] and set(files) == set(good)
        snap.mkdir(parents=True, exist_ok=True)
        for k, v in state["data"].items():
            (snap / k).write_bytes(v)

    monkeypatch.setattr(semantic, "_snapshot", fetch)
    monkeypatch.setattr(semantic, "_text_embedding", lambda download=False, threads=None: object())
    monkeypatch.setattr(semantic, "load_embedder", lambda download=False: object())
    return state, snap, tmp_path / "models"


def test_matching_hashes_write_the_json_marker(pinned):
    _, _, models = pinned
    semantic.prefetch("fast")
    semantic.seal("fast")
    m = json.loads((models / semantic.marker("fast")).read_text("utf-8"))
    assert m["revision"] == "r" * 40 and set(m["sha256"]) == {"a.bin", "b.json"}
    assert semantic.downloaded("fast")


def test_a_bad_hash_deletes_the_file_and_writes_no_marker(pinned):
    state, snap, models = pinned
    state["data"]["a.bin"] = b"evil"
    semantic.prefetch("fast")
    with pytest.raises(VaultError) as e:
        semantic.seal("fast")
    assert "did not match the expected file" in str(e.value)
    assert "keepfold model download" in str(e.value)
    assert not (snap / "a.bin").exists() and not (models / semantic.marker("fast")).exists()


def test_a_missing_pinned_file_refuses(pinned):
    state, _, models = pinned
    del state["data"]["b.json"]
    semantic.prefetch("fast")
    with pytest.raises(VaultError):
        semantic.seal("fast")
    assert not (models / semantic.marker("fast")).exists()


def test_an_old_empty_marker_still_counts(pinned):
    _, _, models = pinned
    models.mkdir(parents=True)
    (models / semantic.marker("fast")).write_text("downloaded\n", encoding="utf-8")
    assert semantic.downloaded("fast")


def test_the_cli_says_what_to_do_on_a_mismatch(pinned, monkeypatch, tmp_path):
    state, _, models = pinned
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    state["data"]["a.bin"] = b"evil"
    r = CliRunner().invoke(app, ["model", "download", "--preset", "fast"])
    assert r.exit_code == 1 and "did not match the expected file" in r.output
    assert not (models / semantic.marker("fast")).exists()
    state["data"]["a.bin"] = b"alpha"
    r = CliRunner().invoke(app, ["model", "download", "--preset", "fast"])
    assert r.exit_code == 0, r.output
    assert (models / semantic.marker("fast")).read_text("utf-8").startswith("{")


def test_every_preset_pins_a_commit_and_a_hash_per_file():
    for s in semantic.PRESETS.values():
        assert len(s["revision"]) == 40 and s["sha256"]
        assert all(len(h) == 64 for h in s["sha256"].values())
