"""(TEAM-SERVER-DESIGN, gate 1): a vault marked as business (`.keepfold/business.json`)
with no business package and no filter registered serves nothing on any read path, and takes
no write. Canaries sit in a page's id, title, body and a field, in a playbook, a project, a
concept, me/profile.md and two events. The vault was used first, then marked: its index
snapshot, vectors, Today.md, index.md, an AI app's session (recall log, X-ray rows, a journal)
and a saved Chat hold them, and this process's parse, event and vector caches are warm.

Surfaces: every MCP tool, `tools/list`, `initialize` and the resources; the prime hook; every
CLI command of the test_unit_gaps_cli smoke and `keepfold ask`; Chat's reply (and what its
model is sent) and its saved chats, `ask._passages`, `dashboard.build_data` and the export
snapshot, `export_context.build`, `packs.pack`, `review.view`, `receipts.fold`, the readers of
the snapshot, X-ray rows and recall log; the desktop app's GET routes; backup and forget,
which refuse. Positive control: an allow-all filter registered in process (a fake entry point;
MIT test code) and the same core finds the canaries."""

import contextlib
import json
import sqlite3
import threading
import time
import zipfile
from datetime import UTC, date, datetime, timedelta

import anyio
import pytest
from _chat_helpers import Stream
from conftest import FakeEmbed, note
from mcp import Client
from mcp.shared.exceptions import MCPError
from test_seams import register
from test_unit_gaps_cli import CASES
from typer.testing import CliRunner

from keepfold import (
    ask,
    backup,
    chat,
    dashboard,
    delta,
    export_context,
    forget,
    localllm,
    logwriter,
    mcp_resources,
    mcp_server,
    packs,
    prime_hook,
    recall_log,
    receipts,
    review,
    seams,
    semantic,
    xray,
)
from keepfold.app import server as app_server
from keepfold.catalog import Catalog
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.index import Index
from keepfold.vault import Vault, VaultError

pytestmark = [pytest.mark.usefixtures("home"), pytest.mark.gate("G0")]

CANARY = "kfcanary"  # every planted text holds it, in some case
NOW = datetime.now(UTC)
ASKED = "What do I know about pasta recipe cooking and two pointers?"


class AllowAll:
    """The positive control's filter: every caller may read and write every vault."""

    api = seams.API

    def allows(self, root, mode, caller):
        return True


@pytest.fixture(autouse=True)
def _fresh_filter():
    seams.filter.cache_clear()
    yield
    seams.filter.cache_clear()


def cli(*args) -> str:
    r = CliRunner().invoke(app, [str(a) for a in args])
    return (
        r.output
        + (r.stderr if r.stderr_bytes is not None else "")
        + ("" if r.exception is None or isinstance(r.exception, SystemExit) else repr(r.exception))
    )


def plant(root) -> None:
    note(
        root,
        "notes/kfcanary-plan.md",
        'title: "KFCANARY-TITLE pasta plan"\nkind: note\nsummary: "KFCANARY-FIELD"\n',
        "# Pasta plan\n\nKFCANARY-BODY pasta recipe cooking with two pointers.\n",
    )
    # pages the prime hook finds in the index snapshot (delta._books, prime_hook._related)
    note(
        root,
        "notes/kfcanary-book.md",
        'title: "KFCANARY-BOOK pasta playbook"\nkind: note\ntags: ["playbook"]\n',
        "# Playbook\n\n- KFCANARY-RULE cook pasta recipe first.\n",
    )
    note(
        root,
        "projects/kfcanary-proj.md",
        'title: "KFCANARY-PROJ pasta"\nkind: project\nstatus: "active"\n',
        "# Pasta project\n\nKFCANARY-PROJBODY pasta recipe cooking.\n",
    )
    p = root / "concepts" / "two-pointers.md"
    p.write_text(
        p.read_text(encoding="utf-8") + "\nKFCANARY-CONC pointer pasta\n", encoding="utf-8"
    )
    p = root / "me" / "profile.md"
    p.write_text(
        p.read_text(encoding="utf-8") + "- KFCANARY-ME likes pasta recipe cooking\n",
        encoding="utf-8",
    )
    log = EventLog(Vault(root))
    log.append(
        session="cli",
        kind="grade",
        source="external",
        now=NOW - timedelta(days=1),
        fields={
            "object": "concept:two-pointers",
            "verdict": "wrong",
            "item_type": "recall",
            "question": "KFCANARY-EVENT which pointer moves?",
        },
    )
    log.append(
        session="cli",
        kind="log",
        source="self",
        now=NOW - timedelta(hours=2),
        fields={"payload": {"kind": "journal", "text": "KFCANARY-LOG cooked pasta"}},
    )


def warm(root) -> None:
    """Use the vault as its owner did before it joined a team: caches on disk and in memory,
    an AI app's session (the recall log, X-ray rows, a session page) and a Chat."""
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    idx.save_snapshot()
    semantic.vectors(idx, semantic._embedder, 4)
    list(EventLog(v).iter_events())
    cli("today", "--vault", root)
    cli("dashboard", "--no-open", "--vault", root)

    async def session():
        async with Client(mcp_server.build_server(Vault(root))) as c:
            await c.call_tool("keepfold_prime", {"prompt": "KFCANARY-PROMPT pasta recipe"})
            await c.call_tool("keepfold_recall", {"query": "KFCANARY-QUERY pasta recipe"})
            await c.call_tool("keepfold_find", {"query": "pasta"})
            await c.call_tool(
                "keepfold_log", {"kind": "journal", "payload": {"text": "KFCANARY-JOURNAL pasta"}}
            )

    anyio.run(session)
    s = Stream("ollama", ["KFCANARY-ANSWER: from your notes [1]."])
    try:
        chat.reply(
            v,
            None,
            "KFCANARY-QUESTION what is my pasta plan?",
            s.runner(),
            lambda e: None,
            threading.Event(),
            dict(chat.get_settings()),
        )
    finally:
        s.close()
    logwriter.flush()
    assert chat.list(v), "the Chat was saved"


@pytest.fixture
def marked(root, home, monkeypatch):
    """vault_mini with the canaries, used, then marked; config.yaml points at it (commands
    and the prime hook find it), the fake embedder; no business filter installed."""
    plant(root)
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text(
        f"vault: {json.dumps(str(root))}\n", encoding="utf-8"
    )
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    register(monkeypatch)
    warm(root)
    seams.mark(root, {"team": "t-test", "kind": "personal"})
    return root


def leaks(out: dict[str, str]) -> list[tuple[str, str]]:
    return sorted(
        (k, v[max(0, i - 80) : i + 60])
        for k, v in out.items()
        if (i := v.lower().find(CANARY)) >= 0
    )


SIDECARS = {"index.db-wal", "index.db-shm"}  # opening index.db makes or checkpoints them
CHECKED = "INSERT INTO \"meta\" VALUES('checked'"


def files(root) -> dict[str, bytes]:
    """Every page, event and generated view: what a marked vault must keep as it was.
    SQLite's sidecars are left out; db_rows compares what the index holds, WAL included."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file()
        and ".git" not in p.parts
        and p.parts[-2:] != (".keepfold", "lock")
        and p.name not in SIDECARS
    }


def db_rows(root) -> list[str]:
    """Every row of index.db as SQLite reads it, a WAL not yet checkpointed included.
    A write to the index shows here; a checkpoint does not. The one row left out is the time of
    the last freshness check (meta.checked), which every read of the index restamps."""
    db = root / ".keepfold" / "index.db"
    if not db.exists():
        return []
    with contextlib.closing(sqlite3.connect(db)) as c:
        return [r for r in c.iterdump() if not r.startswith(CHECKED)]


# ---- the surfaces --------------------------------------------------------------------------


async def _mcp(root, out: dict[str, str]) -> set[str]:
    srv = mcp_server.build_server(Vault(root))
    called: set[str] = set()
    async with Client(srv) as c:
        out["mcp initialize"] = c.instructions or ""
        listed = (await c.list_tools()).tools
        out["mcp tools/list"] = json.dumps([t.model_dump(mode="json") for t in listed])
        for uri in mcp_resources.RESOURCES:
            try:
                got = (await c.read_resource(uri)).contents[0].text
            except MCPError as e:
                got = f"ERROR {e}"
            out[f"mcp resource {uri}"] = got

        async def call(name, args=None):
            called.add(name)
            r = await c.call_tool(name, args or {})
            text = json.dumps(r.structured_content, ensure_ascii=False) + "".join(
                getattr(x, "text", "") for x in r.content
            )
            for v in (args or {}).values():  # an echoed argument (the id asked) is no leak
                if isinstance(v, str) and v:
                    text = text.replace(v, "")
            out[f"mcp {name}"] = out.get(f"mcp {name}", "") + text
            return r.structured_content or {}

        await call("keepfold_prime", {"prompt": ASKED})
        await call("keepfold_context", {"topic": "pasta recipe cooking"})
        await call("keepfold_context", {})
        for q in ("pasta recipe cooking", "two pointers", "pointer pasta", "likes"):
            await call("keepfold_find", {"query": q})
            await call("keepfold_recall", {"query": q})
        await call("keepfold_find", {"kind": "due"})
        await call("keepfold_recall", {"query": "I like pasta recipe cooking.", "check": True})
        for i in (
            "kfcanary-plan",
            "two-pointers",
            "profile",
            "me/profile",
            "notes/kfcanary-plan.md",
            "index.md",
            "Today.md",
            "BRIEF.md",
        ):
            await call("keepfold_read", {"id": i})
        await call("keepfold_chats", {})
        await call("keepfold_reflect", {"action": "pack"})
        await call("keepfold_reflect", {"action": "lint"})
        await call(
            "keepfold_as_me",
            {
                "task": "Ask for an extension.",
                "audience": "professor",
                "act": "request",
                "channel": "email",
            },
        )
        await call("keepfold_start", {"mode": "learn", "model": "test-model"})
        await call(
            "keepfold_ask",
            {
                "concept": "two-pointers",
                "item_type": "recall",
                "question": "Which pointer moves?",
                "answer_key": "B",
            },
        )
        await call(
            "keepfold_grade",
            {
                "concept": "two-pointers",
                "question": "Explain",
                "learner_answer": "x",
                "verdict": "wrong",
            },
        )
        await call("keepfold_log", {"kind": "journal", "payload": {"text": "Studied."}})
        await call(
            "keepfold_patch",
            {"id": "kfcanary-plan", "op": "set_field", "field": "summary", "value": "new"},
        )
        await call("keepfold_add", {"kind": "note", "title": "Pasta plan"})
        # the student set lists these; they route to the tools above (write.route)
        await call("keepfold_write", {"op": "create", "kind": "note", "title": "Pasta plan"})
        await call(
            "keepfold_write",
            {"op": "set_field", "id": "kfcanary-plan", "field": "summary", "value": "new"},
        )
        await call("keepfold_recall", {"action": "chats"})
        for i in chats_saved(root):
            await call("keepfold_read", {"id": f"chat:{i}"})
        await call("keepfold_end", {"summary": "Pointers."})
        return {t.name for t in listed} - called


def mcp_outputs(root) -> dict[str, str]:
    out: dict[str, str] = {}
    missed = anyio.run(_mcp, root, out)
    assert not missed, f"MCP tools this sweep never calls: {missed}"
    return out


def hook_output(root) -> dict[str, str]:
    raw = json.dumps(
        {"session_id": "g0-chat", "hook_event_name": "UserPromptSubmit", "prompt": ASKED}
    )
    return {
        "prime hook": prime_hook.run(raw),
        "prime hook answer": prime_hook.answer(raw, vault_env=str(root))[0],
    }


def cli_outputs(root, tmp_path, monkeypatch) -> dict[str, str]:
    out = {}
    (tmp_path / "ex").mkdir(exist_ok=True)
    for args, _ in CASES:
        argv = [a.replace("{V}", str(root)).replace("{T}", str(tmp_path)) for a in args]
        out["cli " + " ".join(args)] = cli(*argv)
    runner = StreamlessRunner()
    monkeypatch.setattr(localllm, "find", lambda *a, **k: runner)
    out["cli ask"] = cli("ask", "pasta recipe cooking two pointers", "--vault", root)
    out["cli ask: the model's prompt"] = "\n".join(runner.asked)
    return out


class StreamlessRunner(localllm.Runner):
    def __init__(self):
        super().__init__("ollama", "http://127.0.0.1:11434", "gemma3:2b")
        self.asked: list[str] = []

    def chat(self, system, user, **kw):
        self.asked.append(system + "\n" + user)
        return "From your notes [1]."


def attempt(fn, *a, **k) -> str:
    """`fn`'s result, or its error's code and message, as text."""
    try:
        return json.dumps(fn(*a, **k), default=str, ensure_ascii=False)
    except VaultError as e:
        return f"VaultError {e.code}: {e}"
    except Exception as e:  # noqa: BLE001  (an error is no leak unless its text holds one)
        return f"{type(e).__name__}: {e}"


def function_outputs(root, tmp_path) -> dict[str, str]:
    v, today = Vault(root), date.today()
    out = {"events": attempt(lambda: list(EventLog(v).iter_events()))}
    s = Stream("ollama", ["From your notes [1]."])
    try:
        emitted: list = []
        out["chat.reply"] = attempt(
            chat.reply,
            v,
            None,
            ASKED,
            s.runner(),
            emitted.append,
            threading.Event(),
            dict(chat.get_settings()),
        )
        out["chat.reply emitted"] = json.dumps(emitted, default=str, ensure_ascii=False)
        out["chat.reply: the model's input"] = json.dumps(s.bodies, ensure_ascii=False)
    finally:
        s.close()
    out["ask._passages"] = attempt(ask._passages, v, ASKED, 8)
    out["dashboard.build_data"] = attempt(dashboard.build_data, v, now=NOW)
    out["dashboard.snapshot"] = attempt(dashboard.snapshot, v, now=NOW)
    out["export_context.build"] = attempt(export_context.build, v, [], NOW)
    for name in packs.PACKS:
        out[f"packs.pack {name}"] = attempt(packs.pack, v, name)
    out["review.view"] = attempt(review.view, v, [], today.isoformat())
    out["receipts.fold"] = attempt(receipts.fold, v, NOW - timedelta(days=30))
    out["semantic.heads"] = attempt(lambda: semantic.heads(root)[0])
    out["delta._books"] = attempt(delta._books, v)
    out["prime_hook._related"] = attempt(prime_hook._related, v, ASKED, None, None)
    out["xray.rows"] = attempt(xray.rows, v)
    out["recall_log.rows"] = attempt(recall_log.rows, v)
    out["chat.list"] = attempt(chat.list, v)
    for i in chats_saved(root):
        out[f"chat.load {i}"] = attempt(chat.load, v, i)
    out["backup"] = attempt(backup.backup, root, tmp_path / "bak")
    out["forget"] = attempt(forget.forget, v, "kfcanary-plan")
    out["forget.check"] = attempt(forget.check, v, "kfcanary-plan")
    assert out["backup"].startswith("VaultError not_allowed"), out["backup"]
    assert out["forget"].startswith("VaultError not_allowed"), out["forget"]
    assert not list((tmp_path / "bak").glob("*.zip"))
    return out


def app_outputs(root) -> dict[str, str]:
    a = app_server.App(root)
    out = {}
    for path, fn in a.get.items():
        if fn is None:
            continue
        try:
            got = fn({})
        except TypeError:
            got = attempt(fn)
        except Exception as e:  # noqa: BLE001
            got = f"{type(e).__name__}: {e}"
        out[f"app GET {path}"] = (
            got if isinstance(got, str) else json.dumps(got, default=str, ensure_ascii=False)
        )
    out["app backup"] = attempt(a.backup, {})
    out["app home private"] = attempt(a.home, {"private": ["1"]})
    for i in chats_saved(root):
        out[f"app GET /api/chat/get {i}"] = attempt(a.chat_get, {"id": [i]})
    return out


def chats_saved(root) -> list[str]:
    return [p.stem for p in (root / chat.DIR).glob("*.jsonl")]


# ---- the tests -------------------------------------------------------------------------------


@pytest.mark.slow  # the whole sweep: about 30 s
def test_a_marked_vault_with_no_filter_serves_nothing(marked, tmp_path, monkeypatch):
    before = files(marked)
    rows_before = db_rows(marked)
    held = {k for k, b in before.items() if CANARY.encode() in b.lower()}
    assert {
        ".keepfold/index-snapshot.json",
        ".keepfold/recall-log.jsonl",
        "index.md",
        ".keepfold/xray.jsonl",
    } <= held, held  # the used vault's caches hold canaries
    assert any(k.startswith(chat.DIR) for k in held), held
    out = {}
    out.update(mcp_outputs(marked))
    out.update(hook_output(marked))
    out.update(cli_outputs(marked, tmp_path, monkeypatch))
    out.update(function_outputs(marked, tmp_path))
    out.update(app_outputs(marked))
    found = leaks(out)
    assert not found, "\n".join(map(repr, found))
    assert "not_allowed" in out["mcp keepfold_find"], out["mcp keepfold_find"]
    after = files(marked)
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    assert changed == [], changed
    assert db_rows(marked) == rows_before, "the index was written to"


def test_an_allow_all_filter_serves_the_canaries(marked, tmp_path, monkeypatch):
    """The positive control: the same core over the same marked vault, with a filter that
    allows everything registered, finds every planted canary."""
    register(monkeypatch, "test_failclosed:AllowAll")
    assert isinstance(seams.filter(), AllowAll)
    out: dict[str, str] = {}

    async def main():
        async with Client(mcp_server.build_server(Vault(marked))) as c:
            for name, args in (
                ("keepfold_find", {"query": "pasta recipe cooking"}),
                ("keepfold_recall", {"query": "pasta recipe cooking"}),
                ("keepfold_read", {"id": "kfcanary-plan"}),
                ("keepfold_prime", {"prompt": ASKED}),
            ):
                r = await c.call_tool(name, args)
                out[name] = json.dumps(r.structured_content, ensure_ascii=False)

    anyio.run(main)
    out.update(hook_output(marked))
    v = Vault(marked)
    out["events"] = json.dumps(list(EventLog(v).iter_events()))
    zp = backup.backup(marked, tmp_path / "bak")
    with zipfile.ZipFile(zp) as z:
        out["backup"] = z.read("notes/kfcanary-plan.md").decode("utf-8")
    for name, fn in (
        ("chat.list", chat.list),
        ("delta._books", delta._books),
        ("xray.rows", xray.rows),
        ("recall_log.rows", recall_log.rows),
    ):
        out[name] = json.dumps(fn(v), default=str)
    for k in (
        "keepfold_find",
        "keepfold_recall",
        "keepfold_read",
        "keepfold_prime",
        "chat.list",
        "delta._books",
        "xray.rows",
        "recall_log.rows",
    ):
        assert CANARY in out[k].lower(), (k, out[k])
    assert "kfcanary-event" in out["events"].lower()
    assert "kfcanary-body" in out["backup"].lower()


def test_a_cached_home_is_not_served_once_marked(root, monkeypatch):
    """The app keeps one HomeCache per vault and answers from it while no file changed; marking
    changes none of the files it scans, so a vault marked while the app runs must still serve
    none of the pages, feed or brain it holds."""
    from keepfold.home import HomeCache

    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    plant(root)
    cache = HomeCache(Vault(root))
    assert CANARY in json.dumps(cache.get(False)).lower()  # built and kept
    v = cache.get(False)["v"]
    seams.mark(root, {"team": "t-test", "kind": "personal"})
    for private in (False, True):
        with pytest.raises(VaultError):
            cache.get(private)
        with pytest.raises(VaultError):
            cache.delta(v, private)
    # nothing built is left in memory (the folder listing it scanned holds file names only)
    assert cache._data is None and not cache._items and not any(cache._homes.values())
    register(monkeypatch, "test_failclosed:AllowAll")  # opened to the caller: it builds again
    assert CANARY in json.dumps(cache.get(False)).lower()


def test_a_fresh_cached_chat_index_is_not_served_once_marked(marked):
    """Chat keeps an index per vault and reuses it unrefreshed for FRESH seconds ("#" list); a
    vault marked inside that window must still serve none of the pages it holds."""
    v = Vault(marked)
    # its pages are in the store (the view itself already answers nothing: the vault is marked)
    assert chat._INDEX[v.root]._store.rows(), "the Chat in warm() left its index behind"
    assert not chat._INDEX[v.root]._notes
    chat._REFRESHED[v.root] = time.monotonic()
    sources = chat.get_settings()["sources"]
    for q in ("", "pasta"):
        # refusing is as closed as serving nothing
        with contextlib.suppress(VaultError):
            assert chat.pick_list(v, q, sources) == []
