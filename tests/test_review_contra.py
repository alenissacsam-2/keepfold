"""The Review board "Lines that may disagree" (night.nli flags), its two clicks and
nothing else answering them."""

import json
from datetime import UTC, datetime

import pytest
from conftest import events
from test_app import _serve, call
from test_night_nli import chat, page, pair, tick
from test_review import app  # noqa: F401  (a fixture)
from ulid import ULID

from keepfold import review
from keepfold.events import EventLog
from keepfold.night import nli
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def flag_world(root):
    """One flag: two own pages that disagree, found by a real tick (a clock that is today)."""
    tail = " in Berlin [docs](http://evil.test/x) ![i](http://img.test/a.png)."
    pair(root, a="Priya works at Acme Corp" + tail, b="Priya does not work at Acme Corp" + tail)
    from types import SimpleNamespace

    assert nli.run(SimpleNamespace(root=root), 10**12, now=datetime.now(UTC))["flags"] == 1


def clicks(root):
    return [
        e["payload"]["change"]
        for e in events(root)
        if e["kind"] == "change" and (e["payload"].get("change") or {}).get("id") == "contra"
    ]


def test_the_board_lists_a_flag_with_both_sides_escaped(root, app):  # noqa: F811
    flag_world(root)
    view = app.review()
    (c,) = view["contra"]
    assert c["by"] == "one says no" and c["key"] == view["today"][0]["key"]
    assert view["today"][0]["type"] == "contra" and view["more"] >= 1
    assert {c["a"]["page"], c["b"]["page"]} == {"aa-one", "bb-two"}
    assert c["a"]["origin"] == "you wrote" and c["a"]["path"].endswith(".md")
    raw = json.dumps(view)
    for bad in ("evil.test", "img.test", "http"):
        assert bad not in raw
    assert "Not a clash" not in raw  # buttons are the page's words, not data


def test_the_flag_sits_in_today_right_after_the_conflicts():
    out = review._today([], [{"key": "k1"}], [{"key": "r1"}], [{"key": "c1"}])
    assert [x["type"] for x in out] == ["conflict", "contra", "rule"]


@pytest.mark.parametrize(
    "answer, tool, op, vote",
    [("dismiss", "dismiss", "dismiss", "reject"), ("both", "decide", "keep_both", "accept")],
)
def test_each_click_writes_exactly_the_change_and_the_flag_leaves(
    root,
    app,  # noqa: F811
    answer,
    tool,
    op,
    vote,
):
    flag_world(root)
    pid = app.review()["contra"][0]["key"]
    app.review_contra({"key": pid, "answer": answer})
    view = app.review()  # the click answers only that it is written
    assert view["contra"] == [] and view["today"] == []
    (c,) = clicks(root)
    want = {
        "tool": tool,
        "id": "contra",
        "kind": "contra",
        "op": op,
        "target": pid,
        "hash": pid,
        "confirm": "clicked",
        "producer": "night_contra",
    }
    assert {k: c[k] for k in want} == want and c["card"] == "contra" and c["pid"] == pid
    assert nli.answered(events(root)) == {pid: "dismiss" if answer == "dismiss" else "keep_both"}
    led = review.ledger(events(root))["night_contra"]
    assert led["accept"] == (vote == "accept") and led["reject"] == (vote == "reject")
    from types import SimpleNamespace  # answered for good: the pass never flags it again

    assert nli.run(SimpleNamespace(root=root), 10**12, now=datetime.now(UTC))["flags"] == 0


def test_a_bad_key_or_answer_is_refused_and_writes_nothing(root, app):  # noqa: F811
    flag_world(root)
    with pytest.raises(ValueError):
        app.review_contra({"key": "x", "answer": "maybe"})
    from keepfold.app.routes._common import NotFound

    with pytest.raises(NotFound):
        app.review_contra({"key": "nope", "answer": "dismiss"})
    assert clicks(root) == []


def test_the_post_route_is_the_apps_and_escapes(root):
    (root / ".keepfold").mkdir(exist_ok=True)
    flag_world(root)
    srv, a = _serve(root)
    try:
        code, js, raw, _ = call(a, "GET", "/api/review")
        assert code == 200 and len(js["contra"]) == 1
        for bad in (b"evil.test", b"img.test"):
            assert bad not in raw
        assert call(a, "POST", "/api/review/contra", {"key": "x", "answer": "both"})[0] == 404
        code, js, raw2, _ = call(
            a, "POST", "/api/review/contra", {"key": js["contra"][0]["key"], "answer": "dismiss"}
        )
        assert code == 200 and js == {"ok": True}, raw2
        assert call(a, "GET", "/api/review")[1]["contra"] == []
    finally:
        srv.shutdown()
        srv.server_close()


def test_a_noisy_producer_pauses_and_its_card_goes(root, app):  # noqa: F811
    flag_world(root)
    log = EventLog(Vault(root))
    for i in range(review.PAUSE_AFTER):  # twenty rejects, one session each
        log.append(
            session=f"s_{ULID()}",
            kind="change",
            source="self",
            fields={
                "payload": {
                    "note": "patched",
                    "change": {
                        "tool": "dismiss",
                        "id": "contra",
                        "kind": "contra",
                        "op": "dismiss",
                        "target": f"p{i}",
                        "hash": f"p{i}",
                        "confirm": "clicked",
                        "producer": "night_contra",
                    },
                }
            },
        )
    view = app.review()
    assert view["contra"] == [] and [p["producer"] for p in view["paused"]] == ["night_contra"]
    assert review.PRODUCERS["night_contra"] == "Lines that may disagree"


def test_an_ai_and_a_chat_side_read_in_keepfold_words(root, app):  # noqa: F811
    page(root, "ai-one", "Priya works at Acme Corp in Berlin.")
    EventLog(Vault(root)).append(
        session="cli",
        kind="change",
        source="tutor",
        fields={
            "payload": {"change": {"id": "ai-one", "kind": "note", "tool": "add", "op": "create"}}
        },
    )
    chat(root, "chat-me", "**Me:** Priya does not work at Acme Corp in Berlin.")
    from types import SimpleNamespace

    assert nli.run(SimpleNamespace(root=root), 10**12, now=datetime.now(UTC))["flags"] == 1
    (c,) = app.review()["contra"]
    assert (c["a"]["origin"], c["b"]["origin"]) == ("you said in chat", "an AI wrote")


def test_an_ai_side_names_the_app_that_wrote_it(root, app):  # noqa: F811
    """B1-062: "Cursor wrote" instead of "an AI wrote" when the change event holds the app's
    handshake name; the name is cut and cleaned like any shown text."""
    page(root, "ai-one", "Priya works at Acme Corp in Berlin.")
    EventLog(Vault(root)).append(
        session="cli",
        kind="change",
        source="tutor",
        fields={
            "payload": {
                "client": "cursor [x](http://evil.test/a)",
                "change": {"id": "ai-one", "kind": "note", "tool": "add", "op": "create"},
            }
        },
    )
    chat(root, "chat-me", "**Me:** Priya does not work at Acme Corp in Berlin.")
    from types import SimpleNamespace

    assert nli.run(SimpleNamespace(root=root), 10**12, now=datetime.now(UTC))["flags"] == 1
    (c,) = app.review()["contra"]
    assert c["b"]["origin"].endswith(" wrote") and c["b"]["origin"].startswith("cursor")
    assert "evil.test" not in json.dumps(c) and "http" not in json.dumps(c)


def test_tick_import_is_used():  # keeps the shared helper import honest
    assert callable(tick)
