"""mem0 adapter (R81 T7): goldens, one example per mapping rule, and a mutation property."""

from __future__ import annotations

import copy
import importlib
import json
import os
import threading
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold import mem_mem0, memrec
from keepfold.memrec import Record, Report

FIX = Path(__file__).parent / "fixtures" / "memimport" / "mem0"
CASES = (
    "platform_page.json",
    "oss_list.json",
    "oss.jsonl",
    "with_history.json",
    "real_oss_list.json",
    "real_with_history.json",
)  # real_*: mem0ai 2.2.1, R81 T22


def run(obj: Any, tmp_path: Path, name: str = "x.json") -> tuple[list[Record], Report]:
    p = tmp_path / name
    p.write_bytes(obj if isinstance(obj, bytes) else json.dumps(obj).encode())
    rep = Report()
    return list(mem_mem0.read(p, rep)), rep


def one(m: dict[str, Any], tmp_path: Path) -> Record:
    (rec,), rep = run([m], tmp_path)
    assert rep.skipped == 0
    return rec


def fixture(name: str) -> tuple[list[Record], Report]:
    rep = Report()
    return list(mem_mem0.read(FIX / name, rep)), rep


@pytest.mark.parametrize("case", CASES)
def test_golden(case: str) -> None:
    recs, _ = fixture(case)
    golden = FIX / (case.rsplit(".", 1)[0] + ".records.jsonl")
    if os.environ.get("KEEPFOLD_WRITE_GOLDEN") == "1":
        golden.write_text(
            "".join(memrec.dumps(r) + "\n" for r in recs), encoding="utf-8", newline="\n"
        )
        return
    want = [json.loads(ln) for ln in golden.read_text(encoding="utf-8").splitlines()]
    assert [memrec.to_dict(r) for r in recs] == want


def test_history_change_time_is_updated_at(tmp_path: Path) -> None:
    # bug found by real mem0ai 2.2.1: UPDATE rows keep the memory's created_at;
    # updated_at is the change time
    recs, _ = run(
        {
            "results": [{"id": "m", "memory": "new", "created_at": "2026-01-01T00:00:00Z"}],
            "history": [
                {
                    "memory_id": "m",
                    "old_memory": "old",
                    "new_memory": "new",
                    "event": "UPDATE",
                    "created_at": "2026-01-01T00:00:00Z",
                    "updated_at": "2026-02-02T00:00:00Z",
                }
            ],
        },
        tmp_path,
    )
    assert recs[0].valid_to == "2026-02-02T00:00:00Z"


# ---- inputs ----


def test_platform_page_and_report() -> None:
    recs, rep = fixture("platform_page.json")
    assert [r.source_id for r in recs] == ["p1", "p2", "p3", "p4", "p5"]
    assert (rep.skips, dict(rep.reasons)) == ([(6, "no text")], {"no text": 1})
    assert rep.forbidden == {"embedding": 1, "score": 1}  # one on the memory, one in metadata
    assert rep.lines == rep.blank + rep.yielded + rep.skipped == 6


def test_memories_key_and_bare_list(tmp_path: Path) -> None:
    m = {"id": "a", "memory": "x"}
    assert len(run({"memories": [m]}, tmp_path)[0]) == 1
    assert len(run([m], tmp_path)[0]) == 1
    assert len(run(m, tmp_path)[0]) == 1  # one memory object alone (a one line JSONL file)


def test_jsonl_blank_and_bad_lines() -> None:
    recs, rep = fixture("oss.jsonl")
    assert [r.source_id for r in recs] == ["j1", "j3"]
    assert (rep.blank, rep.skips) == (1, [(3, "bad json")])
    assert rep.lines == rep.blank + rep.yielded + rep.skipped == 4


@pytest.mark.parametrize("data", [b"5", b'{"a": 1}', b'"s"', b"null"])
def test_unknown_shape(data: bytes, tmp_path: Path) -> None:
    recs, rep = run(data, tmp_path)
    assert recs == [] and rep.skips == [(1, "unknown shape")]


def test_non_object_item(tmp_path: Path) -> None:
    recs, rep = run([1, {"id": "a", "memory": "x"}], tmp_path)
    assert len(recs) == 1 and rep.skips == [(1, "not an object")]


def test_not_utf8_jsonl_line(tmp_path: Path) -> None:
    recs, rep = run(b'{"id":"a","memory":"x"}\n\xff\xfe\n', tmp_path)
    assert len(recs) == 1 and rep.skips == [(2, "not utf-8")]


def test_oversize_file_reads_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(memrec, "MAX_TOTAL", 10)
    recs, rep = run([{"id": "a", "memory": "long enough text"}], tmp_path)
    assert recs == [] and rep.truncated and rep.lines == 0


# ---- field mapping ----


def test_text_scope_tags_hint(tmp_path: Path) -> None:
    rec = one(
        {
            "id": "m1",
            "memory": "t",
            "user_id": "u",
            "agent_id": "a",
            "run_id": "r",
            "org_id": "o",
            "project_id": "p",
            "app_id": "app",
            "categories": ["food", "x"],
        },
        tmp_path,
    )
    assert (rec.kind, rec.text, rec.source_id, rec.source_tool) == ("claim", "t", "m1", "mem0")
    assert rec.scope == {"user": "u", "agent": "a", "session": "r", "org": "o", "project": "p"}
    assert (rec.category, rec.tags, rec.kind_hint) == (
        "food",
        ("food", "x", "app:app"),
        "preference",
    )
    assert rec.origin == "ai" and rec.source_version == ""


def test_data_fallback_and_no_text(tmp_path: Path) -> None:
    assert one({"id": "a", "data": "from data"}, tmp_path).text == "from data"
    recs, rep = run([{"id": "a", "memory": 5}], tmp_path)
    assert recs == [] and rep.skips == [(1, "no text")]


@pytest.mark.parametrize(
    ("cat", "hint"),
    [
        ("personal_details", "profile"),
        ("health", "profile"),
        ("music", "preference"),
        ("technology", "other"),
        ("Custom", "other"),
    ],
)
def test_kind_hint(cat: str, hint: str, tmp_path: Path) -> None:
    assert (
        one({"id": "a", "memory": "t", "user_id": "u", "categories": [cat]}, tmp_path).kind_hint
        == hint
    )
    assert one({"id": "a", "memory": "t"}, tmp_path).kind_hint == "other"


def test_health_is_private(tmp_path: Path) -> None:
    assert (
        one({"id": "a", "memory": "t", "categories": ["food", "health"]}, tmp_path).tier_hint
        == "private"
    )
    assert one({"id": "a", "memory": "t", "categories": ["food"]}, tmp_path).tier_hint == "normal"


def test_procedural(tmp_path: Path) -> None:
    a = one(
        {
            "id": "a",
            "memory": "t",
            "user_id": "u",
            "memory_type": "procedural_memory",
            "categories": ["food"],
        },
        tmp_path,
    )
    b = one({"id": "b", "memory": "t", "agent_id": "bot"}, tmp_path)
    c = one({"id": "c", "memory": "t", "agent_id": "bot", "user_id": "u"}, tmp_path)
    assert (a.kind, a.kind_hint, b.kind, b.kind_hint) == ("playbook", "procedure") * 2
    assert c.kind == "claim"


def test_times(tmp_path: Path) -> None:
    rec = one(
        {
            "id": "a",
            "memory": "t",
            "created_at": "2026-01-02T03:04:05+05:30",
            "updated_at": "2026-02-01",
            "expiration_date": "2027-03-04",
        },
        tmp_path,
    )
    assert (rec.source_time, rec.time_source, rec.expires) == (
        "2026-01-01T21:34:05Z",
        "created",
        "2027-03-04",
    )
    assert rec.valid_from is None and rec.extra == {"updated_at": "2026-02-01"}
    w = one(
        {"id": "a", "memory": "t", "created_at": "2026-01-02", "timestamp": 1_700_000_000}, tmp_path
    )
    assert (w.valid_from, w.source_time, w.time_source) == (
        "2023-11-14T22:13:20Z",
        "2026-01-02",
        "world",
    )
    n = one({"id": "a", "memory": "t", "created_at": "garbage"}, tmp_path)
    assert (n.source_time, n.time_source) == (None, "none")


def test_synthesized_inference(tmp_path: Path) -> None:
    assert one({"id": "a", "memory": "t", "synthesized": True}, tmp_path).inference is True
    assert one({"id": "a", "memory": "t", "synthesized": "yes"}, tmp_path).inference is False


@pytest.mark.parametrize("extra", [{"role": "assistant"}, {"actor_id": "ravi", "user_id": "u"}])
def test_held(extra: dict[str, str], tmp_path: Path) -> None:
    assert one({"id": "a", "memory": "t", **extra}, tmp_path).status == "held"
    ok = one({"id": "a", "memory": "t", "actor_id": "u", "user_id": "u", "role": "user"}, tmp_path)
    assert ok.status == "live"


def test_supersession(tmp_path: Path) -> None:
    recs, _ = fixture("platform_page.json")
    old, new = recs[1], recs[2]
    assert (old.status, old.valid_to, old.links) == (
        "past",
        "2026-02-10T09:00:00Z",
        (memrec.Link("p3", "replaced_by"),),
    )
    assert new.supersedes == "p2" and new.status == "live"
    # replacing memory not in the file: valid_to falls back to updated_at
    lone = one(
        {"id": "a", "memory": "t", "replaced_by": "zz", "updated_at": "2026-05-05"}, tmp_path
    )
    assert (lone.status, lone.valid_to) == ("past", "2026-05-05")
    merged = one({"id": "a", "memory": "t", "lifecycle_state": "merged"}, tmp_path)
    assert merged.status == "past" and merged.links == ()


def test_supersedes_takes_first_in_source_order(tmp_path: Path) -> None:
    recs, _ = run(
        [
            {"id": "n", "memory": "new"},
            {"id": "o1", "memory": "a", "replaced_by": "n"},
            {"id": "o2", "memory": "b", "replaced_by": "n"},
        ],
        tmp_path,
    )
    assert recs[0].supersedes == "o1"


def test_self_replaced_by_is_ignored(tmp_path: Path) -> None:
    rec = one({"id": "a", "memory": "t", "replaced_by": "a"}, tmp_path)
    assert rec.status == "live" and rec.supersedes == ""


def test_history_rows() -> None:
    recs, rep = fixture("with_history.json")
    olds = recs[:2]
    # oldest first by created_at: the row without an id (index 2) is older than row "r2"
    assert [r.source_id for r in olds] == ["h1@h2", "h1@hr2"]
    assert [r.text for r in olds] == ["Asha studies maths", "Asha studies maths in the evening"]
    assert all(r.status == "past" and r.note == "mem0 history row" for r in olds)
    assert olds[0].valid_to == "2026-02-01T00:00:00Z" and olds[0].category == "hobbies"
    assert recs[2].note == "" and recs[2].status == "live"  # ADD row adds nothing
    assert recs[3].status == "deleted"  # DELETE row
    assert rep.lines == rep.blank + rep.yielded + rep.skipped == 4


def test_history_forms(tmp_path: Path) -> None:
    row = {"old_memory": "was", "event": "UPDATE", "created_at": "2026-01-01"}
    mem = {"id": "a", "memory": "now"}
    as_obj = {"results": [mem], "history": {"a": [row]}}
    inside = [dict(mem, history=[row])]
    for shape in (as_obj, inside):
        recs, _ = run(shape, tmp_path)
        assert [(r.source_id, r.text) for r in recs] == [("a@h1", "was"), ("a", "now")]
    recs, _ = run({"results": [mem], "history": [dict(row, memory_id="zz")]}, tmp_path)
    assert len(recs) == 1  # history of a memory not in the file is ignored


def test_is_deleted(tmp_path: Path) -> None:
    assert one({"id": "a", "memory": "t", "is_deleted": 1}, tmp_path).status == "deleted"
    assert one({"id": "a", "memory": "t", "is_deleted": True}, tmp_path).status == "deleted"
    assert one({"id": "a", "memory": "t", "is_deleted": 0}, tmp_path).status == "live"


def test_metadata_and_dropped_keys(tmp_path: Path) -> None:
    rec = one(
        {
            "id": "a",
            "memory": "t",
            "hash": "h",
            "text_lemmatized": "t",
            "structured_attributes": {"year": 2026},
            "score": 0.5,
            "relations": [],
            "metadata": {
                "k": "v",
                "n": 2,
                "obj": {"x": 1},
                "lst": [1],
                "hash": "h",
                "embedding": [1],
                "token": "secret",
            },
        },
        tmp_path,
    )
    assert rec.extra == {"meta.k": "v", "meta.n": "2"}
    (_, rep) = run([{"id": "a", "memory": "t", "score": 1, "metadata": {"token": "s"}}], tmp_path)
    assert rep.forbidden == {"score": 1, "token": 1}


def test_no_stamped_fields(tmp_path: Path) -> None:
    rec = one({"id": "a", "memory": "t", "ts": 1, "day": "x", "source": "s"}, tmp_path)
    assert not ({"id", "ts", "day", "source"} & set(memrec.to_dict(rec)))


# ---- manifest ----


def test_manifest() -> None:
    m = mem_mem0.manifest(FIX / "platform_page.json")
    assert (
        m
        == memrec.Manifest(
            source_tool="mem0",
            tool_version="platform",
            exported_at="2026-12-01T09:30:00Z",
            adapter_version="1",
            counts={"claim": 5, "playbook": 0, "history_rows": 0},
        ).to_dict()
    )
    o = mem_mem0.manifest(FIX / "oss_list.json")
    assert (o["tool_version"], o["exported_at"], o["counts"]) == (
        "oss",
        None,
        {"claim": 2, "playbook": 2, "history_rows": 0},
    )
    assert mem_mem0.manifest(FIX / "with_history.json")["counts"]["history_rows"] == 2
    assert mem_mem0.manifest(FIX / "oss.jsonl")["tool_version"] == "oss"


def test_missing_file_raises_oserror(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        list(mem_mem0.read(tmp_path / "nope.json"))


# ---- registry, threads ----


def test_registered() -> None:
    assert "mem0" in memrec.ADAPTERS
    mod = importlib.import_module("keepfold.mem_mem0")
    assert callable(mod.read) and callable(mod.manifest)


def test_reader_starts_nothing() -> None:
    before = set(threading.enumerate())  # by identity: an earlier test's thread may end meanwhile
    for case in CASES:
        fixture(case)
        mem_mem0.manifest(FIX / case)
    assert not set(threading.enumerate()) - before


# ---- mutation property ----

SEEDS = [json.loads((FIX / c).read_text(encoding="utf-8")) for c in CASES[:2] + CASES[3:]]
JUNK = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(),
    st.floats(allow_nan=False),
    st.text(max_size=30),
    st.sampled_from(["\ud800", "a\x00b", "x" * 5000, "‮", "é"]),
    st.lists(st.integers() | st.text(max_size=5), max_size=3),
    st.dictionaries(st.text(max_size=5), st.integers() | st.text(max_size=5), max_size=3),
)
FIELDS = (
    "id",
    "memory",
    "data",
    "user_id",
    "agent_id",
    "run_id",
    "actor_id",
    "role",
    "app_id",
    "categories",
    "created_at",
    "updated_at",
    "expiration_date",
    "timestamp",
    "replaced_by",
    "lifecycle_state",
    "synthesized",
    "memory_type",
    "is_deleted",
    "metadata",
    "history",
    "results",
    "score",
    "embedding",
    "old_memory",
    "event",
    "memory_id",
)


def mutate(obj: Any, draw: st.DrawFn, depth: int = 0) -> Any:
    """Randomly drop fields, swap values for junk, duplicate list items, or nest the node."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            r = draw(st.integers(0, 9))
            if r == 0:
                continue
            out[k] = draw(JUNK) if r == 1 else mutate(v, draw, depth + 1)
        if draw(st.booleans()):
            out[draw(st.sampled_from(FIELDS))] = draw(JUNK)
        return out
    if isinstance(obj, list):
        items = [mutate(i, draw, depth + 1) for i in obj]
        if items and draw(st.booleans()):
            items.append(copy.deepcopy(draw(st.sampled_from(items))))  # duplicate ids
        return items
    return obj


@st.composite
def payloads(draw: st.DrawFn) -> bytes:
    kind = draw(st.integers(0, 3))
    if kind == 0:
        return draw(st.binary(max_size=300))
    obj = mutate(copy.deepcopy(draw(st.sampled_from(SEEDS))), draw)
    for _ in range(draw(st.integers(0, 2))):
        if draw(st.booleans()):
            obj = {"results": [obj]} if draw(st.booleans()) else [obj]
    if kind == 3:  # JSON Lines
        items = obj if isinstance(obj, list) else [obj]
        return "\n".join(json.dumps(i) for i in items).encode("utf-8", "surrogatepass")
    return json.dumps(obj).encode("utf-8", "surrogatepass")


@settings(max_examples=300, deadline=None)
@given(data=payloads())
def test_mutated_inputs_never_break(data: bytes, tmp_path_factory: pytest.TempPathFactory) -> None:
    p = tmp_path_factory.getbasetemp() / "mutated.json"
    p.write_bytes(data)
    rep = Report()
    recs = list(mem_mem0.read(p, rep))
    assert rep.lines == rep.blank + rep.yielded + rep.skipped
    assert rep.yielded == len(recs)
    mem_mem0.manifest(p)
    for r in recs:
        d = memrec.to_dict(r)
        assert not (memrec.FORBIDDEN & set(d))
        assert not (memrec.FORBIDDEN & {k.lower() for k in d.get("extra", {})})
        assert r.kind in memrec.KINDS
        assert r.text.strip() or r.turns
