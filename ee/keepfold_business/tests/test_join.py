"""C3: `keepfold business join` and `leave`. A member's fake home with AI apps in it
joins a live team server (TLS 1.3, the generated CA): the CA is pinned only after its fingerprint
is confirmed, the token is checked, team.json is written owner-only, each installed app's Keepfold
entry runs `keepfold business bridge` and its hook `keepfold business hook` (backups made), and
`leave` puts it all back. Fake homes only: never the real ~/.keepfold or any app's config."""

# ruff: noqa: F811  (the `live` and `member` fixtures are imported from test_bridge)
from __future__ import annotations

import json
import ssl
import sys
from pathlib import Path

import pytest
from keepfold_business import bridge, cli, join, tls
from test_bridge import live, member  # noqa: F401  (the fixtures: a live server and ann's token)
from typer.testing import CliRunner

from keepfold import ai_apps, clients

EXE = "C:/keepfold/bin/keepfold.exe"
PERSONAL = {"command": "C:/old/keepfold.exe", "args": ["mcp", "--vault", "C:/vault"]}
OTHER = {"command": "node", "args": ["other.js"]}
OWN_HOOK = {"hooks": [{"type": "command", "command": "echo mine"}]}


@pytest.fixture
def apps(_no_real_home, monkeypatch):
    """A home with Claude Desktop, Claude Code (its ~/.claude.json and settings.json), Codex CLI
    and Gemini CLI, each already holding the member's personal Keepfold entry; no real `claude`."""
    h = _no_real_home
    monkeypatch.setattr(ai_apps, "_which", lambda c: None)
    monkeypatch.setattr(clients, "mcp_command", lambda: EXE)
    for d in (
        "LOCALAPPDATA/Claude-Data/claude_ab12",
        "XDG_CONFIG_HOME/Claude",
        "Library/Application Support/Claude",
        ".claude",
        ".codex",
        ".gemini",
    ):
        (h / d).mkdir(parents=True)
    files = {
        clients.claude_desktop_config_paths()[0]: {
            "mcpServers": {"keepfold": PERSONAL, "other": OTHER}
        },
        h / ".claude.json": {"mcpServers": {"keepfold": PERSONAL}},
        h / ".claude" / "settings.json": {"hooks": {"UserPromptSubmit": [OWN_HOOK]}},
        h / ".gemini" / "settings.json": {"mcpServers": {"keepfold": PERSONAL}},
    }
    for p, data in files.items():
        p.write_text(json.dumps(data, indent=2), "utf-8")
    (h / ".codex" / "config.toml").write_text(
        '[mcp_servers.keepfold]\ncommand = "C:/old/keepfold.exe"\nargs = ["mcp"]\n', "utf-8"
    )
    return h


def _snapshot(home: Path) -> dict[str, bytes]:
    return {
        p.relative_to(home).as_posix(): p.read_bytes()
        for p in sorted(home.rglob("*"))
        if p.is_file()
    }


def _fp(ca) -> str:
    return tls.fingerprint(ca)  # AB:CD:… as the admin's Settings page shows it


def _team() -> dict:
    return json.loads(Path.home().joinpath(*join.TEAM_FILE).read_text("utf-8"))


def test_joining_pins_the_ca_checks_the_token_and_points_the_apps_at_the_team(live, member, apps):
    url, ca = live
    before = _snapshot(apps)
    res = join.connect(url, member, None, _fp(ca).lower().replace(":", ""))
    assert res["fingerprint"] == _fp(ca) and res["url"] == url
    # team.json: exactly {url, token, ca}; the CA is the server's, as PEM text the bridge reads
    team = _team()
    assert set(team) == {"url", "token", "ca"} and team["url"] == url and team["token"] == member
    assert team["ca"].strip() == Path(ca).read_text("utf-8").strip()
    assert bridge.settings()[0] == url + "/mcp" and bridge.settings()[1] == member
    bridge._tls(team["ca"])  # builds: it is a certificate
    # every app's Keepfold entry is the bridge, whatever else it holds stays
    desk = json.loads(clients.claude_desktop_config_paths()[0].read_text("utf-8"))
    assert desk["mcpServers"]["keepfold"] == {"command": EXE, "args": ["business", "bridge"]}
    assert desk["mcpServers"]["other"] == OTHER
    for p in (apps / ".claude.json", apps / ".gemini" / "settings.json"):
        assert json.loads(p.read_text("utf-8"))["mcpServers"]["keepfold"] == {
            "command": EXE,
            "args": ["business", "bridge"],
        }
    codex = (apps / ".codex" / "config.toml").read_text("utf-8")
    assert 'args = ["business", "bridge"]' in codex and "C:/old" not in codex
    # their hooks run `keepfold business hook`, not prime-hook; the owner's own hook stays
    cc = json.loads((apps / ".claude" / "settings.json").read_text("utf-8"))["hooks"]
    assert cc["UserPromptSubmit"][0] == OWN_HOOK
    cmds = [h["command"] for g in cc["UserPromptSubmit"][1:] for h in g["hooks"]]
    assert len(cmds) == 1 and "business hook --client claude-code" in cmds[0]
    assert {"SessionStart", "PreCompact"} <= set(cc)
    for p, client in (
        (apps / ".codex" / "hooks.json", "codex"),
        (apps / ".gemini" / "settings.json", "gemini"),
    ):
        text = p.read_text("utf-8")
        assert f"business hook --client {client}" in text and "prime-hook" not in text
    # a backup of every file that existed, holding the personal setup
    for rel in (
        ".claude.json",
        ".gemini/settings.json",
        ".codex/config.toml",
        ".claude/settings.json",
    ):
        p = apps / rel
        baks = list(p.parent.glob(p.name + ".keepfold-*.bak"))
        assert any(b.read_bytes() == before[rel] for b in baks), rel
    # the token is in team.json and nowhere else: not in an app file, not in what connect returns
    for rel, data in _snapshot(apps).items():
        assert (member.encode() in data) == (rel == ".keepfold/team.json"), rel
    assert member not in json.dumps(res)


def test_team_json_is_readable_by_this_account_only(live, member, apps):
    join.connect(live[0], member, None, _fp(live[1]))
    p = apps / ".keepfold" / "team.json"
    if sys.platform == "win32":
        from keepfold import doctor

        assert doctor._owner_only(doctor._sddl(p), doctor._my_sid())
    else:
        assert p.stat().st_mode & 0o777 == 0o600
    assert not list(p.parent.glob(".team.json.*.tmp"))  # the temp file of the replace is gone


def test_a_wrong_fingerprint_changes_nothing(live, member, apps):
    before = _snapshot(apps)
    with pytest.raises(join.JoinError, match="not the one you gave"):
        join.connect(live[0], member, None, "ab" * 32)
    with pytest.raises(join.JoinError, match="64 hex"):
        join.connect(live[0], member, None, "ab:cd")
    assert _snapshot(apps) == before


def test_nothing_is_trusted_without_a_confirmed_fingerprint(live, member, apps):
    before = _snapshot(apps)
    with pytest.raises(join.JoinError, match="fingerprint"):
        join.connect(live[0], member)  # no fingerprint, nobody to ask
    seen = []
    with pytest.raises(join.JoinError, match="Not trusted"):
        join.connect(live[0], member, None, None, lambda fp: (seen.append(fp), False)[1])
    assert seen == [_fp(live[1])] and _snapshot(apps) == before
    assert join.connect(live[0], member, None, None, lambda fp: True)["fingerprint"] == _fp(live[1])


def test_a_token_the_server_does_not_accept_is_refused_before_anything_is_written(live, apps):
    before = _snapshot(apps)
    with pytest.raises(join.JoinError, match="did not accept"):
        join.connect(live[0], "kft_" + "z" * 43, None, _fp(live[1]))
    with pytest.raises(join.JoinError, match="not a join code"):
        join.connect(live[0], "hunter2", None, _fp(live[1]))
    with pytest.raises(join.JoinError, match="https://"):
        join.connect("http://localhost:1", "kft_" + "z" * 43, None, _fp(live[1]))
    assert _snapshot(apps) == before


def test_an_unreachable_server_is_an_error_not_a_hang(apps):
    with pytest.raises(join.JoinError, match="Cannot reach"):
        join.connect("https://127.0.0.1:1", "kft_" + "z" * 43, None, "ab" * 32)


def test_the_chain_is_the_servers_own_certificate_then_the_ca(live):
    url, ca = live
    ders = join.chain("localhost", int(url.rsplit(":", 1)[1]))
    assert join.show(join.sha(ders[-1])) == _fp(ca) and len(ders) == 2
    assert ssl.DER_cert_to_PEM_cert(ders[-1]).strip() == Path(ca).read_text("utf-8").strip()


def test_the_cli_takes_the_code_from_stdin_and_never_prints_it(live, member, apps):
    url, ca = live
    r = CliRunner().invoke(cli.app, ["join", url, "--fingerprint", _fp(ca)], input=member + "\n")
    assert r.exit_code == 0, r.output
    assert member not in r.output and _fp(ca) in r.output and "Joined" in r.output
    assert _team()["token"] == member
    # a code on the command line is not an option any more
    assert CliRunner().invoke(cli.app, ["join", url, "--code", member]).exit_code == 2


def test_the_cli_shows_the_fingerprint_and_asks_when_none_is_given(live, member, apps):
    url, ca = live
    no = CliRunner().invoke(cli.app, ["join", url], input=member + "\nn\n")
    assert no.exit_code == 1 and _fp(ca) in no.output and member not in no.output
    assert not (apps / ".keepfold" / "team.json").exists()
    yes = CliRunner().invoke(cli.app, ["join", url], input=member + "\ny\n")
    assert yes.exit_code == 0 and "Joined" in yes.output and member not in yes.output
    gone = CliRunner().invoke(cli.app, ["join", url], input="")  # stdin ends: nothing is trusted
    assert gone.exit_code != 0


def test_leaving_puts_every_app_back_and_deletes_team_json(live, member, apps):
    before = _snapshot(apps)
    join.connect(live[0], member, None, _fp(live[1]))
    created = {p for p in _snapshot(apps) if p not in before}
    assert ".codex/hooks.json" in created  # the join made it
    res = join.leave()
    after = _snapshot(apps)
    assert not res["warnings"], res
    assert not (apps / ".keepfold" / "team.json").exists()
    assert not (apps / ".keepfold" / "team-join.json").exists()
    for rel, data in before.items():
        assert after[rel] == data, rel  # the personal setup, byte for byte
    assert ".codex/hooks.json" not in after
    # only Undo's files are new: a backup, and the empty `.new` marker beside a file the join
    # created (ai_apps.files: Undo deletes such a file, so Disconnect leaves the marker as it leaves
    # a backup)
    assert all(rel.endswith((".bak", ".new")) or rel in before for rel in after)
    with pytest.raises(bridge.BridgeError):
        bridge.settings()  # not joined any more


def test_leaving_keeps_what_the_owner_changed_since(live, member, apps):
    join.connect(live[0], member, None, _fp(live[1]))
    desk = clients.claude_desktop_config_paths()[0]
    data = json.loads(desk.read_text("utf-8"))
    data["mcpServers"]["later"] = OTHER  # the owner added a server after joining
    desk.write_text(json.dumps(data), "utf-8")
    res = join.leave()
    got = json.loads(desk.read_text("utf-8"))["mcpServers"]
    assert got == {"other": OTHER, "later": OTHER}  # Keepfold's entry out, theirs kept
    assert any(desk.name in w for w in res["warnings"])


def test_leaving_without_a_record_only_deletes_team_json(apps):
    team = apps / ".keepfold" / "team.json"
    team.parent.mkdir(exist_ok=True)
    team.write_text("{}", "utf-8")
    before = _snapshot(apps)
    res = join.leave()
    assert not team.exists() and any("No record" in w for w in res["warnings"])
    assert dict(_snapshot(apps).items()) == {
        k: v for k, v in before.items() if k != ".keepfold/team.json"
    }


def test_leave_is_a_cli_command(live, member, apps):
    join.connect(live[0], member, None, _fp(live[1]))
    r = CliRunner().invoke(cli.app, ["leave"])
    assert r.exit_code == 0 and "Left the team" in r.output and member not in r.output


def test_joining_a_second_time_leaves_one_team_entry_and_leave_still_restores(live, member, apps):
    before = _snapshot(apps)
    join.connect(live[0], member, None, _fp(live[1]))
    join.connect(live[0], member, None, _fp(live[1]))
    gem = json.loads((apps / ".gemini" / "settings.json").read_text("utf-8"))
    cmds = [h["command"] for gs in gem["hooks"].values() for g in gs for h in g["hooks"]]
    assert sum("business hook" in c for c in cmds) == 2  # BeforeAgent and SessionStart, once each
    assert not join.leave()["warnings"]
    after = _snapshot(apps)
    assert all(after[rel] == data for rel, data in before.items())


# ---- C3 follow-up: with the Claude Code plugin on, the plugin's own commands carry the team ----

PLUGIN = Path(__file__).resolve().parents[3] / "plugin"


@pytest.fixture
def plugin_apps(apps):
    """The same home with the Keepfold plugin on in Claude Code and, as the plugin route gives, no
    `keepfold` entry in ~/.claude.json; a personal vault already on disk."""
    (apps / ".claude.json").write_text(json.dumps({"mcpServers": {}}), "utf-8")
    (apps / ".claude" / "settings.json").write_text(
        json.dumps(
            {
                "enabledPlugins": {"keepfold@keepfold": True},
                "hooks": {"UserPromptSubmit": [OWN_HOOK]},
            },
            indent=2,
        ),
        "utf-8",
    )
    personal = apps / "Notes"
    (personal / "me").mkdir(parents=True)
    (personal / "me" / "profile.md").write_text("# Me\n", "utf-8")
    (apps / ".keepfold").mkdir(exist_ok=True)
    (apps / ".keepfold" / "config.yaml").write_text(f"vault: {personal.as_posix()}\n", "utf-8")
    return apps


def _claude_code_keepfold(home: Path) -> tuple[int, int]:
    """(Keepfold MCP servers, Keepfold prompt hooks) Claude Code runs: the plugin's own (its
    .mcp.json and hooks.json, while it is on), plus ~/.claude.json's entry and settings.json's."""
    from keepfold import doctor

    on = doctor.plugin_enabled()
    servers = on * len(json.loads((PLUGIN / ".mcp.json").read_text("utf-8"))["mcpServers"])
    servers += "keepfold" in json.loads((home / ".claude.json").read_text("utf-8")).get(
        "mcpServers", {}
    )
    plug = json.loads((PLUGIN / "hooks" / "hooks.json").read_text("utf-8"))["hooks"]
    primes = on * sum(
        "prime-hook" in h["command"] for g in plug["UserPromptSubmit"] for h in g["hooks"]
    )
    mine = json.loads((home / ".claude" / "settings.json").read_text("utf-8")).get("hooks", {})
    primes += sum(
        bool(ai_apps._OURS.search(h["command"]))
        for g in mine.get("UserPromptSubmit", [])
        for h in g["hooks"]
    )
    return servers, primes


def test_with_the_plugin_on_claude_code_runs_one_keepfold_server_and_one_prime(
    live, member, plugin_apps, monkeypatch, capsys
):
    import io

    from keepfold_business import bridge as bridge_mod

    from keepfold import entry, taint
    from keepfold import prime_hook as ph

    url, ca = live
    before = _snapshot(plugin_apps)
    assert _claude_code_keepfold(plugin_apps) == (1, 1)
    r = CliRunner().invoke(cli.app, ["join", url, "--fingerprint", _fp(ca)], input=member + "\n")
    assert r.exit_code == 0, r.output
    after = _snapshot(plugin_apps)
    for rel in (".claude.json", ".claude/settings.json", "Notes/me/profile.md"):
        assert after[rel] == before[rel], rel  # nothing written for Claude Code; the vault kept
    assert _claude_code_keepfold(plugin_apps) == (1, 1)  # the plugin's, now the team's
    assert "Claude Code: its Keepfold plugin now serves the team" in r.output
    assert "Your AI apps now use your personal space on the team" in r.output
    assert "stay on disk" in r.output and member not in r.output
    # other apps still get their written entry (no plugin there)
    assert json.loads((plugin_apps / ".gemini" / "settings.json").read_text("utf-8"))["mcpServers"][
        "keepfold"
    ] == {"command": EXE, "args": ["business", "bridge"]}

    # the plugin's `keepfold prime-hook` primes from the team server, through the real seam
    payload = json.dumps(
        {
            "session_id": "s-1",
            "hook_event_name": "UserPromptSubmit",
            "prompt": "tell me about quokkabridge notes",
            "cwd": str(plugin_apps),
        }
    )
    monkeypatch.setattr(sys, "argv", ["keepfold", "prime-hook"])
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(payload.encode())))
    entry.main()
    out = capsys.readouterr().out
    assert json.loads(out)["hookSpecificOutput"]["additionalContext"] and member not in out
    assert ph.NUDGE not in out  # primed by the server, not the fallback
    # the plugin's `keepfold mcp` (no --vault) serves the bridge
    ran = []
    monkeypatch.setattr(bridge_mod, "run", lambda u=None: ran.append(u) or 0)
    monkeypatch.setattr(sys, "argv", ["keepfold", "mcp"])
    entry.main()
    assert ran == [None]

    res = join.leave()
    assert not res["warnings"], res
    assert not any(r["app"] == "claude-code" for r in res["rows"])
    gone = _snapshot(plugin_apps)
    for rel, data in before.items():
        assert gone[rel] == data, rel
    assert not (plugin_apps / ".keepfold" / "team.json").exists()
    assert _claude_code_keepfold(plugin_apps) == (1, 1)  # the plugin's, on the local vault again
    assert not taint.joined_team()


def test_without_a_personal_vault_the_join_says_nothing_about_one(live, member, apps):
    assert not any(
        "personal space" in n for n in join.connect(live[0], member, None, _fp(live[1]))["notes"]
    )


def test_the_chain_fetch_refuses_the_metadata_address():
    with pytest.raises(join.JoinError, match="Cannot reach") as e:
        join.chain("169.254.169.254", 443)  # refused before any connect
    assert "EgressDenied" in str(e.value)
