"""Rival adapters, part B: Mem0 OSS and Graphiti. Everything but the `slow` tests runs
without either rival installed."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from memlife.adapters import ADAPTERS, make_adapter, rival_base, s8_scan
from memlife.adapters.graphiti import GraphitiAdapter
from memlife.adapters.mem0_oss import Mem0Adapter
from memlife.adapters.rival_base import RivalAdapter, RivalError
from memlife.tests.test_rivals import FAKE, Fake  # the stdio fake rival of part A

DRIVERS = Path(rival_base.__file__).parent / "rivals"
LLM_VARS = ("MEMLIFE_GRAPHITI_LLM_BASE_URL", "MEMLIFE_GRAPHITI_LLM_MODEL", "MEMLIFE_GRAPHITI_STUB")
MEM0_VARS = ("MEMLIFE_MEM0_INFER", "MEMLIFE_MEM0_LLM_BASE_URL", "MEMLIFE_MEM0_LLM_MODEL")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for v in (*LLM_VARS, *MEM0_VARS):
        monkeypatch.delenv(v, raising=False)


def test_registry_and_honest_flags():
    assert ADAPTERS["mem0"] is Mem0Adapter
    assert ADAPTERS["graphiti"] is GraphitiAdapter
    off = ("origin", "marks", "abstention", "task")
    m = make_adapter("mem0", model_key="bm25")  # the runner passes model_key
    assert not any(m.support()[k] for k in ("dates", *off))
    assert m.support()["export"] and m.support()["forget"]
    g = make_adapter("graphiti", model_key="bm25")
    assert g.support()["dates"]  # Graphiti keeps fact valid_at times
    assert not any(g.support()[k] for k in off)
    assert g.support()["export"] and g.support()["forget"]


def test_mem0_label_never_hides_infer_false(monkeypatch):
    a = Mem0Adapter()
    assert "infer=False" in a.system_version and "no LLM fact extraction" in a.system_version
    assert "infer=False" in Mem0Adapter.system_version  # the label warm() writes too
    assert "infer=False (no LLM fact extraction)" in sys.modules[Mem0Adapter.__module__].__doc__
    monkeypatch.setenv("MEMLIFE_MEM0_INFER", "1")
    assert "infer=True" in Mem0Adapter().system_version


def test_mem0_infer_refuses_without_endpoint(monkeypatch, tmp_path):
    monkeypatch.setattr(rival_base, "TMP_BASE", tmp_path / "pt")
    monkeypatch.setenv("MEMLIFE_MEM0_INFER", "1")
    with pytest.raises(RivalError, match="MEMLIFE_MEM0_LLM_BASE_URL.*MEMLIFE_MEM0_LLM_MODEL"):
        Mem0Adapter().reset()
    assert not (tmp_path / "pt").exists()  # refused before any folder was made


def test_graphiti_refuses_without_llm_env(monkeypatch, tmp_path):
    monkeypatch.setattr(rival_base, "TMP_BASE", tmp_path / "pt")
    assert not GraphitiAdapter.available()
    both = "MEMLIFE_GRAPHITI_LLM_BASE_URL.*MEMLIFE_GRAPHITI_LLM_MODEL"
    with pytest.raises(RivalError, match=both):
        GraphitiAdapter().reset()
    assert not (tmp_path / "pt").exists()
    monkeypatch.setenv("MEMLIFE_GRAPHITI_LLM_BASE_URL", "http://127.0.0.1:1/v1")
    with pytest.raises(RivalError, match="MEMLIFE_GRAPHITI_LLM_MODEL"):
        GraphitiAdapter().reset()


def test_graphiti_stub_is_labelled(monkeypatch):
    monkeypatch.setenv("MEMLIFE_GRAPHITI_STUB", "1")
    assert "STUB" in GraphitiAdapter().system_version
    assert "STUB" not in GraphitiAdapter.system_version


def test_envs_stay_under_root_and_telemetry_off(monkeypatch, tmp_path):
    monkeypatch.setenv("MEMLIFE_GRAPHITI_STUB", "1")  # skips the LLM-env check
    r = tmp_path / "r"
    m, g = Mem0Adapter()._env(r), GraphitiAdapter()._env(r)
    for env in (m, g):
        for k in ("HOME", "USERPROFILE", "TEMP", "TMP", "XDG_CONFIG_HOME", "XDG_DATA_HOME"):
            assert Path(env[k]).is_relative_to(r), k
        assert env["HF_HUB_OFFLINE"] == "1"
    assert Path(m["MEM0_DIR"]).is_relative_to(r) and m["MEM0_TELEMETRY"] == "False"
    assert g["GRAPHITI_TELEMETRY_ENABLED"] == "false"


@pytest.mark.parametrize("name", ["mem0_driver", "graphiti_driver"])
def test_driver_path_guard(name, tmp_path, monkeypatch):
    monkeypatch.setenv("MEMLIFE_ROOT", str(tmp_path / "root"))
    spec = importlib.util.spec_from_file_location(name, DRIVERS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod._inside(tmp_path / "root" / "qdrant")
    assert not mod._inside(Path.home() / ".mem0")
    assert not mod._inside(tmp_path / "root" / ".." / "other")


def test_s8_probe_finds_planted_canary_before_forget(tmp_path, monkeypatch):
    """The probe machinery over a fake rival whose files keep the canary after forget."""
    drv = tmp_path / "fake_driver.py"
    drv.write_text(FAKE, encoding="utf-8")  # FAKE is already dedented
    monkeypatch.setattr(rival_base, "TMP_BASE", tmp_path / "pt")
    monkeypatch.setitem(ADAPTERS, "fake", Fake)
    monkeypatch.setattr(Fake, "driver", str(drv), raising=False)
    out = s8_scan.probe("fake")
    assert out["probe_works"] and out["files_before"] == ["data.bin"]
    assert out["served_before"] and not out["served_after"]
    assert out["files_after_live"] == ["data.bin"]  # the finding: bytes outlive the forget


def test_s8_probe_accepts_keepfold_adapter():
    """The in-process Keepfold adapter is probed like a rival: canary found, forgotten, gone."""
    out = s8_scan.probe("keepfold")
    assert out["probe_works"] and not out["served_after"], json.dumps(out)
    assert out["files_after_live"] == [] and out["files_after_closed"] == [], json.dumps(out)


# ---- real rivals: need the venvs and the warmed models, so CI skips them ------------------
def _real(cls):
    if not cls.available():
        pytest.skip(f"{cls.name} is not installed and warmed under {rival_base.RIVALS}")


@pytest.mark.slow
def test_real_mem0_s8_probe():
    _real(Mem0Adapter)
    out = s8_scan.probe("mem0")
    assert out["probe_works"], json.dumps(out)  # canary found before the forget
    assert out["served_before"] and not out["served_after"] and not out["exported_after"]


@pytest.mark.slow
def test_real_graphiti_stub_protocol(monkeypatch):
    """Real Graphiti on Kuzu with the stub LLM (no key, no extraction): ingest, query, forget,
    export and the byte scan all answer; the canary is on disk before the forget."""
    monkeypatch.setenv("MEMLIFE_GRAPHITI_STUB", "1")
    _real(GraphitiAdapter)
    out = s8_scan.probe("graphiti")
    assert out["probe_works"], json.dumps(out)
    assert not out["exported_after"] and "STUB" in out["version"]


def test_rival_adapters_are_rival_adapters():
    assert issubclass(Mem0Adapter, RivalAdapter) and issubclass(GraphitiAdapter, RivalAdapter)
