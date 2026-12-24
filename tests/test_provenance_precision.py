"""Keepfold never serves an AI-origin line as the user's own ([you]), across every
memory-import adapter, through the tools an AI app calls (prime, recall, find, read, context).
The converse guard keeps a line the user confirmed as [you]. A read-your-writes check: a page
written through a tool is served by the first recall after the write returns."""

import re
import statistics
import time
from pathlib import Path

import pytest
from conftest import FakeEmbed, pipeline_patch, run

from keepfold import claims, memwrite, origin, semantic
from keepfold.browse import privacy
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
FIX = Path(__file__).parent / "fixtures" / "memimport"
# the adapter's main fixture, as the other test_mem_<adapter> files read it
CASES = {
    "basicmem": "folder",
    "cogx": "archive",
    "langmem": "store_items.jsonl",
    "letta": "sample.af",
    "mem0": "oss_list.json",
    "memobase": "users.jsonl",
    "memos": "graph_dump.json",
    "mempalace": "chroma_palace",
    "paste": "bullets.txt",
    "redis": "memories.jsonl",
    "supermemory": "dump",
    "zep": "dump",
}
# an adapter whose fixture lands nothing a tool can serve (all of it held for Review or private)
NOTHING_SERVABLE = {"memobase"}  # its profile lines are inferences: held for Review, none served
NOT_YOU = {origin.AI, origin.CHAT, origin.WEB}
BOOKKEEPING = ("journal/", "sessions/", "log.md", "Today.md")


def test_every_adapter_has_a_case():
    from keepfold import memrec

    assert set(CASES) == set(memrec.ADAPTERS)


def _lines(*outs, skip=()) -> list[str]:
    """Every line a tool served, from its text, context, passage and read body. `skip`: page
    ids whose hits are left out (a page carries one origin tag for all its lines)."""
    got = []
    for o in outs:
        o = {**o, "hits": [h for h in o.get("hits") or () if h.get("id") not in skip]}
        for k in ("text", "context", "passage"):
            for ln in str(o.get(k) or "").splitlines():  # a find snippet joins its hit line
                if ln.startswith("  ") and got:
                    got[-1] += ln
                else:
                    got.append(ln)
        for h in o["hits"]:
            got += str(h.get("passage") or "").splitlines()
    return got


def _snapshot(root) -> tuple[set[Path], str]:
    files = {p for p in root.rglob("*.md") if ".keepfold" not in p.parts}
    return files, " ".join(p.read_text("utf-8").lower() for p in files)


def _token(text: str, taken: str) -> str | None:
    """The longest word of `text` the vault did not hold before the import."""
    words = sorted(set(re.findall(r"[a-z]{5,}", text.lower())), key=len, reverse=True)
    return next((w for w in words if w not in taken), None)


def _landed(root, before: set[Path], taken: str):
    """(page ids, claim rows, query tokens) the import added and a tool may serve."""
    pages = {}
    for p in sorted({p for p in root.rglob("*.md") if ".keepfold" not in p.parts} - before):
        rel = p.relative_to(root).as_posix()
        text = p.read_text("utf-8")
        if rel.startswith(BOOKKEEPING) or rel.startswith("me/") or "private: true" in text:
            continue
        m = re.search(
            r'^id: "?([^"\r\n]+)', text, re.MULTILINE
        )  # a page's id is not always its stem
        pages[m.group(1) if m else p.stem] = text
    v = Vault(root)
    rows = [r for r in claims.tiers(v, EventLog(v).iter_events()) if origin.claim(r) == origin.AI]
    toks = [t for t in (_token(r["text"], taken) for r in rows[:1]) if t]
    toks += [t for t in (_token(t, taken) for t in list(pages.values())[:1]) if t]
    return pages, rows, toks


@pytest.mark.parametrize("adapter", CASES)
def test_no_ai_line_is_served_as_you(adapter, root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    before, taken = _snapshot(root)
    memwrite.run(
        Vault(root), adapter, FIX / adapter / CASES[adapter], yes=True, settings=privacy.Settings()
    )
    pages, rows, toks = _landed(root, before, taken)
    if adapter in NOTHING_SERVABLE:
        assert not pages and not rows
        return
    assert pages or rows, f"{adapter} landed nothing servable: list it in NOTHING_SERVABLE"
    served: list[dict] = []
    reads: dict[str, dict] = {}

    async def body(call):
        for t in toks:
            for tool, arg in (
                ("keepfold_find", {"query": t}),
                ("keepfold_recall", {"query": t}),
                ("keepfold_prime", {"prompt": f"tell me about {t}"}),
                ("keepfold_context", {"scope": "all", "topic": t}),
            ):
                served.append(await call(tool, arg))
        for i in list(pages)[:6]:
            reads[i] = await call("keepfold_read", {"id": i})
        for pg in {r["page"] for r in rows}:
            reads[pg] = await call("keepfold_read", {"id": pg})
            served.append(reads[pg])

    run(root, body)
    for i in reads.keys() & pages.keys():  # a page the import wrote: AI, chat or web, never you
        assert reads[i]["origin"] in NOT_YOU, (adapter, i, reads[i]["origin"])
        for h in (h for o in served for h in o.get("hits") or () if h.get("id") == i):
            assert h["origin"] in NOT_YOU, (adapter, i)
        assert not [ln for ln in _lines(*served) if f"[[{i}]]" in ln and "[you]" in ln.lower()]
    tokens = {t for t in toks[:1] if rows}  # a claim line: tagged [AI] or (ask), or it is [you]
    seen = 0
    for ln in (
        ln
        for ln in _lines(*served, skip=pages)
        if not any(ln.startswith(f"- [[{i}]]") for i in pages)
    ):
        if not ln.startswith("## Topic:") and any(t in ln.lower() for t in tokens):  # not the echo
            seen += 1
            tagged = NOT_YOU.intersection(re.findall(r"\[(\w+)\]", ln))
            assert tagged or ln.rstrip().endswith("(ask)"), (adapter, ln)
    assert seen or not rows  # the claim was served at least once (read of its me/ page)


def test_a_line_the_user_confirmed_still_serves_as_you(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    seen = {}

    async def body(call):
        p = {"id": "me/profile", "op": "append_to_section", "target": "Brief"}
        pipeline_patch(root, **p, text="- Zorbquat guessed by the agent")  # not an MCP card
        await call(
            "keepfold_patch",
            {**p, "text": "- Quibblewick said by the user", "user_confirmed": True},
        )
        seen["read"] = await call("keepfold_read", {"id": "profile"})
        seen["prime"] = await call("keepfold_prime", {"prompt": "zorbquat quibblewick"})

    run(root, body)
    got = _lines(*seen.values())
    mine = [ln for ln in got if "quibblewick" in ln.lower()]
    theirs = [ln for ln in got if "zorbquat" in ln.lower()]
    assert mine and theirs
    assert all("[AI]" not in ln and not ln.rstrip().endswith("(ask)") for ln in mine), mine
    assert all("[AI]" in ln or ln.rstrip().endswith("(ask)") for ln in theirs), theirs


def _read_your_writes(root, n=20) -> list[float]:
    ms: list[float] = []

    async def body(call):
        for i in range(n):
            tok = f"rywmark{i:02d}zq"
            t0 = time.perf_counter()
            out = await call(
                "keepfold_add",
                {"kind": "note", "title": f"Ryw page {tok}", "fields": {"summary": f"about {tok}"}},
            )
            got = await call("keepfold_recall", {"query": tok})
            ms.append((time.perf_counter() - t0) * 1000)
            assert out["id"] in [h["id"] for h in got["hits"]], (i, got)  # first call, no lag

    run(root, body)
    return ms


def test_a_written_page_is_served_by_the_first_recall(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    assert len(_read_your_writes(root)) == 20


@pytest.mark.perf
def test_read_your_writes_p95_under_budget(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    ms = _read_your_writes(root)
    p95 = statistics.quantiles(ms, n=20)[-1]
    print(f"S11 write-to-served p95 {p95:.0f} ms (median {statistics.median(ms):.0f})")
    assert p95 < 1500
