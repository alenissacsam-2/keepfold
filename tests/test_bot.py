# ruff: noqa: E501
"""P1-01: the Telegram bot against a fake Telegram on loopback (no network). Off means no request;
only the paired chat is answered; /due, /review (three questions, graded through the app's own
path), /ask (never a private note), plain text is a capture; a due reminder reaches the phone; the
switch stops it; the token never leaves the credential store. Made-up vaults and a temp home."""

import json
import shutil
import threading
import time
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from _app_helpers import _serve, call

from keepfold import credstore, egress, levels, routines
from keepfold.bot import client, poll, state
from keepfold.events import EventLog, local_day
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
FIXTURES = Path(__file__).parent / "fixtures"
TOKEN = "123456:" + "AbC-dEf_" * 5  # BotFather's shape; made up
CHAT, OTHER = 4242, 777
LONG_AGO = timedelta(days=9)
NOTE = '---\ntitle: "{title}"\n{extra}---\n# {title}\n\n{body}\n'


class FakeTelegram:
    """A loopback Bot API: queued updates out through getUpdates, sendMessage into `sent`."""

    def __init__(self):
        self.queue, self.sent, self.paths, self.hook, self.status = [], [], [], None, 200
        self.uid = 0
        fake = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                fake.paths.append(self.path)
                if fake.status != 200:
                    self.send_response(fake.status)
                    self.end_headers()
                    return
                method = self.path.rsplit("/", 1)[1]
                result: object = {}
                if method == "getUpdates":
                    if fake.hook:
                        fake.hook()
                    result = [u for u in fake.queue if u["update_id"] >= body.get("offset", 0)]
                    time.sleep(0.01)
                elif method == "sendMessage":
                    fake.sent.append(body)
                out = json.dumps({"ok": True, "result": result}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def say(self, text, chat=CHAT, kind="private"):
        self.uid += 1
        msg = {"chat": {"id": chat, "type": kind}}
        if text is not None:
            msg["text"] = text
        self.queue.append({"update_id": 100 + self.uid, "message": msg})

    def said(self) -> list[str]:
        return [m["text"] for m in self.sent]

    def requests(self) -> list[str]:
        return [p.rsplit("/", 1)[1] for p in self.paths]


def _event(log: EventLog, kind: str, concept: str, ago: timedelta, **fields) -> None:
    log.append(
        session="cli",
        kind=kind,
        source="external",
        now=datetime.now(UTC) - ago,
        fields={"object": f"concept:{concept}", "item_type": "recall", **fields},
    )


@pytest.fixture
def root(tmp_path):
    """vault_mini with four due, asked concepts (three public, one private), a private note and
    a public one that share a word, a note in the browse folder, and an open loop due today."""
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    (r / ".keepfold" / "browse").mkdir(parents=True)
    cat = (r / "catalog.yaml").read_text("utf-8")
    extra = '          - id: "hash-maps"\n            title: "Hash maps"\n            aliases: []\n            requires: []\n'
    (r / "catalog.yaml").write_text(
        cat.replace('          - id: "secret-diary"', extra + '          - id: "secret-diary"'),
        "utf-8",
    )
    (r / "concepts" / "hash-maps.md").write_text(
        NOTE.format(title="Hash maps", extra='id: "hash-maps"\n', body="Buckets."), "utf-8"
    )
    log = EventLog(Vault(r))
    for k, c in enumerate(("two-pointers", "arrays-basics", "hash-maps", "secret-diary")):
        _event(log, "ask", c, LONG_AGO, question=f"Question about {c}?", answer_key=f"Answer {c}")
        _event(log, "grade", c, LONG_AGO + timedelta(hours=k), verdict="wrong")
    (r / "notes").mkdir()
    (r / "notes" / "zebra-open.md").write_text(
        NOTE.format(title="Zebra open", extra="", body="The quokkaword is public."), "utf-8"
    )
    (r / "notes" / "zebra-private.md").write_text(
        NOTE.format(title="Zebra hidden", extra="private: true\n", body="The quokkaword secret."),
        "utf-8",
    )
    (r / ".keepfold" / "browse" / "visit.md").write_text("The quokkaword was browsed.\n", "utf-8")
    today = datetime.now().date().isoformat()
    (r / "loops").mkdir(exist_ok=True)
    (r / "loops" / "email-prof.md").write_text(
        NOTE.format(
            title="Email the professor", extra=f"status: open\ndue: {today}\n", body="Soon."
        ),
        "utf-8",
    )
    return r


@pytest.fixture
def fake(monkeypatch):
    f = FakeTelegram()
    monkeypatch.setattr(client, "BASE", f.base)
    monkeypatch.setattr(client, "POLICY", egress.Policy(public_only=False, allow_http=True))
    yield f
    f.srv.shutdown()
    f.srv.server_close()


@pytest.fixture
def bot(root, fake):
    """The app on the vault, the bot switched on with a token, nobody paired yet."""
    srv, app = _serve(root)
    state.set_token(TOKEN)
    state.set_enabled(True)
    yield SimpleNamespace(app=app, fake=fake, root=root)
    app.stop.set()
    srv.shutdown()
    srv.server_close()


def tick(b) -> int:
    return poll.step(b.app, 0)


def paired(b) -> None:
    b.fake.say(f"/pair {state.new_code()}")
    tick(b)
    b.fake.sent.clear()


def say(b, text, chat=CHAT) -> list[str]:
    """What the bot answered to one message."""
    b.fake.sent.clear()
    b.fake.say(text, chat)
    tick(b)
    return b.fake.said()


def journal(root) -> str:
    """Today's journal lines, without the session summaries a closed session adds."""
    p = Vault(root).path_for("journal", local_day(datetime.now(UTC)))  # the day rolls at 04:00
    lines = p.read_text(encoding="utf-8").splitlines() if p.is_file() else []
    return "\n".join(x for x in lines if x.startswith("- ") and " session " not in x)


# ---- off: no request ----------------------------------------------------------------------


def test_off_is_the_default_and_means_no_request_at_all(root, fake, home):
    srv, app = _serve(root)
    try:
        state.set_token(TOKEN)  # a token alone does not start anything
        assert not state.enabled() and not poll.ready(app)
        with pytest.raises(client.BotError) as e:
            poll.step(app, 0)
        assert e.value.reason == "off" and poll.forward("hi") is False
        assert not (home / ".keepfold" / "bot.json").exists()
        poll.IDLE_S, old = 0.01, poll.IDLE_S
        th = threading.Thread(target=poll.run, args=(app, print), daemon=True)
        th.start()
        time.sleep(0.3)  # the loop ran many times and found nothing to do
        app.stop.set()
        th.join(3)
        poll.IDLE_S = old
        assert fake.paths == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_switched_on_but_not_paired_waits_for_a_code(bot):
    assert not poll.ready(bot.app)
    state.new_code()
    assert poll.ready(bot.app)


def test_the_loop_answers_while_on_and_stops_when_switched_off(bot, monkeypatch):
    paired(bot)
    monkeypatch.setattr(poll, "IDLE_S", 0.01)
    th = threading.Thread(target=poll.run, args=(bot.app, print), daemon=True)
    th.start()
    bot.fake.say("/help")
    for _ in range(300):
        if bot.fake.sent:
            break
        time.sleep(0.02)
    assert bot.fake.said() == [poll.commands.HELP]
    state.set_enabled(False)
    time.sleep(0.3)  # one poll may still be on its way
    seen = len(bot.fake.paths)
    time.sleep(0.3)
    bot.app.stop.set()
    th.join(3)
    assert len(bot.fake.paths) == seen  # the kill switch: no request after it


def test_the_switch_flipped_during_a_poll_drops_what_it_fetched(bot):
    paired(bot)
    bot.fake.say("remember the milk")
    bot.fake.hook = lambda: state.set_enabled(False)  # the owner's switch, mid-poll
    before = state.load()["offset"]
    assert tick(bot) == 0
    assert bot.fake.sent == [] and "milk" not in journal(bot.root)
    assert state.load()["offset"] == before  # Telegram keeps it for when the bot is on again


# ---- pairing ------------------------------------------------------------------------------


def test_an_unpaired_chat_gets_no_answer_and_is_counted(bot):
    state.new_code()
    for text in ("hello", "/due", "/review", "/ask zebra"):
        assert say(bot, text, OTHER) == []
    assert state.load()["ignored"] == 4
    assert "milk" not in journal(bot.root)


def test_a_wrong_code_is_refused_and_five_of_them_burn_the_code(bot):
    code = state.new_code()
    assert "wrong" in say(bot, "/pair 000000" if code != "000000" else "/pair 111111")[0]
    assert not state.view()["paired"]
    for _ in range(4):
        say(bot, "/pair 999999" if code != "999999" else "/pair 888888")
    assert say(bot, f"/pair {code}") == []  # spent by the misses: no code is live, so silence
    assert not state.view()["paired"]


def test_the_right_code_binds_one_chat_and_nobody_else_is_answered(bot):
    state.new_code()
    code = state.load()["code"]["value"]
    assert say(bot, f"/pair {code}")[0].startswith("Paired")
    assert state.view()["paired"] and state.view()["code"] is None
    assert say(bot, "/help") == [poll.commands.HELP]
    assert say(bot, "/due", OTHER) == [] and say(bot, "hello", OTHER) == []
    assert state.load()["chat"] == CHAT and state.load()["ignored"] == 2


def test_a_group_chat_cannot_pair(bot):
    code = state.new_code()
    bot.fake.say(f"/pair {code}", chat=-100, kind="group")
    tick(bot)
    assert bot.fake.sent == [] and not state.view()["paired"]


def test_pair_with_no_live_code_is_silent_and_counted(bot):
    assert say(bot, "/pair 123456") == []  # no code was ever shown: a stranger gets nothing
    assert state.load()["ignored"] == 1 and not state.view()["paired"]


def test_an_expired_code_is_refused(bot):
    code = state.new_code()
    st = state.load()
    st["code"]["until"] = time.time() - 1
    state.save(st)
    assert say(bot, f"/pair {code}") == []
    assert not state.view()["paired"]


# ---- the commands -------------------------------------------------------------------------


def test_due_lists_cards_and_loops_but_never_a_private_concept(bot):
    paired(bot)
    (text,) = say(bot, "/due")
    assert "3 to review" in text and "Two pointers" in text and "Private concept" not in text
    assert "Due: Email the professor" in text


def test_review_asks_three_questions_and_grades_each_through_the_app(bot):
    paired(bot)
    before = {e["id"] for e in EventLog(Vault(bot.root)).iter_events()}
    got = []
    (q,) = say(bot, "/review")
    got.append(q)
    assert q.startswith("Question 1 of 3") and "Question about" in q
    for rating in ("3", "1", "4"):
        (reveal,) = say(bot, "my attempt at the answer")  # any text reveals the answer
        assert "Answer " in reveal and "Send 1 for Again" in reveal
        assert say(bot, "ok") == [poll.commands.RATE]  # not a rating: asked again
        (nxt,) = say(bot, rating)
        got.append(nxt)
    assert got[1].startswith("Question 2 of 3") and got[2].startswith("Question 3 of 3")
    assert got[3] == "Review done: 3 graded."
    assert "session" not in state.load()
    grades = [
        e
        for e in EventLog(Vault(bot.root)).iter_events()
        if e["id"] not in before and e["kind"] == "grade"
    ]
    assert len(grades) == 3
    assert sorted((g["verdict"], g["learner_answer"]) for g in grades) == [
        ("correct", "Easy"),
        ("correct", "Good"),
        ("wrong", "Again"),
    ]
    for g in grades:  # stamped by the server, never by the phone
        assert g["grader"]["client"] == levels.APP_CLIENT and g["source"] and g["ts"] and g["day"]
        assert "my attempt" not in json.dumps(g) and g["object"] != "concept:secret-diary"
    assert "my attempt" not in journal(bot.root)  # an answer in a review is not a capture


def test_stop_ends_a_review_and_the_next_text_is_a_capture_again(bot):
    paired(bot)
    say(bot, "/review")
    assert say(bot, "/stop") == ["Review stopped."]
    assert say(bot, "back to taking notes")[0].startswith("Saved.")
    assert "back to taking notes" in journal(bot.root)


def test_review_with_nothing_due_says_so(bot):
    paired(bot)
    for c in ("two-pointers", "arrays-basics", "hash-maps"):
        _event(EventLog(Vault(bot.root)), "grade", c, timedelta(0), verdict="correct", confidence=4)
    assert say(bot, "/review") == ["Nothing is due to review."]


def test_plain_text_is_a_capture_with_the_apps_refusals(bot):
    paired(bot)
    assert say(bot, "Read chapter four tomorrow")[0].startswith("Saved.")
    assert "Read chapter four" in journal(bot.root)
    before = journal(bot.root)
    key = "my key is sk-ant-api03-" + "a" * 40
    assert say(bot, key)[0].startswith("Not saved.")
    assert say(bot, "<private>only me</private>")[0].startswith("Not saved.")
    assert journal(bot.root) == before and "sk-ant" not in before
    assert say(bot, None)[0] == "I read text only."


def test_ask_never_returns_a_private_note_or_a_browse_record(bot):
    paired(bot)
    (text,) = say(bot, "/ask quokkaword")
    assert "Zebra open" in text
    assert "Zebra hidden" not in text and "secret" not in text and "browsed" not in text
    assert say(bot, "/ask") == ["Send /ask and a question."]
    assert say(bot, "/ask zzzqqq nothing")[0] == "Nothing found in your notes."
    assert len(text.splitlines()) <= 5


def test_find_is_an_alias_of_ask(bot):
    paired(bot)
    assert say(bot, "/find quokkaword") == say(bot, "/ask quokkaword")
    assert say(bot, "/find") == ["Send /ask and a question."]


def test_an_unknown_command_gets_the_help(bot):
    paired(bot)
    assert say(bot, "/frobnicate") == [poll.commands.HELP]


# ---- reminders ----------------------------------------------------------------------------


def test_a_due_reminder_reaches_the_phone_when_the_bot_is_on(bot):
    paired(bot)
    v = Vault(bot.root)
    lid = "call-dentist"
    when = (datetime.now() - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M")
    (bot.root / "loops" / f"{lid}.md").write_text(
        NOTE.format(title="Call the dentist", extra=f"status: open\nremind_at: {when}\n", body="x"),
        "utf-8",
    )
    assert routines._remind(bot.app, {})["sent"] == 1
    assert bot.fake.said() == ["Reminder: Call the dentist"]
    assert v.read("loop", lid).fields["remind_at"] == when


def test_a_reminder_with_the_bot_off_goes_nowhere_near_telegram(bot):
    paired(bot)
    state.set_enabled(False)
    when = (datetime.now() - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M")
    (bot.root / "loops" / "call-dentist.md").write_text(
        NOTE.format(title="Call the dentist", extra=f"status: open\nremind_at: {when}\n", body="x"),
        "utf-8",
    )
    n = len(bot.fake.paths)
    assert routines._remind(bot.app, {})["sent"] == 1
    assert len(bot.fake.paths) == n and bot.fake.sent == []


def test_forward_needs_a_paired_chat(bot):
    assert poll.forward("hello") is False and bot.fake.sent == []
    paired(bot)
    assert poll.forward("hello") is True and bot.fake.said() == ["hello"]


# ---- the token and the failures -----------------------------------------------------------


def test_the_token_lives_only_in_the_credential_store(bot, home):
    paired(bot)
    say(bot, "/due")
    assert credstore.get(state.TOKEN) == TOKEN.encode()
    seen = [
        p for p in [*bot.root.rglob("*"), *home.rglob("*")] if p.is_file() and "keys" not in p.parts
    ]
    assert seen and not [p for p in seen if TOKEN.encode() in p.read_bytes()]
    assert TOKEN not in json.dumps(state.view()) and TOKEN not in json.dumps(
        call(bot.app, "GET", "/api/phone")[1]
    )
    assert all(TOKEN in p for p in bot.fake.paths)  # only in the address, as Telegram wants


@pytest.mark.parametrize(
    ("code", "why"),
    [(401, "token"), (404, "token"), (409, "busy"), (429, "rate"), (500, "network")],
)
def test_a_failed_call_is_one_word_that_never_holds_the_token(bot, code, why):
    bot.fake.status = code
    with pytest.raises(client.BotError) as e:
        poll.step(bot.app, 0)
    assert e.value.reason == why and TOKEN not in str(e.value) and e.value.__cause__ is None


def test_a_dead_server_is_a_network_error(bot, monkeypatch):
    monkeypatch.setattr(client, "BASE", "http://127.0.0.1:1")
    with pytest.raises(client.BotError) as e:
        poll.step(bot.app, 0)
    assert e.value.reason == "network"


def test_the_default_policy_reaches_api_telegram_org_only(monkeypatch):
    f = FakeTelegram()  # no `fake` fixture: the real policy stays, only the address is moved
    try:
        state.set_token(TOKEN)
        state.set_enabled(True)
        monkeypatch.setattr(client, "BASE", f.base)  # loopback and plain http: not Telegram
        with pytest.raises(client.BotError) as e:
            client.call(TOKEN, "getMe")
        assert e.value.reason == "network" and f.paths == []
        assert client.POLICY.hosts == ("api.telegram.org",)
    finally:
        f.srv.shutdown()
        f.srv.server_close()


def test_the_offset_moves_past_each_update_so_a_capture_is_not_repeated(bot):
    paired(bot)
    bot.fake.say("one note")
    assert tick(bot) == 1 and tick(bot) == 0
    assert journal(bot.root).count("one note") == 1


def test_a_failed_reply_still_keeps_the_capture(bot):
    paired(bot)
    bot.fake.say("kept note")
    real = poll.send
    poll.send = lambda *a: (_ for _ in ()).throw(client.BotError("network"))
    try:
        assert tick(bot) == 1
    finally:
        poll.send = real
    assert "kept note" in journal(bot.root) and state.load()["last"]["why"] == "send"


# ---- the registry -------------------------------------------------------------------------


def test_the_registry_has_exactly_one_new_host_and_its_switch():
    (e,) = [x for x in egress.REGISTRY if x.module == "bot/client.py"]
    assert e.dest == "api.telegram.org" and e.switch == "bot.enabled" and not e.loopback
    assert [x.dest for x in egress.REGISTRY if "telegram" in x.dest.lower()] == ["api.telegram.org"]
    assert client.BASE == "https://api.telegram.org"
    assert not egress.allowed("bot/client.py")  # off until bot.enabled is true


# ---- the routes and the command line --------------------------------------------------------


@pytest.fixture
def served(root, fake):
    srv, app = _serve(root)
    yield app
    app.stop.set()
    srv.shutdown()
    srv.server_close()


def test_the_phone_routes_walk_through_setup(served):
    assert call(served, "GET", "/api/phone", token=False)[0] == 401
    _, v, _, _ = call(served, "GET", "/api/phone")
    assert (v["on"], v["token"], v["paired"], v["code"]) == (False, False, False, None)
    assert call(served, "POST", "/api/phone/set", {"on": True})[0] == 400  # no token yet
    assert call(served, "POST", "/api/phone/code", {})[0] == 400
    code, bad, _, _ = call(served, "POST", "/api/phone/token", {"token": "not a token"})
    assert code == 400 and "bot token" in bad["error"]
    code, v, raw, _ = call(served, "POST", "/api/phone/token", {"token": TOKEN})
    assert code == 200 and v["token"] is True and TOKEN.encode() not in raw
    _, v, _, _ = call(served, "POST", "/api/phone/code", {})
    assert len(v["code"]) == 6 and 0 < v["code_left"] <= state.CODE_S
    _, v, _, _ = call(served, "POST", "/api/phone/set", {"on": True})
    assert v["on"] is True and egress.allowed("bot/client.py")
    assert call(served, "POST", "/api/phone/set", {"on": "yes"})[0] == 400
    _, v, _, _ = call(served, "POST", "/api/phone/forget", {})
    assert (v["on"], v["token"], v["code"]) == (False, False, None)
    assert credstore.get(state.TOKEN) is None and not egress.allowed("bot/client.py")


def test_the_command_line_sets_up_and_switches(home):
    from typer.testing import CliRunner

    from keepfold.cli import app

    def run(*args, **kw):
        return CliRunner().invoke(app, ["bot", *args], **kw)

    assert "off; token missing; not paired" in run("status").output
    assert run("on").exit_code == 1 and run("pair").exit_code == 1  # no token yet
    r = run("setup", input=TOKEN + "\n")
    assert r.exit_code == 0 and TOKEN not in r.output
    assert run("pair").output.startswith("Send this to your bot: /pair ")
    assert run("on").exit_code == 0 and egress.allowed("bot/client.py")
    assert "on; token stored; not paired" in run("status").output
    assert run("off").exit_code == 0 and not egress.allowed("bot/client.py")
    assert run("forget").exit_code == 0 and credstore.get(state.TOKEN) is None
    assert json.loads(run("status", "--json").output)["token"] is False


def _age_review(minutes: int) -> None:
    st = state.load()
    st["session"]["at"] -= minutes * 60
    state.save(st)


def test_a_review_idle_for_15_minutes_ends_and_the_next_text_is_a_note(bot):
    paired(bot)
    say(bot, "/review")
    _age_review(16)
    first = say(bot, "bought milk on the way")[0]
    assert first.startswith("The review ended") and "Saved." in first
    assert "session" not in state.load()
    assert "bought milk" in journal(bot.root)
    assert not say(bot, "second note")[0].startswith("The review ended")  # said once


def test_an_answer_within_15_minutes_still_grades(bot):
    paired(bot)
    say(bot, "/review")
    _age_review(14)
    assert "Send 1 for Again" in say(bot, "my attempt")[0]
    assert say(bot, "3")[0].startswith("Question 2 of 3")


@pytest.mark.parametrize("line", ["//fact: I live in Pune", "https://example.com/a?b=1"])
def test_a_fact_line_or_bare_url_in_a_review_is_a_note_not_an_answer(bot, line):
    paired(bot)
    say(bot, "/review")
    reply = say(bot, line)[0]
    assert reply.startswith(("Saved.", "Not saved."))
    assert state.load()["session"]["phase"] == "ask"  # still waiting for the first answer
