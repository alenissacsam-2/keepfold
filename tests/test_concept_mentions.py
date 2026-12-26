"""A bare mention of an unknown concept name (a chat the safety net read, a problem's concepts)
waits as a Review card when no embedder can judge it, instead of becoming a stub page (B47).
Near-duplicates still link, an embedder or a taught log still makes the page, and Create makes
it as a taught log would. vault_mini, a fake embedder, no model."""

import pytest
from conftest import events, run
from test_app import app as app
from test_app import call
from test_app import vault as vault
from test_safety_net import Embed, Runner, chat, go

from keepfold import planner, semantic
from keepfold import safety_net as sn
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.index import Index
from keepfold.night import proposals
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def cards(root):
    v = Vault(root)
    return [
        p for p in proposals.pending(v, EventLog(v).iter_events()) if p["type"] == "concept_name"
    ]


def known(root):
    return {i for i, e in Catalog.load(Vault(root)).entries.items() if e.kind == "concept"}


def test_a_chats_unknown_name_with_no_embedder_waits_as_a_card_not_a_page(root):
    chat(root, "c1", "What is heap sort and why is it in place?")
    out = go(root, Runner({"concepts": ["Heap sort"]}))
    assert out["held"] == 1 and "new" not in out and "taught" not in out
    assert "heap-sort" not in known(root)
    [card] = cards(root)
    assert (card["title"], card["sources"], card["producer"]) == (
        "Heap sort",
        ["c1"],
        proposals.CONCEPT_PRODUCER,
    )
    assert [e for e in events(root) if e["kind"] == "taught"] == []  # the mention is no teaching
    chat(root, "c2", "heap sort again, the in-place part")
    go(root, Runner({"concepts": ["Heap sort"]}))
    assert len(cards(root)) == 1  # the same name is one card, however often it is mentioned


def test_a_dry_run_counts_the_held_name_and_writes_nothing(root):
    chat(root, "c1", "What is heap sort?")
    out = go(root, Runner({"concepts": ["Heap sort"]}), dry_run=True)
    assert out["held"] == 1 and cards(root) == []


def test_a_near_duplicate_of_a_concept_links_to_it_with_no_card(root):
    chat(root, "c1", "Explain the two pointer trick")
    before = known(root)
    go(root, Runner({"concepts": ["Two pointer"]}))
    assert known(root) == before and cards(root) == []
    assert [e["object"] for e in events(root) if e["kind"] == "taught"] == ["concept:two-pointers"]


def test_an_embedder_in_memory_judges_the_name_and_the_page_is_made(root):
    chat(root, "c1", "What is heap sort and why is it in place?")
    out = go(root, Runner({"concepts": ["Heap sort"]}), Embed())
    assert out["new_ids"] == ["heap-sort"] and cards(root) == []


def test_a_taught_log_of_an_unknown_name_still_makes_the_page(root):
    async def body(call):
        await call("keepfold_log", {"kind": "taught", "payload": {"concept": "Heap sort"}})

    run(root, body)
    assert "heap-sort" in known(root) and cards(root) == []


def _problem(root, concepts):
    async def body(call):
        await call(
            "keepfold_log",
            {
                "kind": "problem_status",
                "payload": {"problem": "Sort Colors", "status": "attempted", "concepts": concepts},
            },
        )

    run(root, body)


def test_a_problems_unknown_concept_waits_as_a_card_and_its_known_one_links(root):
    _problem(root, ["Two pointers", "Dutch flag"])
    assert list(Vault(root).read("problem", "sort-colors").fields["concepts"]) == [
        "[[two-pointers]]"
    ]
    assert "dutch-flag" not in known(root)
    [card] = cards(root)
    assert card["title"] == "Dutch flag" and "a problem's concepts" in card["why"]


def test_a_problems_unknown_concept_is_made_when_an_embedder_is_in_memory(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", Embed())
    _problem(root, ["Dutch flag"])
    assert "dutch-flag" in known(root) and cards(root) == []


def _click(app, body):
    return call(app, "POST", "/api/review/night", body)


def _hold(root, name):
    v = Vault(root)
    cat = Catalog.load(v)
    sn.Linker(v, cat, Index(v, cat, save=False), planner.hidden(v, cat)).hold(
        name, "a test", ["c1"]
    )
    return cards(root)[0]["pid"]


def test_create_makes_the_concept_and_a_decide_click_Undo_can_take_back(app, vault):
    pid = _hold(vault, "Dutch flag")
    assert _click(app, {"pid": pid, "answer": "create"})[0] == 200
    assert "dutch-flag" in known(vault) and cards(vault) == []
    changes = [e["payload"]["change"] for e in events(vault) if e["kind"] == "change"]
    assert {c["tool"] for c in changes} >= {"add", "decide"}
    assert next(c for c in changes if c["tool"] == "decide")["target"] == "dutch-flag"
    assert next(c for c in changes if c["tool"] == "add")["pid"] == pid


def test_not_now_makes_nothing_and_the_name_never_comes_back(app, vault):
    pid = _hold(vault, "Dutch flag")
    assert _click(app, {"pid": pid, "answer": "dismiss"})[0] == 200
    assert "dutch-flag" not in known(vault) and cards(vault) == []
    _hold_again = proposals.make_concept(Vault(vault), "Dutch flag", "a test")
    assert _hold_again is None
