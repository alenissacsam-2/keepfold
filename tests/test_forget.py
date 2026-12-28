"""a forget takes the text out of every store Keepfold owns, and its receipt names the rest."""

import json
import threading
import time
from datetime import UTC, datetime

import pytest
from _browse_helpers import chromium, hubbed, m
from conftest import FakeEmbed, git, note
from test_browse_sites import OWNER
from test_chat_log import serve
from typer.testing import CliRunner

from keepfold import (
    ai_apps,
    chat_import,
    claims,
    clients,
    forget,
    levels,
    prime_hook,
    semantic,
    tags,
)
from keepfold.app import server
from keepfold.browse import build, sources
from keepfold.catalog import Catalog
from keepfold.cli import app
from keepfold.events import EventLog, void_event
from keepfold.index import Index
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture(autouse=True)
def _no_grace(monkeypatch):
    """These tests sweep a queued //forget at once; the grace window has its own tests
    (test_tag_channels.py)."""
    monkeypatch.setattr("keepfold.forget.entry.GRACE_H", 0)


CANARY = "zqcanary9x"


def test_forget_yes_skips_prompt_and_prints_receipt(root):
    page = root / "problems" / "lc-1.md"
    assert page.exists()

    result = CliRunner().invoke(app, ["forget", "lc-1", "--vault", str(root), "--yes"], input="")

    assert result.exit_code == 0, result.output
    assert "Forget Two Sum everywhere" not in result.output
    assert "removed the page" in result.output
    assert not page.exists()


def test_a_forget_deletes_older_rules_backups_that_hold_the_text(tmp_path, monkeypatch):
    """B58: `<rules>.keepfold-<date>.bak` files are Keepfold's own; the ones holding the forgotten
    text are deleted, the others stay, and a file that cannot be deleted is still named."""
    import re

    from keepfold.forget import receipt

    rules = tmp_path / "AGENTS.md"
    rules.write_text(f"core: {CANARY}", encoding="utf-8")  # the rules file itself: never deleted
    held = tmp_path / "AGENTS.md.keepfold-20260101.bak"
    held.write_text(f"core: {CANARY}", encoding="utf-8")
    clean = tmp_path / "AGENTS.md.keepfold-20260102.bak"
    clean.write_text("core: nothing", encoding="utf-8")
    stuck = tmp_path / "AGENTS.md.keepfold-20260103.bak"
    stuck.write_text(f"core: {CANARY}", encoding="utf-8")
    monkeypatch.setattr(receipt, "_rule_files", lambda: [rules, held, clean, stuck])
    real_unlink = type(stuck).unlink

    def unlink(self, *a, **k):
        if self == stuck:
            raise PermissionError("in use")
        return real_unlink(self, *a, **k)

    monkeypatch.setattr(type(stuck), "unlink", unlink)
    pat = re.compile(CANARY)
    assert receipt._sweep_rule_backups(pat) == 1
    assert not held.exists() and clean.exists() and rules.exists() and stuck.exists()
    (line,) = receipt._rules_files_left(pat)
    assert str(stuck) in line and str(rules) in line and str(held) not in line


def _data(p):
    """`p`'s bytes, lowercased; b"" for a lock or temp file that goes between the walk and the
    read, or one Windows will not open while another process replaces it."""
    try:
        return p.read_bytes().lower()
    except FileNotFoundError, PermissionError:
        return b""


def hits(root, home):
    """Every file under the vault (but .git) and the temp home (.keepfold, the AI apps' rules
    files and their backups) holding the canary."""
    out = []
    for base in (root, home):
        out += [
            p.relative_to(base.parent).as_posix()
            for p in base.rglob("*")
            if p.is_file()
            and ".git" not in p.relative_to(base).parts
            and CANARY.encode() in _data(p)
        ]
    return sorted(out)


def cli(*args, ok=True):
    r = CliRunner().invoke(app, [str(a) for a in args], input="y\n")
    assert (r.exit_code == 0) == ok, r.output
    return r.output


def test_canary_leaves_every_store(root, home, tmp_path, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_CHAT_EXPORT_DIR", str(home / ".keepfold" / "claude-chat"))
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    hubbed(root)
    note(root, "me/core.md", "id: core\n", "# Core\n\n## Core\n- Call me Sam.\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "core")
    got = {}

    async def body(call):  # a chat, a page, claim lines, all through the normal paths
        p = await call("keepfold_prime", {"prompt": f"remember my word {CANARY} please"})
        got["add"] = await call(
            "keepfold_add",
            {"kind": "note", "title": f"Note {CANARY}", "fields": {"summary": f"Note {CANARY}"}},
        )
        await call(
            "keepfold_patch",
            {
                "id": got["add"]["id"],
                "op": "append_to_section",
                "target": "Notes",
                "text": f"- Note {CANARY} car",
            },
        )
        got["claim"] = await call(
            "keepfold_patch",
            {
                "id": "me/profile",
                "op": "append_to_section",
                "target": "Brief",
                "user_confirmed": True,
                "text": f"- My lucky word is {CANARY}",
            },
        )
        await call(
            "keepfold_patch",
            {  # the pinned core, served into AI apps' rules files once
                "id": "me/core",
                "op": "append_to_section",
                "target": "Core",  # the owner approves
                "user_confirmed": True,
                "text": f"- Greet me with {CANARY}",
            },
        )
        await call(
            "keepfold_log",
            {
                "kind": "chat_turn",
                "payload": {
                    "chat": p["chat"],
                    "user": f"My lucky word is {CANARY}",
                    "gist": "noted",
                },
            },
        )
        await call("keepfold_end", {"summary": f"added Note {CANARY}"})

    serve(root, body)
    (home / ".codex").mkdir()  # Codex, Cursor and VS Code rules files, all under the temp home
    (home / ".cursor").mkdir()
    ai_apps._vscode_user().mkdir(parents=True)
    rules = [ai_apps.by_id()[t] for t in ("codex", "cursor", "vscode")]
    for t in rules:
        t.apply(clients.server_entry("keepfold", root))
    rules = [t.rule_path() for t in rules]
    a = server.App(root)
    monkeypatch.setattr(a, "entry", lambda: clients.server_entry("keepfold", root))
    a.review_approve({"key": next(x for x in a.review()["pending"] if x["page"] == "core")["key"]})
    assert all(str(p).startswith(str(home)) and CANARY in p.read_text("utf-8") for p in rules)
    local = tmp_path / "local"  # a browse page
    chromium(
        local / "Google" / "Chrome" / "User Data" / "Default" / "History",
        [(m(0), f"https://lichess.org/study/{CANARY}", f"Chess {CANARY} openings", 300)],
    )
    build.run(
        Vault(root),
        sources.discover(local, tmp_path / "roaming"),
        OWNER,
        tz=UTC,
        now=m(0, 2),
        embed=FakeEmbed(),
    )
    assert chat_import.run(Vault(root), now=time.time() + 10**5)["saved"] == 1
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    idx.save_snapshot()
    assert semantic.vectors(idx, FakeEmbed(), 4) is not None
    before = hits(root, home)
    assert {
        "vault/.keepfold/vectors.db",
        "vault/.keepfold/index-snapshot.json",
        "vault/.keepfold/chat-import.sqlite",
        "home/.keepfold/claude-chat",
    } & {h if h.startswith("vault/") else h.rsplit("/", 2)[0] for h in before}
    chat = next(
        e["payload"]["pages"][0]
        for e in EventLog(v).iter_events()
        if (e.get("payload") or {}).get("kind") == "chat_saved"
    )
    cid = {r["page"]: r["id"] for r in claims.rows(v) if CANARY in r["text"]}
    git(root, "add", "-A")  # what the imports above left uncommitted
    git(root, "commit", "-qm", "imports")

    out = cli("forget", f"me/profile^{cid['profile']}", "--vault", root)
    assert out.startswith("Forget the line ") and "removed 1 claim lines" in out
    assert "1 chat transcripts swept" in out and "filter-repo" in out, out
    assert "Backups" in out and "raw/" in out and "AI apps keep" in out
    out = cli("forget", f"me/core^{cid['core']}", "--vault", root)
    assert "3 AI apps' rules files rewritten" in out, out
    assert all(f"rewritten: {p}" in out for p in rules) and "rules files, or the" not in out
    assert not any(CANARY in p.read_text("utf-8") for p in rules)
    out = cli("forget", chat, "--vault", root)
    assert "chat transcripts swept or deleted" in out, out
    out = cli("forget", got["add"]["id"], "--vault", root)
    assert "removed the page; 3 events redacted" in out, out  # 2 changes, the close summary
    out = cli("browse", "forget", "--site", "lichess.org", "--vault", root)
    assert "forgot lichess.org:" in out and "Future imports skip it" in out
    assert hits(root, home) == [], [
        (
            h,
            [
                ln
                for ln in (root.parent / h).read_text("utf-8", "replace").splitlines()
                if CANARY in ln
            ][:3],
        )
        for h in hits(root, home)
    ]
    assert git(root, "status", "--porcelain") == ""  # each forget is committed
    v = Vault(root)
    assert all(e.get("id") and e.get("ts") and e.get("kind") for e in EventLog(v).iter_events())
    assert Index(v, Catalog.load(v)).find(CANARY) == []
    assert chat_import.run(Vault(root), now=time.time() + 10**5).get("saved", 0) == 0
    assert hits(root, home) == []  # the chat is not imported again


def _session(root, when, text, verdict="correct"):
    from keepfold.session import SessionManager

    mgr = SessionManager(Vault(root), clock=lambda: when)
    s = mgr.start()
    ev = mgr.log.append(
        session=s.id,
        kind="grade",
        source="tutor",
        mode="learn",
        now=when,
        fields={
            "object": "concept:two-pointers",
            "verdict": verdict,
            "hints": 0,
            "confidence": 3,
            "payload": {"answer": f"{text}, said twice: {text}"},
        },
    )
    mgr.note("graded", "two-pointers")
    assert mgr.close()["commit"]
    return s.id, ev["id"]


def _levels(root):
    return levels.replay(Vault(root), today="2026-11-20")[0].get("two-pointers")


def test_redacted_events_still_fold_void_and_undo(root):
    git(root, "config", "core.autocrlf", "false")
    p = root / "me" / "profile.md"
    p.write_text(
        p.read_text(encoding="utf-8") + f"- My lucky word is {CANARY} ^c-aaaaa\n", encoding="utf-8"
    )
    git(root, "commit", "-qam", "a claim")
    first, ev1 = _session(
        root, datetime(2026, 11, 10, 12, tzinfo=UTC), f"My lucky word is {CANARY}"
    )
    second, ev2 = _session(root, datetime(2026, 11, 11, 12, tzinfo=UTC), "two pointers meet")
    v = Vault(root)
    lv, before = _levels(root), list(EventLog(v).iter_events())
    out = cli("forget", "me/profile^c-aaaaa", "--vault", root)
    assert "1 events redacted" in out
    after = list(EventLog(Vault(root)).iter_events())
    assert CANARY not in json.dumps(after) and _levels(root) == lv
    assert {e["session"] for e in after if e["kind"] == "redact"} == {"redact"}  # the ledger
    after = [e for e in after if e["kind"] != "redact"]
    assert [{k: e[k] for k in sorted(e) if k != "payload"} for e in after] == [
        {k: e[k] for k in sorted(e) if k != "payload"} for e in before
    ]
    graded = next(e for e in after if e["id"] == ev1)
    assert graded["payload"] == {"answer": "[forgotten], said twice: [forgotten]"}
    assert git(root, "status", "--porcelain") == ""

    out = cli("undo", first, "--vault", root)  # its redacted event file goes with it
    assert "reverted" in out and "events" not in out
    assert not list(root.glob(f"events/**/{first}.jsonl"))
    v = Vault(root)
    assert {e["session"] for e in EventLog(v).iter_events() if e["kind"] == "grade"} == {second}
    assert _levels(root).attempts == lv.attempts - 1
    void_event(EventLog(v), session="cli", event_id=ev2, reason="test", source="external")
    assert _levels(root) is None  # no live grade left


def test_app_forget_card_forgets_and_returns_the_receipt(root):
    from conftest import run

    from keepfold.app import server

    (root / ".keepfold").mkdir(exist_ok=True)
    (root / "me" / "preferences.md").write_text(
        "# Preferences\n\n## Coding\n- Writes Python with type hints\n"
        "- Writes Rust for small CLI tools\n",
        encoding="utf-8",
    )

    async def body(call):  # matches both lines: a Review card
        await call("keepfold_prime", {"prompt": "hello"})
        out = await call(
            "keepfold_log",
            {"kind": "chat_turn", "payload": {"user": "//forget: writes python rust", "gist": "x"}},
        )
        assert "nothing changed" in out["tags"][0]

    run(root, body)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "the card")
    app = server.App(root)
    (card,) = app.review()["forget"]
    pick = next(c for c in card["candidates"] if c["text"].startswith("Writes Python"))
    view = app.review_retire({"id": pick["id"]})
    assert view["forget"] == [] and "events redacted" in " ".join(forget.lines(view["receipt"]))
    assert view["receipt_lines"] == forget.lines(view["receipt"])  # what the Review board shows
    assert not [
        p
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.parts and b"writes python" in _data(p)
    ]
    assert "Writes Rust" in (root / "me" / "preferences.md").read_text(encoding="utf-8")
    assert git(root, "status", "--porcelain") == ""


def _texts_in(root, *texts):
    """The files under the vault (but .git) and the chat exports holding one of `texts`."""
    from keepfold import chats

    return sorted(
        p.name
        for base in (root, chats.export_root())
        for p in base.rglob("*")
        if p.is_file()
        and ".git" not in p.relative_to(base).parts
        and any(t.lower().encode() in _data(p) for t in texts)
    )


def _said(root):
    """The events and the live chat logs (a chat_turn writes no event), as one text."""
    from keepfold import chats

    return json.dumps(list(EventLog(Vault(root)).iter_events())) + "".join(
        p.read_text("utf-8") for p in chats.export_root().rglob("*.jsonl")
    )


def test_a_common_title_sweeps_only_the_page_and_its_id(root, monkeypatch):
    run = serve  # logs chats, as an owner app does

    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    got = {}

    async def body(call):
        got["add"] = await call(
            "keepfold_add",
            {"kind": "note", "title": "Python", "fields": {"summary": "Snakes and scripts"}},
        )
        await call(
            "keepfold_log",
            {"kind": "chat_turn", "payload": {"user": "I write Python every day", "gist": "noted"}},
        )
        await call(
            "keepfold_log",
            {
                "kind": "taught",
                "payload": {
                    "concept": "two-pointers",
                    "summary": "Python slices meet in the middle",
                },
            },
        )

    run(root, body)
    pid, v = got["add"]["id"], Vault(root)
    idx = Index(v, Catalog.load(v))
    idx.save_snapshot()
    semantic.vectors(idx, FakeEmbed(), 4)
    assert pid in semantic._read(root)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "vectors")

    out = cli("forget", pid, "--vault", root)
    assert 'Too short or common to sweep safely: "Python"' in out, out
    assert not list(root.glob(f"**/{pid}.md")) and pid not in semantic._read(root)
    named = [
        e["payload"]["change"] for e in EventLog(Vault(root)).iter_events() if e["kind"] == "change"
    ]
    assert named and all(c["id"] == forget.MARK for c in named)  # the events naming its id
    said = _said(root)
    assert "I write Python every day" in said and "Python slices meet in the middle" in said


def test_a_forget_tag_of_one_word_takes_only_its_line(root):
    run = serve  # logs chats, as an owner app does

    (root / "me" / "preferences.md").write_text(  # "python" holds all its content words
        "# Preferences\n\n## Coding\n- Python is it for me\n- Uses tabs for indentation\n",
        encoding="utf-8",
    )
    # a said path (the prime hook) retires at once; over MCP a forget only proposes
    from keepfold import review
    from keepfold.events import local_day

    day = local_day(datetime.now(UTC))
    assert tags.apply_in(Vault(root), [("forget", "python", day)], said=tags.SAID["hook"]) == [
        "//forget retired a line on me/preferences; the Keepfold app removes it from "
        "everywhere Keepfold keeps it within 10 minutes"
    ]

    async def body(call):
        await call(
            "keepfold_log",
            {"kind": "chat_turn", "payload": {"user": "I write Python every day", "gist": "x"}},
        )
        out = await call("keepfold_prime", {"prompt": "//forget: python"})  # the same turn
        assert "tags" not in out  # the hook handled it
        out = await call("keepfold_prime", {"prompt": "//forget: tabs for indentation"})
        assert "nothing changed" in out["tags"][0]

    run(root, body)
    assert forget.run_due(Vault(root))  # the app's periodic pass
    assert _texts_in(root, "python is it for me") == []
    said = _said(root)
    assert "I write Python every day" in said and "//forget: python" in said  # nothing else
    assert "- Uses tabs for indentation" in (root / "me" / "preferences.md").read_text("utf-8")
    v = Vault(root)
    (card,) = review.view(v, EventLog(v).iter_events(), day)["forget"]
    assert card["text"] == "tabs for indentation"


TABS = "# Preferences\n\n## Coding\n- Uses tabs for indentation\n- Writes Python with type hints\n"


def _payloads(root, kind):
    return [
        e
        for e in EventLog(Vault(root)).iter_events()
        if e.get("kind") == "log"
        and isinstance(e.get("payload"), dict)
        and e["payload"].get("kind") == kind
    ]


def test_a_forget_tag_in_a_prompt_hook_only_retires_and_queues(root, monkeypatch):
    """A hook times out at 30 s and a cold sweep can take a minute: the hook retires the line
    and queues the sweep; the app's periodic pass (run_due) sweeps it, once."""
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
    (root / "me" / "preferences.md").write_text(TABS, encoding="utf-8")
    (root / "log.md").write_text(
        "# Log\n\n- 2026-11-20 uses tabs for indentation\n", encoding="utf-8"
    )

    def hook(prompt):
        return prime_hook.run(
            json.dumps(
                {"session_id": "chat-1", "prompt": prompt, "hook_event_name": "UserPromptSubmit"}
            )
        )

    hook("hello there")  # primes the chat
    t = time.monotonic()
    out = hook("//forget: tabs for indentation")
    assert time.monotonic() - t < 30  # Claude Code, Codex and Gemini kill a hook at 30 s
    assert "//forget retired a line on me/preferences; the Keepfold app removes it" in out
    assert (
        "tabs for indentation"
        in (root / "me/preferences.md").read_text("utf-8").split("## Past")[1]
    )  # retired at once: prime no longer serves it
    assert "tabs for indentation" in (root / "log.md").read_text("utf-8")  # swept nothing
    v = Vault(root)
    (due,) = forget.due(EventLog(v).iter_events())
    assert due["payload"]["text"] == "tabs for indentation"

    (root / ".keepfold").mkdir(exist_ok=True)
    git(root, "add", "-A")
    git(root, "commit", "-qm", "the fixture", "--allow-empty")
    (receipt,) = server.App(root).forget_due()  # the app's periodic pass
    assert receipt["removed"]["lines"] == 1 and git(root, "status", "--porcelain") == ""
    assert _texts_in(root, "tabs for indentation") == []
    (swept,) = _payloads(root, "forget_due")
    assert swept["payload"]["text"] == forget.MARK
    (done,) = _payloads(root, "forget_done")
    assert done["payload"] == {
        "kind": "forget_done",
        "ref": due["id"],
        "removed": receipt["removed"],
    }
    n = len(list(EventLog(v).iter_events()))
    assert forget.run_due(v) == [] and len(list(EventLog(v).iter_events())) == n  # once


def test_a_due_forget_whose_line_went_meanwhile_is_marked_done(root):
    (root / "me" / "preferences.md").write_text(TABS, encoding="utf-8")
    v = Vault(root)
    (line,) = tags.apply_in(v, [("forget", "tabs for indentation", "2026-11-23")])
    assert line.startswith("//forget retired a line")
    (due,) = forget.due(EventLog(v).iter_events())
    forget.forget(v, f"me/preferences^{due['payload']['claim']}")  # the CLI, meanwhile
    assert forget.run_due(v) == []
    assert forget.due(EventLog(v).iter_events()) == []
    assert _payloads(root, "forget_due")[0]["payload"]["text"] == forget.MARK


def test_a_person_forget_redacts_every_mention_of_the_name(root):
    run = serve  # logs chats, as an owner app does

    from keepfold import people

    people.add(Vault(root), "Asha", {"relation": "friend"})

    async def body(call):
        p = await call("keepfold_prime", {"prompt": "Asha and I went hiking"})
        await call(
            "keepfold_log",
            {
                "kind": "chat_turn",
                "payload": {"chat": p["chat"], "user": "Asha said hi to [[asha]]", "gist": "noted"},
            },
        )

    run(root, body)
    assert _texts_in(root, "asha")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "people")
    out = cli("forget", "people/asha", "--vault", root)
    assert 'Every mention of "Asha" was redacted, including other people with that name.' in out, (
        out
    )
    assert _texts_in(root, "asha") == []


def test_a_forget_takes_the_short_name_out_of_imported_chats_too(root, monkeypatch):
    """Lifecycle w6: a chat names the forgotten thing in fewer words than the forgotten line
    ("Hunter 350" for "Royal Enfield Hunter 350", "Farah Siddiqui" for "My therapist is Dr Farah
    Siddiqui", "spare key Ramesh bhaiya" from a page's body); after the forget, recall with
    chats=true serves none of it, and a chat line with only a lone word of it stays whole."""
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    keep = [
        "Ramesh from the office sent the report",
        "Hunter boots for the trek",
        "Mr Siddiqui the landlord called",
    ]
    got = {}

    async def body(call):
        for t in ("- I ride a Royal Enfield Hunter 350", "- My therapist is Dr Farah Siddiqui"):
            await call(
                "keepfold_patch",
                {
                    "id": "me/profile",
                    "op": "append_to_section",
                    "target": "Brief",
                    "text": t,
                    "user_confirmed": True,
                },
            )
        got["key"] = await call(
            "keepfold_add",
            {"kind": "note", "title": "Spare key", "fields": {"summary": "Where the key is"}},
        )
        await call(
            "keepfold_patch",
            {
                "id": got["key"]["id"],
                "op": "append_to_section",
                "target": "Notes",
                "text": "- Spare key Ramesh bhaiya ke paas hai, gali ke kirana shop pe.",
            },
        )
        for said in (
            "Hunter 350 ka seat height kitna hai? Helmet for my bike?",
            "Farah Siddiqui ma'am ke saath session acha tha, my therapist",
            "Ghar ki spare key Ramesh bhaiya ke paas rakhi hai",
            *keep,
        ):
            p = await call("keepfold_prime", {"prompt": said})
            await call(
                "keepfold_log",
                {
                    "kind": "chat_turn",
                    "payload": {"chat": p["chat"], "user": said, "gist": "noted"},
                },
            )

    serve(root, body)
    assert chat_import.run(Vault(root), now=time.time() + 10**5)["saved"] == 6
    gone = ("Hunter 350", "Farah Siddiqui", "Ramesh bhaiya")
    assert len(_texts_in(root, *gone)) > 3  # the chat pages and the transcripts hold them

    v = Vault(root)
    said = tags.apply_in(
        v, [("forget", "Royal Enfield Hunter 350", "2026-11-03")], said=tags.SAID["hook"]
    )
    assert said[0].startswith("//forget retired a line"), said
    assert forget.run_due(v)  # the //forget tag, as the app's pass runs it
    (cid,) = [r["id"] for r in claims.rows(v) if "Siddiqui" in r["text"]]
    receipt = forget.forget(v, f"me/profile^{cid}")  # a claim line
    # the receipt names the short names it swept, so the person sees what left other chats
    assert any('"Farah Siddiqui"' in n for n in receipt["notes"]), receipt["notes"]
    forget.forget(v, got["key"]["id"])  # a page: its body's names
    assert _texts_in(root, *gone) == []

    async def ask(call):
        for q, lacks in (
            ("helmet for my bike", "Hunter 350"),
            ("who is my therapist", "Siddiqui ma'am"),
            ("spare key kiske paas hai", "Ramesh bhaiya"),
        ):
            out = await call("keepfold_recall", {"query": q, "chats": True})
            assert lacks.casefold() not in json.dumps(out).casefold(), (q, out)

    serve(root, ask)
    for t in keep:  # an unrelated chat that shares one word keeps it
        assert len(_texts_in(root, t)) >= 2, t  # its chat page and its transcript
    said = _said(root)
    assert "ka seat height kitna hai" in said and "ke paas rakhi hai" in said  # only the names


def test_phrases_are_names_never_a_lone_or_vague_word():
    assert forget._phrases("Royal Enfield Hunter 350") >= {"Hunter 350", "Enfield Hunter 350"}
    assert "Farah Siddiqui" in forget._phrases("My therapist is Dr Farah Siddiqui")
    assert forget._phrases("Spare key Ramesh bhaiya ke paas hai", pairs=False) >= {
        "key Ramesh bhaiya"
    }
    for vague in (
        "Python is it for me",
        "I moved there in October 2026",
        "It is in the US",
        "Met Ramesh.",
        "My therapist is Dr. X",
        "- ## Notes",
    ):
        assert forget._phrases(vague) == set(), vague


def test_a_forgotten_page_from_a_watched_folder_stays_forgotten(root, tmp_path):
    from keepfold import watch

    d = tmp_path / "Docs"
    d.mkdir()
    (d / "Big data pipelines.md").write_bytes(b"# Big data pipelines\n\nKafka and Spark.\n")
    v = Vault(root)
    watch.add(v, d, "docs", "normal")
    assert watch.run(v)[0]["read"] == 1
    (page,) = list((root / "resources").glob("docs-*.md"))
    r = forget.forget(v, page.stem)
    assert any(x.startswith("Watched folders") for x in r["left"]) and not page.exists()
    assert watch.run(v)[0]["read"] == 0 and not page.exists()  # its file is unchanged


def test_drop_takes_the_line_and_its_past(tmp_path):
    text = (
        "# Profile\n\n## Brief\n- Lives in Pune ^c-bbbbb\n- Keeps this ^c-ccccc\n\n## Past\n"
        "- Lives in Delhi (until 2026-01-02 → ^c-bbbbb) ^c-ddddd\n"
        "- Lives in Agra (until 2025-01-02 → ^c-ddddd) ^c-eeeee\n"
    )
    new, gone = claims.drop(text, "profile", "c-bbbbb")
    assert new == "# Profile\n\n## Brief\n- Keeps this ^c-ccccc\n\n## Past\n"
    assert sorted(r["id"] for r in gone) == ["c-bbbbb", "c-ddddd", "c-eeeee"]
    assert gone[0]["line"] == "- Lives in Pune ^c-bbbbb"


def test_refuses_what_it_cannot_forget(root):
    v = Vault(root)
    for bad, why in (
        ("concepts/two-pointers", "catalog.yaml"),
        ("me/profile", "^c-"),
        ("nothing-here", "No page"),
        ("me/profile^c-zzzzz", "No claim line"),
    ):
        with pytest.raises(VaultError, match=why.replace("^", r"\^")):
            forget.forget(v, bad)


def test_the_cache_registry_covers_the_mapped_vector_files(root):
    """A forget sweeps `vectors/*.f32` (the map) and `*.f16` (an old-layout file a crash left):
    `cache_files` lists both, and a test that reads their bytes covers them."""
    d = root / ".keepfold" / "vectors"
    d.mkdir(parents=True, exist_ok=True)
    for name in ("vectors-3.f32", "vectors-embeddinggemma-2-1.f32", "vectors-2.f16", "x.txt"):
        (d / name).write_bytes(b"x")
    got = {p.name for p in forget.cache_files(root)}
    assert {"vectors-3.f32", "vectors-embeddinggemma-2-1.f32", "vectors-2.f16"} <= got
    assert "x.txt" not in got


def test_a_forget_deletes_the_fold_checkpoints_and_none_holds_the_phrase(root):
    """T6: `folds/*` is in the cache registry and a forget deletes the slots (they hold
    question text, and a refold makes them again). A slot is zlib, so the check reads its
    decompressed bytes too, after proving the phrase was in them."""
    import zlib

    from keepfold import foldcache

    d = root / ".keepfold" / "folds"
    d.mkdir(parents=True, exist_ok=True)
    slot, month = d / "levels-latest.json.z", d / "levels-2026-11.json.z"
    slot.write_bytes(zlib.compress(f'{{}}\n{{"last_q": "what is {CANARY} ?"}}'.encode()))
    month.write_bytes(slot.read_bytes())
    torn = d / ".levels-latest.json.z.ab12.tmp"  # a write that died before its replace
    torn.write_bytes(slot.read_bytes())
    assert {p.name for p in forget.cache_files(root)} >= {slot.name, month.name, torn.name}
    assert CANARY.encode() in zlib.decompress(slot.read_bytes())  # the check is not vacuous
    foldcache._C["levels"] = foldcache._Slot("c", "i")  # this process's warm state
    pid = f"{CANARY}-note"
    note(root, f"notes/{pid}.md", f"title: Note {CANARY}\n", f"# Note {CANARY}\n\nbody")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "note")

    forget.forget(Vault(root), pid)

    assert [p for p in d.glob("*") if p.is_file()] == []
    assert not [p for p in forget.cache_files(root) if p.parent == d]
    assert "levels" not in foldcache._C


def test_a_sweep_with_no_finish_deletes_the_fold_slots(root):
    """`run_due` sweeps a text with `_sweep` alone: the slots must go there too."""
    d = root / ".keepfold" / "folds"
    d.mkdir(parents=True, exist_ok=True)
    (d / "levels-latest.json.z").write_bytes(b"x")
    forget._sweep(Vault(root), {f"phrase {CANARY}"})
    assert list(d.iterdir()) == []


def test_a_forget_clears_and_compacts_every_search_models_store(root, monkeypatch):
    """a page's rows in another search model's store (vectors-embeddinggemma-2.db)
    go with the fast store's, and that store is compacted too, so no copy keeps its id."""
    meaning = semantic.PRESETS["meaning"]["model"]
    pid = f"{CANARY}-note"
    note(root, f"notes/{pid}.md", f"title: Note {CANARY}\n", f"# Note {CANARY}\n\nA car motor.")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "note")
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    embed = FakeEmbed()
    embed.model = meaning  # semantic.model_of: its rows go to the meaning model's store
    semantic.vectors(idx, embed, 4)
    store = root / semantic.store_rel(semantic.CACHE, meaning)
    assert store.is_file() and pid in semantic._read(root, meaning)
    compacted = []
    real = forget._compact
    monkeypatch.setattr(forget, "_compact", lambda p: compacted.append(p) or real(p))

    cli("forget", pid, "--vault", root)

    assert store in compacted and pid not in semantic._read(root, meaning)
    left = [
        f.name
        for f in root.glob(".keepfold/vectors*")
        if f.is_file() and CANARY.encode() in f.read_bytes()
    ]
    assert left == []


def test_a_forget_sweeps_the_log_rows_still_queued(root, tmp_path, monkeypatch):
    """A recall-log row queued in this process while the writer cannot write (a busy vault)
    holds the forgotten title and id: forget sweeps it in the queue, so it lands clean. Another
    vault's queued row is left as it is."""
    from pathlib import Path

    from keepfold import logwriter, recall_log

    monkeypatch.setattr(logwriter, "RETRY_S", (0.01, 0.02))
    gate, real = threading.Event(), Vault.write_text

    def write(self, path, text):
        if Path(path).as_posix().endswith(recall_log.FILE) and not gate.is_set():
            raise VaultError("busy", "held for the test")
        return real(self, path, text)

    monkeypatch.setattr(Vault, "write_text", write)
    other = tmp_path / "other"
    other.mkdir()
    v, ov = Vault(root), Vault(other)
    recall_log.log_recall(v, "keepfold_recall", "two sum trick", ["lc-1", "lc-2"])
    recall_log.log_recall(ov, "keepfold_recall", "two sum trick", ["lc-1"])
    assert not logwriter.flush(v, timeout=5)  # still queued: the writer keeps failing

    forget.forget(v, "lc-1")
    gate.set()
    logwriter.at_exit()  # waits through the retries (a flush would not)

    rows = recall_log.rows(v)
    assert [(r["query"], r["ids"]) for r in rows] == [(forget.MARK, [forget.MARK, "lc-2"])]
    assert "two sum" not in (root / recall_log.FILE).read_text("utf-8").lower()
    assert [(r["query"], r["ids"]) for r in recall_log.rows(ov)] == [("two sum trick", ["lc-1"])]


def test_a_recall_row_that_found_a_forgotten_page_loses_its_query_too(root):
    """The recall log keeps what was asked beside what was found: a row whose ids a forget
    redacts is one that found the forgotten page, so its query goes whole (a lone name asked for
    is in no phrase the forget sweeps); a row that found nothing of it keeps its query."""
    from keepfold import recall_log

    v = Vault(root)
    recall_log.log_recall(v, "keepfold_recall", "Zorvathine", ["lc-1", "lc-2"])
    recall_log.log_recall(v, "keepfold_recall", "Quillandra", ["lc-2"])
    rid = recall_log.log_recall(v, "keepfold_recall", "Zorvathine again", ["lc-1"])
    recall_log.log_open(v, rid, "lc-1")

    forget.forget(v, "lc-1")

    rows = recall_log.rows(v)
    assert [(r.get("query"), r.get("ids")) for r in rows] == [
        (forget.MARK, [forget.MARK, "lc-2"]),
        ("Quillandra", ["lc-2"]),
        (forget.MARK, [forget.MARK]),
        (None, None),
    ]
    assert "zorvathine" not in (root / recall_log.FILE).read_text("utf-8").lower()
    assert recall_log.eval_set(rows) == []  # a forgotten query is no eval question


def test_lowercase_and_caseless_names_the_vault_knows_are_forgotten_from_chats(root):
    """a name written in lowercase ("farah siddiqui") or in Devanagari, which has no capitals,
    leaves the chats when a people page already holds that name; a longer word that merely starts
    with it stays, and the receipt warns that the match was loose."""
    from keepfold import people

    v = Vault(root)
    people.add(v, "Farah Siddiqui", {"relation": "therapist"})
    people.add(v, "रमेश शर्मा", {"relation": "uncle"})
    said = [
        "met farah siddiqui today, my therapist",
        "रमेश शर्मा के घर गया था",
        "farah siddiquite is a made-up word",
    ]

    async def body(call):
        for t in said:
            p = await call("keepfold_prime", {"prompt": t})
            await call(
                "keepfold_log",
                {"kind": "chat_turn", "payload": {"chat": p["chat"], "user": t, "gist": "noted"}},
            )
        out = await call(
            "keepfold_add",
            {"kind": "note", "title": "Family notes", "fields": {"summary": "who is who"}},
        )
        await call(
            "keepfold_patch",
            {
                "id": out["id"],
                "op": "append_to_section",
                "target": "Notes",
                "text": "- farah siddiqui and रमेश शर्मा came",
            },
        )
        return out

    got = {}

    async def run(call):
        got["id"] = (await body(call))["id"]

    serve(root, run)

    def found(*texts):
        return _texts_in(root, *texts, *(json.dumps(t)[1:-1] for t in texts))

    assert found("met farah siddiqui", "रमेश शर्मा के")
    receipt = forget.forget(v, got["id"])
    assert found("met farah siddiqui", "रमेश शर्मा के") == [], receipt
    assert any("lowercase or caseless" in n for n in receipt["notes"]), receipt["notes"]
    assert found("farah siddiquite")  # not inside a longer word


def test_word_edges_hold_for_combining_marks_and_cjk():
    pat = forget._pattern(["रमेश शर्मा", "രാജു കുട്ടി", "张伟"])
    assert pat.search("मेरे रमेश  शर्मा से") and pat.search("രാജു കുട്ടി വന്നു")
    assert pat.search("我和张伟去了")  # no spaces between words in Chinese
    assert not pat.search("रमेश शर्माे") and not pat.search("രാജു കുട്ടിയുടെ")
    assert not pat.search("xरमेश शर्मा")
    assert forget._pattern(["Asha"]).search("hi asha!")
    assert not forget._pattern(["Asha"]).search("ashamed")


def test_only_names_the_vault_knows_count_as_lowercase_names(root):
    from keepfold import people

    v = Vault(root)
    people.add(v, "Asha", {"relation": "friend"})  # one word: never a lowercase phrase
    people.add(v, "Farah Siddiqui", {"relation": "friend"})
    known = forget._known(v)
    assert known == {"Farah Siddiqui"}
    assert forget._seen(["my friend farah  siddiqui", "asha"], known) == {"Farah Siddiqui"}
    assert forget._seen(["i saw a farah siddiquite"], known) == set()
    assert forget._seen(["the weather is nice today"], known) == set()


def _graph_bytes(root, name: str) -> int:
    needles = {name.encode().lower(), name.casefold().encode()}
    return sum(
        sum(p.read_bytes().lower().count(n) for n in needles) for p in forget.cache_files(root)
    )


def _graph_vault(root, name, rel="notes/q1.md"):
    from keepfold import graph, index_store

    note(
        root, rel, "id: q1\ntitle: Quill page\n", f"# Quill page\n\nmy aunt {name} lives far away\n"
    )
    note(root, "notes/q2.md", "id: q2\ntitle: Gadgets\n", "# Gadgets\n\nordinary words\n")
    v = Vault(root)
    Index(v, Catalog.load(v))
    st = index_store.IndexStore.open(v)
    graph.fill(st)
    with st.lock:
        assert st.db.execute("SELECT count(*) FROM ment WHERE src = 'q1'").fetchone()[0] > 0
        st.db.execute("PRAGMA wal_checkpoint(PASSIVE)")
    assert _graph_bytes(root, name) > 0  # the key is in the cache, so the checks below bite
    return v


def test_forget_scrubs_graph_keys(root):
    name = "Quillanerith Moss"
    v = _graph_vault(root, name)
    forget.forget(v, "q1")
    assert _graph_bytes(root, name) == 0
    assert _graph_bytes(root, "quillanerith") == 0


def test_redact_drops_graph_key(root):
    """A page Keepfold wrote (sessions/) keeps its place and loses the name's text; its keys go
    with the old text, and a fill over the new text brings none back."""
    from keepfold import graph, index_store

    name = "Quillanerith Moss"
    v = _graph_vault(root, name, "sessions/q1.md")
    forget.forget(v, "q2", also=(name,))
    assert (root / "sessions" / "q1.md").is_file()
    assert "Quillanerith" not in (root / "sessions" / "q1.md").read_text(encoding="utf-8")
    assert _graph_bytes(root, name) == 0  # at once: the keys went with the old text
    v = Vault(root)
    Index(v, Catalog.load(v))
    graph.fill(index_store.IndexStore.open(v))
    assert _graph_bytes(root, name) == 0
    assert _graph_bytes(root, "quillanerith") == 0


def _live_chat(cid: str, *turns: str):
    from keepfold import chats

    d = chats.export_root() / chats.LIVE
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{cid}.jsonl"
    p.write_text(
        "".join(json.dumps({"type": "user", "message": {"content": t}}) + "\n" for t in turns),
        encoding="utf-8",
    )
    return p


def test_a_long_page_keeps_every_name_phrase_and_the_chats_lose_the_last(root):
    body = "\n".join(f"I met Kira {i}." for i in range(1000))
    assert {"Kira 0", "Kira 900", "Kira 999"} <= forget._phrases(body)
    _, chat_texts = forget._texts([body])
    p = _live_chat("01HZ0000000000000000000000", "Kira 999 came by", "Kira 5 left")
    swept = forget.chat_stores._sweep_transcripts(
        Vault(root), forget._pattern(chat_texts, exact=False), forget._needles(chat_texts)
    )
    assert swept
    assert "Kira" not in p.read_text("utf-8")


def test_a_turn_appended_during_the_chat_rewrite_survives_scrubbed(root, monkeypatch):
    """chats.log_live waits for the rewrite's read-replace (chats.LOG_LOCK), so a turn that
    arrives right before the replace lands after it: kept, and the forgotten text is gone."""
    import os
    from pathlib import Path

    from keepfold import atomic, chats

    v, cid = Vault(root), "01HZ0000000000000000001111"
    p = _live_chat(cid, "Farah Siddiqui called")
    pat = forget._pattern(["Farah Siddiqui"], exact=False)
    real, writer = os.replace, []

    def replace_after_an_append_starts(src, dst):
        if Path(dst) == p and not writer:  # a live turn arrives just before the replace
            t = threading.Thread(
                target=chats.log_live,
                args=(cid, [("user", "and then lunch")], datetime.now(UTC), v),
                daemon=True,
            )
            writer.append(t)
            t.start()
            t.join(0.3)
            assert t.is_alive()  # held back until the rewrite is done
        real(src, dst)

    monkeypatch.setattr(atomic.os, "replace", replace_after_an_append_starts)
    assert forget.chat_stores._sweep_transcripts(v, pat, ["farah siddiqui"])
    writer[0].join(10)
    assert not writer[0].is_alive()
    text = p.read_text("utf-8")
    assert "Siddiqui" not in text and "[forgotten]" in text
    assert text.count("\n") == 2 and "and then lunch" in text


def test_a_chat_turn_append_is_quick_when_no_forget_runs(root):
    from keepfold import chats

    v, t0 = Vault(root), time.monotonic()
    for i in range(20):
        chats.log_live("01HZ0000000000000000002222", [("user", f"turn {i}")], datetime.now(UTC), v)
    assert time.monotonic() - t0 < 5
    log = chats.export_root() / chats.LIVE / "01HZ0000000000000000002222.jsonl"
    assert log.read_text("utf-8").count("\n") == 20
    assert not (v.root / chats.LOG_LOCK).exists()  # the lock is released after each append


def test_a_forget_leaves_the_forgotten_id_in_no_research_row(root):
    """The retrieval and cited rows (`.keepfold/research/`, and the mirror of the last answers)
    hold page ids: a forget takes the id out of them, as out of the recall log."""
    from keepfold import logwriter, retrieval

    v = Vault(root)
    retrieval.record(v, "keepfold_find", "app", ["lc-1", "lc-2"])
    retrieval.cite_read(v, "app", "lc-1")
    retrieval.cite_read(v, "app", "lc-2")
    logwriter.flush(v)
    month = next((root / retrieval.RESEARCH).glob("retrieval-*.jsonl"))
    assert "lc-1" in month.read_text("utf-8") and "lc-1" in (root / retrieval.FILE).read_text(
        "utf-8"
    )

    result = CliRunner().invoke(app, ["forget", "lc-1", "--vault", str(root), "--yes"], input="")

    assert result.exit_code == 0, result.output
    for p in (month, root / retrieval.FILE):
        assert "lc-1" not in p.read_text("utf-8"), p
    assert "lc-2" in month.read_text("utf-8")  # the rest of the research stays


def test_a_forget_redacts_an_own_page_that_already_holds_a_key_like_string(root):
    """L21: a redaction only removes text, so the secret scan must not stop it; before, the
    refused rewrite aborted the forget and left the events, caches and index unswept."""
    index = root / "index.md"
    index.write_text("# Index\n\nTwo Sum, saved with ghp_" + "a1" * 12 + "\n", encoding="utf-8")

    forget.forget(Vault(root), "lc-1")

    text = index.read_text(encoding="utf-8")
    assert "Two Sum" not in text
    assert "ghp_" in text  # only the forgotten phrase goes; the owner's other text is kept
