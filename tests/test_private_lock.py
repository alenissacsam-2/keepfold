"""The Hello lock also covers Chat's private switch, a cited passage from a private page,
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


class _Clock:
    """Stands in for `time` where the unlock's end is read: it moves only when the test says,
    so no real sleep races a loaded machine. Every other `time` attribute is the real one."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def advance(self, s):
        self.now += s

    def __getattr__(self, name):
        return getattr(time, name)


def test_every_use_renews_the_unlock_and_no_use_lets_it_expire(vault_app, prompts, monkeypatch):
    """One unlock lasts while it is used: a reply with private on, a cited page, the Home page
    asking with ?private=1 and `need_private` each push the end out; idle, it expires."""
    from _chat_helpers import Stream

    from keepfold.app.routes import chat as chat_route
    from keepfold.app.routes import home as home_route
    from keepfold.app.server import application

    clock = _Clock()
    for mod in (application, chat_route, home_route):  # the three modules that read the clock
        monkeypatch.setattr(mod, "time", clock)
    monkeypatch.setattr(server, "PRIVATE_S", 2.0)
    app = vault_app
    assert app.renew_private() is False  # locked: nothing to renew
    assert app.unlock({})["unlocked"] and app.private_unlocked
    s = Stream("ollama", ["It is in [1]."])
    uses = (
        lambda: _reply(app, s.runner(), [].append),  # a Chat reply that runs with private on
        lambda: _passage(app, SECRET),  # a cited page in view
        lambda: app._private({"private": ["1"]}),  # the dashboard asking
        app.need_private,
    )
    try:
        for use in uses:
            clock.advance(0.6)
            use()  # 0.6 s plus the use after the last renewal, inside the 2 s: renews again
            clock.advance(0.6)
            assert app.private_unlocked, (
                use
            )  # by round 4 the first unlock is over 2 s old: open only by renewing
    finally:
        s.close()
    assert prompts.asked == 1  # one Hello prompt for all of it
    clock.advance(2.1)  # no use: expired
    assert not app.private_unlocked and app.renew_private() is False


def test_the_chat_page_asks_first_and_the_choice_decides_the_prompt(vault_app, prompts):
    """GET /api/chat/private says when to ask; "skip" never calls Hello and holds for
    PRIVATE_S, "unlock" calls it, and no choice is today's behaviour."""
    app, events = vault_app, []
    assert app.chat_private() == {"ask": True}  # private on, locked, something private
    assert app.reply_settings(events.append, "skip")["sources"]["private"] is False
    assert prompts.asked == 0 and app.chat_private() == {"ask": False}  # the refusal holds
    assert events == [{"t": "step", "s": "Answering without your private notes"}]
    prompts.answer = (False, "Cancelled; private items stay hidden.")
    got = app.reply_settings(events.append, "unlock")  # asks even while the refusal holds
    assert prompts.asked == 1 and got["sources"]["private"] is False
    prompts.answer = (True, None)
    assert app.reply_settings(events.append, "unlock") is None  # asked, given: saved settings
    assert prompts.asked == 2 and app.private_unlocked and app.private_refused_until == 0.0
    assert app.chat_private() == {"ask": False}  # unlocked
    app.lock()
    assert app.chat_private() == {"ask": True}
    assert app.reply_settings(events.append) is None and prompts.asked == 3  # no choice: asks
    app.lock()
    app.chat_settings({"sources": {"private": False}})
    assert app.chat_private() == {"ask": False}  # Chat's private source is off


def test_the_chat_private_route_is_served(vault_app):
    from test_app import _serve, call

    srv, app = _serve(vault_app.root)
    try:
        assert call(app, "GET", "/api/chat/private")[:2] == (200, {"ask": True})
        assert call(app, "GET", "/api/chat/private", token=False)[0] == 401
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_vault_with_nothing_private_is_never_asked_first(root, prompts):
    (root / "concepts" / "secret-diary.md").unlink()  # vault_mini's one private page
    (root / ".keepfold").mkdir(exist_ok=True)
    app = server.App(root)
    assert app.chat_private() == {"ask": False}
    assert app.reply_settings([].append, "skip") is None and prompts.asked == 0
