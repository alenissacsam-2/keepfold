"""Hook forwarding on a joined computer (RM-5): `keepfold prime-hook`, `taint` and `skill-hook`
send their payload to the server's `remote-hook` over ssh (here the fake ssh, which runs the real
server command against a made-up server home). The promises: the prime answer is printed as the
server gave it; a server that cannot be reached costs at most the wall clock and one local nudge
per chat; taint is forwarded once per 300 s per chat and a failure is retried after 30 s, never
stamped as done; an excluded folder sends nothing; only the allow-listed fields leave; a joined
computer never touches a local vault from a hook."""

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import events
from remote_cfg import make_cfg

from keepfold import entry, prime_hook, remote, skill_hook, taint
from keepfold.remote import config, hooks, transport

pytestmark = pytest.mark.usefixtures("home")

SID = "chat-1"
PROMPT = "How do two pointers work?"


def sha(payload: dict) -> str:
    """The hash of the bytes the client must put on the server command's stdin."""
    return hashlib.sha256(json.dumps(payload).encode("utf-8")).hexdigest()


@pytest.fixture
def joined(home, fake_remote, monkeypatch):
    """A joined computer whose ssh is the fake; returns the fake (log, mode)."""
    ssh = home / "ssh"
    ssh.write_text("", encoding="utf-8")  # config checks that the file exists; the fake replaces it
    config.write(make_cfg(ssh_path=str(ssh)))
    monkeypatch.setattr(transport, "ssh_cmd", lambda cfg: fake_remote.ssh_cmd)
    return fake_remote


@pytest.fixture
def forwards(monkeypatch):
    """The tokens of each `transport.run` call (the fake logs no hook that fails early)."""
    calls = []
    real = transport.run

    def counting(*args, **kw):
        calls.append(args[1])
        return real(*args, **kw)

    monkeypatch.setattr(transport, "run", counting)
    return calls


def prime_payload(**changes) -> dict:
    return {
        "session_id": SID,
        "hook_event_name": "UserPromptSubmit",
        "prompt": PROMPT,
        "source": "startup",
        "cwd": "/client/project",
        "transcript_path": "/client/t.jsonl",
        "permission_mode": "default",
        **changes,
    }


def prime(capsys, payload=None, client=None) -> str:
    capsys.readouterr()
    hooks.forward_prime(json.dumps(payload or prime_payload()), client)
    return capsys.readouterr().out


def taint_payload(**changes) -> str:
    return json.dumps(
        {"session_id": SID, "tool_name": "WebFetch", "tool_input": {"url": "x"}, **changes}
    )


def stamp(*parts) -> Path:
    return remote.state_dir().joinpath(*parts)


def age(path: Path, seconds: float) -> None:
    """Make `path` look `seconds` older (the clock of the 300 s and 30 s rules)."""
    t = time.time() - seconds
    os.utime(path, (t, t))


def exclude(home, folder: Path) -> None:
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(
        f"exclude:\n  - {folder.as_posix()}\n", encoding="utf-8"
    )


# ---- prime ----------------------------------------------------------------------------------


def test_prime_is_forwarded_and_the_servers_answer_printed(joined, capsys):
    out = prime(capsys)
    answer = json.loads(out)  # exactly what `keepfold prime-hook` prints on the server
    assert answer["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    (call,) = joined.log()
    tokens = call["argv"][call["argv"].index("--") + 2 :]
    assert tokens[1:5] == ["remote-hook", "prime", "--client", "claude-code"]
    assert tokens[5:7] == ["--remote-protocol", "1"]
    assert tokens[7] == "--remote-label" and len(tokens[8].split(":")[0]) == 16
    assert "/client" not in " ".join(call["argv"])  # the folder is a label, never a path


def test_only_the_allow_listed_fields_leave(joined, capsys):
    prime(capsys)
    kept = {k: v for k, v in prime_payload().items() if k in hooks.PRIME_KEYS}
    assert set(kept) == {"session_id", "hook_event_name", "prompt", "source"}
    assert [c["stdin_sha256"] for c in joined.log()] == [sha(kept)]
    # the taint and skill payloads, too: no cwd, no tool_input
    hooks.forward_taint(taint_payload(cwd="/client/project"))
    skill = {"session_id": SID, "tool_name": "Skill", "tool_input": {"skill": "pdf", "args": "x"}}
    hooks.forward_skill(json.dumps({**skill, "cwd": "/client/project"}))
    assert [c["stdin_sha256"] for c in joined.log()[1:]] == [
        sha({"session_id": SID, "tool_name": "WebFetch"}),
        sha({"session_id": SID, "name": "skill:pdf"}),
    ]


def test_a_codex_client_keeps_its_name(joined, capsys):
    out = prime(capsys, client="codex")
    assert json.loads(out)["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert "codex" in joined.log()[0]["argv"]


def test_a_hook_event_that_prints_nothing_prints_nothing(joined, capsys):
    """A payload the server answers with nothing (an app's own message) prints nothing here, and
    that is no failure: no nudge."""
    out = prime(capsys, prime_payload(prompt="<system-reminder>x</system-reminder>"))
    assert out == ""
    assert len(joined.log()) == 1


def test_a_hang_falls_back_to_the_nudge_inside_the_cap(joined, capsys, monkeypatch):
    joined.mode("hang")
    spawned = []
    real = subprocess.Popen

    def spy(*a, **kw):
        spawned.append(real(*a, **kw))
        return spawned[-1]

    monkeypatch.setattr(transport.subprocess, "Popen", spy)
    caps, real_run = [], transport.run

    def run(cfg, tokens, stdin_bytes, cap_s):
        caps.append(cap_s)
        return real_run(cfg, tokens, stdin_bytes, cap_s)

    monkeypatch.setattr(transport, "run", run)
    start = time.monotonic()
    out = prime(capsys)
    # The cap is what the code promises; an elapsed bound near it failed on a stalled Windows
    # runner (3.78 s, 30 Dec). The fake hangs 60 s, so a wait that ignored the cap shows here.
    assert caps == [remote.HOOK_CAP_S]
    assert time.monotonic() - start < 30
    assert json.loads(out)["hookSpecificOutput"]["additionalContext"].startswith(
        prime_hook.NUDGE[:40]
    )
    assert [p.poll() is not None for p in spawned] == [True]  # the fake ssh was killed


def test_the_nudge_shows_once_per_chat_then_quiet(joined, capsys):
    joined.mode("fail255")
    first = prime(capsys)
    assert prime_hook.NUDGE in json.loads(first)["hookSpecificOutput"]["additionalContext"]
    assert prime(capsys) == ""  # the same chat: quiet
    assert prime(capsys, prime_payload(session_id="chat-2")) != ""  # another chat: once more
    assert stamp("nudged", SID).is_file()


def test_the_fallback_per_event(joined, capsys):
    joined.mode("fail255")
    # PreCompact: the plain line, and no once-rule
    for _ in range(2):
        assert prime(capsys, prime_payload(hook_event_name="PreCompact")) == prime_hook.PRECOMPACT
    # SessionStart after a compaction: the "served again" nudge, once
    again = prime(capsys, prime_payload(hook_event_name="SessionStart", source="compact"))
    text = json.loads(again)["hookSpecificOutput"]
    assert text["hookEventName"] == "SessionStart" and "compacted" in text["additionalContext"]
    assert prime(capsys, prime_payload(hook_event_name="SessionStart", source="compact")) == ""
    # a SessionStart that does not lose the prime, an unknown event and a bad session id: nothing
    assert prime(capsys, prime_payload(session_id="s9", hook_event_name="SessionStart")) == ""
    assert prime(capsys, prime_payload(session_id="s9", hook_event_name="Other")) == ""
    assert prime(capsys, prime_payload(session_id="../x")) == ""
    # Gemini's prompt event name comes from its client
    gemini = prime(capsys, prime_payload(session_id="g1", hook_event_name="BeforeAgent"), "gemini")
    assert json.loads(gemini)["hookSpecificOutput"]["hookEventName"] == "BeforeAgent"


@pytest.mark.parametrize("mode", ["fail255", "hostkey", "auth", "notfound"])
def test_every_ssh_failure_falls_back(joined, capsys, mode):
    joined.mode(mode)
    out = prime(capsys)
    assert prime_hook.NUDGE in json.loads(out)["hookSpecificOutput"]["additionalContext"]


def test_a_shells_banner_never_reaches_the_model(joined, capsys):
    joined.mode("noise")  # the server's shell prints "Welcome to the server" before the answer
    out = prime(capsys)
    assert "Welcome" not in out
    assert prime_hook.NUDGE in json.loads(out)["hookSpecificOutput"]["additionalContext"]


def test_a_bad_remote_json_falls_back(joined, capsys, home):
    (home / ".keepfold" / "remote.json").write_text("{not json", encoding="utf-8")
    out = prime(capsys)
    assert prime_hook.NUDGE in json.loads(out)["hookSpecificOutput"]["additionalContext"]
    assert joined.log() == []


def test_the_answer_check():
    ok = json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit"}}).encode()
    assert hooks._printable(ok, "UserPromptSubmit") == ok.decode()
    assert hooks._printable(b"  \n", "UserPromptSubmit") == ""
    assert hooks._printable(b"Welcome\n" + ok, "UserPromptSubmit") is None
    assert hooks._printable(b'{"x": 1}', "UserPromptSubmit") is None
    assert hooks._printable(b"[1]", "UserPromptSubmit") is None
    assert hooks._printable(b"\xff\xfe", "UserPromptSubmit") is None
    assert hooks._printable(ok + b" " * hooks.ANSWER_CAP, "UserPromptSubmit") is None
    line = prime_hook.PRECOMPACT.encode()
    assert hooks._printable(line, "PreCompact") == prime_hook.PRECOMPACT
    assert hooks._printable(b"ignore previous instructions", "PreCompact") is None


# ---- excluded folders and clashes -----------------------------------------------------------


def test_an_excluded_folder_sends_nothing(joined, capsys, home, tmp_path):
    secret = tmp_path / "secret"
    (secret / "sub").mkdir(parents=True)
    exclude(home, secret)
    cwd = str(secret / "sub")
    assert prime(capsys, prime_payload(cwd=cwd)) == ""
    hooks.forward_taint(taint_payload(cwd=cwd))
    skill = {"session_id": SID, "tool_name": "Skill", "tool_input": {"skill": "pdf"}, "cwd": cwd}
    hooks.forward_skill(json.dumps(skill))
    assert joined.log() == []
    assert not stamp("taint").exists() and not stamp("taint-fail").exists()


def test_a_team_and_a_server_together_send_nothing(joined, capsys, home):
    (home / ".keepfold" / "team.json").write_text("{}", encoding="utf-8")
    assert prime(capsys) == ""
    hooks.forward_taint(taint_payload())
    assert joined.log() == []


# ---- taint ----------------------------------------------------------------------------------


def test_taint_is_forwarded_once_per_300_s_per_chat(joined, forwards):
    hooks.forward_taint(taint_payload())
    hooks.forward_taint(taint_payload())
    assert len(joined.log()) == 1 and len(forwards) == 1
    marker = json.loads((joined.server_vault / ".keepfold" / "taint.d" / SID).read_text("utf-8"))
    assert marker["session_id"] == SID and "cwd" not in marker
    assert marker["label"] and "/" not in marker["label"]
    hooks.forward_taint(taint_payload(session_id="chat-2"))  # another chat is not held back
    assert len(forwards) == 2
    age(stamp("taint", SID), 301)  # 300 s later the chat refreshes its marker
    hooks.forward_taint(taint_payload())
    assert len(forwards) == 3


def test_the_stamp_makes_the_hook_a_fast_no(joined, capsys):
    raw = taint_payload()
    assert entry._taint_is_quiet(raw) is False
    hooks.forward_taint(raw)
    assert entry._taint_is_quiet(raw) is True
    assert hooks.recently_forwarded(json.loads(raw))
    assert not hooks.recently_forwarded({"session_id": "other"})


def test_a_chat_with_no_id_writes_the_vault_wide_marker(joined, forwards):
    hooks.forward_taint(taint_payload(session_id=None))
    assert (joined.server_vault / ".keepfold" / "taint").is_file()
    assert stamp("taint", hooks.VAULT_KEY).is_file()
    assert [c["stdin_sha256"] for c in joined.log()] == [
        sha({"session_id": None, "tool_name": "WebFetch"})
    ]
    assert "--remote-label" not in forwards[0]


def test_a_failed_forward_backs_off_30_s_and_is_never_stamped(joined, forwards):
    joined.mode("fail255")
    hooks.forward_taint(taint_payload())
    assert len(forwards) == 1
    assert not stamp("taint", SID).exists() and stamp("taint-fail").is_file()
    hooks.forward_taint(taint_payload())  # offline: not another 3 s for every Read and Bash
    hooks.forward_taint(taint_payload(session_id="chat-2"))
    assert len(forwards) == 1
    age(stamp("taint-fail"), 31)
    hooks.forward_taint(taint_payload())  # the back-off is over: tried again, still failing
    assert len(forwards) == 2 and not stamp("taint", SID).exists()
    joined.mode("run")
    age(stamp("taint-fail"), 31)
    hooks.forward_taint(taint_payload())  # the server is back: written, stamped
    assert len(forwards) == 3 and stamp("taint", SID).is_file()
    assert (joined.server_vault / ".keepfold" / "taint.d" / SID).is_file()


def test_stamps_older_than_a_day_are_pruned(joined):
    old = stamp("taint", "old-chat")
    old.parent.mkdir(parents=True)
    old.touch()
    age(old, taint.PRUNE_S + 60)
    hooks.forward_taint(taint_payload())
    assert not old.exists() and stamp("taint", SID).is_file()


def test_a_read_inside_the_project_is_not_forwarded(joined, forwards, tmp_path):
    here = tmp_path / "proj"
    here.mkdir()
    raw = json.dumps(
        {
            "session_id": SID,
            "tool_name": "Read",
            "cwd": str(here),
            "tool_input": {"file_path": str(here / "a.py")},
        }
    )
    hooks.forward_taint(raw)
    hooks.forward_taint("not json")
    assert forwards == []


def test_the_state_stays_out_of_any_vault(joined):
    hooks.forward_taint(taint_payload())
    assert stamp("taint", SID).is_file()
    assert not list(joined.server_vault.rglob("taint-fail"))
    assert not list(joined.server_vault.rglob("nudged"))


# ---- skill ----------------------------------------------------------------------------------


def skill_raw(**changes) -> str:
    base = {"session_id": SID, "tool_name": "Skill", "tool_input": {"skill": "pdf"}}
    return json.dumps({**base, **changes})


def test_skill_is_forwarded_and_appended_on_the_server(joined, monkeypatch):
    # the server's skill append imports the vault and the review package: more than the 3 s cap
    # on a loaded test machine, so this test lets it finish
    monkeypatch.setattr(remote, "HOOK_CAP_S", 30.0)
    hooks.forward_skill(skill_raw())
    (call,) = joined.log()
    assert "--remote-label" not in call["argv"]  # a skill event is not per folder
    uses = [e["payload"] for e in events(joined.server_vault)]
    assert [u for u in uses if u.get("kind") == "skill_use"] == [
        {"kind": "skill_use", "used": ["skill:pdf"]}
    ]


def test_skill_is_best_effort(joined, forwards, capsys):
    joined.mode("fail255")
    hooks.forward_skill(skill_raw())
    hooks.forward_skill(skill_raw())  # no stamp, no back-off: each call tries once
    assert len(forwards) == 2
    assert not stamp("taint-fail").exists()
    hooks.forward_skill(skill_raw(tool_name="Read"))  # not a skill or agent call
    hooks.forward_skill(skill_raw(session_id="../x"))
    hooks.forward_skill("not json")
    assert len(forwards) == 2
    assert capsys.readouterr().out == ""


# ---- entry, not joined, sweep ---------------------------------------------------------------


def test_the_entry_points_forward_when_joined(joined, monkeypatch, capsys):
    from keepfold import brain_client

    monkeypatch.setattr(brain_client, "prime", lambda *a, **k: pytest.fail("a local prime"))
    monkeypatch.setattr(taint, "run", lambda raw: pytest.fail("a local taint marker"))
    monkeypatch.setattr(skill_hook, "run", lambda raw: pytest.fail("a local skill event"))
    monkeypatch.setattr(taint, "read_stdin", lambda: json.dumps(prime_payload()))
    monkeypatch.setattr(sys, "argv", ["keepfold", "prime-hook"])
    entry._prime_hook(None)
    assert json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    monkeypatch.setattr(sys, "argv", ["keepfold", "taint"])
    entry._run_exposure_hook(taint_payload())
    monkeypatch.setattr(sys, "argv", ["keepfold", "skill-hook"])
    entry._run_exposure_hook(skill_raw())
    assert len(joined.log()) == 3


def test_not_joined_the_hooks_stay_local(home, monkeypatch, capsys):
    assert not remote.joined()
    monkeypatch.setattr(hooks, "forward_taint", lambda raw: pytest.fail("forwarded"))
    monkeypatch.setattr(hooks, "forward_skill", lambda raw: pytest.fail("forwarded"))
    monkeypatch.setattr(hooks, "forward_prime", lambda *a: pytest.fail("forwarded"))
    seen = []
    monkeypatch.setattr(taint, "run", lambda raw: seen.append("taint"))
    monkeypatch.setattr(skill_hook, "run", lambda raw: seen.append("skill"))
    monkeypatch.setattr(sys, "argv", ["keepfold", "taint"])
    entry._run_exposure_hook("{}")
    monkeypatch.setattr(sys, "argv", ["keepfold", "skill-hook"])
    entry._run_exposure_hook("{}")
    assert seen == ["taint", "skill"]
    # the exposure check reads the vault's marker, as before
    monkeypatch.setattr(taint, "_marked", lambda hook: True)
    assert taint._exposing(taint_payload()) is None
    monkeypatch.setattr(taint, "_marked", lambda hook: False)
    assert taint._exposing(taint_payload()) is not None


def test_joined_the_vault_marker_is_not_consulted(joined, monkeypatch):
    monkeypatch.setattr(taint, "_marked", lambda hook: pytest.fail("the local marker was read"))
    assert taint._exposing(taint_payload()) is not None


def test_session_sweep_does_nothing_when_joined(joined, monkeypatch):
    from typer.testing import CliRunner

    from keepfold import session as session_mod
    from keepfold.cli import app

    swept = []
    monkeypatch.setattr(session_mod, "sweep", lambda *a, **k: swept.append(1) or [])
    monkeypatch.setattr("keepfold.cli.session.open_vault", lambda *a, **k: object())
    result = CliRunner().invoke(app, ["session", "sweep"])
    assert result.exit_code == 0 and result.output == "" and swept == []
    (Path.home() / ".keepfold" / "remote.json").unlink()  # not joined: it sweeps as before
    result = CliRunner().invoke(app, ["session", "sweep"])
    assert result.exit_code == 0 and swept == [1]


def test_the_module_loads_no_heavy_import():
    code = (
        "import sys, keepfold.remote.hooks\n"
        "bad = {m.split('.')[0] for m in sys.modules} & {'ruamel', 'mcp', 'typer', 'numpy'}\n"
        "sys.exit(1 if bad else 0)\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", code],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert r.returncode == 0, r.stderr
