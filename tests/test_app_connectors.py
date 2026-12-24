"""`keepfold app` connectors on a temp home: add, remove, other keys kept, backups, bad files
refused, for every AI app's config format."""

import json
import sys
import tomllib
from pathlib import Path

import pytest
from _app_helpers import ENTRY, call, wait_job
from _app_helpers import app as app
from _app_helpers import fakes as fakes
from _app_helpers import vault as vault

from keepfold import ai_apps

pytestmark = pytest.mark.usefixtures("home")

# ---- connectors on temp homes --------------------------------------------------------------


JSON_TARGETS = {
    "antigravity": ".gemini/config/mcp_config.json",
    "cursor": ".cursor/mcp.json",
    "windsurf": ".codeium/windsurf/mcp_config.json",
    "lmstudio": ".lmstudio/mcp.json",
    "gemini-cli": ".gemini/settings.json",
    "vscode": None,
}


def _baks(p: Path) -> list[Path]:
    return sorted(p.parent.glob(p.name + ".keepfold-*.bak"))


@pytest.mark.parametrize("tid", JSON_TARGETS)
def test_json_connector_add_remove_keep_backup(home, tid):
    rel = JSON_TARGETS[tid]
    path = home / rel if rel else ai_apps._vscode_user() / "mcp.json"  # APPDATA is in home
    assert str(path).startswith(str(home))
    key = "servers" if tid == "vscode" else "mcpServers"
    t = ai_apps.by_id()[tid]
    assert not t.detect() and not t.connected()
    path.parent.mkdir(parents=True)
    assert t.detect()
    old = {"theme": "dark", key: {"other": {"command": "x"}}}
    path.write_text(json.dumps(old, indent=4), encoding="utf-8")
    original = path.read_bytes()
    assert [r["change"] for r in t.plan(True, ENTRY)][:1] == ["add"]
    t.apply(ENTRY)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["theme"] == "dark" and data[key]["other"] == {"command": "x"}
    assert data[key]["keepfold"] == ({"type": "stdio", **ENTRY} if tid == "vscode" else ENTRY)
    assert t.connected() and t.plan(True, ENTRY) == []
    writes = 2 if tid == "gemini-cli" else 1  # Gemini's settings.json also gets the hooks
    baks = [b.read_bytes() for b in _baks(path)]
    assert original in baks and len(baks) == writes
    t.remove()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert "keepfold" not in data[key] and data[key]["other"] == {"command": "x"}
    assert data["theme"] == "dark" and not t.connected() and len(_baks(path)) == 2 * writes
    assert "hooks" not in data


def test_antigravity_moves_to_its_2_0_config_file(home):
    """Antigravity 2.0 (editor, app and `agy`) reads ~/.gemini/config/mcp_config.json: an entry
    in the old ~/.gemini/antigravity file shows out of date until Apply writes the new one, and
    remove cleans both."""
    old = home / ".gemini" / "antigravity" / "mcp_config.json"
    new = home / ".gemini" / "config" / "mcp_config.json"
    old.parent.mkdir(parents=True)
    old.write_text(json.dumps({"mcpServers": {"keepfold": ENTRY}}), encoding="utf-8")
    t = ai_apps.by_id()["antigravity"]
    assert t.detect() and t.connected() and t.paths() == [new]
    assert [r["change"] for r in t.plan(True, ENTRY)] == ["add"]  # describe: stale
    t.apply(ENTRY)
    assert json.loads(new.read_text(encoding="utf-8"))["mcpServers"]["keepfold"] == ENTRY
    assert t.plan(True, ENTRY) == []
    t.remove()
    assert not t.connected()
    for p in (old, new):
        assert "keepfold" not in json.loads(p.read_text(encoding="utf-8"))["mcpServers"]


@pytest.mark.parametrize(
    "bad", ["{not json", "[1, 2]", '{"mcpServers": []}', '{\n  // a comment\n  "mcpServers": {}\n}']
)
def test_bad_json_is_refused_and_untouched(home, bad):
    path = home / ".cursor" / "mcp.json"
    path.parent.mkdir(parents=True)
    path.write_text(bad, encoding="utf-8")
    t = ai_apps.by_id()["cursor"]
    rows = t.plan(True, ENTRY)
    assert rows[0]["change"] == "error" and "untouched" in rows[0]["detail"]
    with pytest.raises(ValueError, match="untouched"):
        t.apply(ENTRY)
    assert path.read_text(encoding="utf-8") == bad and not _baks(path)


def test_new_file_gets_no_backup(home):
    (home / ".cursor").mkdir()
    t = ai_apps.by_id()["cursor"]
    t.apply(ENTRY)
    p = home / ".cursor" / "mcp.json"
    assert json.loads(p.read_text())["mcpServers"]["keepfold"] == ENTRY and not _baks(p)


def test_claude_desktop_uses_its_config_folder(home):
    folder = (
        home
        / {"win32": "APPDATA", "darwin": "Library/Application Support"}.get(sys.platform, ".config")
        / "Claude"
    )  # clients.claude_desktop_config_paths
    t = ai_apps.by_id()["claude-desktop"]
    if not str(folder).startswith(str(home)):
        pytest.skip("APPDATA is not under the temp home")
    assert not t.detect()
    folder.mkdir(parents=True)
    cfg = folder / "claude_desktop_config.json"
    cfg.write_text('{"preferences": {"x": 1}}', encoding="utf-8")
    assert t.detect() and t.plan(True, ENTRY)[0]["file"] == str(cfg)
    t.apply(ENTRY)
    data = json.loads(cfg.read_text())
    assert data["preferences"] == {"x": 1} and data["mcpServers"]["keepfold"] == ENTRY
    t.remove()
    assert json.loads(cfg.read_text())["mcpServers"] == {} and len(_baks(cfg)) == 2


def test_gemini_block_between_markers(home):
    (home / ".gemini").mkdir()
    md = home / ".gemini" / "GEMINI.md"
    md.write_text("# Mine\n\nKeep this.\n", encoding="utf-8")
    t = ai_apps.by_id()["gemini-cli"]
    assert {r["file"] for r in t.plan(True, ENTRY)} == {
        str(home / ".gemini" / "settings.json"),
        str(md),
    }
    t.apply(ENTRY)
    t.apply(ENTRY)  # idempotent: one block
    text = md.read_text(encoding="utf-8")
    assert text.count(ai_apps.Gemini.START) == 1 and text.startswith("# Mine\n\nKeep this.\n")
    t.remove()
    assert md.read_text(encoding="utf-8") == "# Mine\n\nKeep this.\n"
    assert t.plan(False) == []


CODEX = """# my settings
model = "o3"

[mcp_servers.other]
command = "other"
args = ["a"]

[mcp_servers.other.env]
KEY = "v"

[profiles.fast]
model = "o4-mini"
"""


def test_codex_toml_exact_writer(home):
    p = home / ".codex" / "config.toml"
    p.parent.mkdir()
    p.write_text(CODEX, encoding="utf-8")
    t = ai_apps.by_id()["codex"]
    assert t.detect() and not t.connected()
    t.apply(ENTRY)
    data = tomllib.loads(p.read_text(encoding="utf-8"))
    assert data["mcp_servers"]["keepfold"] == ENTRY and data["model"] == "o3"
    assert data["mcp_servers"]["other"]["env"] == {"KEY": "v"}
    assert data["profiles"]["fast"]["model"] == "o4-mini"
    assert p.read_text(encoding="utf-8").startswith(CODEX.rstrip("\n"))
    assert t.connected() and t.plan(True, ENTRY) == []
    t.remove()
    assert p.read_text(encoding="utf-8") == CODEX and len(_baks(p)) == 2


def test_codex_refuses_bad_or_inline_toml(home):
    p = home / ".codex" / "config.toml"
    p.parent.mkdir()
    t = ai_apps.by_id()["codex"]
    for bad in ('model = "o3\n', 'mcp_servers = { keepfold = { command = "x" } }\n'):
        p.write_text(bad, encoding="utf-8")
        assert t.plan(True, ENTRY)[0]["change"] == "error"
        with pytest.raises(ValueError):
            t.apply(ENTRY)
        assert p.read_text(encoding="utf-8") == bad and not _baks(p)


def test_codex_sub_table_of_keepfold_goes_too(home):
    p = home / ".codex" / "config.toml"
    p.parent.mkdir()
    p.write_text(
        '[mcp_servers.keepfold]\ncommand = "old"\n\n[mcp_servers.keepfold.env]\nA = "1"\n'
        "\n[tui]\nx = 1\n",
        encoding="utf-8",
    )
    ai_apps.by_id()["codex"].apply(ENTRY)
    data = tomllib.loads(p.read_text(encoding="utf-8"))
    assert data["mcp_servers"]["keepfold"] == ENTRY and data["tui"] == {"x": 1}


def test_claude_code_plugin_via_cli(home, monkeypatch, fakes):
    monkeypatch.setattr(
        ai_apps, "_which", lambda c: "C:\\bin\\claude.exe" if c == "claude" else None
    )
    monkeypatch.setattr(
        ai_apps, "_run", lambda args, timeout=300: (fakes.append(args), (True, "ok"))[1]
    )
    t = ai_apps.by_id()["claude-code"]
    assert t.detect() and not t.connected()
    plan = t.plan(True, ENTRY)
    assert len(plan) == 1 and "claude plugin install keepfold@keepfold" in plan[0]["detail"]
    t.apply(ENTRY)

    assert fakes[-2:] == [
        ["C:\\bin\\claude.exe", "plugin", "marketplace", "add", str(ai_apps.marketplace())],
        ["C:\\bin\\claude.exe", "plugin", "install", "keepfold@keepfold"],
    ]
    s = home / ".claude" / "settings.json"
    s.parent.mkdir()
    s.write_text('{"enabledPlugins": {"keepfold@keepfold": true}}', encoding="utf-8")
    assert t.connected() and t.plan(True, ENTRY) == []
    t.remove()
    assert fakes[-1] == ["C:\\bin\\claude.exe", "plugin", "uninstall", "keepfold@keepfold"]


def test_claude_code_without_cli_edits_claude_json(home):
    p = home / ".claude.json"
    p.write_text('{"numStartups": 3, "mcpServers": {"x": {"command": "y"}}}', encoding="utf-8")
    t = ai_apps.by_id()["claude-code"]
    assert t.detect()
    t.apply(ENTRY)
    data = json.loads(p.read_text())
    assert data["numStartups"] == 3 and data["mcpServers"]["x"] == {"command": "y"}
    assert data["mcpServers"]["keepfold"] == ENTRY and t.connected()
    t.remove()
    assert "keepfold" not in json.loads(p.read_text())["mcpServers"]


def test_connect_copies_the_five_text_under_five(app, home):
    from keepfold import packs  # TOOLS5: Copy instructions follows `mcp.tools`

    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text("mcp: {tools: five}\n", encoding="utf-8")
    assert call(app, "GET", "/api/connect")[1]["instructions"] == packs.USE_TEXT_FIVE


def test_connect_over_the_api(app, home, vault):
    (home / ".cursor").mkdir()
    _, js, _, _ = call(app, "GET", "/api/connect")
    rows = {r["id"]: r for r in js["targets"]}
    assert len(rows) == 16 and rows["cursor"]["detected"] and not rows["windsurf"]["detected"]
    from keepfold import packs  # CN: Copy instructions copies this, on rows saying where

    assert js["instructions"] == packs.use_text()
    assert rows["cursor"]["paste"] == ai_apps.PASTE_CURSOR
    assert (
        str(vault.resolve())
        in json.loads(rows["cursor"]["snippet"])["mcpServers"]["keepfold"]["args"]
    )
    want = {"cursor": True, "windsurf": True}
    _, plan, _, _ = call(app, "POST", "/api/connect/plan", {"want": want})
    rule = home / ".cursor" / "rules" / "keepfold.mdc"
    assert [(r["id"], r["change"], r["file"]) for r in plan["rows"]] == [  # windsurf: not found
        ("cursor", "add", str(home / ".cursor" / "mcp.json")),
        ("cursor", "add", str(rule)),
    ]
    assert not (home / ".cursor" / "mcp.json").exists()
    assert call(app, "POST", "/api/connect/apply", {"want": want})[0] == 200
    job = wait_job(app)
    assert job["error"] is None and [r["id"] for r in job["result"]["rows"]] == ["cursor"] * 2
    assert "keepfold" in json.loads((home / ".cursor" / "mcp.json").read_text())["mcpServers"]
    assert "keepfold_prime" in rule.read_text(encoding="utf-8")
    call(app, "POST", "/api/connect/apply", {"want": {"cursor": False}})
    wait_job(app)
    assert json.loads((home / ".cursor" / "mcp.json").read_text())["mcpServers"] == {}
    assert not rule.exists()  # only Keepfold's own rule was in it
    assert call(app, "POST", "/api/connect/plan", {"want": {"cursor": "yes"}})[0] == 400
