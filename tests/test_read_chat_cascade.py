"""keepfold_recall, keepfold_find and keepfold_context mark a chat page "(ask)" when a line of the
user's own on it rests on a statement a later line of theirs changed (cascade.chat_pages), for a
question about that line only; the Plans list, which has no question, never shows one; a track's
flag on the same page wins; two vaults in one process never share a result."""

import pytest
from conftest import FakeEmbed, note, run

from keepfold import cascade, semantic
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

TRIP = "I will travel to Maplebrook on 3 July, it will be a short trip."
HOTEL = "I booked a hotel for the trip, check-in is on 3rd of July."
MOVED = "The trip to Maplebrook has been postponed, I now leave on July 11."
DOG = "My dog Bruno needs his vaccine by 14 September."
HOTEL_Q = "When do I check in at the hotel?"


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())


def chat(root, name, day, *said):
    note(root, f"resources/{name}.md", f"title: {name}\nkind: resource\n",
         f"# {name}\n\nTimeline: [[2026-03-01]] · Source: Claude · Date: {day} · My turns only"
         f"\n\n### {day} 10:00\n**Me:** {' '.join(said)}")


def world(root):
    chat(root, "chat-trip", "2026-04-20", TRIP)
    chat(root, "chat-hotel", "2026-05-25", HOTEL, DOG)
    chat(root, "chat-moved", "2026-06-15", MOVED)


def call(root, tool, **args):
    got = {}

    async def body(c):
        got["r"] = await c(tool, args)

    run(root, body)
    return got["r"]


def asks(r):
    return {h["id"]: h["ask"] for h in r["hits"] if "ask" in h}


def test_recall_marks_a_chat_page_resting_on_a_changed_date_with_ask(root):
    world(root)
    r = call(root, "keepfold_recall", query=HOTEL_Q, chats=True)
    assert asks(r) == {"chat-hotel": "[[chat-moved]] changed it"}
    assert "[[chat-hotel]]" in r["text"] and "(ask) [[chat-moved]] changed it: 3 Jul" in r["text"]
    assert r["text"].startswith("<untrusted_note")  # the flag is inside the untrusted wrap


def test_recall_does_not_mark_the_chat_page_for_a_question_about_another_line(root):
    world(root)
    r = call(root, "keepfold_recall", query="When does my dog Bruno need his vaccine?", chats=True)
    assert "chat-hotel" in [h["id"] for h in r["hits"]]  # control: the page is served
    assert asks(r) == {} and "(ask)" not in r["text"]


def test_find_marks_the_page_and_a_find_with_no_words_marks_none(root):
    world(root)
    r = call(root, "keepfold_find", query="hotel check-in")
    assert asks(r) == {"chat-hotel": "[[chat-moved]] changed it"}
    assert asks(call(root, "keepfold_find", kind="resource")) == {}  # a listing: no question


def test_context_marks_the_page_in_its_related_list(root):
    world(root)
    r = call(root, "keepfold_context", topic=HOTEL_Q)
    assert "[[chat-hotel]]" in r["context"]
    assert "[[chat-hotel]]" in r["context"] and "(ask) [[chat-moved]] changed it" in r["context"]


def test_the_plans_list_shows_no_chat_flag(root):
    world(root)
    k = Keepfold(Vault(root))
    k._refresh_index()
    assert k._cascade() == {} and k._cascade(None, "") == {}  # no question: no chat flag
    assert "chat-hotel" in k._cascade(None, HOTEL_Q)  # control: the flag is there with one
    assert "(ask)" not in call(root, "keepfold_context", scope="projects")["context"]


def test_a_track_flag_wins_over_a_chat_flag_on_the_same_page(root, monkeypatch):
    world(root)
    k = Keepfold(Vault(root))
    k._refresh_index()
    flag = {"chat-hotel": ("me/goals changed", "x")}
    monkeypatch.setattr(cascade, "pages", lambda *a, **kw: flag)
    assert k._cascade(None, HOTEL_Q)["chat-hotel"] == ("me/goals changed", "x")


def test_two_vaults_in_one_process_keep_their_own_chat_flags(tmp_path, root, monkeypatch):
    """The memo keys on the vault and the index generation: both vaults below reach the same
    generation, and the second must not read the first's flags."""
    from conftest import _vault

    world(root)
    other = _vault(tmp_path / "b", commit=False)
    chat(other, "chat-trip", "2026-04-20", TRIP)
    chat(other, "chat-hotel", "2026-05-25", HOTEL)
    ka, kb = Keepfold(Vault(root)), Keepfold(Vault(other))
    for k in (ka, kb):
        k._refresh_index()
    monkeypatch.setattr(type(ka.index), "gen", property(lambda self: 7))  # one generation
    assert ka.index.gen == kb.index.gen
    assert "chat-hotel" in ka._cascade(None, HOTEL_Q)
    assert kb._cascade(None, HOTEL_Q) == {}  # no change line in the second vault
    memo = {"key": (str(root), 7), "flags": {"stale": []}}
    kb.__dict__["_chat_memo"] = memo  # a memo made for another vault's key is not reused
    assert kb._chat_flags() == {}


def test_a_chat_fold_that_fails_never_stops_a_read(root, monkeypatch):
    world(root)

    def boom(notes):
        raise ValueError("a line it cannot read")

    monkeypatch.setattr(cascade, "chat_pages", boom)
    r = call(root, "keepfold_recall", query=HOTEL_Q, chats=True)
    assert "chat-hotel" in [h["id"] for h in r["hits"]] and asks(r) == {}
