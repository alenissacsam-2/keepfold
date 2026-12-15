"""keepfold_recall, keepfold_find and keepfold_context mark a chat page "(ask)" when a line of the
user's own on it rests on a statement a later line of theirs changed (cascade.chat_pages), for a
question about that line only; the Plans list, which has no question, never shows one; a track's
flag on the same page wins; two vaults in one process never share a result."""

import threading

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
    note(
        root,
        f"resources/{name}.md",
        f"title: {name}\nkind: resource\n",
        f"# {name}\n\nTimeline: [[2026-03-01]] · Source: Claude · Date: {day} · My turns only"
        f"\n\n### {day} 10:00\n**Me:** {' '.join(said)}",
    )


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
    cf = ka._chat_flags_memo
    cf.index, cf.root = kb.index, str(other)  # ka's finished fold, asked of the second vault
    assert cf.get() == {}  # same generation, other vault: the key differs, so it is not reused


def test_a_chat_fold_that_fails_never_stops_a_read(root, monkeypatch):
    world(root)

    def boom(notes):
        raise ValueError("a line it cannot read")

    monkeypatch.setattr(cascade, "chat_pages", boom)
    r = call(root, "keepfold_recall", query=HOTEL_Q, chats=True)
    assert "chat-hotel" in [h["id"] for h in r["hits"]] and asks(r) == {}


# ---- a big vault folds in the background ---------------------------------------------------------


def chat_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "keepfold-chat-flags" and t.is_alive()]


@pytest.fixture
def gated(monkeypatch):
    """CHAT_SYNC_MAX 1 (the three chat pages are a big vault) and a fold that waits for `go`,
    or for its stop Event, like the real one between pages."""
    go = threading.Event()
    real = cascade.chat_pages

    def slow(pages, stop=None):
        while not go.is_set():
            if stop is not None and stop.wait(0.01):
                raise cascade.Stopped
        return real(pages, stop)

    monkeypatch.setattr(cascade, "CHAT_SYNC_MAX", 1)
    monkeypatch.setattr(cascade, "chat_pages", slow)
    return go


def test_a_small_vault_folds_in_the_read_with_no_thread(root):
    world(root)
    k = Keepfold(Vault(root))
    k._refresh_index()
    assert "chat-hotel" in k._cascade(None, HOTEL_Q)  # the first read has its flag
    assert chat_threads() == [] and k._chat_flags_memo._thread is None
    assert cascade.CHAT_SYNC_MAX >= 45  # MemLife's worlds (41-45 chat pages) stay in the read


def test_a_big_vault_serves_no_flag_until_its_fold_lands_then_the_last_one(root, gated):
    world(root)
    k = Keepfold(Vault(root))
    k._refresh_index()
    assert k._cascade(None, HOTEL_Q) == {}  # the fold runs: nothing before the first result
    cf = k._chat_flags_memo
    assert cf._thread.is_alive() and len(chat_threads()) == 1
    assert k._cascade(None, HOTEL_Q) == {} and len(chat_threads()) == 1  # never two at once
    gated.set()
    cf._thread.join(30)  # bounded: no sleep loop
    assert not cf._thread.is_alive()
    assert "chat-hotel" in k._cascade(None, HOTEL_Q)
    # a page changes the generation: the last result is served while the next fold runs, and
    # only for pages still there
    gated.clear()
    chat(root, "chat-later", "2026-07-01", "I like tea.")
    k._refresh_index()
    assert "chat-hotel" in k._cascade(None, HOTEL_Q)  # stale, and fine
    (root / "resources" / "chat-hotel.md").unlink()
    k._refresh_index()
    assert "chat-hotel" not in k._cascade(None, HOTEL_Q)  # filtered to what is still there
    gated.set()
    k._chat_flags_memo._thread.join(30)


def test_a_release_of_the_store_ends_the_fold_thread(root, gated):
    world(root)
    k = Keepfold(Vault(root))
    k._refresh_index()
    k._cascade(None, HOTEL_Q)
    assert len(chat_threads()) == 1
    k.index._store.release()  # the fold waits on `gated`, which is never set
    assert chat_threads() == []
    k._cascade(None, HOTEL_Q)  # a later read starts a fold again
    assert len(chat_threads()) == 1
    k.index._store.release()
    assert chat_threads() == []


def test_a_resident_store_reads_only_resource_bodies(root, monkeypatch):
    world(root)
    note(root, "notes/idea.md", "title: Idea\n", "# Idea\n\n**Me:** a note, not a chat")
    k = Keepfold(Vault(root))
    k._refresh_index()
    seen: list[tuple] = []
    real = type(k.index).iter_notes
    monkeypatch.setattr(
        type(k.index),
        "iter_notes",
        lambda self, kinds=None: seen.append(kinds) or real(self, kinds),
    )
    k._cascade(None, HOTEL_Q)
    assert seen == [("resource",)]  # the fold asks for the resource pages' bodies only
