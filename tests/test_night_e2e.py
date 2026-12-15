"""W6: the night end to end on a seeded synthetic vault of 300 chats. Repeated `run_new` ticks
with a fake embedder and a local-model runner that fails the test if it is ever called: the
morning letter equals the folds over the events and the ledger, a canary planted in a chat is in
no event, a second run writes nothing, and Undo leaves every page byte for byte as it was."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import events, note
from test_app import fakes as fakes  # noqa: F401 (fixture: nothing real runs or opens)
from test_app import vault as vault  # noqa: F401 (fixture)
from test_topics import BASE, LEAVES, Dims, build_tree

from keepfold import flags, localllm, semantic, undo
from keepfold.app import server
from keepfold.events import local_day
from keepfold.night import ledger, letter, passes
from keepfold.vault import Vault

pytestmark = [pytest.mark.slow, pytest.mark.usefixtures("home")]

CANARY = "Zanzibar-7f3q-canary"
N = 300
KINDS = [("sure", 230), ("mixed", 30), ("below", 25), ("coding", 10), ("private", 5)]


def seed(r) -> None:
    """build_tree's 12 hubs over 3 levels, then N chats: most sit on one leaf's axis (sure),
    some between two leaves, some on no axis, coding sessions, private chats. One chat has the
    canary in an assistant turn, one private chat in its "Me" turn."""
    build_tree(r)
    (r / ".keepfold").mkdir(exist_ok=True)
    axes = [a for _, a, n in LEAVES.values() if n >= 3]
    today = datetime.now(UTC)
    kinds = [k for k, n in KINDS for _ in range(n)]
    assert len(kinds) == N
    for i, kind in enumerate(kinds):
        day = (today - timedelta(days=i % 40)).strftime("%Y-%m-%d")
        words = {
            "sure": f"{BASE} d{axes[i % 5]}",
            "mixed": f"{BASE} d{axes[0]} d{axes[1]}",
            "below": "d8",
            "coding": "d5",
            "private": f"{BASE} d0 {CANARY}-me",
        }[kind]
        src = "Claude Code" if kind == "coding" else ["Claude", "ChatGPT", "Gemini"][i % 3]
        extra = f"**Assistant:** sure, {CANARY} is a fine word\n" if i == 7 else ""
        body = (
            f"# Chat {i}\n\nTimeline: [[{day[:8]}01]] · Source: {src} · Date: {day}\n\n"
            f"### {day} 10:00\n**Me:** {words}\n{extra}"
        )
        note(
            r,
            f"resources/chat-{day}-{i:03d}.md",
            f'title: "Chat {i}"\nkind: resource\n'
            + ("private: true\n" if kind == "private" else ""),
            body,
        )


def snap(r, *parts) -> dict:
    return {
        p.relative_to(r).as_posix(): p.read_bytes()
        for p in r.rglob("*")
        if p.is_file() and p.relative_to(r).parts[0] in parts
    }


def state(r) -> dict:
    """Every file but .git, the lock files and the caches (vectors, the search index), as bytes."""
    return {
        p.relative_to(r).as_posix(): p.read_bytes()
        for p in r.rglob("*")
        if p.is_file()
        and ".git" not in p.relative_to(r).parts
        and p.suffix != ".lock"
        and p.name != "vectors.db"
        and p.suffix not in (".f16", ".f32")  # the mapped files
        and not p.name.startswith("index.db")
    }


@pytest.fixture
def night(vault, monkeypatch):  # noqa: F811
    seed(vault)
    monkeypatch.setattr(flags, "night", lambda: True)
    monkeypatch.setattr(server.App, "read_only", lambda self: "")
    monkeypatch.setattr(semantic, "loaded_embedder", lambda: Dims())

    def no_model(*a, **k):
        pytest.fail("the night called the local model")

    monkeypatch.setattr(localllm, "_request", no_model)
    app = server.App(vault)
    app.echo = lambda line: pytest.fail(line)  # a pass failure is a test failure
    return vault, app


def run_until_quiet(app, root, cap=8) -> int:
    """run_new until a tick adds no event; returns the ticks run."""
    for n in range(1, cap + 1):
        before = len(events(root))
        passes.run_new(app)
        if len(events(root)) == before:
            return n
    pytest.fail("the night never settled")


def test_the_night_end_to_end(night):
    r, app = night
    pages = snap(r, "resources", "notes")
    ticks = run_until_quiet(app, r)
    assert ticks >= 2

    ev = events(r)
    filed = [e for e in ev if (e.get("payload") or {}).get("kind") == "filed"]
    assert filed and all(e["source"] == "night" for e in filed)

    # a canary planted in a chat is in no event, no hub page and not the ledger
    assert not any(CANARY in json.dumps(e) for e in ev)
    for p in (r / "notes").glob("*.md"):
        assert CANARY not in p.read_text(encoding="utf-8")
    assert CANARY.encode() not in (r / ledger.PATH).read_bytes()

    # the morning letter equals the folds
    now = datetime.now(UTC) + timedelta(days=1)  # tomorrow morning's letter is about tonight
    lt = letter.build(Vault(r), now=now)
    fold = undo.Fold(Vault(r), ev)
    want = {it["page"] for e in filed for it in fold.live_items(e)}
    hubs = {h for e in filed for it in fold.live_items(e) for h in it["hubs"]}
    assert want
    lines = {ln["id"]: ln for ln in lt["lines"]}
    assert lines["filed"]["n"] == len(want)
    assert lines["filed"]["text"].startswith(f"Filed {len(want):,} chat")
    assert (" into " in lines["filed"]["text"]) == (len(hubs) > 1)
    led = ledger.Ledger(Vault(r))
    try:
        settled = {x["item"] for x in led.items("extract") if x["state"] in letter.SETTLED}
    finally:
        led.close()
    chats = [p.stem for p in Vault(r).note_paths("resource") if p.stem.startswith("chat-")]
    left = sum(ledger.key(c) not in settled for c in chats)
    assert lines["backlog"]["n"] == left
    assert lt["day"] == local_day(now - timedelta(days=1))

    # a second run writes nothing
    before = state(r)
    passes.run_new(app)
    passes.run_new(app)
    assert state(r) == before

    # Undo leaves the pages byte for byte as they were
    for e in filed:
        undo.undo_event(Vault(r), e["id"])
    assert snap(r, "resources", "notes") == pages
