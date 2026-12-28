"""L07, the forget eval: after `keepfold forget`, a forgotten fact does not come back through any
answer Keepfold gives, in any byte it keeps, or by a re-import.

- `test_a_forgotten_fact_leaks_into_no_answer_surface`: one fixture vault built through the real
  paths (MCP prime, add, patch, log, recall, end; the chat import; the index; the vectors; the
  dashboard), the fact forgotten through the real CLI (a claim line, a page, a chat page), then
  every outward surface asked about it: every MCP read tool, the prime hook, `export context`,
  the dashboard snapshot, the index, the folds, the event log. A positive control first shows the
  same surfaces DO carry the fact before the forget, and a fact that was kept is still answered
  after it, so a clean result is not an eval that cannot see.
- `test_ten_forgets_each_leave_no_byte_an_independent_grep_finds`: ten facts through ten different
  paths, forgotten one at a time; after each, a grep of raw bytes written here (not
  `verify_forgotten`) over every file of the vault and the home (sqlite files and their WAL
  included, `.git` excluded: a forget cannot rewrite history, the receipt says so), in the UTF-8,
  UTF-16, JSON-escaped and percent-encoded forms, finds none of it, and every other fact is still
  on disk (the grep is not blind).
- a forgotten chat whose transcript comes back (the same export copied in again) is not imported.

Never the owner's vault or home: the fixture vault and the `home` fixture's folder only."""

import json
import re
import time
from datetime import UTC, datetime
from urllib.parse import quote

import anyio
import pytest
from _browse_helpers import hubbed
from conftest import FakeEmbed, git
from mcp import Client
from mcp.types import Implementation
from test_chat_log import serve
from test_forget import cli

from keepfold import (
    chat_import,
    chats,
    claims,
    dashboard,
    export_context,
    levels,
    prime_hook,
    semantic,
)
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.index import Index
from keepfold.mcp_server import build_server
from keepfold.vault import Vault

pytestmark = [pytest.mark.usefixtures("home"), pytest.mark.slow]

FACT = "Blorptwist harvest festival"
KEPT = "Marnovik lantern fair"


@pytest.fixture(autouse=True)
def _no_grace(monkeypatch):
    monkeypatch.setattr("keepfold.forget.entry.GRACE_H", 0)


def _forms(text: str) -> list[bytes]:
    """The byte forms a store could hold `text` in, lowercased: a store that folds case or
    escapes a character must not hide a leak from this grep."""
    low = text.lower()
    out = [low.encode("utf-8"), low.encode("utf-16-le"), json.dumps(low).strip('"').encode()]
    out += [
        quote(low).encode().lower(),
        low.replace(" ", "_").encode(),
        low.replace(" ", "-").encode(),
    ]
    return out


def grep(root, home, text: str) -> list[str]:
    """Every file under the vault (but .git) and the home holding `text` in any form: raw bytes,
    no parsing, so an sqlite page, a WAL frame and a temp file count like a note."""
    forms = _forms(text)
    out = []
    for base in (root, home):
        for p in base.rglob("*"):
            if not p.is_file() or ".git" in p.relative_to(base).parts:
                continue
            try:
                data = p.read_bytes().lower()
            except FileNotFoundError, PermissionError:  # a temp or lock file that went away
                continue
            if any(f in data for f in forms):
                out.append(p.relative_to(base.parent).as_posix())
    return sorted(out)


def _mcp_texts(root, queries: list[str], ids: list[str]) -> dict[str, str]:
    """{surface: text}: each MCP tool's result for questions about `queries` and reads of `ids`.
    A call's own string arguments are cut out of what it returned (an echo is not a leak); an
    error result counts as text too."""
    out: dict[str, str] = {}

    async def main():
        srv = build_server(Vault(root))
        schemas = {t.name: t for t in await srv.list_tools()}

        def enum(tool, field):
            p = schemas[tool].input_schema["properties"][field]
            for alt in [p, *p.get("anyOf", [])]:
                if "enum" in alt:
                    return alt["enum"]
            raise AssertionError((tool, field))

        async with Client(srv, client_info=Implementation(name="claude-ai", version="1")) as c:

            async def call(name, args=None):
                args = args or {}
                r = await c.call_tool(name, args)
                text = json.dumps(r.structured_content, ensure_ascii=False) + "".join(
                    getattr(x, "text", "") for x in r.content
                )
                for v in args.values():
                    if isinstance(v, str) and v:
                        text = text.replace(v, "").replace(json.dumps(v)[1:-1], "")
                out[name] = out.get(name, "") + "\n" + text

            await call("keepfold_prime", {"prompt": f"What do I know about {queries[0]}?"})
            for q in queries:
                await call("keepfold_recall", {"query": q})
                await call("keepfold_recall", {"query": q, "chats": True})
                await call("keepfold_recall", {"query": f"I like the {q}.", "check": True})
                await call("keepfold_find", {"query": q})
                await call("keepfold_context", {"topic": q})
            for scope in enum("keepfold_context", "scope"):
                await call("keepfold_context", {"scope": scope})
            for kind in enum("keepfold_find", "kind"):
                await call("keepfold_find", {"kind": kind})
            for i in ids:
                await call("keepfold_read", {"id": i})
            for action in enum("keepfold_chats", "action"):
                await call("keepfold_chats", {"action": action})
            await call("keepfold_reflect", {"action": "pack"})
            await call("keepfold_reflect", {"action": "lint"})
            await call(
                "keepfold_as_me",
                {"task": "Write a note about my week.", "audience": "friend", "channel": "email"},
            )

    anyio.run(main)
    return out


def _other_surfaces(root, home, texts: list[str]) -> dict[str, str]:
    """The non-MCP answers: the prime hook, `export context`, `today`, the dashboard snapshot,
    the index and the folds."""
    v = Vault(root)
    out = {
        "export context": export_context.build(
            v, list(EventLog(v).iter_events()), datetime.now(UTC)
        )[0],
        "today": cli("today", "--vault", root),
        "dashboard snapshot": dashboard.snapshot(v, now=datetime.now(UTC)),
        "events": json.dumps(list(EventLog(v).iter_events()), ensure_ascii=False),
        "claims": json.dumps(claims.rows(v), ensure_ascii=False, default=str),
        "folds": json.dumps(levels.replay(v, today="2026-12-28")[0], default=str),
    }
    idx = Index(v, Catalog.load(v))
    for t in texts:
        out[f"index {t}"] = json.dumps(idx.find(t), default=str)
        out[f"hook {t}"] = prime_hook.answer(
            json.dumps({"prompt": f"tell me about the {t}", "session_id": "s-eval"}),
            client="claude-code",
            dirs=(str(root), None),
            vault_env=str(root),
        )[0]
    return out


def _leaks(surfaces: dict[str, str], text: str) -> list[str]:
    pat = re.compile(re.escape(text).replace(r"\ ", r"[\s_-]+"), re.IGNORECASE)
    return [name for name, s in surfaces.items() if pat.search(s)]


def _build(root, home, monkeypatch) -> dict:
    """Both facts, each as a page, a claim line, a chat turn and a recall, through the real
    paths; imported, indexed, embedded and shown on the dashboard."""
    monkeypatch.setenv("KEEPFOLD_CHAT_EXPORT_DIR", str(home / ".keepfold" / "claude-chat"))
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    hubbed(root)
    got: dict = {}

    async def body(call):
        p = await call("keepfold_prime", {"prompt": f"remember the {FACT} and the {KEPT}"})
        for key, text in (("fact", FACT), ("kept", KEPT)):
            got[key] = await call(
                "keepfold_add",
                {"kind": "note", "title": f"About the {text}", "fields": {"summary": f"{text}"}},
            )
            got[f"{key}-claim"] = await call(
                "keepfold_patch",
                {
                    "id": "me/profile",
                    "op": "append_to_section",
                    "target": "Brief",
                    "user_confirmed": True,
                    "text": f"- I always go to the {text}",
                },
            )
            await call(
                "keepfold_log",
                {
                    "kind": "chat_turn",
                    "payload": {"chat": p["chat"], "user": f"I love the {text}", "gist": "noted"},
                },
            )
            await call("keepfold_recall", {"query": text})
        await call("keepfold_end", {"summary": f"talked about the {FACT} and the {KEPT}"})

    serve(root, body)
    v = Vault(root)
    assert chat_import.run(v, now=time.time() + 10**5)["saved"] == 1
    idx = Index(v, Catalog.load(v))
    idx.save_snapshot()
    assert semantic.vectors(idx, FakeEmbed(), 4) is not None
    dashboard.write_index(v, now=datetime.now(UTC))
    git(root, "add", "-A")
    git(root, "commit", "-qm", "built")
    return got


def test_a_forgotten_fact_leaks_into_no_answer_surface(root, home, monkeypatch):
    got = _build(root, home, monkeypatch)
    v = Vault(root)
    chat = next(p.stem for p in (root / "archive" / "chats").glob("*.md"))
    line = next(r["id"] for r in claims.rows(v) if FACT in r["text"])
    ids = [got["fact"]["id"], got["kept"]["id"], chat, "me/profile"]
    texts = [FACT, KEPT]

    def surfaces():
        return {**_mcp_texts(root, texts, ids), **_other_surfaces(root, home, texts)}

    before = surfaces()  # the positive control: the eval can see the fact while it is there
    assert grep(root, home, FACT), "the fixture never put the fact on disk"
    seen = _leaks(before, FACT)
    assert {"keepfold_recall", "keepfold_read", "events", "claims"} <= set(seen), seen

    stems = {"chat": chat, "fact": got["fact"]["id"]}
    notes_before = {p.stem for p in (root / "notes").glob("*.md")}
    cli("forget", f"me/profile^{line}", "--vault", root)
    # a forget renames each page whose id holds the forgotten words: forget those by their new ids
    (stems["chat"],) = (p.stem for p in (root / "archive" / "chats").glob("*.md"))
    (stems["fact"],) = {p.stem for p in (root / "notes").glob("*.md")} - notes_before
    assert "blorptwist" not in stems["chat"] + stems["fact"]
    cli("forget", stems["chat"], "--vault", root)
    cli("forget", stems["fact"], "--vault", root)

    after = surfaces()
    assert _leaks(after, FACT) == [], _leaks(after, FACT)
    assert (leftover := grep(root, home, FACT)) == [], leftover
    # a kept fact is still answered: the eval is not clean because the surfaces went blind
    assert KEPT.lower() in after["keepfold_recall"].lower() or KEPT in after["keepfold_find"]
    assert grep(root, home, KEPT)


# (how it reaches the stores, the phrase): each is forgotten on its own, so ten forgets
TEN = [
    ("note", "Quillandra moth archive"),
    ("claim", "Vexnorth tide almanac"),
    ("chat", "Drumlinhaven kite club"),
    ("note", "Oskerfold glass orchard"),
    ("claim", "Pellamoor rope ladder"),
    ("note", "Yarrowick bell tower"),
    ("chat", "Tessaly copper kettle"),
    ("claim", "Brindlemoss fern map"),
    ("note", "Haldrenwick salt road"),
    ("note", "Ombrelune paper boat"),
]


def _chat_of(root, phrase: str) -> tuple[str, object]:
    """(the chat page's id, its live transcript file) for the chat that holds `phrase`."""
    pat = re.compile(re.escape(phrase), re.IGNORECASE)
    page = next(
        p.stem
        for p in (root / "archive" / "chats").glob("*.md")
        if pat.search(p.read_text("utf-8"))
    )
    live = next(
        p
        for p in chats.export_root().rglob("*.jsonl")
        if phrase.lower().encode() in p.read_bytes().lower()
    )
    return page, live


def test_ten_forgets_each_leave_no_byte_an_independent_grep_finds(root, home, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_CHAT_EXPORT_DIR", str(home / ".keepfold" / "claude-chat"))
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    hubbed(root)
    made: dict[str, str] = {}

    async def pages(call):  # the notes and the claim lines, in one chat of their own
        said = " ".join(f"I keep the {p}." for k, p in TEN if k == "claim")  # a claim is theirs
        await call("keepfold_prime", {"prompt": f"remember some things for me. {said}"})
        for kind, phrase in TEN:
            if kind == "note":
                made[phrase] = (
                    await call(
                        "keepfold_add",
                        {"kind": "note", "title": phrase, "fields": {"summary": phrase}},
                    )
                )["id"]
            elif kind == "claim":
                await call(
                    "keepfold_patch",
                    {
                        "id": "me/profile",
                        "op": "append_to_section",
                        "target": "Brief",
                        "user_confirmed": True,
                        "text": f"- I keep the {phrase}",
                    },
                )
            else:
                continue
            await call("keepfold_recall", {"query": phrase})
        await call("keepfold_end", {"summary": "noted some things"})

    serve(root, pages)
    for phrase in (p for k, p in TEN if k == "chat"):  # each chat fact is a chat page

        async def talk(call, phrase=phrase):
            first = await call("keepfold_prime", {"prompt": f"I want to talk about the {phrase}"})
            await call(
                "keepfold_log",
                {
                    "kind": "chat_turn",
                    "payload": {
                        "chat": first["chat"],
                        "user": f"The {phrase} is on my mind",
                        "gist": "ok",
                    },
                },
            )

        serve(root, talk)
    v = Vault(root)
    assert chat_import.run(v, now=time.time() + 10**5)["saved"] == 3  # the pages' chat, the two
    idx = Index(v, Catalog.load(v))
    idx.save_snapshot()
    assert semantic.vectors(idx, FakeEmbed(), 4) is not None
    git(root, "add", "-A")
    git(root, "commit", "-qm", "built")
    for _, phrase in TEN:
        assert grep(root, home, phrase), f"the fixture never put {phrase!r} on disk"

    lines = {r["text"]: r["id"] for r in claims.rows(v)}
    chat_of = {p: _chat_of(root, p) for k, p in TEN if k == "chat"}
    transcripts = {p: live.read_bytes() for p, (_, live) in chat_of.items()}
    gone: list[str] = []
    for kind, phrase in TEN:
        if kind == "note":
            cli("forget", made[phrase], "--vault", root)
        elif kind == "claim":
            cid = next(i for t, i in lines.items() if phrase in t)
            cli("forget", f"me/profile^{cid}", "--vault", root)
        else:
            cli("forget", chat_of[phrase][0], "--vault", root)
        gone.append(phrase)
        for g in gone:  # after each forget, the independent grep for everything forgotten so far
            assert (left := grep(root, home, g)) == [], (phrase, g, left)
        for _, other in TEN:  # and the grep sees what is still there
            if other not in gone:
                assert grep(root, home, other), f"{other!r} was lost by a forget of {phrase!r}"

    # the forgotten chats' transcripts come back (the same export copied in again): not imported
    for p, (_, live) in chat_of.items():
        live.parent.mkdir(parents=True, exist_ok=True)
        live.write_bytes(transcripts[p])
    res = chat_import.run(Vault(root), now=time.time() + 2 * 10**5)
    assert not res.get("saved") and not res.get("updated"), res
    assert not [
        pid for pid, _ in chat_of.values() if (root / "archive" / "chats" / f"{pid}.md").exists()
    ]
    back = {live.relative_to(home.parent).as_posix() for _, live in chat_of.values()}
    for p in chat_of:  # the files this test put back hold the text by construction; no other does
        assert (left := set(grep(root, home, p)) - back) == set(), (p, left)


def test_a_query_or_turn_said_after_a_forget_writes_the_phrase_back_nowhere(
    root, home, monkeypatch
):
    """The two write paths the first eval run found leaking: the recall log's query (the
    dashboard feed shows it) and the live chat log (the import cut it, the raw file kept it)."""
    from keepfold import recall_log, tombstone

    monkeypatch.setenv("KEEPFOLD_CHAT_EXPORT_DIR", str(home / ".keepfold" / "claude-chat"))
    v = Vault(root)
    tombstone.add(v, tombstone.phrases({FACT}, {FACT}))
    recall_log.log_recall(v, "keepfold_recall", f"about the {FACT} again", [])
    recall_log.log_recall(v, "keepfold_recall", "something else", [])
    chats.log_live("c-eval", [("user", f"the {FACT} is back")], datetime.now(UTC), v)
    assert [r["query"] for r in recall_log.rows(v)] == [
        "about the [forgotten] again",
        "something else",
    ]
    assert grep(root, home, FACT) == []
    assert "[forgotten]" in next(chats.export_root().rglob("c-eval.jsonl")).read_text("utf-8")
