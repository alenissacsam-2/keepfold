"""The opt-in model download mirror (`models.mirror` / KEEPFOLD_MODEL_MIRROR): off by default,
https only, validated before any download, and the pinned hashes still checked so a mirror cannot
swap the model. Nothing is downloaded: huggingface_hub's snapshot_download is a fake that records
the endpoint it was given and writes tiny files."""

import hashlib

import pytest
from typer.testing import CliRunner

from keepfold import semantic
from keepfold.cli import app
from keepfold.semantic import model_load
from keepfold.vault import VaultError

pytestmark = pytest.mark.usefixtures("home")
GOOD = {"a.bin": b"alpha", "b.json": b"{}"}


def _config(home, text: str) -> None:
    p = home / ".keepfold" / "config.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


@pytest.fixture(autouse=True)
def _no_env_mirror(monkeypatch):
    monkeypatch.delenv(model_load.MIRROR_ENV, raising=False)


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """The fast preset pinned to two tiny files, and a fake snapshot_download (what the real
    `_snapshot` calls) that records its endpoint and writes `state["data"]`."""
    monkeypatch.setattr(semantic, "models_dir", lambda: tmp_path / "models")
    spec = dict(
        semantic.PRESETS["fast"],
        revision="r" * 40,
        sha256={k: hashlib.sha256(v).hexdigest() for k, v in GOOD.items()},
    )
    monkeypatch.setitem(semantic.PRESETS, "fast", spec)
    snap = tmp_path / "models" / semantic._folder(spec["hf"]) / "snapshots" / spec["revision"]
    state = {"data": dict(GOOD), "endpoints": []}

    def snapshot_download(repo, **kw):
        state["endpoints"].append(kw.get("endpoint"))
        snap.mkdir(parents=True, exist_ok=True)
        for k, v in state["data"].items():
            (snap / k).write_bytes(v)

    import huggingface_hub

    monkeypatch.setattr(huggingface_hub, "snapshot_download", snapshot_download)
    monkeypatch.setattr(semantic, "load_embedder", lambda download=False: object())
    return state, tmp_path / "models"


def test_no_mirror_means_the_default_host(hub):
    state, _ = hub
    assert semantic.mirror() is None
    semantic.prefetch("fast")
    assert state["endpoints"] == [None]  # huggingface_hub's own default: huggingface.co


def test_a_configured_mirror_is_the_endpoint_and_is_said(hub, home):
    state, models = hub
    _config(home, "models:\n  mirror: https://HF-Mirror.com/\n")
    assert semantic.mirror() == "https://hf-mirror.com"
    r = CliRunner().invoke(app, ["model", "download", "--preset", "fast"])
    assert r.exit_code == 0, r.output
    assert "downloading through your mirror hf-mirror.com instead of huggingface.co" in r.output
    assert state["endpoints"] == ["https://hf-mirror.com"]
    assert (models / semantic.marker("fast")).read_text("utf-8").startswith("{")


def test_the_env_var_wins_over_the_config(hub, home, monkeypatch):
    state, _ = hub
    _config(home, "models:\n  mirror: https://one.example.com\n")
    monkeypatch.setenv(model_load.MIRROR_ENV, "https://two.example.com/models")
    semantic.prefetch("fast")
    assert state["endpoints"] == ["https://two.example.com/models"]


def test_a_mirror_cannot_swap_the_model_the_hash_still_refuses(hub, monkeypatch):
    state, models = hub
    monkeypatch.setenv(model_load.MIRROR_ENV, "https://hf-mirror.com")
    state["data"]["a.bin"] = b"evil"  # what a hostile mirror serves
    r = CliRunner().invoke(app, ["model", "download", "--preset", "fast"])
    assert r.exit_code == 1 and "did not match the expected file" in r.output
    assert "hf-mirror.com" in r.output  # it was used
    assert not (models / semantic.marker("fast")).exists()  # no marker: not sealed
    snaps = models / semantic._folder(semantic.PRESETS["fast"]["hf"]) / "snapshots"
    assert not (snaps / ("r" * 40) / "a.bin").exists()  # the bad file is deleted


@pytest.mark.parametrize(
    "bad",
    [
        "http://hf-mirror.com",  # not https
        "hf-mirror.com",  # no scheme
        "ftp://hf-mirror.com",
        "file:///c:/models",
        "https://user:pw@hf-mirror.com",  # user info
        "https://hf-mirror.com?x=1",
        "https://hf-mirror.com/#frag",
        "https://127.0.0.1",  # an IP number
        "https://[::1]/",
        "https://hf-mirror.com:notaport",
        "https://hf mirror.com",
        "https://hf-mirror.com/a b",
        "https://",
        "https://" + "a" * 300 + ".com",
    ],
)
def test_a_bad_mirror_is_refused_before_any_download(hub, monkeypatch, bad):
    state, _ = hub
    monkeypatch.setenv(model_load.MIRROR_ENV, bad)
    with pytest.raises(VaultError) as e:
        semantic.mirror()
    assert e.value.code == "invalid_argument"
    # never echoed; the fixed example in the sentence may repeat a short value, so drop it first
    msg = str(e.value).replace("https://hf-mirror.com", "")
    assert "pw@" not in msg and bad not in msg
    r = CliRunner().invoke(app, ["model", "download", "--preset", "fast"])
    assert r.exit_code == 2 and "model mirror must be an https" in r.output  # invalid_argument
    assert state["endpoints"] == []  # nothing was fetched


def test_a_config_value_that_is_not_text_is_refused(home):
    _config(home, "models:\n  mirror: 7\n")
    with pytest.raises(VaultError):
        semantic.mirror()


def test_an_empty_mirror_means_none(home, monkeypatch):
    _config(home, "models:\n  mirror: ''\n")
    assert semantic.mirror() is None
    monkeypatch.setenv(model_load.MIRROR_ENV, "  ")
    assert semantic.mirror() is None


def test_a_tool_call_never_downloads_even_with_a_mirror_set(monkeypatch):
    import huggingface_hub

    def fail(*a, **k):
        raise AssertionError("a tool call fetched a model")

    monkeypatch.setenv(model_load.MIRROR_ENV, "https://hf-mirror.com")
    monkeypatch.setattr(huggingface_hub, "snapshot_download", fail)
    monkeypatch.setattr(model_load, "_snapshot", fail)
    assert semantic.embedder_at(None) is None  # not downloaded: no model, and no fetch


def test_a_failed_hash_check_leaves_a_folder_that_is_not_downloaded(hub):
    state, _ = hub
    state["data"]["a.bin"] = b"evil"
    r = CliRunner().invoke(app, ["model", "download", "--preset", "fast"])
    assert r.exit_code == 1
    assert not semantic.downloaded("fast")  # b.json is left, a.bin deleted: not whole
    state["data"]["a.bin"] = GOOD["a.bin"]  # a good retry clears the failure
    r = CliRunner().invoke(app, ["model", "download", "--preset", "fast"])
    assert r.exit_code == 0 and semantic.downloaded("fast")


def test_an_older_whole_unmarked_download_still_reads_downloaded(hub):
    _, models = hub
    snap = models / semantic._folder(semantic.PRESETS["fast"]["hf"]) / "snapshots" / "old"
    snap.mkdir(parents=True)
    (snap / "model.onnx").write_bytes(b"x")  # a pre-marker download: no marker, no pin
    semantic.forget_downloaded()
    assert semantic.downloaded("fast")
