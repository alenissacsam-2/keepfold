"""D-16: the Hello lock also covers Chat's private switch, a cited passage from a private page,
a backup that holds private notes and `keepfold ask --private`. hello.verify is faked: no test
shows a real prompt."""

import time

import pytest
from conftest import FakeEmbed, note
from typer.testing import CliRunner

from keepfold import ask, chat, semantic
from keepfold import cli as cli_mod
from keepfold.app import hello, server
from keepfold.cli import search

pytestmark = pytest.mark.usefixtures("home")
SECRET = "notes/secret-garage.md"


@pytest.fixture
def prompts(monkeypatch):
    """hello.verify replaced: `answers` is what it says next; `asked` counts the prompts."""

    class P:
        asked = 0
        answer = (True, None)

    p = P()

    def verify(*a, **k):
        p.asked += 1
        return p.answer

    monkeypatch.setattr(hello, "verify", verify)
    return p


@pytest.fixture
def vault_app(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    note(
        root,
        SECRET,
        "title: Secret garage\nprivate: true\n",
        "# Secret garage\n\nCar motor zanzibarquux stash.",
    )
    note(root, "notes/engines.md", "title: Engines\n", "# Engines\n\nAutomobile car motor basics.")
    (root / ".keepfold").mkdir(exist_ok=True)
    return server.App(root)


def _passage(app, path):
    return app.chat_passage({"path": [path], "at": ["0"], "len": ["0"]})


def test_the_private_switch_needs_the_unlock_once(vault_app, prompts):
    app = vault_app
    app.chat_settings({"sources": {"private": False}})  # turning it off never asks
    assert prompts.asked == 0
    prompts.answer = (False, "Cancelled; private items stay hidden.")
    with pytest.raises(ValueError, match="Cancelled"):
        app.chat_settings({"sources": {"private": True}})
    assert chat.get_settings()["sources"]["private"] is False
    prompts.answer = (True, None)
    assert app.chat_settings({"sources": {"private": True}})["sources"]["private"] is True
    assert prompts.asked == 2 and app.private_unlocked
    app.chat_settings({"sources": {"private": False}})
    app.chat_settings({"sources": {"private": True}})  # still unlocked: PRIVATE_S
    assert prompts.asked == 2


def test_a_cited_private_passage_shows_only_after_the_unlock(vault_app):
    app = vault_app
    got = _passage(app, SECRET)
    assert got["locked"] is True and got["text"] == chat.LOCKED_PASSAGE
    assert "zanzibarquux" not in str(got)
    app.private_until = time.monotonic() + 60
    shown = _passage(app, SECRET)
    assert "zanzibarquux" in shown["text"] and "locked" not in shown
    app.private_until = 0.0
    assert "zanzibarquux" not in str(_passage(app, SECRET))
    assert "Automobile" in _passage(app, "notes/engines.md")["text"]  # public: never locked


def test_a_backup_with_private_notes_needs_the_unlock(vault_app, prompts, monkeypatch):
    app = vault_app
    started = []
    monkeypatch.setattr(app.jobs, "start", lambda *a, **k: started.append(a) or {"job": 1})
    prompts.answer = (False, "Cancelled; private items stay hidden.")
    with pytest.raises(ValueError, match="Cancelled"):
        app.backup({})
    assert not started
    prompts.answer = (True, None)
    app.backup({})
    assert len(started) == 1 and prompts.asked == 2


def test_a_backup_without_private_notes_never_asks(root, prompts, monkeypatch):
    (root / ".keepfold").mkdir(exist_ok=True)
    from keepfold import backup

    monkeypatch.setattr(backup, "private_files", lambda r: set())
    app = server.App(root)
    started = []
    monkeypatch.setattr(app.jobs, "start", lambda *a, **k: started.append(a) or {"job": 1})
    app.backup({})
    assert started and prompts.asked == 0
    note(root, "browse/private/browse-private-2026-11-15.md", "title: P\n", "x")
    prompts.answer = (False, "Cancelled; private items stay hidden.")
    with pytest.raises(ValueError, match="Cancelled"):  # private browsing is held too
        app.backup({})
    assert len(started) == 1 and prompts.asked == 1


def test_ask_private_needs_the_unlock(vault_app, prompts, monkeypatch):
    seen = []
    monkeypatch.setattr(
        ask,
        "ask",
        lambda v, q, private: (
            seen.append(private) or {"answer": "Yes.", "model": "m", "sources": []}
        ),
    )
    monkeypatch.setattr(search, "is_terminal", lambda: True)
    args = ["ask", "x", "--private", "--vault", str(vault_app.root)]
    prompts.answer = (False, "Cancelled; private items stay hidden.")
    r = CliRunner().invoke(cli_mod.app, args)
    assert r.exit_code == 1 and "Cancelled" in r.output and not seen
    prompts.answer = (True, None)
    assert CliRunner().invoke(cli_mod.app, args).exit_code == 0 and seen == [True]
    prompts.asked = 0
    assert (
        CliRunner().invoke(cli_mod.app, ["ask", "x", "--vault", str(vault_app.root)]).exit_code == 0
        and prompts.asked == 0
    )  # public: no prompt


def _reply(app, runner, emit):
    import threading
    from datetime import date

    chat.reply(
        app._vault(),
        None,
        "car motor",
        runner,
        emit,
        threading.Event(),
        settings=app.reply_settings(emit),
        today=date(2026, 11, 18),
    )


def test_a_reply_in_a_locked_session_asks_once_and_a_refusal_hides_private_pages(
    vault_app, prompts
):
    from _chat_helpers import Stream

    app, events = vault_app, []
    assert chat.get_settings()["sources"]["private"] is True  # saved from an earlier session
    s = Stream("ollama", ["It is in [1]."])
    try:
        prompts.answer = (False, "Cancelled; private items stay hidden.")
        _reply(app, s.runner(), events.append)
        assert prompts.asked == 1 and "zanzibarquux" not in str(s.bodies[-1])
        assert any("Answering without your private notes" in e.get("s", "") for e in events)
        prompts.answer = (True, None)
        _reply(app, s.runner(), events.append)  # the refusal holds: no second prompt
        assert prompts.asked == 1 and "zanzibarquux" not in str(s.bodies[-1])
        app.private_refused_until = 0.0  # the hold ran out (PRIVATE_S)
        _reply(app, s.runner(), events.append)
        assert prompts.asked == 2 and "zanzibarquux" in str(s.bodies[-1])
        _reply(app, s.runner(), events.append)  # unlocked: no third prompt
        assert prompts.asked == 2
    finally:
        s.close()


def test_a_reply_in_a_vault_with_nothing_private_never_asks(root, prompts, monkeypatch):
    from _chat_helpers import Stream

    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    (root / "concepts" / "secret-diary.md").unlink()  # vault_mini's one private page
    note(root, "notes/engines.md", "title: Engines\n", "# Engines\n\nAutomobile car motor basics.")
    (root / ".keepfold").mkdir(exist_ok=True)
    s = Stream("ollama", ["It is in [1]."])
    try:
        _reply(server.App(root), s.runner(), [].append)
        assert prompts.asked == 0 and "Automobile" in str(s.bodies[-1])
    finally:
        s.close()
