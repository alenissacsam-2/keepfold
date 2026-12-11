"""RCPT (PLAN 4.1, D19 §4.1) and gate G20 (D21): every write path's writes land on one memory
receipt, and the receipt's Undo restores the tree and the fold; a second Undo is a no-op.

The cases come from the registries, so a new write path without a case fails
(`test_every_registry_entry_has_a_case`): the MCP tools whose contract snapshot says
`readOnlyHint: false`, the //tags the prime hook saves, each `importers.SOURCES` key and each
registered night pass. Each case records every `Vault._atomic_write`, `Vault.remove` and
`EventLog.append` from the start of its calls (a tool's prerequisites too: one client within a
minute is one receipt), then asserts:
- one receipt covers every write event, and every file written outside housekeeping is a page
  the receipt names (anything else is a silent write);
- its Undo restores the tree (housekeeping and the tool-owned `keepfold_status`/`keepfold_next`
  props aside) and the fold: the live write events and the live about-me lines. About-me pages
  are compared by that fold, not by bytes: an undone line goes to `## Not me` on purpose (D19
  §4.1's reject), so it is never learned again;
- a second Undo writes nothing.
Housekeeping (no receipt needed): `.keepfold/`, `events/`, a session's record (`sessions/`,
`journal/`, `Today.md`, `log.md`) and session bookkeeping events (open, close, a `keyed` mark)."""

import json
import os
import re
import shutil
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import anyio
import pytest
from conftest import FIXTURES
from mcp import Client
from test_app_js import HARNESS, _run, _sweep_routes
from test_night_file import chats as chats  # noqa: F401 (fixture: test_topics' tree, 3 chats)
from test_night_file import run as file_run
from test_safety_net import chat
from test_topics import vault as vault  # noqa: F401 (fixture the `chats` one needs)

from keepfold import chat_import, claims, edge_history, importers, prime_hook, receipts, tags, undo
from keepfold import chats as chat_exports
from keepfold.app import server
from keepfold.events import EventLog, live, parse_ts
from keepfold.mcp_server import build_server
from keepfold.night import extract, passes
from keepfold.night import lint as night_lint
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

SNAP = json.loads((FIXTURES / "contract" / "mcp-1.json").read_text(encoding="utf-8"))
WRITE_TOOLS = sorted({n for tools in SNAP["servers"].values() for n, t in tools.items()
                      if (t.get("annotations") or {}).get("readOnlyHint") is False})
HOOK_TAGS = sorted(re.search(r"\(([a-z|]+)\)", tags.TAG.pattern).group(1).split("|"))
HOUSE_DIRS = (".keepfold/", "events/", ".git/", "sessions/", "journal/")
HOUSE_FILES = ("Today.md", "log.md", ".gitignore")
CLAIM_PAGES = {f"me/{p}.md" for p in claims.PAGES}
PROPS = re.compile(r"^keepfold_(status|next):.*\r?\n", re.M)


def housekeeping(rel: str) -> bool:
    return rel.startswith(HOUSE_DIRS) or rel in HOUSE_FILES


def tree(root) -> dict:
    """Every file outside housekeeping and the about-me pages, minus the tool-owned props."""
    return {rel: PROPS.sub("", p.read_bytes().decode("utf-8", "replace"))
            for p in root.rglob("*") if p.is_file()
            and not housekeeping(rel := p.relative_to(root).as_posix()) and rel not in CLAIM_PAGES}


def fold(root) -> tuple:
    """The live write events and the live about-me lines."""
    v = Vault(root)
    evs = list(EventLog(v).iter_events())
    return (sorted(e["id"] for e in live(evs) if receipts.writes(e)),
            sorted((r["page"], r["text"]) for r in claims.rows(v) if r["status"] == "live"))


def everything(root) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and p.relative_to(root).parts[0] not in (".git", ".keepfold")}


def recorder(monkeypatch):
    """(paths, events): what the vault writes from now on."""
    paths, evs = [], []
    w, rm, ap = Vault._atomic_write, Vault.remove, EventLog.append

    def rel(self, path):
        try:
            paths.append(Path(path).resolve().relative_to(self.root).as_posix())
        except ValueError:
            pass  # outside the vault (an export folder)

    def write(self, path, text, expect=None):
        rel(self, path)
        return w(self, path, text, expect)

    def remove(self, path):
        rel(self, path)
        return rm(self, path)

    def append(self, **kw):
        e = ap(self, **kw)
        evs.append(e)
        return e

    monkeypatch.setattr(Vault, "_atomic_write", write)
    monkeypatch.setattr(Vault, "remove", remove)
    monkeypatch.setattr(EventLog, "append", append)
    return paths, evs


def check(root, act, monkeypatch, *, write=True):
    """Run `act` and prove G20 on its writes (module docstring). `write=False`: a path that
    only keeps house; it must not write anything else. Returns the receipt."""
    t0, f0 = tree(root), fold(root)
    with monkeypatch.context() as m:
        paths, evs = recorder(m)
        act()
    wrote = [e["id"] for e in evs if receipts.writes(e)]
    after = tree(root)

    def changed(p):  # a write that changed only the tool-owned props keeps house too
        return p in CLAIM_PAGES or after.get(p) != t0.get(p)
    files = {p for p in paths if not housekeeping(p) and changed(p)}
    if not write:
        assert not wrote and not files, (wrote, files)
        return None
    assert wrote, "the path wrote nothing, so this case proves nothing"
    v = Vault(root)
    since = min(parse_ts(e["ts"]) for e in evs)
    rs = [r for r in receipts.fold(v, since) if set(r["events"]) & set(wrote)]
    assert len(rs) == 1, rs
    (r,) = rs
    assert set(wrote) <= set(r["events"]) and not r["undone"]
    assert files <= set(r["pages"]), f"silent writes: {files - set(r['pages'])}"
    n = undo.undo_receipt(v, r["events"])
    assert n["undone"] and not n["kept"], n
    assert tree(root) == t0
    assert fold(root) == f0
    assert next(x for x in receipts.fold(Vault(root), since) if x["id"] == r["id"])["undone"]
    before = everything(root)
    assert undo.undo_receipt(Vault(root), r["events"]) == {}
    assert everything(root) == before  # a second Undo: no page, no event
    return r


# ---- MCP tools ----------------------------------------------------------------------------

ASK = ("keepfold_ask", {"concept": "two-pointers", "item_type": "recall",
                        "question": "Which option?", "answer_key": "B"})
GRADE = ("keepfold_grade", {"item_id": None, "learner_answer": "B", "verdict": "correct"})
START = ("keepfold_start", {"mode": "learn", "model": "test-model"})
MCP = {  # tool -> (its calls, prerequisites first; does it write?)
    "keepfold_prime": ([("keepfold_prime", {"prompt": "help me with two pointers"})], False),
    # its one event is an `access` audit of what it read: no receipt, never undone
    "keepfold_as_me": ([("keepfold_as_me", {"task": "Cover letter", "audience": "recruiter"})],
                       False),
    "keepfold_reflect": ([("keepfold_reflect", {"action": "lint"})], False),
    "keepfold_start": ([START], False),
    "keepfold_ask": ([START, ASK], True),
    "keepfold_grade": ([START, ASK, GRADE], True),
    "keepfold_log": ([("keepfold_log", {"kind": "taught",
                                        "payload": {"concept": "two-pointers"}})], True),
    "keepfold_patch": ([("keepfold_patch", {"id": "me/profile", "op": "append_to_section",
                                            "target": "Brief", "text": "- Likes Python."})],
                       True),
    "keepfold_add": ([("keepfold_add", {"kind": "resource", "title": "Two pointer notes"})],
                     True),
    "keepfold_write": ([("keepfold_write", {"op": "create", "kind": "problem",
                                            "title": "Container With Most Water"})], True),
    "keepfold_end": ([START, ASK, GRADE, ("keepfold_end", {"summary": "Done."})], True),
}


def call_all(root, calls):
    async def main():
        out = []
        async with Client(build_server(Vault(root))) as c:
            for name, args in calls:
                if args.get("item_id", 0) is None:
                    args = {**args, "item_id": out[-1]["item_id"]}
                r = await c.call_tool(name, args)
                assert not r.is_error and "error" not in r.structured_content, r.content
                out.append(r.structured_content)
        return out
    return anyio.run(main)


@pytest.mark.gate("G20")
@pytest.mark.parametrize("tool", WRITE_TOOLS)
def test_g20_mcp_write_tool(root, tool, monkeypatch):
    calls, writes = MCP[tool]
    r = check(root, lambda: call_all(root, calls), monkeypatch, write=writes)
    if r is not None:
        assert r["client"] not in ("Keepfold app", "Keepfold CLI") and r["toast"] == any(
            n in ("keepfold_patch", "keepfold_add", "keepfold_write") for n, _ in calls)


def test_a_guess_reads_ask_and_its_undo_sends_it_to_not_me(root):
    call_all(root, MCP["keepfold_patch"][0])
    (r,) = receipts.fold(Vault(root), datetime.now(UTC) - timedelta(minutes=5))
    assert r["text"] == f"{r['client']} saved 1 line to your profile."
    assert r["lines"] == ["Likes Python. (ask)"] and r["pages"] == ["me/profile.md"]
    assert undo.undo_receipt(Vault(root), r["events"]) == {"undone": 1}
    text = (root / "me" / "profile.md").read_text(encoding="utf-8")
    assert "## Not me" in text and "Likes Python" in text.split("## Not me")[1]


def test_an_added_page_edited_since_is_kept(root):
    call_all(root, MCP["keepfold_add"][0])
    (r,) = receipts.fold(Vault(root), datetime.now(UTC) - timedelta(minutes=5))
    page = root / r["pages"][0]
    page.write_bytes(page.read_bytes() + b"\nMy own line.\n")  # the owner's edit, a second on
    t = page.stat().st_mtime + 5
    os.utime(page, (t, t))
    assert undo.undo_receipt(Vault(root), r["events"]) == {"kept": 1}
    assert page.is_file() and b"My own line." in page.read_bytes()


# ---- the hook's //tags --------------------------------------------------------------------

PROFILE_LINE = "- Studies at Quuxford Zanzibar College."


@pytest.mark.gate("G20")
@pytest.mark.parametrize("tag", HOOK_TAGS)
def test_g20_hook_tag(root, tag, monkeypatch):
    text = {"pref": "short answers please", "fact": "I live in Kochi",
            "forget": "Quuxford Zanzibar College"}[tag]
    if tag == "forget":  # one strong match to retire
        p = root / "me" / "profile.md"
        p.write_bytes(p.read_bytes() + f"{PROFILE_LINE}\n".encode())

    def act():
        saved, refused = prime_hook._tags(root, f"//{tag}: {text}")
        assert saved and not refused, (saved, refused)
    r = check(root, act, monkeypatch)
    assert r["toast"]


# ---- imports ------------------------------------------------------------------------------

EXPORTS = FIXTURES / "exports"


def _zip(tmp_path, name, text):
    z = tmp_path / "export.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr(name, text)
    return z


def _claude(tmp_path):
    conv = {"uuid": "aaaa-bbbb-1", "name": "t", "updated_at": "2026-11-10T10:11:00Z",
            "chat_messages": [{"sender": s, "created_at": f"2026-11-10T10:0{i}:00Z",
                               "content": [{"type": "text", "text": x}]}
                              for i, (s, x) in enumerate([
                                  ("human", "How do heaps keep their order on insert?"),
                                  ("assistant", "They sift up."),
                                  ("human", "And on delete, what happens to the root?")])]}
    f = tmp_path / "conversations.json"
    f.write_text(json.dumps([conv]), encoding="utf-8")
    return f


CHAT_EXPORTS = {
    "claude": _claude,
    "chatgpt": lambda t: _zip(t, "conversations.json",
                              (EXPORTS / "chatgpt_conversations.json").read_text("utf-8")),
    "gemini": lambda t: _zip(t, "Takeout/My Activity/Gemini Apps/MyActivity.json",
                             (EXPORTS / "gemini_MyActivity.json").read_text("utf-8")),
    "perplexity": lambda t: EXPORTS / "perplexity_thread.md",
}
# sources.run writes their pages with no event, so no receipt can cover them yet: they need an
# import event (and a skip of voided ones on the next run) in keepfold.sources, outside RCPT's
# files; google-activity goes through the browse import, whose Undo is not built either
NOT_YET = {k for k, v in importers.SOURCES.items() if v != "chats"}
IMPORT_CASES = [k if k not in NOT_YET else pytest.param(k, marks=pytest.mark.xfail(
    run=False, reason="no import event to put on a receipt (keepfold.sources)"))
    for k in sorted(importers.SOURCES)]


@pytest.mark.gate("G20")
@pytest.mark.parametrize("source", IMPORT_CASES)
def test_g20_import(root, source, tmp_path, monkeypatch):
    src = CHAT_EXPORTS[source](tmp_path)

    def act():
        chat_exports.import_export(src, source)
        assert chat_import.run(Vault(root)).get("saved")
    r = check(root, act, monkeypatch)
    assert not r["toast"] and r["text"].endswith(("chat.", "chats."))
    # KEEP: an undone chat is never imported again
    before = everything(root)
    chat_import.run(Vault(root))
    assert everything(root) == before


# ---- the Night shift ----------------------------------------------------------------------

def _night_file(request, monkeypatch):
    r = request.getfixturevalue("chats")
    return check(r, lambda: file_run(r), monkeypatch)


def _night_extract(request, monkeypatch):
    r = request.getfixturevalue("root")
    chat(r, "c1", "I moved to Pune last month. Any good cafes near the station?")
    return check(r, lambda: extract.run(Vault(r)), monkeypatch)


def _night_lint(request, monkeypatch):
    r = request.getfixturevalue("root")  # R16: keeps house only (ledger rows), writes no event
    return check(r, lambda: night_lint.run(SimpleNamespace(root=r), 0.0), monkeypatch,
                 write=False)


def _night_edges(request, monkeypatch):
    r = request.getfixturevalue("root")  # R60 G4: logs edges events, which no receipt covers
    return check(r, lambda: edge_history.run(SimpleNamespace(root=r), time.monotonic() + 60),
                 monkeypatch, write=False)


def _night_nli(request, monkeypatch):
    r = request.getfixturevalue("root")  # R61: logs a disagreement flag, which no receipt covers
    for i, w in (("nli-a", "works"), ("nli-b", "does not work")):
        (r / "notes").mkdir(exist_ok=True)
        (r / "notes" / f"{i}.md").write_text(
            f'---\nid: "{i}"\ntitle: "{i}"\n---\nPriya {w} at Acme Corp in Berlin.\n',
            encoding="utf-8", newline="\n")
    from keepfold.night import nli
    return check(r, lambda: nli.run(SimpleNamespace(root=r), time.monotonic() + 60), monkeypatch,
                 write=False)


def _night_brain(request, monkeypatch):
    r = request.getfixturevalue("root")  # R58 T6: keeps the brain's view cache only
    from keepfold import brainmap
    return check(r, lambda: brainmap.refresh(r, time.monotonic() + 60), monkeypatch, write=False)


def _night_ann(request, monkeypatch):
    r = request.getfixturevalue("root")  # R58 T4u: rebuilds the add-on's index files only
    from keepfold import ann_usearch
    return check(r, lambda: ann_usearch.night(SimpleNamespace(root=r), time.monotonic() + 60),
                 monkeypatch, write=False)


NIGHT = {"file": _night_file, "extract": _night_extract, "lint": _night_lint,
         "edges": _night_edges, "brain": _night_brain, "ann": _night_ann, "nli": _night_nli}


@pytest.mark.gate("G20")
@pytest.mark.parametrize("name", sorted(passes._passes))
def test_g20_night_pass(name, request, monkeypatch):
    r = NIGHT[name](request, monkeypatch)
    if name in ("lint", "edges", "brain", "ann", "nli"):
        assert r is None  # no receipt: the pass changes no page; lint logs no event, and the
        # events of edges and nli are bookkeeping (receipts.writes skips them); brain and ann
        # keep caches under .keepfold only
        return
    assert r["night"] and not r["toast"] and r["client"] == "Night shift"


# ---- the registries -----------------------------------------------------------------------

@pytest.mark.gate("G20")
def test_every_registry_entry_has_a_case():
    """A write path added to a registry without a case here fails."""
    assert WRITE_TOOLS and set(MCP) == set(WRITE_TOOLS)
    assert set(HOOK_TAGS) == {"pref", "fact", "forget"}
    assert set(CHAT_EXPORTS) | NOT_YET == set(importers.SOURCES)
    assert not set(CHAT_EXPORTS) & NOT_YET
    assert set(NIGHT) == set(passes._passes)


# ---- the fold ------------------------------------------------------------------------------

def _ev(i, ts, session, kind="log", payload=None):
    return {"id": f"01KB{i:022d}", "ts": ts, "day": ts[:10], "session": session, "kind": kind,
            "source": "tutor", "payload": payload or {"kind": "touch", "concept": "x"}}


def test_receipts_group_by_client_within_a_minute(root):
    a, b = "s_" + "A" * 26, "s_" + "B" * 26
    evs = [_ev(1, "2026-12-03T10:00:00Z", a, "open", {"client": "Claude Code"}),
           _ev(2, "2026-12-03T10:00:00Z", b, "open", {"client": "Cursor"}),
           _ev(3, "2026-12-03T10:00:10Z", a), _ev(4, "2026-12-03T10:00:50Z", a),
           _ev(5, "2026-12-03T10:00:20Z", b), _ev(6, "2026-12-03T10:01:15Z", a),
           _ev(7, "2026-12-03T10:00:30Z", a, "close", {})]
    rs = receipts.fold(Vault(root), datetime(2026, 12, 3, tzinfo=UTC), evs)
    got = [(r["client"], r["events"], r["text"], r["toast"]) for r in rs]
    assert got == [("Claude Code", [evs[5]["id"]], "Claude Code saved 1 record.", False),
                   ("Cursor", [evs[4]["id"]], "Cursor saved 1 record.", False),
                   ("Claude Code", [evs[2]["id"], evs[3]["id"]],
                    "Claude Code saved 2 records.", False)]
    later = receipts.fold(Vault(root), datetime(2026, 12, 3, 10, 1, tzinfo=UTC), evs)
    assert [r["events"] for r in later] == [[evs[5]["id"]]]


def test_a_private_page_is_counted_never_named(root):
    (root / "resources").mkdir(exist_ok=True)
    (root / "resources" / "diary-x.md").write_bytes(
        b"---\ntitle: \"SECRET-TITLE-7\"\nkind: resource\nprivate: true\n---\n# x\n")
    s = "s_" + "A" * 26
    evs = [_ev(1, "2026-12-03T10:00:00Z", s, "open", {"client": "Claude Code"}),
           _ev(2, "2026-12-03T10:00:01Z", s, "change", {"note": "added", "change": {
               "tool": "add", "id": "diary-x", "kind": "resource", "op": "create"}})]
    (r,) = receipts.fold(Vault(root), datetime(2026, 12, 3, tzinfo=UTC), evs)
    assert r["text"] == "Claude Code saved 1 page." and r["lines"] == [] and r["toast"]
    assert "SECRET-TITLE-7" not in json.dumps(r)


# ---- the routes ---------------------------------------------------------------------------

def test_the_routes_list_and_undo_a_receipt(root):
    call_all(root, MCP["keepfold_add"][0])
    app = server.App(root)
    since = (datetime.now(UTC) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    d = app.receipts({"since": [since]})
    (r,) = d["receipts"]
    assert d["undo_for"] == 3600 and app.receipts()["receipts"] == [r]  # today's, by default
    for bad in ({}, {"events": "x"}, {"events": ["../x"]}, {"events": ["0" * 26]}):
        with pytest.raises(ValueError):
            app.receipts_undo(bad)
    with pytest.raises(ValueError):
        app.receipts({"since": ["yesterday"]})
    assert app.receipts_undo({"events": r["events"]}) == {"ok": True, "undone": 1, "kept": 0}
    assert not (root / r["pages"][0]).exists()
    assert app.receipts_undo({"events": r["events"]}) == {"ok": True, "undone": 0, "kept": 0}


def test_the_poll_does_not_refold_an_unchanged_log(root, monkeypatch):
    call_all(root, MCP["keepfold_add"][0])
    app, folds = server.App(root), []
    real = receipts.fold
    monkeypatch.setattr(receipts, "fold", lambda *a, **k: folds.append(1) or real(*a, **k))
    since = (datetime.now(UTC) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    first = app.receipts({"since": [since]})["receipts"]
    assert app.receipts({"since": [since]})["receipts"] == first and len(folds) == 1
    app.receipts_undo({"events": first[0]["events"]})  # a new event: the next poll folds again
    assert app.receipts({"since": [since]})["receipts"][0]["undone"] and len(folds) == 2


# ---- the app page ---------------------------------------------------------------------------

PAGE = HARNESS[:HARNESS.index("const out = {};")] + r"""
const out = { errors };
const R = DATA.receipt;
(async () => {
  try {
    DATA.routes['/api/receipts'] = { receipts: [R], undo_for: 3600 };
    vm.runInThisContext(fs.readFileSync(appPath, 'utf8'), { filename: appPath });
    await tick();
    out.atOpen = $('toast-msg').textContent;  // saved before the page opened: no toast
    const fresh = { ...R, id: 'R2', text: 'Cursor saved 1 page.', events: ['01KB0000000000000000000009'] };
    DATA.routes['/api/receipts'] = { receipts: [fresh, R], undo_for: 3600 };
    for (const fn of [...(docL.visibilitychange || [])]) fn();
    await tick();
    out.toast = $('toast-msg').textContent;
    DATA.routes['/api/receipts/undo'] = { ok: true, undone: 2, kept: 1 };
    body.querySelectorAll('button').find((b) => b.textContent === 'Undo').fire('click');  // the toast's
    await tick();
    out.undone = $('toast-msg').textContent;
    nav.querySelectorAll('button').find((b) => b.dataset.s === 'tonight').fire('click');
    await tick();
    const row = $('tonight').querySelectorAll('.brow').find((r) => r.querySelector('.ttl').textContent === R.text);
    out.row = [row.querySelector('.val').textContent, row.querySelector('.sub').textContent];
    row.querySelectorAll('button').find((b) => b.textContent === 'Undo').fire('click');
    await tick();
    out.posted = fetched.filter((f) => f.method === 'POST').map((f) => [f.path, f.body]);
  } catch (e) { errors.push(String(e && e.stack || e)); }
  out.sinks = sinks;
  process.stdout.write(JSON.stringify(out) + '\n', () => process.exit(0));
})();
"""  # noqa: E501  (JavaScript)


def test_the_page_toasts_a_new_receipt_and_tonight_lists_them_with_undo(root_committed,
                                                                        tmp_path, monkeypatch):
    """A receipt saved after the page opened gets the toast with Undo; Tonight's Saves board
    lists the day's receipts, a hostile line as plain text, each with Undo posting its events."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    routes = _sweep_routes(root_committed, monkeypatch)
    routes["/api/tonight"] = server.App(root_committed).tonight()
    hostile = '<img src=x onerror=alert(1)>Likes tea'
    receipt = {"id": "R1", "client": "Claude Code", "time": "10:00", "ts": "2026-12-03T04:30:00Z",
               "night": False, "toast": True, "undone": False, "pages": ["me/profile.md"],
               "text": "Claude Code saved 2 lines to your profile.", "lines": [hostile, "Kochi"],
               "events": ["01KB0000000000000000000001", "01KB0000000000000000000002"]}
    out = _run(node, tmp_path, "receipts", PAGE, {"routes": routes, "stream": [],
                                                  "receipt": receipt})
    assert out["errors"] == [] and out["sinks"] == [], out["errors"]
    assert out["atOpen"] == "" and out["toast"] == "Cursor saved 1 page."
    assert out["undone"] == "Undone. 1 change made since was kept."
    assert out["row"] == ["10:00", f"{hostile} · Kochi"]
    assert out["posted"] == [["/api/receipts/undo", {"events": ["01KB0000000000000000000009"]}],
                             ["/api/receipts/undo", {"events": receipt["events"]}]]
