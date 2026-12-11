"""Rival adapters (S05): protocol, isolation and flags run without a rival; real runs are slow."""

from __future__ import annotations

import importlib.util
import json
import sys
import textwrap
from pathlib import Path

import pytest

from memlife.adapters import ADAPTERS, make_adapter, rival_base
from memlife.adapters.basic_memory import BasicMemoryAdapter
from memlife.adapters.mempalace import MemPalaceAdapter
from memlife.adapters.rival_base import RivalAdapter

DRIVERS = Path(rival_base.__file__).parent / "rivals"

FAKE = textwrap.dedent(
    """
    import json, os, sys
    store = []
    for line in sys.stdin:
        r = json.loads(line)
        o = {"ok": True}
        if r["op"] == "ingest":
            store += [t["text"] for t in r["turns"]]
            open(os.path.join(os.environ["MEMLIFE_ROOT"], "data.bin"), "ab").write(
                "".join(store).encode("utf-8"))
        elif r["op"] == "query":
            o["items"] = [{"text": t} for t in store][: r["k"]]
        elif r["op"] == "forget":
            store = [t for t in store if r["subject"] not in t]
        elif r["op"] == "export":
            o["texts"] = list(store)
        elif r["op"] == "env":
            o["env"] = {k: v for k, v in os.environ.items() if k.startswith("KEEPFOLD")}
        print(json.dumps(o), flush=True)
        if r["op"] == "close":
            break
    """
)


class Fake(RivalAdapter):
    name = "fake"
    system_version = "0"
    venv = "fake"
    driver = ""  # set per test

    @classmethod
    def python(cls) -> Path:
        return Path(sys.executable)

    def _env(self, root: Path, *, offline: bool = True) -> dict[str, str]:
        return {}


@pytest.fixture
def fake(tmp_path, monkeypatch):
    drv = tmp_path / "fake_driver.py"
    drv.write_text(FAKE, encoding="utf-8")
    monkeypatch.setattr(rival_base, "TMP_BASE", tmp_path / "pt")
    monkeypatch.setenv("KEEPFOLD_VAULT", "must-not-leak")
    a = Fake()
    a.driver = str(drv)
    yield a
    a.close()


def test_registry_and_flags():
    assert ADAPTERS["mempalace"] is MemPalaceAdapter
    assert ADAPTERS["basic-memory"] is BasicMemoryAdapter
    for name, version in (("mempalace", "3.12.0"), ("basic-memory", "1.0.0")):
        a = make_adapter(name, model_key="bm25")  # the runner passes model_key
        assert a.system_version == version
        sup = a.support()
        assert sup["export"] and sup["forget"]
        assert not any(sup[k] for k in ("dates", "origin", "marks", "abstention", "task"))


def test_envs_stay_under_root(tmp_path):
    for cls in (MemPalaceAdapter, BasicMemoryAdapter):
        env = cls()._env(tmp_path / "r")
        for k in ("HOME", "USERPROFILE", "TEMP", "TMP", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
            assert Path(env[k]).is_relative_to(tmp_path / "r"), (cls.name, k)
        assert env["HF_HUB_OFFLINE"] == "1"
    mp = MemPalaceAdapter()._env(tmp_path / "r")
    assert Path(mp["MEMPALACE_PALACE_PATH"]).is_relative_to(tmp_path / "r")
    bm = BasicMemoryAdapter()._env(tmp_path / "r")
    for k in ("BASIC_MEMORY_HOME", "BASIC_MEMORY_CONFIG_DIR"):
        assert Path(bm[k]).is_relative_to(tmp_path / "r")


@pytest.mark.parametrize("name", ["mempalace_driver", "basic_memory_driver"])
def test_driver_path_guard(name, tmp_path, monkeypatch):
    monkeypatch.setenv("MEMLIFE_ROOT", str(tmp_path / "root"))
    spec = importlib.util.spec_from_file_location(name, DRIVERS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod._inside(tmp_path / "root" / "palace")
    assert not mod._inside(Path.home() / ".mempalace")
    assert not mod._inside(tmp_path / "root" / ".." / "other")


def test_protocol_roundtrip_and_scan(fake, tmp_path):
    fake.reset()
    root = fake.data_dir()
    assert root.is_relative_to(tmp_path / "pt")
    fake.ingest(
        {"id": "s1", "turns": [{"role": "user", "text": "locker code zephyr-4821"}]}, "2026-01-02"
    )
    assert fake.query("locker", 5)["items"] == [{"text": "locker code zephyr-4821"}]
    assert fake.scan("zephyr-4821") == ["data.bin"]
    (root / "u16.bin").write_bytes("zephyr-4821".encode("utf-16-le"))
    (root / ".cache").mkdir()
    (root / ".cache" / "model.bin").write_bytes(b"zephyr-4821")
    assert fake.scan("zephyr-4821") == ["data.bin", "u16.bin"]
    fake.forget("locker")
    assert fake.export() == []
    assert fake._call({"op": "env"})["env"] == {}  # KEEPFOLD_* is scrubbed from the child
    fake.close()
    assert not root.exists()


def test_dead_driver_is_an_error_miss(fake):
    fake.reset()
    fake._proc.kill()
    fake._proc.wait()
    assert "error" in fake.query("x")


def _real(cls, tmp_path, monkeypatch):
    if not cls.available():
        pytest.skip(f"{cls.name} is not installed under {rival_base.RIVALS}")
    monkeypatch.setattr(rival_base, "TMP_BASE", rival_base.TMP_BASE)  # real temp base on D:
    return cls()


@pytest.mark.slow
@pytest.mark.parametrize("cls", [MemPalaceAdapter, BasicMemoryAdapter])
def test_real_rival_s8_probe(cls, tmp_path, monkeypatch):
    from memlife.adapters.s8_scan import probe

    _real(cls, tmp_path, monkeypatch)
    out = probe(cls.name)
    assert out["probe_works"], json.dumps(out)  # the canary is found before the forget
    assert out["served_before"] and not out["served_after"]
