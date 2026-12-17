"""EDGE B1 T3: after `keepfold forget`, `verify_forgotten.verify` finds no copy of the forgotten
string in a store Keepfold DERIVES from the pages: the full-text index, the vectors, the chat
import state, the recall log and X-ray, the index page, Today.md, the chat transcripts, the
sessions and events. One fixture vault is built through the real paths, forgotten through the
real CLI, and scanned before and after; each store is one case, so a failure names it.

Kept on purpose, and so listed, not hidden: a backup Keepfold made on its own under
~/.keepfold/backups (a forget cannot rewrite a zip; the receipt names it). Out of scope: a backup
zip the owner asked for at a named path (`keepfold backup --to`), the vault's git history, the OS
and cloud copies (verify_forgotten.NOT_SCANNED says so)."""

import time
from datetime import UTC, datetime

import pytest
from _browse_helpers import hubbed
from conftest import FakeEmbed, git
from test_chat_log import serve
from test_forget import cli
from test_lesson_retire import lesson

from keepfold import chat_import, dashboard, semantic, verify_forgotten
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

# One build serves every case (`_RUN`, filled by the first case a worker runs, under the full
# conftest isolation); the group puts the file on one worker under `--dist loadgroup`, so CI
# builds once, not once per worker.
pytestmark = [
    pytest.mark.usefixtures("home"),
    pytest.mark.slow,
    pytest.mark.xdist_group("forget-derived"),
]
NAME = "Zorvathine"  # a made-up person: no page or word of the fixture vault holds it

# store -> does a hit's (place, path) belong to it? The path is the report's (a name holding the
# string is shown as [match]).
STORES = {
    "fts index": lambda p, f: f.startswith(".keepfold/index.db"),
    "vectors db": lambda p, f: f == ".keepfold/vectors.db",
    "vector cache files": lambda p, f: f.startswith(".keepfold/vectors/"),
    "chat import state": lambda p, f: f == ".keepfold/chat-import.sqlite",
    "recall log": lambda p, f: f == ".keepfold/recall-log.jsonl",
    "xray log": lambda p, f: f == ".keepfold/xray.jsonl",
    "chat transcripts": lambda p, f: p == "home" and "claude-chat/" in f,
    "chat pages": lambda p, f: f.startswith("archive/chats/"),
    "lesson page": lambda p, f: f == "notes/cn-lesson.md",
    "events and sessions": lambda p, f: f.startswith(("events/", "sessions/")),
    "index.md": lambda p, f: f == "index.md",
    "Today.md": lambda p, f: f == "Today.md",
    "journal and log": lambda p, f: f in ("log.md", "journal.md") or f.startswith("journal/"),
    "dashboard snapshot": lambda p, f: f in (".keepfold/dashboard.html", "dashboard.html"),
    "prime hook caches": lambda p, f: (
        f.startswith(".keepfold/primed") or f == ".keepfold/hook-ring.json"
    ),
    "brain map caches": lambda p, f: f.startswith(".keepfold/brain-"),
    # kept on purpose: the automatic backup in ~/.keepfold/backups
    "automatic backup": lambda p, f: p == "home" and f.startswith("backups/"),
}
KEPT = {"automatic backup"}
# Stores the build does not fill with the string (no case in the fixture reaches them: Today.md
# lists plans, the dashboard snapshot is only exported to a path the owner picks, the vectors are
# floats from a fake embedder, the hook caches keep no text). They stay as guards: a forget must
# leave them clean if a later build does fill them.
EMPTY = {
    "journal and log",
    "dashboard snapshot",
    "prime hook caches",
    "brain map caches",
    "Today.md",
    "vector cache files",
}
PLANTED = set(STORES) - EMPTY
_RUN: dict = {}


def build(root, home, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_CHAT_EXPORT_DIR", str(home / ".keepfold" / "claude-chat"))
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    hubbed(root)
    got = {}

    async def body(call):
        p = await call("keepfold_prime", {"prompt": f"remember my friend {NAME} please"})
        got["add"] = await call(
            "keepfold_add",
            {"kind": "note", "title": f"Friend {NAME}", "fields": {"summary": f"Friend {NAME}"}},
        )
        got["claim"] = await call(
            "keepfold_patch",
            {
                "id": "me/profile",
                "op": "append_to_section",
                "target": "Brief",
                "user_confirmed": True,
                "text": f"- My best friend is {NAME}",
            },
        )
        await call(
            "keepfold_log",
            {
                "kind": "chat_turn",
                "payload": {"chat": p["chat"], "user": f"My friend is {NAME}", "gist": "noted"},
            },
        )
        await call("keepfold_recall", {"query": NAME})
        await call("keepfold_end", {"summary": f"added Friend {NAME}"})

    serve(root, body)
    lesson(root, "cn-lesson", "", cue=f"When {NAME} comes up.", title=f"{NAME} routine")
    v = Vault(root)
    assert chat_import.run(v, now=time.time() + 10**5)["saved"] == 1
    idx = Index(v, Catalog.load(v))
    assert semantic.vectors(idx, FakeEmbed(), 4) is not None
    dashboard.write_index(v, now=datetime.now(UTC))
    cli("today", "--vault", root)
    cli("backup", "--vault", root)  # the automatic place: ~/.keepfold/backups/<vault id>
    git(root, "add", "-A")
    git(root, "commit", "-qm", "built")
    return got


def scan(root, home):
    return verify_forgotten.verify(root, NAME, home=home / ".keepfold")


def run_all(root, home, monkeypatch):
    got = build(root, home, monkeypatch)
    before = scan(root, home)
    v = Vault(root)
    chat = next(p.stem for p in (root / "archive" / "chats").glob("*.md"))
    cid = {
        r["page"]: r["id"]
        for r in __import__("keepfold.claims", fromlist=["rows"]).rows(v)
        if NAME in r["text"]
    }
    out = [
        cli("forget", f"me/profile^{cid['profile']}", "--vault", root),
        cli("forget", chat, "--vault", root),
        cli("forget", got["add"]["id"], "--vault", root),
        cli("forget", "cn-lesson", "--vault", root),
    ]
    _RUN.update(before=before, after=scan(root, home), receipts="\n".join(out))


def hit_stores(rep):
    got = {s: [] for s in STORES}
    for h in rep["found"] + rep["index_terms"]:
        for s, ok in STORES.items():
            if ok(h["place"], h["path"]):
                got[s].append(h)
    return got


@pytest.fixture
def ran(request):
    """The one build and forget, made by the first case a worker runs (under every conftest
    isolation fixture: it touches git, the home and the MCP server); later cases copy no vault."""
    if not _RUN:
        run_all(*(request.getfixturevalue(n) for n in ("root", "home", "monkeypatch")))
    return _RUN


@pytest.mark.parametrize("store", sorted(STORES))
def test_the_store_loses_the_string(store, ran):
    before, after = hit_stores(ran["before"]), hit_stores(ran["after"])
    if store in PLANTED:
        assert before[store], f"{store}: the fixture never put the string there"
    if store in KEPT:
        assert after[store], f"{store} is meant to keep a copy; it no longer does"
        assert "Backups" in ran["receipts"]  # the receipt names what it keeps
    else:
        assert not after[store], f"{store} still holds a copy: {after[store]}"


def test_no_copy_outside_the_listed_stores(ran):
    claimed = {id(h) for hs in hit_stores(ran["after"]).values() for h in hs}
    stray = [
        (h["place"], h["path"])
        for h in ran["after"]["found"] + ran["after"]["index_terms"]
        if id(h) not in claimed
    ]
    assert not stray, stray


def test_the_scan_was_complete(ran):
    assert not ran["after"]["unreadable"], ran["after"]["unreadable"]
