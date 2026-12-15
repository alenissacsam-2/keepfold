"""The chat-page cascade (cascade.chat_pages) runs once per index generation, on a recall: it stays
quick on a vault of 2,000 imported chat pages, and finds the planted change among them. Made-up
text only; a dense vault (every line one of 20 topics with a date) is the slow case, bounded
separately."""

import random
import time

import pytest

from keepfold import cascade

pytestmark = [pytest.mark.slow, pytest.mark.perf]  # a time budget: run alone with -m perf
PAGES = 2000
BOUND_S = 15.0  # cold: about 7 s on a busy box; a warm fold (the sentences seen) is about 3 s
DENSE_BOUND_S = 30.0
RECALL_BOUND_S = 2.0  # a recall on this vault; the fold itself is held shut
SYLLABLES = "ba be bi bo ka ke ki ko la le li lo ma me mi mo na ne ni no ra re ri ro".split()
MONTHS = (
    "January February March April May June July August September October November December"
).split()


def page(i: int, sentences: list[str], day: str | None = None) -> dict:
    day = day or f"2026-{1 + i % 12:02d}-{1 + i % 28:02d}"
    return {
        "kind": "resource",
        "title": f"chat {i}",
        "fields": {},
        "body": (
            f"# chat {i}\n\nTimeline: [[2026-03-01]] · Source: Claude · My turns only\n\n"
            f"### {day} 10:{i % 60:02d}\n**Me:** {' '.join(sentences)}\n"
        ),
    }


def corpus(pages: int, dense: bool, seed: int = 3) -> dict:
    rng = random.Random(seed)
    words = ["".join(rng.choices(SYLLABLES, k=3)) for _ in range(40 if dense else 1500)]
    names = [w.capitalize() + " " + rng.choice(words).capitalize() for w in words[:300]]

    def said() -> str:
        w, w2, who = rng.choice(words), rng.choice(words), rng.choice(names)
        d = f"{rng.randrange(1, 28)} {rng.choice(MONTHS)}"
        if dense:  # every line a topic, most with a date or a name and an update word
            return rng.choice(
                (
                    f"My {w} with {who} is on {d}.",
                    f"The {w} has been postponed, it is now on {d}.",
                    f"I now work at {who}, I switched jobs.",
                    f"I booked the {w} for the {w2}, it is on {d}.",
                    f"Today I read about the {w} and the {w2} for a long time.",
                    f"I work at {who} and my {w} is fine.",
                )
            )
        return rng.choice(
            (
                f"My {w} with {who} is on {d}.",
                f"The {w} was fine, I read about the {w2}.",
                f"Today I studied the {w} and cooked for a long time.",
                f"I will travel to {who} for the {w} on {d}.",
                f"Now the {w} is on {d}, I have changed my plan.",
            )
        )

    notes = {f"chat-{i}": page(i, [said() for _ in range(8)]) for i in range(pages)}
    # one planted story, last in time: the trip, the hotel, the trip postponed (30 December is a
    # date the random lines never say)
    notes["chat-trip"] = page(
        0, ["I will travel to Zorvane Cove on 30 December, a short trip."], "2027-01-01"
    )
    notes["chat-hotel"] = page(
        1, ["I booked a hotel for the trip, check-in is on 30th of December."], "2027-02-01"
    )
    notes["chat-moved"] = page(
        2, ["The trip to Zorvane Cove has been postponed, I now leave on January 11."], "2027-03-01"
    )
    return notes


def timed(notes: dict) -> tuple[dict, float]:
    t = time.perf_counter()
    out = cascade.chat_pages(notes)
    return out, time.perf_counter() - t


@pytest.mark.parametrize("dense, bound", [(False, BOUND_S), (True, DENSE_BOUND_S)])
def test_two_thousand_chat_pages_are_folded_quickly_and_the_planted_change_is_found(dense, bound):
    cascade.chat_pages(corpus(40, dense, seed=1))  # the first call imports and fills the caches
    notes = corpus(PAGES, dense)
    out, took = timed(notes)
    assert took < bound, f"{took:.1f}s"
    assert out["chat-hotel"][0][:2] == ("[[chat-moved]] changed it", "30 Dec")
    assert "chat-moved" not in out


def test_a_recall_is_not_blocked_by_the_chat_fold_of_a_big_vault(root, home, monkeypatch):
    """Above CHAT_SYNC_MAX resource pages the fold runs in a background thread: after a change of
    the generation a recall returns inside the recall bound while the fold is still running
    (here: held shut), with no flag yet; once it lands, the flags are served."""
    import threading

    from conftest import FakeEmbed
    from test_read_chat_cascade import HOTEL_Q, chat, world

    from keepfold import semantic
    from keepfold.mcp_server import Keepfold
    from keepfold.vault import Vault

    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    world(root)
    for i in range(cascade.CHAT_SYNC_MAX + 20):
        chat(root, f"chat-filler-{i}", f"2026-02-{1 + i % 28:02d}", f"Today I studied topic {i}.")
    go, real = threading.Event(), cascade.chat_pages

    def held(pages, stop=None):
        while not go.is_set():
            if stop is not None and stop.wait(0.01):
                raise cascade.Stopped
        return real(pages, stop)

    monkeypatch.setattr(cascade, "chat_pages", held)
    k = Keepfold(Vault(root))

    def recall() -> dict:
        return k._call("keepfold_recall", k.keepfold_recall, {"query": HOTEL_Q, "chats": True})

    recall()  # warm: the index, the model stand-in, the first (held) fold
    chat(root, "chat-new", "2026-07-01", "I like tea.")  # a new page: the generation changes
    took = time.perf_counter()
    r = recall()
    took = time.perf_counter() - took
    assert took < RECALL_BOUND_S, f"{took:.2f}s"
    assert not any("ask" in h for h in r["hits"])  # the fold is still held: no flag yet
    assert k._chat_flags_memo._thread.is_alive()
    go.set()
    k._chat_flags_memo._thread.join(60)  # bounded wait, no sleep loop
    r = recall()  # the held fold started on the old generation: this read starts the next
    k._chat_flags_memo._thread.join(60)
    flagged = {h["id"] for h in recall()["hits"] if "ask" in h}
    assert flagged == {"chat-hotel"}
    k.index._store.release()
