"""Roo Code and Trae as Connect targets, and the Roo Code, Cherry Studio and Trae profiles, on a
temp home (the `home` fixture sets HOME, APPDATA and LOCALAPPDATA)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from keepfold import ai_apps, profiles

ENTRY = {"command": "C:\\tools\\keepfold.exe", "args": ["mcp", "--vault", "C:\\vault"]}
ROO_TAIL = ("globalStorage", "rooveterinaryinc.roo-cline", "settings", "mcp_settings.json")


def _folder(tid, path):
    return path.parents[1] if tid == "roo-code" else path.parent


def _path(tid):
    return ai_apps.by_id()[tid].paths()[0]


@pytest.mark.parametrize("tid", ["roo-code", "trae"])
def test_detect_add_keep_remove(home, tid):
    path, t = _path(tid), ai_apps.by_id()[tid]
    assert not t.detect() and not t.connected()
    assert t.snippet(ENTRY) == json.dumps({"mcpServers": {"keepfold": ENTRY}}, indent=2)
    _folder(tid, path).mkdir(parents=True)
    assert t.detect() and not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}), encoding="utf-8")
    original = path.read_bytes()
    assert [r["change"] for r in t.plan(True, ENTRY)] == ["add"]
    assert path.read_bytes() == original  # a plan writes nothing
    t.apply(ENTRY)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["mcpServers"] == {"other": {"command": "x"}, "keepfold": ENTRY}
    assert t.connected() and t.plan(True, ENTRY) == []  # idempotent
    t.apply(ENTRY)
    assert json.loads(path.read_text(encoding="utf-8")) == data
    t.remove()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["mcpServers"] == {"other": {"command": "x"}} and not t.connected()


@pytest.mark.parametrize("tid", ["roo-code", "trae"])
def test_a_missing_file_is_created_and_an_absent_app_skipped(home, tid):
    assert ai_apps.plan_all({tid: True}, ENTRY) == []
    path = _path(tid)
    _folder(tid, path).mkdir(parents=True)
    ai_apps.apply_all({tid: True}, ENTRY)
    assert json.loads(path.read_text(encoding="utf-8"))["mcpServers"]["keepfold"] == ENTRY


def test_paths_per_os(home, monkeypatch):
    roo, trae = ai_apps.by_id()["roo-code"], ai_apps.by_id()["trae"]
    for plat, base in (
        ("win32", home / "APPDATA"),
        ("darwin", home / "Library" / "Application Support"),
        ("linux", home / ".config"),
    ):
        monkeypatch.setattr(sys, "platform", plat)
        assert roo.paths() == [base / "Code" / "User" / Path(*ROO_TAIL)]
        assert trae.paths() == [base / "Trae" / "User" / "mcp.json"]


@pytest.mark.parametrize("name", ["Roo Code", "roo-code", "Cherry Studio", "cherry-studio", "Trae"])
def test_default_profile_is_the_coding_set(name):
    assert profiles.scopes_for(profiles.DEFAULT, name) == frozenset(profiles.CODING), name
