"""R64 T2: the GPU pack's install, seal and remove. A fake runner only: no GPU, no download."""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from keepfold import cli
from keepfold.gpu import detect, pack

pytestmark = pytest.mark.usefixtures("home")
SMI = "NVIDIA GeForce RTX 4050 Laptop GPU, {}, 6141, 5800\n"


class Fake:
    """Answers nvidia-smi, the uv install and the seal child; keeps every call."""

    def __init__(self, driver="610.62", seal=0, smi_code=0, uv_fails=False):
        self.driver, self.seal, self.smi_code, self.uv_fails = driver, seal, smi_code, uv_fails
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if cmd[0] == "nvidia-smi":
            return SimpleNamespace(
                returncode=self.smi_code, stdout=SMI.format(self.driver), stderr=""
            )
        if cmd[1:3] == ["pip", "install"]:
            if self.uv_fails:
                raise OSError("uv died")
            target = Path(cmd[cmd.index("--target") + 1])
            (target / "onnxruntime").mkdir(parents=True)  # what the wheels would leave
            return SimpleNamespace(returncode=0)
        return SimpleNamespace(returncode=self.seal, stdout="", stderr="x\nImportError: no cudart")

    def installs(self):
        return [c for c in self.calls if c[0][1:3] == ["pip", "install"]]

    def seals(self):
        return [c for c in self.calls if c[0][0] == sys.executable]


@pytest.fixture(autouse=True)
def _host(monkeypatch, tmp_path):
    monkeypatch.setattr(detect, "_exe", lambda: "nvidia-smi")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(pack.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(pack, "_uv", lambda: ("uv", None))
    monkeypatch.delenv("UV_CACHE_DIR", raising=False)


def test_install_builds_the_uv_command_and_seals_after():
    f = Fake()
    pack.install(say=lambda s: None, run=f)
    cmd, kw = f.installs()[0]
    assert cmd[:3] == ["uv", "pip", "install"]
    assert cmd[cmd.index("--target") + 1] == str(pack.folder())
    assert "--no-deps" in cmd and "--require-hashes" in cmd
    assert Path(cmd[cmd.index("-r") + 1]) == pack.REQUIREMENTS
    assert "-c" not in cmd  # no installer constraints in this env
    assert f.calls.index(f.seals()[0]) > f.calls.index(f.installs()[0])
    assert pack.installed()
    assert (pack.folder() / ".complete").read_text().strip() == pack.ort_version()


def test_installer_constraints_and_cache_dir(monkeypatch, tmp_path):
    d = tmp_path / "app"
    d.mkdir()
    (d / "constraints.txt").write_text("numpy==2.5.5\n")
    monkeypatch.setattr(pack, "_uv", lambda: ("uv", d))
    f = Fake()
    pack.install(say=lambda s: None, run=f)
    cmd, kw = f.installs()[0]
    assert cmd[-2:] == ["-c", "constraints.txt"] and kw["cwd"] == str(d)
    assert kw["env"]["UV_CACHE_DIR"] == str(d / "cache")
    monkeypatch.setenv("UV_CACHE_DIR", "D:/mine")  # the user's own cache wins
    pack.remove()
    f = Fake()
    pack.install(say=lambda s: None, run=f)
    assert f.installs()[0][1]["env"]["UV_CACHE_DIR"] == "D:/mine"


def test_no_marker_and_no_folder_when_the_seal_fails():
    f = Fake(seal=1)
    with pytest.raises(RuntimeError, match="did not load.*no cudart"):
        pack.install(say=lambda s: None, run=f)
    assert not pack.installed() and not pack.folder().exists()


def test_the_folder_goes_when_uv_fails():
    with pytest.raises(OSError):
        pack.install(say=lambda s: None, run=Fake(uv_fails=True))
    assert not pack.folder().exists()


def test_a_leftover_half_install_is_cleared_and_a_sealed_one_is_kept():
    pack.folder().mkdir(parents=True)
    (pack.folder() / "stale.txt").write_text("")
    pack.install(say=lambda s: None, run=Fake())
    assert not (pack.folder() / "stale.txt").exists() and pack.installed()
    f = Fake()
    pack.install(say=lambda s: None, run=f)
    assert f.calls == []  # already installed: nothing runs, not even nvidia-smi


def test_remove():
    assert pack.remove() is False
    pack.install(say=lambda s: None, run=Fake())
    assert pack.remove() is True and not pack.installed()


@pytest.mark.parametrize(
    "setup, text",
    [
        (lambda m: m.setattr(sys, "platform", "darwin"), "this Mac"),
        (lambda m: m.setattr(pack.platform, "machine", lambda: "arm64"), "ARM"),
        (lambda m: m.setattr(detect, "_exe", lambda: None), "No NVIDIA"),
        (lambda m: m.setattr(pack, "_uv", lambda: (None, None)), "uv is not on PATH"),
    ],
)
def test_refusals(monkeypatch, setup, text):
    setup(monkeypatch)
    f = Fake()
    with pytest.raises(RuntimeError, match=text):
        pack.install(say=lambda s: None, run=f)
    assert f.installs() == [] and not pack.folder().exists()


def test_refused_below_driver_580_and_allowed_at_580():
    with pytest.raises(RuntimeError, match="driver is too old.*579"):
        pack.install(say=lambda s: None, run=Fake(driver="579.9"))
    assert pack.refusal(Fake(driver="580.1")) is None


def test_the_cli_says_it_in_a_sentence(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    r = CliRunner().invoke(cli.app, ["model", "download", "--gpu"])
    assert r.exit_code == 1 and "this Mac" in r.output and "Traceback" not in r.output
    r = CliRunner().invoke(cli.app, ["model", "download", "--gpu", "--voice"])
    assert r.exit_code != 0 and "--gpu stands alone" in r.output
    assert (
        CliRunner().invoke(cli.app, ["model", "remove", "--gpu"]).output.strip()
        == "no GPU pack installed"
    )
    assert CliRunner().invoke(cli.app, ["model", "remove"]).exit_code != 0


def test_the_pin_equals_the_lock():
    lock = tomllib.loads((Path(__file__).parent.parent / "uv.lock").read_text(encoding="utf-8"))
    cpu = next(p["version"] for p in lock["package"] if p["name"] == "onnxruntime")
    assert pack.ort_version() == cpu


def test_every_requirement_has_a_sha256():
    lines = [
        x
        for x in pack.REQUIREMENTS.read_text(encoding="utf-8").splitlines()
        if x.strip() and not x.startswith("#")
    ]
    pins = [i for i, x in enumerate(lines) if not x.startswith(" ")]
    assert len(pins) == 8 and all(re.fullmatch(r"[\w.-]+==\S+ \\", lines[i]) for i in pins)
    for i in pins:  # at least one hash under each pin, and nothing else
        j = i + 1
        while j < len(lines) and lines[j].startswith(" "):
            assert re.fullmatch(r" {4}--hash=sha256:[0-9a-f]{64}( \\)?", lines[j]), lines[j]
            j += 1
        assert j > i + 1, lines[i]


def test_the_seal_opens_a_real_session_on_its_own_identity_model():
    # the seal proves CUDA by opening a session, so its embedded model must be a valid graph;
    # here the env's CPU onnxruntime runs it (the CUDA half was checked by hand on an RTX 4050)
    np = pytest.importorskip("numpy")
    ort = pytest.importorskip("onnxruntime")
    assert 'preload_dlls(directory="")' in pack.SEAL
    assert 'get_providers()[0] == "CUDAExecutionProvider"' in pack.SEAL
    ns: dict = {}
    exec(re.search(r"^IDENTITY = \(.*?\)$", pack.SEAL, re.MULTILINE | re.DOTALL)[0], ns)
    s = ort.InferenceSession(ns["IDENTITY"], providers=["CPUExecutionProvider"])
    assert s.run(None, {"x": np.array([2.5], dtype=np.float32)})[0].tolist() == [2.5]
