"""C3: `keepfold business hook` (design §1.5). The member's own `exclude:` folders are checked on
their computer first; then the hook JSON goes to the team server's /api/team/hook with the bearer
token over the pinned CA, and its answer is printed. A server that is down, slow (3 s), refusing or
missing falls back to the core hook's plain nudge. The token is never printed. Fake home only."""

# ruff: noqa: F811  (the `live` and `member` fixtures are imported from test_bridge)
from __future__ import annotations

import io
import json
import socket
import threading
import time
from pathlib import Path

import pytest
from keepfold_business import hook
from test_bridge import live, member  # noqa: F401  (the fixtures: a live server and ann's token)

from keepfold import prime_hook as ph
from keepfold import taint


def _payload(
    prompt="tell me about quokkabridge notes", cwd=None, event="UserPromptSubmit", **more
) -> str:
    return json.dumps(
        {
            "session_id": "s-1",
            "hook_event_name": event,
            "prompt": prompt,
            "cwd": cwd or str(Path.home()),
            **more,
        }
    )


def _team(home, url, token, ca=None) -> None:
    f = home / ".keepfold" / "team.json"
    f.parent.mkdir(exist_ok=True)
    f.write_text(json.dumps({"url": url, "token": token, "ca": ca}), "utf-8")


def _context(out: str) -> str:
    return json.loads(out)["hookSpecificOutput"]["additionalContext"]


@pytest.fixture
def joined(live, member, _no_real_home):
    """A member's computer already joined to the live server: team.json written."""
    url, ca = live
    _team(_no_real_home, url, member, Path(ca).read_text("utf-8"))
    return _no_real_home


@pytest.fixture
def dead(_no_real_home):
    """A TCP port that accepts and never answers (a server that hangs), and its team.json."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(5)
    held = []

    def accept():
        try:
            while True:
                held.append(s.accept()[0])
        except OSError:  # closed at the end of the test
            pass

    threading.Thread(target=accept, daemon=True).start()
    _team(_no_real_home, f"https://127.0.0.1:{s.getsockname()[1]}", "kft_" + "a" * 43)
    yield
    s.close()
    for c in held:
        c.close()


def test_the_budget_is_three_seconds():
    assert hook.BUDGET == 3.0


def test_the_servers_answer_is_printed(joined, member):
    # 60 s, not the 3 s budget: a cold server on a loaded box can pass 3 s and answer the nudge
    out = hook.answer(_payload(), budget=60)
    assert out and _context(out) and ph.NUDGE not in out  # primed by the server, not the nudge
    assert member not in out


def test_the_hook_reaches_the_server_with_the_bearer_over_the_pinned_ca(
    joined, member, monkeypatch
):
    seen = []
    real = hook.post
    monkeypatch.setattr(hook, "post", lambda *a, **k: (seen.append(a), real(*a, **k))[1])
    hook.answer(_payload(), "codex")
    ((url, token, ca, path, body),) = [a[:5] for a in seen]
    assert url.endswith("/mcp") and token == member and ca.startswith("-----BEGIN CERTIFICATE")
    assert path == "/api/team/hook?client=codex" and json.loads(body)["session_id"] == "s-1"


def test_an_excluded_folder_sends_nothing_and_prints_nothing(joined, tmp_path, monkeypatch):
    repo = tmp_path / "client-repo"
    (repo / "src").mkdir(parents=True)
    taint.write_config({"exclude": [str(repo)]})
    sent = []
    monkeypatch.setattr(hook, "post", lambda *a, **k: (sent.append(a), (200, "ANSWER"))[1])
    assert hook.answer(_payload(cwd=str(repo / "src"))) == ""
    assert hook.answer(_payload(cwd=str(repo), event="SessionStart", source="compact")) == ""
    assert sent == []  # nothing left the computer
    assert hook.answer(_payload(cwd=str(tmp_path))) == "ANSWER" and len(sent) == 1


def test_a_server_that_does_not_answer_in_time_falls_back_to_the_nudge(dead):
    t0 = time.monotonic()
    out = hook.answer(_payload(), budget=0.4)
    assert time.monotonic() - t0 < 2.5  # the budget bounds the whole call
    assert (
        _context(out) == ph.NUDGE
        and json.loads(out)["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    )


def test_a_refusing_or_missing_server_falls_back_too(joined, _no_real_home):
    _team(_no_real_home, "https://127.0.0.1:1", "kft_" + "a" * 43)  # nothing listens
    assert _context(hook.answer(_payload())) == ph.NUDGE
    (_no_real_home / ".keepfold" / "team.json").unlink()  # not joined
    assert _context(hook.answer(_payload(session_id="s-2"))) == ph.NUDGE


def test_a_token_the_server_refuses_falls_back(joined, live):
    _team(joined, live[0], "kft_" + "z" * 43, Path(live[1]).read_text("utf-8"))
    assert _context(hook.answer(_payload())) == ph.NUDGE


def test_a_certificate_that_is_not_the_pinned_one_is_not_talked_to(joined, member, live):
    from cryptography.hazmat.primitives import serialization
    from keepfold_business import tls

    other = tls._make_ca()[0].public_bytes(serialization.Encoding.PEM).decode()
    for i, ca in enumerate((other, None)):  # another CA pinned; the system's store (no team CA)
        _team(joined, live[0], member, ca)
        assert _context(hook.answer(_payload(session_id=f"c-{i}"))) == ph.NUDGE


def test_the_fallback_is_the_core_hooks_own_words(dead):
    # a greeting, a machine line, a pre-compaction and garbage get nothing; a resume gets the
    # "served again" nudge, under the event's own name
    assert hook.answer(_payload("hello"), budget=0.2) == "" and hook.answer("not json") == ""
    assert hook.answer(_payload("<system-reminder>x</system-reminder>"), budget=0.2) == ""
    assert hook.answer(_payload(event="PreCompact"), budget=0.2) == ""
    assert hook.answer(_payload(session_id="../x"), budget=0.2) == ""  # not a session id
    out = hook.answer(_payload(event="SessionStart", prompt=None, source="resume"), budget=0.2)
    assert _context(out) == ph.AGAIN_NUDGE.format(source="resumed")
    assert json.loads(out)["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    gem = json.loads(hook.answer(_payload(event="BeforeAgent"), "gemini", budget=0.2))
    assert gem["hookSpecificOutput"]["hookEventName"] == "BeforeAgent"


def test_run_prints_the_answer_exits_zero_and_never_prints_the_token(dead, monkeypatch, capsys):
    token = json.loads(Path.home().joinpath(".keepfold", "team.json").read_text("utf-8"))["token"]
    monkeypatch.setattr(hook, "BUDGET", 0.3)
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(_payload().encode())))
    assert hook.run() == 0
    cap = capsys.readouterr()
    assert _context(cap.out) == ph.NUDGE and token not in cap.out + cap.err


def test_the_cli_command_takes_the_client(monkeypatch):
    from keepfold_business import cli
    from typer.testing import CliRunner

    got = []
    monkeypatch.setattr(cli, "_later", lambda m, f: lambda *a: got.append((m, f, a)))
    assert CliRunner().invoke(cli.app, ["hook", "--client", "gemini"]).exit_code == 0
    assert CliRunner().invoke(cli.app, ["hook"]).exit_code == 0
    assert got == [("hook", "run", ("gemini",)), ("hook", "run", ("claude-code",))]


def test_the_nudge_is_said_once_per_chat_not_on_every_prompt(dead):
    first = hook.answer(_payload(), budget=0.2)
    assert _context(first) == ph.NUDGE
    for prompt in ("and another question about quokkabridge", "one more, please explain it"):
        assert hook.answer(_payload(prompt), budget=0.2) == ""  # the same chat: said already
    assert _context(hook.answer(_payload(session_id="s-other"), budget=0.2)) == ph.NUDGE
    # a chat compacted or resumed starts again once
    start = _payload(event="SessionStart", prompt=None, source="compact")
    assert _context(hook.answer(start, budget=0.2)).startswith(ph.AGAIN_NUDGE[:20])
    assert hook.answer(start, budget=0.2) == ""
    state = json.loads(Path.home().joinpath(".keepfold", "team-hook.json").read_text("utf-8"))
    assert state == {"s-1": "nudged", "s-other": "nudged", "s-1/start": "nudged"}


def test_a_chat_the_team_primed_gets_no_nudge_when_the_server_goes_down(joined, member, live):
    assert _context(hook.answer(_payload())) != ph.NUDGE  # served by the server
    assert json.loads(Path.home().joinpath(".keepfold", "team-hook.json").read_text("utf-8")) == {
        "s-1": "ok"
    }
    _team(joined, "https://127.0.0.1:1", member)  # the server is gone
    assert hook.answer(_payload("a later prompt in the same chat")) == ""
    assert _context(hook.answer(_payload(session_id="s-new"))) == ph.NUDGE  # a new chat is told


def test_only_the_last_chats_are_remembered(dead, monkeypatch):
    monkeypatch.setattr(hook, "KEEP", 3)
    for i in range(5):
        hook.answer(_payload(session_id=f"k-{i}"), budget=0.1)
    state = json.loads(Path.home().joinpath(".keepfold", "team-hook.json").read_text("utf-8"))
    assert list(state) == ["k-2", "k-3", "k-4"]


def test_the_hook_goes_through_the_pinned_opener_and_refuses_the_metadata_address():
    from keepfold import egress as core

    with pytest.raises(core.EgressDenied) as e:  # an IP literal: refused before any connect
        hook.post("https://169.254.169.254", "kft_" + "a" * 43, None, hook.HOOK_PATH, "{}")
    assert e.value.reason == "link_local"
