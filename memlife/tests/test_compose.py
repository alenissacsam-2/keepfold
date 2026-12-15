"""Docker rerun kit (S04): compose.yaml and Dockerfile agree with SUPPLY.md; no Docker needed."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
SUPPLY = (ROOT / "adapters" / "rivals" / "SUPPLY.md").read_text(encoding="utf-8")


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\\\n", " "))


def _supply_lines() -> list[str]:
    lines = re.findall(r"^    (uv (?:venv|pip install) .+)$", SUPPLY, re.MULTILINE)
    # Linux paths: the Dockerfile runs in /rivals with bin/python
    lines = [ln.replace("$MEMLIFE_RIVALS", "/rivals") for ln in lines]
    return [" ".join(ln.replace("Scripts/python.exe", "bin/python").split()) for ln in lines]


def test_every_supply_install_line_is_in_the_dockerfile():
    lines = _supply_lines()
    assert len(lines) == 8  # 4 rivals x (venv + pip install)
    flat = _flat(DOCKERFILE)
    for ln in lines:
        assert ln in flat, ln


def test_dockerfile_has_no_extra_install():
    installs = re.findall(r"uv pip install [^;]+?(?= ;|;|$)", _flat(DOCKERFILE))
    assert len(installs) == 4
    for ln in installs:
        assert any(ln.strip() in s for s in _supply_lines()), ln


def test_base_images_are_digest_pinned():
    refs = re.findall(r"^FROM (\S+)", DOCKERFILE, re.MULTILINE)
    refs += re.findall(r"--from=(\S+)", DOCKERFILE)
    assert len(refs) == 2
    for r in refs:
        assert re.search(r"@sha256:[0-9a-f]{64}$", r), r
    assert refs[0].startswith("python:3.14-slim@")


def test_telemetry_off_non_root_no_rivals_by_default():
    assert "MEM0_TELEMETRY=False" in DOCKERFILE
    assert "GRAPHITI_TELEMETRY_ENABLED=false" in DOCKERFILE
    assert 'ARG RIVALS=""' in DOCKERFILE
    assert "MEMLIFE_RIVALS=/rivals" in DOCKERFILE
    assert re.search(r"^USER (?!root)\S+", DOCKERFILE, re.MULTILINE)
    assert 'ENTRYPOINT ["memlife"]' in DOCKERFILE


def test_compose_shape_and_no_secrets():
    yaml = pytest.importorskip("ruamel.yaml")
    doc = yaml.YAML(typ="safe").load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    svc = doc["services"]["memlife"]
    assert svc["build"]["dockerfile"] == "memlife/Dockerfile"
    assert any(v.startswith("./out:") for v in svc["volumes"])
    rivals = doc["services"]["memlife-rivals"]
    assert rivals["profiles"] == ["rivals"]
    for s in (svc, rivals):
        for k, v in s["environment"].items():
            assert v is None, k  # pass-through from the host only, never a value
        assert "MEMLIFE_GRAPHITI_LLM_KEY" in s["environment"]
    # no key-looking literal anywhere in either file
    for text in (DOCKERFILE, (ROOT / "compose.yaml").read_text(encoding="utf-8")):
        assert not re.search(r"sk-\w{8,}", text)
        assert not re.search(r"(?i)(api[_-]?key|token|secret|password)\s*[=:]\s*\S{6,}", text)
