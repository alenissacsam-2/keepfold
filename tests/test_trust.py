"""P2-081: stop trusting an AI app. Its pages leave every app's prime, find and recall, its
writes are refused, its grades leave the levels fold; trusting it again restores all of it,
because each effect is computed from `.keepfold/untrusted.json` at read time. B3-019 lives in
tests/test_since_last.py."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from typer.testing import CliRunner

from keepfold import levels, trust
from keepfold.cli import app as cli_app
from keepfold.events import EventLog, local_day
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")

TITLE = "Quokka xylophone rehearsal plan"


@pytest.fixture
def v(root, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
    return Vault(root)


def app(v, client):
    """A server as one AI app's connection sees it (its own name, over MCP)."""
    c = Keepfold(v)
    c.over_mcp, c.sessions.client = True, client
    return c


def add_note(c, title=TITLE):
    return c._call("keepfold_add", c.keepfold_add, {"kind": "note", "title": title})


def find(c, query="quokka xylophone"):
    return [h["id"] for h in c._call("keepfold_find", c.keepfold_find, {"query": query})["hits"]]


def test_an_untrusted_apps_pages_leave_every_app_and_come_back(v):
    a = app(v, "claude-a")
    nid = add_note(a)["id"]
    assert nid in find(app(v, "claude-b"))
    assert TITLE in app(v, "claude-b").keepfold_prime("quokka xylophone rehearsal")["context"]

    trust.set_trusted(v, "claude-a", False)
    for who in (a, app(v, "claude-b")):
        assert nid not in find(who)
        assert TITLE not in who.keepfold_prime("quokka xylophone rehearsal")["context"]
    assert any(v.root.rglob(f"{nid}.md"))  # marked, not deleted

    trust.set_trusted(v, "claude-a", True)
    assert nid in find(app(v, "claude-b"))


def test_a_trusted_apps_later_edit_clears_the_mark(v):
    a, b = app(v, "claude-a"), app(v, "claude-b")
    nid = add_note(a)["id"]
    trust.set_trusted(v, "claude-a", False)
    assert nid not in find(b)
    b._call(
        "keepfold_patch",
        b.keepfold_patch,
        {"id": nid, "op": "append_to_section", "target": "Notes", "text": "b checked it"},
    )
    # b's write was allowed; the page's latest writer is b now
    trust.set_trusted(v, "claude-a", False)
    assert nid in find(app(v, "claude-b"))


def test_an_untrusted_apps_new_write_is_refused_with_a_plain_message(v):
    a = app(v, "claude-a")
    trust.set_trusted(v, "claude-a", False)
    out = add_note(a, "Another plan")
    assert out["error"] == "untrusted_app" and "stopped trusting claude-a" in out["message"]
    log = a._call("keepfold_log", a.keepfold_log, {"kind": "touch", "payload": {"ids": []}})
    assert log["error"] == "untrusted_app"
    assert "hits" in a._call("keepfold_find", a.keepfold_find, {"query": "plan"})  # reads work
    assert "error" not in add_note(app(v, "claude-b"), "B plan")  # another app still writes
    trust.set_trusted(v, "claude-a", True)
    assert "error" not in add_note(a, "Another plan")


def grade(v, client, verdict, days_ago):
    return EventLog(v).append(
        session="cli",
        kind="grade",
        source="external",
        now=datetime.now(UTC) - timedelta(days=days_ago),
        fields={"object": "concept:two-pointers", "verdict": verdict, "item_type": "recall"},
        grader={"client": client, "model": "m"},
    )


def test_an_untrusted_apps_grades_do_not_count_while_untrusted(v):
    grade(v, "claude-a", "correct", 5)
    grade(v, "claude-b", "wrong", 1)
    both = levels.replay(v)[0]["two-pointers"]
    trust.set_trusted(v, "claude-a", False)
    only_b = levels.replay(v)[0]["two-pointers"]
    assert only_b != both and only_b.attempts < both.attempts
    assert (
        only_b
        == levels.fold(
            [e for e in EventLog(v).iter_events() if e["grader"]["client"] == "claude-b"],
            local_day(datetime.now(UTC)),
            levels.problem_concepts(v),
        )[0]["two-pointers"]
    )
    trust.set_trusted(v, "claude-a", True)
    assert levels.replay(v)[0]["two-pointers"] == both
    assert (v.root / trust.PATH).is_file() and not trust.load(v)  # nothing stored in a note


def test_the_apps_own_clicks_and_the_cli_are_never_dropped(v):
    grade(v, "keepfold-app", "correct", 3)
    trust.set_trusted(v, "claude-a", False)
    assert len(trust.counted(v, list(EventLog(v).iter_events()))) == 1
    with pytest.raises(VaultError):
        trust.set_trusted(v, "keepfold-app", False)
    with pytest.raises(VaultError):
        trust.set_trusted(v, "  ", False)


def test_a_bad_file_trusts_everyone_and_the_list_is_capped(v):
    (v.root / trust.PATH).parent.mkdir(exist_ok=True)
    (v.root / trust.PATH).write_text("{not json", encoding="utf-8")
    assert trust.load(v) == frozenset() and not trust.blocked(v, "claude-a")
    (v.root / trust.PATH).write_text(json.dumps({"apps": ["x"] * 3}), encoding="utf-8")
    assert trust.load(v) == {"x"}
    for i in range(trust.MAX_APPS - 1):  # "x" is the first
        trust.set_trusted(v, f"app-{i}", False)
    with pytest.raises(VaultError):
        trust.set_trusted(v, "one-more", False)


def test_the_cli_switches_an_app_off_and_on(v):
    run = CliRunner().invoke
    assert run(cli_app, ["trust", "off", "claude-a", "--vault", str(v.root)]).exit_code == 0
    assert trust.blocked(v, "claude-a")
    out = run(cli_app, ["trust", "list", "--vault", str(v.root)]).output
    assert "claude-a: NOT trusted" in out
    assert run(cli_app, ["trust", "on", "claude-a", "--vault", str(v.root)]).exit_code == 0
    assert not trust.blocked(v, "claude-a")


def test_one_server_shared_by_two_apps_tells_their_writes_apart(v):
    c = app(v, "claude-a")
    first = add_note(c, "Alpha plan from a")["id"]
    c.sessions.client = "claude-b"  # the same server, session and process: another app calls
    second = add_note(c, "Beta plan from b")["id"]
    trust.set_trusted(v, "claude-a", False)
    assert trust.withheld(v) == {first} and second not in trust.withheld(v)


def test_the_app_lists_and_switches_apps(v):
    from test_app import _serve, call

    (v.root / ".keepfold").mkdir(exist_ok=True)
    srv, a = _serve(v.root)
    try:
        assert call(a, "GET", "/api/connect")[1]["untrusted"] == []
        status, out, _, _ = call(a, "POST", "/api/trust", {"app": "claude-a", "trusted": False})
        assert status == 200 and out == {"untrusted": ["claude-a"]}
        assert call(a, "GET", "/api/connect")[1]["untrusted"] == ["claude-a"]
        assert call(a, "POST", "/api/trust", {"app": "claude-a", "trusted": "no"})[0] == 400
        assert call(a, "POST", "/api/trust", {"app": "keepfold-app", "trusted": False})[0] == 400
        assert call(a, "POST", "/api/trust", {"app": "claude-a", "trusted": True})[1] == {
            "untrusted": []
        }
    finally:
        srv.shutdown()
        srv.server_close()
