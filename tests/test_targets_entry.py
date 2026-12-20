"""C3: the command and arguments override in ai_apps.py. A joined team points each app's
Keepfold entry at `keepfold business bridge` and its prompt hook at `keepfold business hook`
(`Override`); the writers, the backups and Disconnect work as for the usual entry. Fake homes only
(the `home` fixture), never a real app config or `claude`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from keepfold import ai_apps, clients

BASE = {"command": "C:\\k\\keepfold.exe", "args": ["mcp", "--vault", "C:\\vault"]}
TEAM = ai_apps.Override("C:\\k\\keepfold.exe", ["business", "bridge"], "business hook")


@pytest.fixture(autouse=True)
def _fake_apps(home, monkeypatch):
    monkeypatch.setattr(ai_apps, "_which", lambda c: None)  # never the real `claude` or `gemini`
    for d in (
        ".claude",
        ".codex",
        ".gemini",
        ".cursor",
        ".config/Claude",
        "LOCALAPPDATA/Claude-Data/claude_ab12",
        "Library/Application Support/Claude",
    ):
        (home / d).mkdir(parents=True)


def _json(p: Path) -> dict:
    return json.loads(p.read_text("utf-8"))


def test_an_override_is_a_plain_entry_in_every_file_it_is_written_to(home):
    assert dict(TEAM) == {"command": "C:\\k\\keepfold.exe", "args": ["business", "bridge"]}
    assert type(json.loads(json.dumps(TEAM))) is dict and TEAM.hook == "business hook"
    rows = ai_apps.apply_all({"gemini-cli": True, "cursor": True, "claude-desktop": True}, TEAM)
    assert {r["id"] for r in rows} >= {"gemini-cli", "cursor", "claude-desktop"}
    for p in (
        home / ".gemini" / "settings.json",
        home / ".cursor" / "mcp.json",
        clients.claude_desktop_config_paths()[0],
    ):
        assert _json(p)["mcpServers"]["keepfold"] == dict(TEAM), p
    assert "keepfold_prime" in (home / ".cursor" / "rules" / "keepfold.mdc").read_text("utf-8")


def test_gemini_and_codex_hooks_run_the_team_hook_and_keep_their_taint_hook(home):
    ai_apps.apply_all({"gemini-cli": True, "codex": True}, TEAM)
    gem = _json(home / ".gemini" / "settings.json")["hooks"]
    cmd = lambda g: g["hooks"][0]["command"]  # noqa: E731
    assert all(
        cmd(g).endswith("business hook --client gemini")
        for g in gem["BeforeAgent"] + gem["SessionStart"]
    )
    assert cmd(gem["AfterTool"][0]).endswith("taint --client gemini")
    codex = _json(home / ".codex" / "hooks.json")["hooks"]
    assert all(
        cmd(g).endswith("business hook --client codex")
        for g in codex["UserPromptSubmit"] + codex["SessionStart"]
    )
    assert cmd(codex["PostToolUse"][0]).endswith("taint --client codex")
    assert 'args = ["business", "bridge"]' in (home / ".codex" / "config.toml").read_text("utf-8")


def test_the_usual_entry_still_writes_prime_hook(home):
    ai_apps.apply_all({"gemini-cli": True, "codex": True}, BASE)
    text = (home / ".gemini" / "settings.json").read_text("utf-8")
    assert "prime-hook --client gemini" in text and "business" not in text
    assert "prime-hook --client codex" in (home / ".codex" / "hooks.json").read_text("utf-8")


def test_the_team_hooks_replace_the_usual_ones_and_back_without_doubling(home):
    ai_apps.apply_all({"gemini-cli": True}, BASE)
    ai_apps.apply_all({"gemini-cli": True}, TEAM)
    text = (home / ".gemini" / "settings.json").read_text("utf-8")
    assert text.count("business hook --client gemini") == 2 and "prime-hook" not in text
    ai_apps.apply_all({"gemini-cli": True}, BASE)
    text = (home / ".gemini" / "settings.json").read_text("utf-8")
    assert text.count("prime-hook --client gemini") == 2 and "business" not in text


def test_disconnect_takes_the_team_hooks_and_entries_out(home):
    ai_apps.apply_all({"gemini-cli": True, "codex": True, "claude-code": True}, TEAM)
    ai_apps.apply_all({"gemini-cli": False, "codex": False, "claude-code": False}, None)
    for p in (
        home / ".gemini" / "settings.json",
        home / ".claude.json",
        home / ".codex" / "config.toml",
        home / ".claude" / "settings.json",
        home / ".codex" / "hooks.json",
    ):
        assert not p.exists() or "business" not in p.read_text("utf-8"), p


def test_claude_code_gets_the_entry_and_the_hooks_never_the_plugin(home, monkeypatch):
    ran = []
    monkeypatch.setattr(
        ai_apps, "_which", lambda c: "C:\\bin\\claude.exe" if c == "claude" else None
    )
    monkeypatch.setattr(
        ai_apps, "_run", lambda args, timeout=300: (ran.append(args), (True, ""))[1]
    )
    monkeypatch.setattr(ai_apps.ClaudeCode, "_source", lambda self: "owner/repo")
    (home / ".claude" / "settings.json").write_text(
        json.dumps(
            {
                "hooks": {
                    "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "echo mine"}]}]
                },
                "theme": "dark",
            }
        ),
        "utf-8",
    )
    t = ai_apps.by_id()["claude-code"]
    assert {r["file"] for r in t.plan(True, TEAM)} == {
        str(home / ".claude.json"),
        str(home / ".claude" / "settings.json"),
    }
    rows = ai_apps.apply_all({"claude-code": True}, TEAM)
    assert not any(r["change"] == "error" for r in rows) and ran == []  # no `claude plugin ...`
    assert _json(home / ".claude.json")["mcpServers"]["keepfold"] == dict(TEAM)
    s = _json(home / ".claude" / "settings.json")
    assert (
        s["theme"] == "dark"
        and s["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"] == "echo mine"
    )
    cmds = {ev: [h["command"] for g in gs for h in g["hooks"]] for ev, gs in s["hooks"].items()}
    assert set(cmds) == {"UserPromptSubmit", "SessionStart", "PreCompact"}
    assert all(c[-1].endswith("business hook --client claude-code") for c in cmds.values())
    assert list((home / ".claude").glob("settings.json.keepfold-*.bak"))  # backed up first
    # remove_team: the entry and the hooks out, the owner's hook and settings stay, no plugin call
    t.remove_team()
    assert ran == [] and "keepfold" not in _json(home / ".claude.json").get("mcpServers", {})
    s = _json(home / ".claude" / "settings.json")
    assert s == {
        "hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "echo mine"}]}]},
        "theme": "dark",
    }


def test_with_the_plugin_on_claude_code_gets_nothing_written(home):
    """The plugin's own `keepfold mcp` and `prime-hook` hand over to the team (taint.to_team), so
    a second entry or hook would give Claude Code two Keepfold servers and two primes."""
    settings = home / ".claude" / "settings.json"
    settings.write_text(json.dumps({"enabledPlugins": {"keepfold@keepfold": True}}), "utf-8")
    before = settings.read_bytes()
    t = ai_apps.by_id()["claude-code"]
    assert t.plan(True, TEAM) == [] and t.apply(TEAM) == []
    assert ai_apps.apply_all({"claude-code": True}, TEAM) == []
    assert settings.read_bytes() == before and not (home / ".claude.json").exists()


def test_a_settings_file_that_is_not_json_is_left_alone(home):
    p = home / ".claude" / "settings.json"
    p.write_text("// mine\n{}", "utf-8")
    t = ai_apps.by_id()["claude-code"]
    with pytest.raises(ValueError, match="not plain JSON"):
        t.apply(TEAM)
    assert p.read_text("utf-8") == "// mine\n{}" and not (home / ".claude.json").exists()


def test_the_first_backup_since_is_the_file_before_the_change(home):
    f = home / ".gemini" / "settings.json"
    f.write_text("{}", "utf-8")
    start = ai_apps.datetime.now().strftime(ai_apps._STAMP)
    ai_apps.apply_all({"gemini-cli": True}, TEAM)  # MCP entry, then hooks: two writes
    assert len(list(f.parent.glob("settings.json.keepfold-*.bak"))) == 2
    assert ai_apps.first_backup_since(f, start).read_text("utf-8") == "{}"
    assert ai_apps.first_backup_since(f, "29990101-000000") is None
    assert ai_apps.undo_files(ai_apps.by_id()["gemini-cli"])  # Undo still finds the newest


@pytest.mark.skipif(ai_apps.sys.platform != "win32", reason="the Windows shells")
def test_the_hook_command_runs_under_the_shell_each_app_uses_with_spaces_in_the_path(tmp_path):
    """Claude Code (bash) and Codex (cmd.exe) run `"exe" args`, Gemini (PowerShell) `& 'exe'
    args`; each is run for real, from a folder with a space in its name. A form in the wrong
    shell fails, which is why each app has its own."""
    import shutil
    import subprocess

    src = Path(ai_apps.sys.executable).parent / "keepfold.exe"  # a launcher that finds its Python
    bash = shutil.which("bash")
    if not src.is_file() or not bash:
        pytest.skip("no keepfold.exe launcher or no bash here")
    exe = tmp_path / "Program Files" / "Keep fold" / "keepfold.exe"
    exe.parent.mkdir(parents=True)
    shutil.copy2(src, exe)
    base = {"command": str(exe), "args": []}
    plain = ai_apps.hook_command(base, "--help --client claude-code")
    ps = ai_apps.hook_command(base, "--help --client gemini", powershell=True)

    def ran(argv) -> bool:
        r = subprocess.run(
            argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60
        )
        return "Usage: keepfold" in r.stdout + r.stderr

    assert ran(f'cmd.exe /s /c "{plain}"') and ran([bash, "-c", plain])
    assert ran(["powershell.exe", "-NoProfile", "-Command", ps])
    assert not ran(["powershell.exe", "-NoProfile", "-Command", plain])  # PowerShell's own form
