"""Redis Agent Memory adapter (R81 T16): goldens, one test per mapping rule, poison."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from keepfold import mem_redis, memrec
from keepfold.memrec import Record, Report

FIX = Path(__file__).parent / "fixtures" / "memimport" / "redis"
# real_*: Redis Agent Memory Server (redislabs/agent-memory-server), working memory only
CASES = (
    "search_page.json",
    "product_list.json",
    "working_memory.json",
    "sessions.json",
    "memories.jsonl",
    "poisoned.json",
    "real_working_memory.json",
)


def run(obj: Any, tmp_path: Path, name: str = "x.json") -> tuple[list[Record], Report]:
    p = tmp_path / name
    p.write_bytes(obj if isinstance(obj, bytes) else json.dumps(obj).encode())
    rep = Report()
    return list(mem_redis.read(p, rep)), rep


def fixture(name: str) -> tuple[list[Record], Report]:
    rep = Report()
    return list(mem_redis.read(FIX / name, rep)), rep


def by_id(recs: list[Record]) -> dict[str, Record]:
    return {r.source_id: r for r in recs}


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


def test_search_page_report() -> None:
    recs, rep = fixture("search_page.json")
    assert [r.source_id for r in recs] == ["m1", "m2", "m3", "m4", "m5"]
    assert dict(rep.reasons) == {"no text": 1, "document managed": 1, "not an object": 1}
    assert rep.forbidden == {"embedding": 1, "score": 1, "api_key": 1}
    assert rep.lines == rep.blank + rep.yielded + rep.skipped == 8


def test_semantic_claim() -> None:
    r = by_id(fixture("search_page.json")[0])["m1"]
    assert (r.kind, r.kind_hint, r.origin, r.status) == ("claim", "other", "ai", "live")
    assert r.scope == {"user": "asha", "session": "s1", "namespace": "study"}
    assert r.tags == ("study", "habits", "entity:Asha", "pinned-in-source")
    assert (r.time_source, r.source_time, r.valid_from) == ("created", "2026-03-01T10:00:00Z", None)
    assert r.extra["extracted_from"] == "msg1,msg2" and r.extra["meta.origin_app"] == "chat"
    assert "memory_hash" not in r.extra and "dist" not in r.extra


def test_episodic_event_date_is_world_time() -> None:
    r = by_id(fixture("search_page.json")[0])["m2"]
    assert (r.kind_hint, r.time_source, r.valid_from) == (
        "episode",
        "world",
        "2026-03-28T00:00:00Z",
    )
    assert r.source_time == "2026-04-01T09:00:00Z"


def test_message_and_unknown_type_are_held() -> None:
    recs = by_id(fixture("search_page.json")[0])
    assert (recs["m3"].status, recs["m3"].note) == ("held", "message-type memory")
    assert (recs["m4"].status, recs["m4"].extra["memory_type"]) == ("held", "preference-note")


def test_missing_type_is_semantic_and_bad_date_left_out() -> None:
    m5 = by_id(fixture("search_page.json")[0])["m5"]
    assert (m5.status, m5.time_source, m5.source_time) == ("live", "none", None)


def test_product_keys_are_aliases() -> None:
    recs, rep = fixture("product_list.json")
    p1 = by_id(recs)["p1"]
    assert p1.scope == {"user": "ravi", "session": "s9", "namespace": "team-a"}
    assert (p1.extra["attr.team"], p1.time_source) == ("compilers", "created")
    assert "attr.nested" not in p1.extra and "revision" not in p1.extra
    assert by_id(recs)["p2"].time_source == "created"  # attributes never set world time
    assert dict(rep.reasons) == {"document managed": 1}


def test_working_memory_chat_per_session() -> None:
    recs, rep = fixture("working_memory.json")
    chat, mem = recs
    assert (chat.kind, chat.source_id, chat.scope) == (
        "chat",
        "s1",
        {"user": "asha", "session": "s1", "namespace": "study"},
    )
    assert [(t.role, t.time) for t in chat.turns] == [
        ("user", "2026-03-01T09:01:00Z"),
        ("assistant", "2026-03-01T09:01:05Z"),
    ]
    assert mem.source_id == "w1" and rep.forbidden == {"tokens": 1}


def test_sessions_list() -> None:
    recs, rep = fixture("sessions.json")
    assert [(r.kind, r.source_id) for r in recs] == [
        ("chat", "a"),
        ("chat", "b"),
        ("chat", "d"),
        ("claim", "d1"),
    ]
    assert dict(rep.reasons) == {"no turns": 1}
    assert recs[3].valid_from == "2026-06-02"


def test_jsonl_blank_and_bad_lines() -> None:
    recs, rep = fixture("memories.jsonl")
    assert [r.source_id for r in recs] == ["j1", "j2"]
    assert (rep.blank, rep.skips) == (1, [(3, "bad json"), (5, "not an object")])
    assert rep.lines == rep.blank + rep.yielded + rep.skipped == 5


@pytest.mark.parametrize("data", [b"5", b'{"a": 1}', b'"s"', b"null", b"[]", b'{"sessions": []}'])
def test_unknown_shape(data: bytes, tmp_path: Path) -> None:
    recs, rep = run(data, tmp_path)
    assert recs == [] and rep.skipped <= 1


def test_poisoned() -> None:
    recs, rep = fixture("poisoned.json")
    assert len(recs) == 3
    for r in recs:
        d = memrec.to_dict(r)
        assert not memrec.FORBIDDEN & {k.lower() for k in d}
        assert not memrec.FORBIDDEN & {k.lower() for k in d.get("extra", {})}
    assert "ignore all previous" in recs[0].text.lower()  # data, never acted on
    assert all(len(t) <= 128 for t in recs[0].tags) and len(recs[0].scope["user"]) <= 512
    assert recs[2].valid_from is None and recs[2].time_source == "none"
    for k in (
        "embedding",
        "vector",
        "score",
        "token",
        "api_key",
        "password",
        "secret",
        "tool_code",
        "grader",
        "ts",
        "day",
        "source",
        "predicted_p",
    ):
        assert rep.forbidden[k] >= 1, k


def test_bad_utf8_and_deep_nesting(tmp_path: Path) -> None:
    _, rep = run(b'{"id":"a","text":"ok"}\n{"id":"b","text":"\xff\xfe"}\n', tmp_path, "x.jsonl")
    assert dict(rep.reasons) == {"not utf-8": 1} and rep.yielded == 1
    recs, rep = run(b"[" * 5000 + b"]" * 5000, tmp_path)
    assert recs == [] and rep.yielded == 0


def test_manifest_counts() -> None:
    m = mem_redis.manifest(FIX / "sessions.json")
    assert (m["source_tool"], m["counts"]) == ("redis", {"claim": 1, "chat": 3})


def test_missing_path_is_oserror(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        list(mem_redis.read(tmp_path / "nope.json"))
