"""And (N9): the morning letter, a fold over D−1's in-effect night events plus the
ledger's backlog; counts and public hub titles only; its notification off unless turned on."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import events, note
from test_app import app as app
from test_app import call
from test_app import fakes as fakes
from test_app import vault as vault
from test_night_record import NIGHT, build

from keepfold import review, taint, undo
from keepfold.app import desktop
from keepfold.browse import titles
from keepfold.events import EventLog
from keepfold.night import ledger, letter, record

pytestmark = pytest.mark.usefixtures("home")

MORNING = NIGHT + timedelta(hours=9)  # 08:30 local on Saturday the 28th: last night is the 27th
SUNDAY = MORNING + timedelta(days=1)
SID = "s_" + "0" * 26
CANARY = "Zanzibar-7f3q canary"


def hub_titled(r, id, title):
    note(
        r,
        f"notes/{id}.md",
        f'title: "{title}"\nkind: note\ntags: ["topic"]\nrelated: []\n',
        f"# {id}\n\nHand text.\n",
    )


def guess(v, claim, when, tier="agent"):
    return EventLog(v).append(
        session=SID,
        kind="change",
        source="self",
        now=when,
        fields={
            "payload": {
                "note": "patched",
                "change": {
                    "tool": "patch",
                    "id": "preferences",
                    "kind": "me",
                    "op": "append_to_section",
                    "target": "Style",
                    "claim": claim,
                    "tier": tier,
                    "producer": "night_facts",
                },
            }
        },
    )


def held(r, v, fact, when):
    """A night fact held for Review: its inbox line and its `propose` change (night_facts)."""
    note(
        r,
        "inbox.md",
        'title: "Inbox"\n',
        f"# Inbox\n\n## About me (unconfirmed)\n- Style: {fact} (proposed 2026-11-27, "
        "me/preferences)\n",
    )
    EventLog(v).append(
        session=SID,
        kind="change",
        source="self",
        now=when,
        fields={
            "payload": {
                "note": "patched",
                "change": {
                    "tool": "propose",
                    "id": "preferences",
                    "kind": "me",
                    "op": "append_to_section",
                    "target": "Style",
                    "hash": review.text_hash(fact),
                    "producer": "night_facts",
                },
            }
        },
    )


def read(v, *pages, ext="t0.1", at=NIGHT):
    led = ledger.Ledger(v)
    try:
        for p in pages:
            led.put("extract", p, "done", tier=0, ext=ext, at=at.timestamp())
    finally:
        led.close()


def texts(lt):
    return [ln["text"] for ln in lt["lines"]]


def a_night(tmp_path):
    v = build(tmp_path)  # hubs hub-a, hub-b, hub-c; chats chat-0..3; resource res-0
    hub_titled(tmp_path, "hub-a", "Graph algorithms")
    note(
        tmp_path,
        "me/preferences.md",
        'title: "Preferences"\n',
        f"# Preferences\n\n## Style\n- Likes {CANARY} ^c-aaaaa\n",
    )
    record.file(
        v, "file", [("chat-0", ["hub-a"]), ("chat-1", ["hub-b"]), ("chat-2", ["hub-a"])], now=NIGHT
    )
    guess(v, "c-aaaaa", NIGHT)
    held(tmp_path, v, f"Prefers {CANARY}", NIGHT)
    record.propose(
        v,
        "age",
        {
            "pid": "a" * 16,
            "type": "still_true",
            "title": CANARY,
            "sources": ["chat-0"],
            "why": CANARY,
        },
        now=NIGHT,
    )
    record.propose(
        v,
        "propose",
        {
            "pid": "b" * 16,
            "type": "decision",
            "title": CANARY,
            "sources": ["chat-1"],
            "why": CANARY,
            "quotes": [CANARY],
        },
        now=NIGHT,
    )
    read(v, "chat-0", "chat-1", "chat-2")  # chat-3 is still to read
    return v


def test_the_golden_letter_of_d8_7_2(tmp_path):
    v = a_night(tmp_path)
    lt = letter.build(v, MORNING)
    assert (lt["day"], lt["title"], lt["morning"], lt["week"]) == (
        "2026-11-27",
        "While you slept",
        True,
        None,
    )
    assert texts(lt) == [
        "Filed 3 chats into 2 topics.",
        "Found 2 things about you (1 to confirm).",
        "1 fact may be out of date.",
        "1 new page is waiting for your yes.",
        "1 chat left to read.",
    ]
    assert letter.note(lt) == (
        "3 chats filed, 2 things found about you, 1 to confirm, "
        "1 fact may be out of date, 1 new page waiting"
    )
    assert not letter.build(v, MORNING + timedelta(hours=4))["morning"]  # noon: the card goes


def test_counts_follow_the_in_effect_fold(tmp_path):
    v = a_night(tmp_path)
    [filed] = [e for e in events(tmp_path) if (e.get("payload") or {}).get("kind") == "filed"]
    undo.undo_event(v, filed["id"], "chat-1", now=MORNING)  # one item undone
    EventLog(v).append(
        session=SID,
        kind="change",
        source="self",
        fields={
            "payload": {
                "note": "patched",
                "change": {
                    "tool": "dismiss",
                    "id": "night",
                    "hash": "b" * 16,
                    "confirm": "clicked",
                },
            }
        },
    )  # the decision dismissed
    assert texts(letter.build(v, MORNING)) == [
        "Filed 2 chats.",  # one hub left: no "into"
        "Found 2 things about you (1 to confirm).",
        "1 fact may be out of date.",
        "1 chat left to read.",
    ]
    undo.undo_night(v, now=MORNING)  # the rest of the filing
    [g] = [e for e in events(tmp_path) if undo._guess(e)]
    undo.undo_event(v, g["id"], now=MORNING)  # the guess goes to Not me
    assert texts(letter.build(v, MORNING)) == [
        "Found 1 thing about you (1 to confirm).",
        "1 fact may be out of date.",
        "1 chat left to read.",
    ]


def test_caught_up_error_and_nothing(tmp_path, monkeypatch):
    v = build(tmp_path, n=1)
    assert letter.build(v, MORNING)["lines"] == [] and letter.build(v, MORNING)["title"] is None
    record.file(v, "file", [("chat-0", ["hub-a"])], now=NIGHT)
    read(v, "chat-0")
    assert " ".join(texts(letter.build(v, MORNING))) == "Filed 1 chat. You're all caught up."
    at = datetime(2026, 11, 28, 1, 12).astimezone().timestamp()
    monkeypatch.setattr(
        letter.health,
        "view",
        lambda root: {
            "passes": [
                {"name": "file", "state": "warn", "first_fail": at},
                {"name": "updates", "state": "bad", "first_fail": at},
            ]
        },
    )
    assert texts(letter.build(v, MORNING))[-1] == "Filing stopped after an error at 01:12."
    v2 = build(tmp_path / "empty")
    lt = letter.build(v2, MORNING)  # nothing happened, but a pass is failing
    assert (lt["title"], texts(lt)) == (
        "While you were away",
        ["Filing stopped after an error at 01:12."],
    )


def test_the_title_rule(tmp_path):
    v = build(tmp_path)
    record.file(v, "file", [("chat-0", ["hub-a"])], now=NIGHT - timedelta(hours=9, minutes=30))
    assert letter.build(v, MORNING)["title"] == "While you were away"  # 14:00
    for k in (1, 2, 3):  # three events at 23:30-23:32
        record.file(v, "file", [(f"chat-{k}", ["hub-b"])], now=NIGHT + timedelta(minutes=k))
    assert letter.build(v, MORNING)["title"] == "While you were away"  # 3 of 4: under 80 %
    record.file(v, "file", [("res-0", ["hub-c"])], now=NIGHT + timedelta(hours=2))
    assert letter.build(v, MORNING)["title"] == "While you slept"  # 4 of 5


def test_the_sunday_letter(tmp_path):
    v = build(tmp_path)
    hub_titled(tmp_path, "hub-a", "Graph algorithms")
    note(
        tmp_path,
        "me/preferences.md",
        'title: "Preferences"\n',
        f"# Preferences\n\n## Style\n- Likes {CANARY} ^c-aaaaa\n- Uses tabs ^c-bbbbb\n",
    )
    record.file(v, "file", [("chat-0", ["hub-a"]), ("chat-1", ["hub-a"])], now=NIGHT)
    record.file(v, "file", [("chat-2", ["hub-b"])], now=NIGHT - timedelta(days=2))
    guess(v, "c-aaaaa", NIGHT - timedelta(days=1))
    guess(v, "c-bbbbb", NIGHT - timedelta(days=1))
    EventLog(v).append(
        session=SID,
        kind="log",
        source="self",
        fields={
            "payload": {
                "kind": "reconfirm",
                "claim": "c-aaaaa",
                "verdict": "yes",
                "confirm": "clicked",
            }
        },
    )
    read(v, "chat-0", "chat-1", at=NIGHT - timedelta(days=1))
    read(v, "chat-2", ext="legacy")  # seeded from the old stores: not read this week
    assert letter.build(v, MORNING)["week"] is None  # Saturday
    lt = letter.build(v, SUNDAY)
    assert lt["week"] == {
        "text": "This week in your brain: 2 chats read, 2 things about you (1 you confirmed). "
        "Graph algorithms grew most (+2 chats). 1 chat left.",
        "page": "rollup-2026-w48",
    }
    assert CANARY not in json.dumps(lt)


def test_no_fact_text_no_chat_titles_and_short_plain_hub_titles(tmp_path):
    v = a_night(tmp_path)
    shown = json.dumps([letter.build(v, MORNING), letter.build(v, SUNDAY)])
    shown += letter.note(letter.build(v, MORNING))
    assert CANARY not in shown and "Zanzibar" not in shown
    assert "Chat chat-" not in shown  # chat titles
    hub_titled(
        tmp_path, "hub-c", "[Rust](https://example.com/x) and a much longer title that keeps going"
    )
    t = letter._hub(v, "hub-c")
    assert len(t) <= letter.HUB_CHARS and "http" not in t and t.startswith("Rust and")
    note(
        tmp_path,
        "notes/hub-p.md",
        'title: "Secret hub"\nkind: note\ntags: ["topic"]\nprivate: true\n',
        "# p\n",
    )
    assert letter._hub(v, "hub-p") is None
    assert letter._n(1200, "chat") == "1,200 chats"


def test_the_route(app, vault):
    v = build(vault)
    record.file(v, "file", [("chat-0", ["hub-a"])], now=datetime.now(UTC) - timedelta(days=1))
    st, js, _, _ = call(app, "GET", "/api/night/letter")
    assert st == 200 and js["lines"][0] == {"id": "filed", "text": "Filed 1 chat.", "n": 1}
    assert set(js) == {"day", "title", "lines", "week", "morning"}


# ---- the notification -----------------------------------------------------------------


def test_the_notification_is_off_unless_explicitly_true(tmp_path):
    assert desktop.notify_settings()["letter"] is False
    for v in (1, "yes", "true", None):
        taint.write_config({"app": {"notify": {"letter": v}}})
        assert desktop.notify_settings()["letter"] is False, v
    taint.write_config({"app": {"notify": {}}})
    assert all(desktop.notify_settings()[k] for k in ("reviews", "exams", "jobs", "updates"))
    with pytest.raises(ValueError):
        desktop.save_notify({"letter": "yes"})
    assert desktop.save_notify({"letter": True})["letter"] is True
    assert desktop.save_notify({"letter": False})["letter"] is False


def test_the_daily_check_sends_counts_only_once_on(tmp_path, monkeypatch):
    a_night(tmp_path)
    desktop.save_notify({"reviews": False, "exams": False})
    screen = [False]
    monkeypatch.setattr(titles, "full_screen", lambda: screen[0])
    assert desktop.daily_notes(tmp_path, MORNING) == []  # off by default
    desktop.save_notify({"letter": True})
    [(key, text)] = desktop.daily_notes(tmp_path, MORNING)
    assert key == "letter:2026-11-28" and text.startswith("3 chats filed, 2 things found")
    assert CANARY not in text and "Graph" not in text  # counts only: no hub title either
    assert desktop.daily_notes(tmp_path, MORNING - timedelta(hours=3)) == []  # 05:30
    screen[0] = True
    assert desktop.daily_notes(tmp_path, MORNING) == []  # a full-screen app: it waits


def test_the_backlog_line_gives_the_time_left_from_measured_runs(tmp_path):
    v = a_night(tmp_path)
    led = ledger.Ledger(v)
    led.run("extract", "2026-11-27", 1000.0, 1300.0, "ok", {"chats": 3})  # 100 s a chat
    led.close()
    # one chat is left: 100 s is "about 2 min"
    assert texts(letter.build(v, MORNING))[-1] == "1 chat left to read, about 2 min left."
    led = ledger.Ledger(v)
    led.run("extract", "2026-11-27", 2000.0, 2000.0, "ok", {"chats": 0})  # no chat read: no rate
    led.close()
    assert texts(letter.build(v, MORNING))[-1] == "1 chat left to read, about 2 min left."
