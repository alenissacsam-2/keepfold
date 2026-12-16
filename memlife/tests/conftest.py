"""Shared test isolation and offline fake-embedder fixtures for MemLife tests."""

from __future__ import annotations

import ctypes
import os
import re
import time
from pathlib import Path

import numpy as np
import pytest

_n = int(os.environ.get("GIT_CONFIG_COUNT") or 0)
for _i, (_key, _value) in enumerate((("maintenance.auto", "false"), ("gc.auto", "0")), _n):
    os.environ[f"GIT_CONFIG_KEY_{_i}"], os.environ[f"GIT_CONFIG_VALUE_{_i}"] = _key, _value
os.environ["GIT_CONFIG_COUNT"] = str(_n + 2)

os.environ["TZ"] = "UTC0"
if hasattr(time, "tzset"):
    time.tzset()
else:
    ctypes.cdll.ucrtbase._tzset()

AXES = {
    "vehicle": 0,
    "automobile": 0,
    "car": 0,
    "motor": 0,
    "recipe": 1,
    "kitchen": 1,
    "cooking": 1,
    "pasta": 1,
}


class FakeEmbed:
    """Deterministic offline fake embedder matching tests/conftest.py's FakeEmbed."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    def __call__(self, texts):
        self.texts += texts
        out = np.zeros((len(texts), 4), dtype=np.float32)
        for k, t in enumerate(texts):
            for w in re.findall(r"\w+", t.lower()):
                if w in AXES:
                    out[k, AXES[w]] += 1
        return out


@pytest.fixture(autouse=True)
def _no_real_home(tmp_path_factory, monkeypatch):
    h = tmp_path_factory.mktemp("kf-home")
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(h))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: h))
    for var in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(var, str(h / var))
    monkeypatch.setenv("KEEPFOLD_CHAT_EXPORT_DIR", str(h / "chat-export"))
    monkeypatch.setenv("KEEPFOLD_CHATS_DIR", str(h / "claude-projects"))
    monkeypatch.setenv("KEEPFOLD_DOWNLOADS_DIR", str(h / "downloads"))
    for var in (
        "KEEPFOLD_VAULT",
        "CLAUDE_PROJECT_DIR",
        "CODEX_HOME",
        "GEMINI_CLI_HOME",
        "COPILOT_HOME",
    ):
        monkeypatch.delenv(var, raising=False)
    for var in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(var, "Test")
    for var in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(var, "test@example.invalid")
    return h


@pytest.fixture(autouse=True)
def _no_real_embedder(monkeypatch):
    from keepfold import logwriter, mcp_server, semantic
    from keepfold.tools import engine, restart

    monkeypatch.setattr(logwriter, "FLUSH_S", 30.0)
    monkeypatch.setattr(mcp_server, "WARM_EMBEDDER", False)
    monkeypatch.setattr(engine, "RESCAN_S", 0.0)
    monkeypatch.setattr(semantic, "FILL_LATER", False)
    monkeypatch.setattr(semantic, "HOLD", False)
    monkeypatch.setattr(semantic, "QUERY_LRU", 0)
    semantic._QUERIES.clear()
    monkeypatch.setattr(restart, "CODE_MTIME", float("inf"))
    monkeypatch.setattr(semantic, "_embedder", None)
    real = semantic.load_embedder
    monkeypatch.setattr(
        semantic,
        "load_embedder",
        lambda download=False: real(download) if semantic._embedder is not None else None,
    )
    yield
    logwriter.flush()
