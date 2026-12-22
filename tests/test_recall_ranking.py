"""W2-4: hub and overdue weights, near-copy collapse, the date and status on recall rows, and the
server-written `retrieval` and `cited` rows of the local research log (never events)."""

import shutil
from pathlib import Path

import pytest
from conftest import FakeEmbed, note, run
from test_semantic import CARS, FIXTURE

from keepfold import logwriter, retrieval, semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.mcp_server import Keepfold
from keepfold.tools.read import copies
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")

BODY = CARS.format(t="Car plan", tl="", z="")


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    return r


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())


def idx_of(root):
    v = Vault(root)
    return Index(v, Catalog.load(v))


def fold(root, kind):
    """The research rows of one kind."""
    return [r for r in retrieval.research_rows(Vault(root)) if r["kind"] == kind]


def event_files(root):
    return list(Path(root, "events").rglob("*.jsonl"))


# ---- weights ---------------------------------------------------------------------------


def test_a_topic_hub_weighs_less_than_a_page_with_the_same_text(root):
    note(root, "notes/hub.md", "title: Cars\ntags: [topic]\n", BODY)
    note(root, "notes/plain.md", "title: Cars\n", BODY)
    idx = idx_of(root)
    sc = {h["id"]: h["score"] for h in semantic.recall(idx, "vehicle", FakeEmbed(), hops=0)}
    assert sc["hub"] == pytest.approx(sc["plain"] * semantic.HUB_WEIGHT)
    assert semantic._factors(idx, "hub", False, None) == {"hub": semantic.HUB_WEIGHT}
    assert semantic._factors(idx, "plain", False, None) == {}


@pytest.mark.parametrize(
    ("status", "review_on", "factors"),
    [
        ("proposed", "2026-11-01", {"overdue": 0.8}),
        ("proposed", "2026-12-30", {}),  # review not yet due
        ("proposed", "", {}),
        ("accepted", "2026-11-01", {}),  # only a decision nobody confirmed
    ],
)
def test_a_proposed_decision_past_its_review_day_weighs_0_8(
    root, monkeypatch, status, review_on, factors
):
    monkeypatch.setattr(semantic, "_today", lambda: "2026-12-22")
    front = f"title: Car plan\nstatus: {status}\n" + (
        f"review_on: {review_on}\n" if review_on else ""
    )
    note(root, "decisions/car-plan.md", front, BODY)
    assert semantic._factors(idx_of(root), "car-plan", False, None) == factors


# ---- near copies -----------------------------------------------------------------------


def hit(i):
    return {"id": i, "title": i.title(), "summary": ""}


def pages(**bodies):
    return {
        i: {"kind": "note", "title": i.title(), "body": b, "fields": {"date": d}}
        for i, (b, d) in bodies.items()
    }


def test_identical_bodies_keep_the_newest_and_count_the_rest():
    notes = pages(a=("same text here", "2026-01-01"), b=("same text here", "2026-03-01"))
    notes |= pages(c=("something else entirely", "2026-02-01"))
    out = copies.collapse([hit("a"), hit("c"), hit("b")], notes)
    assert [h["id"] for h in out] == ["b", "c"] and out[0]["copies"] == 1
    assert copies.note(out[0]) == " (+1 copy)" and copies.note(out[1]) == ""


def test_pages_sharing_80_percent_of_their_words_are_copies_and_others_are_not():
    base = "one two three four five six seven eight nine ten"
    notes = pages(
        a=(base + " eleven", "2026-01-01"),
        b=(base + " twelve", "2026-01-02"),  # 10 of 12 words shared
        c=(
            "one two three four five six seven eight nine ten eleven twelve thirteen "
            "fourteen fifteen sixteen",
            "2026-01-03",
        ),
    )
    notes["a"]["title"] = notes["b"]["title"] = notes["c"]["title"] = "T"
    out = copies.collapse([hit("a"), hit("b"), hit("c")], notes)
    assert [h["id"] for h in out] == ["b", "c"] and out[0]["copies"] == 1


def test_a_me_page_and_a_page_of_another_kind_are_never_copies():
    notes = pages(a=("same", "2026-01-01"), b=("same", "2026-01-02"), c=("same", "2026-01-03"))
    notes["a"]["kind"] = notes["b"]["kind"] = "me"
    notes["c"]["kind"] = "problem"
    assert [h["id"] for h in copies.collapse([hit("a"), hit("b"), hit("c")], notes)] == [
        "a",
        "b",
        "c",
    ]


def test_tag_puts_the_count_in_the_summary():
    notes = pages(a=("same", "2026-01-01"), b=("same", "2026-01-02"))
    (out,) = copies.collapse([hit("a"), hit("b")], notes, tag=True)
    assert out["summary"] == "B (+1 copy)"


def test_recall_shows_a_copy_group_once_with_its_date_and_decision_status(root):
    note(root, "notes/car-old.md", "title: Car plan\ndate: 2026-01-01\n", BODY)
    note(root, "notes/car-new.md", "title: Car plan\ndate: 2026-03-01\n", BODY)
    note(
        root, "decisions/car-call.md", "title: Car call\nstatus: proposed\ndate: 2026-02-02\n", BODY
    )
    out = {}

    async def body(call):
        out["r"] = await call("keepfold_recall", {"query": "vehicle", "hops": 0})

    run(root, body)
    rows = {h["id"]: h for h in out["r"]["hits"]}
    assert "car-new" in rows and "car-old" not in rows
    assert "(+1 copy)" in out["r"]["text"]
    assert rows["car-new"]["date"] == "2026-03-01" and "status" not in rows["car-new"]
    assert rows["car-call"]["status"] == "proposed" and rows["car-call"]["date"] == "2026-02-02"


# ---- retrieval and cited rows ----------------------------------------------------------


def test_each_answer_writes_one_retrieval_row_with_ids_only(root):
    note(root, "notes/engines.md", "title: Engines\n", "# Engines\n\nAutomobile car motor basics.")
    out = {}

    async def body(call):
        out["recall"] = await call("keepfold_recall", {"query": "vehicle secret words"})
        out["find"] = await call("keepfold_find", {"query": "engines"})
        out["ctx"] = await call("keepfold_context", {"topic": "automobile"})
        out["prime"] = await call("keepfold_prime", {"prompt": "tell me about automobile engines"})

    run(root, body)
    got = fold(root, "retrieval")
    assert [g["tool"] for g in got] == [
        "keepfold_recall",
        "keepfold_find",
        "keepfold_context",
        "keepfold_prime",
    ]
    assert got[0]["ids"] == [h["id"] for h in out["recall"]["hits"]]
    assert all(g["rid"] and g["ids"] and len(g["ids"]) <= retrieval.KEEP for g in got)
    assert all(g["client"] and g["ts"] for g in got)
    files = list((root / ".keepfold" / "research").glob("retrieval-*.jsonl"))
    assert len(files) == 1 and "secret" not in files[0].read_text("utf-8")  # no query text
    assert event_files(root) == []  # a read never touches the event log


def test_a_read_cites_a_shown_page_once_and_an_unshown_page_not_at_all(root):
    note(root, "notes/engines.md", "title: Engines\n", "# Engines\n\nAutomobile car motor.")
    note(root, "notes/pasta.md", "title: Pasta\n", "# Pasta\n\nA recipe from the kitchen.")

    async def body(call):
        r = await call("keepfold_recall", {"query": "vehicle", "limit": 1, "hops": 0})
        assert [h["id"] for h in r["hits"]] == ["engines"]
        await call("keepfold_read", {"id": "engines"})
        await call("keepfold_read", {"id": "engines"})  # same answer, page, how: one row
        await call("keepfold_read", {"id": "pasta"})  # never shown

    run(root, body)
    (shown,) = fold(root, "retrieval")
    assert [(c["rid"], c["id"], c["how"]) for c in fold(root, "cited")] == [
        (shown["rid"], "engines", "read")
    ]


def test_a_read_in_another_process_still_cites_the_answer(root):
    note(root, "notes/engines.md", "title: Engines\n", "# Engines\n\nAutomobile car motor.")

    async def ask(call):
        await call("keepfold_recall", {"query": "vehicle", "limit": 1, "hops": 0})

    run(root, ask)
    logwriter.flush()
    retrieval._MEM.clear()  # what this process remembers: another process has only the file
    Keepfold(Vault(root)).keepfold_read("engines")  # a new core, as another process has
    assert [c["id"] for c in fold(root, "cited")] == ["engines"]


def test_a_gist_or_taught_summary_naming_a_shown_page_cites_it(root):
    note(root, "notes/engines.md", "title: Engines\n", "# Engines\n\nAutomobile car motor.")

    async def body(call):
        await call("keepfold_recall", {"query": "vehicle", "limit": 1, "hops": 0})
        await call(
            "keepfold_log",
            {
                "kind": "chat_turn",
                "payload": {"user": "go on", "gist": "see [[engines]] and [[nowhere]]"},
            },
        )
        await call(
            "keepfold_log",
            {"kind": "taught", "payload": {"concept": "Motors", "summary": "per [[engines]]"}},
        )

    run(root, body)
    (shown,) = fold(root, "retrieval")
    assert [(c["id"], c["how"], c["rid"]) for c in fold(root, "cited")] == [
        ("engines", "link", shown["rid"]),
        ("engines", "taught", shown["rid"]),
    ]


def test_a_reader_server_writes_no_retrieval_rows(root):
    async def body(call):
        await call("keepfold_recall", {"query": "vehicle"})

    run(root, body, role="reader")
    assert fold(root, "retrieval") == [] and event_files(root) == []


@pytest.mark.parametrize("kind", ["retrieval", "cited", "access"])
def test_the_server_only_kinds_are_refused_as_tool_input(root, kind):
    with pytest.raises(VaultError, match="written by the server"):
        Keepfold(Vault(root)).keepfold_log(kind, {"rid": "x"})


def test_the_xray_shows_per_app_the_share_of_primes_a_read_followed(root):
    from keepfold import xray

    v = Vault(root)

    def add(client, row):
        retrieval._write(v, client, row)

    def got(tool, rid):
        return {"kind": "retrieval", "tool": tool, "rid": rid, "ids": ["a"]}

    for rid, client in (("r1", "claude-code"), ("r2", "claude-code"), ("r3", "codex")):
        add(client, got("keepfold_prime", rid))
    add("claude-code", got("keepfold_recall", "r4"))
    add("codex", {"kind": "cited", "rid": "r1", "id": "a", "how": "read"})
    add("codex", {"kind": "cited", "rid": "r1", "id": "a", "how": "link"})  # still one prime
    assert xray.read_after_prime(v) == {
        "claude-code": {"primes": 2, "cited": 1, "rate": 0.5},
        "codex": {"primes": 1, "cited": 0, "rate": 0.0},
    }
    assert xray.view(v)["clients"] == []  # no ring row yet: nothing to attach it to


def test_research_log_false_writes_no_rows_and_an_unreadable_config_none(root, monkeypatch):
    """research.log: false in config.yaml turns the research rows off; a config Keepfold cannot
    read turns them off too (privacy choices fail closed); a missing key keeps them on."""
    from keepfold import flags, taint

    monkeypatch.setattr(taint, "config_error", lambda: None)
    monkeypatch.setattr(taint, "config", lambda: {"research": {"log": False}})
    assert flags.research_log() is False
    monkeypatch.setattr(taint, "config", dict)
    assert flags.research_log() is True
    monkeypatch.setattr(taint, "config_error", lambda: "unreadable")
    assert flags.research_log() is False

    monkeypatch.setattr(flags, "research_log", lambda: False)

    async def body(call):
        await call("keepfold_recall", {"query": "vehicle"})
        await call("keepfold_prime", {"prompt": "tell me about automobile engines"})

    run(root, body)
    assert fold(root, "retrieval") == [] and fold(root, "cited") == []
    assert not (root / ".keepfold" / "research").exists()
