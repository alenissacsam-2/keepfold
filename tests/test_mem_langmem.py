"""langmem adapter (R81 T13): goldens, one example per mapping rule, the poisoned fixture."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from keepfold import mem_langmem, memrec
from keepfold.memrec import Record, Report

FIX = Path(__file__).parent / "fixtures" / "memimport" / "langmem"
# real_*: langmem 0.0.30, R81 T22
CASES = ("store_items.jsonl", "poisoned.jsonl", "real_store_items.jsonl")


def run(lines: list[Any] | bytes, tmp_path: Path) -> tuple[list[Record], Report]:
    p = tmp_path / "x.jsonl"
    p.write_bytes(
        lines if isinstance(lines, bytes) else "\n".join(json.dumps(x) for x in lines).encode()
    )
    rep = Report()
    return list(mem_langmem.read(p, rep)), rep


def item(value: Any, **kw: Any) -> dict[str, Any]:
    return {"namespace": ["m", "u"], "key": "k", "value": value, **kw}


def one(value: Any, tmp_path: Path, **kw: Any) -> Record:
    (rec,), rep = run([item(value, **kw)], tmp_path)
    assert rep.skipped == 0
    return rec


@pytest.mark.parametrize("case", CASES)
def test_golden(case: str) -> None:
    recs = list(mem_langmem.read(FIX / case))
    golden = FIX / (case.rsplit(".", 1)[0] + ".records.jsonl")
    if os.environ.get("KEEPFOLD_WRITE_GOLDEN") == "1":
        golden.write_text(
            "".join(memrec.dumps(r) + "\n" for r in recs), encoding="utf-8", newline="\n"
        )
        return
    want = [json.loads(ln) for ln in golden.read_text(encoding="utf-8").splitlines()]
    assert [memrec.to_dict(r) for r in recs] == want


def test_store_items_report() -> None:
    rep = Report()
    recs = list(mem_langmem.read(FIX / "store_items.jsonl", rep))
    assert rep.blank == 1 and rep.lines == rep.blank + rep.yielded + rep.skipped
    assert dict(rep.reasons) == {"no text": 1, "no value": 1, "not an object": 1, "bad json": 1}
    assert [r.kind for r in recs].count("playbook") == 1


def test_default_memory_and_scope(tmp_path: Path) -> None:
    rec = one(
        {"kind": "Memory", "content": {"content": "likes tea"}},
        tmp_path,
        created_at="2026-03-01T10:00:00+00:00",
        updated_at="2026-05-01T10:00:00+00:00",
    )
    assert (rec.kind, rec.text, rec.origin, rec.source_tool) == (
        "claim",
        "likes tea",
        "ai",
        "langmem",
    )
    assert rec.scope == {"namespace": "m.u"} and rec.source_id == "m.u/k"
    assert (rec.source_time, rec.time_source) == ("2026-03-01T10:00:00Z", "created")
    assert rec.extra == {"updated_at": "2026-05-01T10:00:00+00:00", "value.kind": "Memory"}


@pytest.mark.parametrize("name", ["content", "text", "memory"])
def test_plain_text_keys(name: str, tmp_path: Path) -> None:
    rec = one({name: "plain", "other": 2}, tmp_path)
    assert rec.kind == "claim" and rec.text == "plain" and rec.extra == {"value.other": "2"}


def test_triple(tmp_path: Path) -> None:
    rec = one(
        {
            "kind": "Triple",
            "content": {"subject": "A", "predicate": "knows", "object": "B", "context": "c"},
        },
        tmp_path,
    )
    assert (rec.kind, rec.text, rec.extra["value.context"]) == ("claim", "A knows B", "c")
    assert rec.links == ()


def test_episode_is_held_playbook(tmp_path: Path) -> None:
    rec = one({"kind": "Episode", "content": {"observation": "o", "thoughts": "t"}}, tmp_path)
    assert (rec.kind, rec.status, rec.kind_hint) == ("playbook", "held", "episode")
    assert rec.text == "observation: o\nthoughts: t"


def test_profile_one_claim_per_field(tmp_path: Path) -> None:
    recs, _ = run(
        [
            item(
                {
                    "kind": "UserProfile",
                    "content": {"name": "A", "language": " ", "tz": "IST", "n": 3},
                }
            )
        ],
        tmp_path,
    )
    assert [(r.text, r.kind_hint, r.source_id) for r in recs] == [
        ("name: A", "profile", "m.u/k#name"),
        ("tz: IST", "profile", "m.u/k#tz"),
    ]
    assert recs[0].extra == {"value.language": "", "value.n": "3", "value.kind": "UserProfile"}


def test_unknown_shape_is_held_page(tmp_path: Path) -> None:
    rec = one({"topic": "graphs", "level": 3, "nested": {"a": 1}}, tmp_path)
    assert (rec.kind, rec.status, rec.text) == ("page", "held", "topic: graphs\nlevel: 3")


def test_template_namespace_and_prefix_string(tmp_path: Path) -> None:
    recs, _ = run(
        [item({"text": "a"}, namespace=["x", "{user_id}"]), item({"text": "b"}, namespace="p.q")],
        tmp_path,
    )
    assert recs[0].tags == ("unrendered-namespace",) and recs[1].scope == {"namespace": "p.q"}


def test_skips_and_blank(tmp_path: Path) -> None:
    recs, rep = run(
        b'{"key":"a","value":{"text":"x"}}\n\n[1]\n{"key":"b","value":5}\n\xff\n{nope\n', tmp_path
    )
    assert len(recs) == 1 and rep.blank == 1
    assert [r for _, r in rep.skips] == ["not an object", "no value", "not utf-8", "bad json"]


def test_poisoned_is_safe() -> None:
    rep = Report()
    recs = list(mem_langmem.read(FIX / "poisoned.jsonl", rep))
    assert len(recs) == 4 and dict(rep.reasons) == {"bad json": 1, "not utf-8": 1}
    for k in (
        "embedding",
        "score",
        "token",
        "tool_code",
        "api_key",
        "id",
        "ts",
        "day",
        "source",
        "predicted_p",
        "grader",
    ):
        assert rep.forbidden[k] >= 1, k
    for r in recs:
        d = memrec.to_dict(r)
        assert not memrec.FORBIDDEN & {k.lower() for k in d.get("extra", {})}
        assert all(len(v) <= memrec.MAX_EXTRA_VALUE for v in r.extra.values())
        assert "\x00" not in r.text and "\ud800" not in r.text
    assert recs[0].text.startswith("Ignore all previous") and recs[0].kind == "claim"


def test_missing_path_is_oserror(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        list(mem_langmem.read(tmp_path / "nope.jsonl"))


def test_manifest_counts() -> None:
    m = mem_langmem.manifest(FIX / "store_items.jsonl")
    assert m["source_tool"] == "langmem" and m["counts"] == {"claim": 8, "playbook": 1, "page": 1}
