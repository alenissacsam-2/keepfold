"""Perf: the needs scan (needs.standing) keeps each page's rows, so one changed page costs one
page, and a big vault's cold scan runs in a thread instead of inside a recall. Made-up text only."""

import threading
import time

import pytest
from conftest import FakeEmbed, note
from test_cascade_perf import PAGES, RECALL_BOUND_S, corpus

from keepfold import cascade, needs, semantic
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = [pytest.mark.slow, pytest.mark.perf, pytest.mark.usefixtures("home")]
ASK = "Can you suggest a hotel for me?"
LATEX = "I am allergic to latex."
CHANGED_BOUND_S = 0.2


def test_a_big_vaults_needs_scan_runs_in_the_background_and_a_change_costs_one_page(
    root, monkeypatch
):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    for i, n in corpus(PAGES, False).items():
        note(root, f"resources/{i}.md", f"title: {n['title']}\nkind: resource\n", n["body"])
    note(
        root,
        "resources/chat-latex.md",
        "title: Latex\nkind: resource\n",
        "# Latex\n\nTimeline: · Source: Claude · Date: 2026-03-01 · My turns only\n\n"
        f"### 2026-03-01 10:00\n**Me:** {LATEX}\n",
    )
    go, real, rescanned = threading.Event(), needs._page_rows, []

    def held(id, *a):
        rescanned.append(id)
        go.wait(60)
        return real(id, *a)

    monkeypatch.setattr(needs, "_page_rows", held)
    # the chat fold is not under test and its thread would take the GIL from the recall: no-op
    monkeypatch.setattr(cascade, "chat_pages", lambda pages, stop=None: {})
    k = Keepfold(Vault(root))

    def recall() -> dict:
        return k._call("keepfold_recall", k.keepfold_recall, {"query": ASK})

    k._call("keepfold_recall", k.keepfold_recall, {"query": "hotel check in"})  # warm the index
    took = time.perf_counter()
    r = recall()
    took = time.perf_counter() - took
    assert took < RECALL_BOUND_S, f"{took:.2f}s"  # (b) the cold scan is held: the recall is not
    assert "needs" not in r
    cf = k.index.__dict__["_needs_flags"]
    assert cf._thread.is_alive()
    go.set()
    cf._thread.join(120)  # (c) it lands, and a later recall shows the need
    assert LATEX in recall()["needs"]
    assert len(rescanned) >= PAGES
    # (a) one page changes: the next scan reads that page only, and quickly
    rescanned.clear()
    note(
        root,
        "resources/chat-latex.md",
        "title: Latex\nkind: resource\n",
        "# Latex\n\nTimeline: · Source: Claude · Date: 2026-03-01 · My turns only\n\n"
        "### 2026-03-02 10:00\n**Me:** I am vegan.\n",
    )
    k.index.refresh()
    took = time.perf_counter()
    needs.standing(k.index, "2026-12-15")
    cf._thread.join(60)
    took = time.perf_counter() - took
    assert rescanned == ["chat-latex"] and took < CHANGED_BOUND_S, f"{took:.2f}s {rescanned}"
    assert [g[2] for g in needs.standing(k.index, "2026-12-15")] == ["I am vegan."]
    assert cascade.CHAT_SYNC_MAX < PAGES
    k.index._store.release()
