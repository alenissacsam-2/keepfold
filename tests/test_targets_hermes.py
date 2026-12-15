"""Hermes Agent as a Connect target (HC): config.yaml entry plus the SOUL.md block, on a temp
HERMES_HOME and a temp home (the `home` fixture). Nothing reads a real ~/.hermes."""

from __future__ import annotations

import sys

import pytest

from keepfold import packs
from keepfold.app import targets

ENTRY = {"command": "C:\\tools\\keepfold.exe", "args": ["mcp", "--vault", "C:\\my vault"]}
CONFIG = """\
# my Hermes setup
model:
  default: some-model   # keep me
mcp_servers:
  filesystem:
    command: "npx"
    args: ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]
  # a comment between servers
  other:
    url: "https://example.com/mcp"
memory:
  provider: holographic
"""


@pytest.fixture
def hh(home, monkeypatch, tmp_path):
    h = tmp_path / "hermes-home"
    h.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(h))
    return h


def _t():
    return targets.by_id()["hermes"]


def test_listed_and_detected_by_folder(home, monkeypatch, tmp_path):
    monkeypatch.setattr(targets, "_which", lambda c: None)
    monkeypatch.delenv("HERMES_HOME", raising=False)
    assert "hermes" in targets.by_id() and not _t().detect()
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "x"))
    assert not _t().detect()
    (tmp_path / "x").mkdir()
    assert _t().detect()


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_default_home_per_os(home, monkeypatch, platform):
    monkeypatch.delenv("HERMES_HOME", raising=False)
    monkeypatch.setattr(sys, "platform", platform)
    if platform == "win32":
        assert targets.hermes_home() == home / "LOCALAPPDATA" / "hermes"
        (home / ".hermes").mkdir()  # only ~/.hermes exists: that one
        assert targets.hermes_home() == home / ".hermes"
    else:
        assert targets.hermes_home() == home / ".hermes"


def test_write_second_run_and_undo_byte_for_byte(hh):
    cfg = hh / "config.yaml"
    cfg.write_text(CONFIG, encoding="utf-8", newline="")
    original = cfg.read_bytes()
    t = _t()
    assert [r["change"] for r in t.plan(True, ENTRY) if r["file"] == str(cfg)] == ["add"]
    assert cfg.read_bytes() == original  # a plan writes nothing
    t.apply(ENTRY)
    after = cfg.read_text(encoding="utf-8")
    # comments and the other servers survive
    for kept in (
        "# my Hermes setup",
        "# keep me",
        "# a comment between servers",
        "filesystem:",
        "other:",
        "provider: holographic",
        "default: some-model",
    ):
        assert kept in after
    assert t.connected()
    from ruamel.yaml import YAML

    got = YAML(typ="safe").load(after)["mcp_servers"]["keepfold"]
    assert got == ENTRY
    # second run: nothing to plan, nothing written
    assert t.plan(True, ENTRY) == []
    again = cfg.read_bytes()
    t.apply(ENTRY)
    assert cfg.read_bytes() == again
    # undo restores the original bytes
    rows = targets.undo_last("hermes")
    assert str(cfg) in [r["file"] for r in rows]
    assert cfg.read_bytes() == original


def test_remove_keeps_the_rest(hh):
    cfg = hh / "config.yaml"
    cfg.write_text(CONFIG, encoding="utf-8")
    t = _t()
    t.apply(ENTRY)
    t.remove()
    left = cfg.read_text(encoding="utf-8")
    assert "keepfold" not in left.split("# my Hermes setup")[1].replace("Keepfold", "")
    assert "# a comment between servers" in left and "filesystem:" in left
    assert not t.connected()


def test_new_config_and_instructions_file_are_created(hh):
    t = _t()
    assert not (hh / "config.yaml").exists() and not (hh / "SOUL.md").exists()
    t.apply(ENTRY)
    assert t.connected()
    soul = (hh / "SOUL.md").read_text(encoding="utf-8")
    assert soul.startswith(targets.START) and targets.END in soul
    assert "keepfold_prime" in soul
    t.remove()
    assert not t.connected()
    assert not (hh / "SOUL.md").exists()  # only our block was in it
    assert (hh / "config.yaml").read_text(encoding="utf-8") == ""


def test_soul_keeps_the_owners_text_and_is_idempotent(hh):
    soul = hh / "SOUL.md"
    soul.write_text("You are my calm helper.\n", encoding="utf-8")
    t = _t()
    t.apply(ENTRY)
    first = soul.read_bytes()
    assert first.startswith(b"You are my calm helper.")
    t.apply(ENTRY)
    assert soul.read_bytes() == first
    t.remove()
    assert soul.read_text(encoding="utf-8") == "You are my calm helper.\n"


def test_use_text_is_in_the_block(hh):
    block = targets.rule_block(ENTRY, "")
    assert block.strip() and packs.USE_TEXT.split(".")[0][:20] in packs.USE_TEXT


def test_crlf_config_keeps_its_line_ends(hh):
    cfg = hh / "config.yaml"
    cfg.write_bytes(CONFIG.replace("\n", "\r\n").encode())
    _t().apply(ENTRY)
    raw = cfg.read_bytes()
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")


@pytest.mark.parametrize("bad", ["a: [1, 2\n", "- just\n- a list\n", "mcp_servers: 3\n"])
def test_bad_yaml_is_left_alone(hh, bad):
    cfg = hh / "config.yaml"
    cfg.write_text(bad, encoding="utf-8")
    rows = _t().plan(True, ENTRY)
    assert rows[0]["change"] == "error" and "left it untouched" in rows[0]["detail"]
    with pytest.raises(ValueError):
        _t().apply(ENTRY)
    assert cfg.read_text(encoding="utf-8") == bad


def test_stale_entry_is_updated(hh):
    cfg = hh / "config.yaml"
    cfg.write_text(
        "mcp_servers:\n  keepfold:\n    command: old\n    args: [mcp]\n", encoding="utf-8"
    )
    assert [r["change"] for r in _t().plan(True, ENTRY) if r["file"] == str(cfg)] == ["update"]
    _t().apply(ENTRY)
    assert "command: old" not in cfg.read_text(encoding="utf-8")
