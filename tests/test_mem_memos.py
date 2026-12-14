"""MemOS adapter (R81 T15): goldens, one example per mapping rule, poisoned input."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from keepfold import mem_memos, memrec

FIX = Path(__file__).parent / "fixtures" / "memimport" / "memos"
# real_naive: MemoryOS 2.0.33, R81 T22
CASES = ("graph_dump", "bare_list", "poisoned", "real_naive")


def run(path: Path) -> tuple[list[memrec.Record], memrec.Report]:
    rep = memrec.Report()
    return list(mem_memos.read(path, rep)), rep


def by_id(recs: list[memrec.Record]) -> dict[str, memrec.Record]:
    return {r.source_id: r for r in recs}


@pytest.mark.parametrize("case", CASES)
def test_golden(case: str) -> None:
    recs, _ = run(FIX / f"{case}.json")
    golden = FIX / f"{case}.records.jsonl"
    if os.environ.get("KEEPFOLD_WRITE_GOLDEN") == "1":
        golden.write_text("".join(memrec.dumps(r) + "\n" for r in recs), encoding="utf-8",
                          newline="\n")
        return
    want = [json.loads(ln) for ln in golden.read_text(encoding="utf-8").splitlines()]
    assert [memrec.to_dict(r) for r in recs] == want


def test_graph_mapping() -> None:
    recs, rep = run(FIX / "graph_dump.json")
    r = by_id(recs)
    assert (r["n1"].kind, r["n1"].kind_hint, r["n1"].status) == ("claim", "profile", "live")
    assert r["n1"].scope == {"user": "alice", "session": "s1", "namespace": "cubeA"}
    assert r["n1"].title == "Study topic" and r["n1"].time_source == "created"
    assert "confidence" not in r["n1"].extra and r["n1"].extra["visibility"] == "private"
    assert r["n1@v1"].status == "past" and r["n1@v1"].valid_to == "2026-04-01T10:00:00Z"
    assert [(link.id, link.rel) for link in r["n1"].links] == [("n12", "parent"),
                                                              ("n2", "relate_to")]  # not nX
    assert (r["n2"].kind_hint, r["n2"].status, r["n2"].inference) == ("preference", "live", False)
    assert (r["n3"].status, r["n3"].inference) == ("held", True)
    assert r["n4"].status == "past" and r["n4"].links[0].rel == "replaced_by"
    assert (r["n6"].kind, r["n6"].title) == ("page", "Lecture 1")
    assert "notes/l1.pdf" in r["n6"].note
    assert r["n12"].kind == "page"
    assert (r["n7"].kind, r["n7"].status) == ("playbook", "held")
    assert all(r[i].origin == "ai" for i in r)
    assert dict(rep.reasons) == {"transient memory": 1, "tool memory": 1, "deleted": 1,
                                 "parametric or activation memory": 2}  # n11 and act_memory


def test_never_lands_heavy_memory() -> None:
    recs, _ = run(FIX / "graph_dump.json")
    assert not {"n8", "n9", "n10", "n11"} & {r.source_id for r in recs}


def test_bare_list_and_unknown_type() -> None:
    recs, rep = run(FIX / "bare_list.json")
    r = by_id(recs)
    assert (r["a2"].status, r["a2"].tier_hint) == ("held", "private")
    assert dict(rep.reasons) == {"no text": 1, "not an object": 1}


def test_poisoned() -> None:
    recs, rep = run(FIX / "poisoned.json")
    assert [r.source_id for r in recs] == ["p1"]
    assert recs[0].extra == {"meta.custom": "kept"}
    assert {"api_key", "token", "password", "score", "weights", "tool_code", "credentials",
            "secret", "vector", "rank", "grader", "predicted_p", "ts", "day", "source"} <= set(
                rep.forbidden)
    assert rep.reasons == {"parametric or activation memory": 1}


def test_bad_input(tmp_path: Path) -> None:
    for name, data, why in (("u.json", b'{"nodes":[{"id":"1","memory":"\xff"}]}', "not utf-8"),
                            ("j.json", b"{nope", "bad json"),
                            ("s.json", b'{"a":1}', "unknown shape"),
                            ("d.json", b"[" * 100000, "bad json")):
        (tmp_path / name).write_bytes(data)
        recs, rep = run(tmp_path / name)
        assert recs == [] and dict(rep.reasons) == {why: 1}, name


def test_long_field_and_nesting(tmp_path: Path) -> None:
    node: dict[str, Any] = {"id": "x" * 2000, "memory": "ok",
                            "metadata": {"key": "t" * 2000, "n": {"a": [{"b": 1}]}}}
    p = tmp_path / "x.json"
    p.write_text(json.dumps([node]))
    (rec,), _ = run(p)
    assert len(rec.title) <= memrec.MAX_FIELD and len(rec.source_id) <= memrec.MAX_FIELD
    assert rec.extra == {}


def test_folder_reads_json_files(tmp_path: Path) -> None:
    (tmp_path / "a.json").write_text(json.dumps([{"id": "1", "memory": "one"}]))
    (tmp_path / "b.json").write_text(json.dumps([{"id": "2", "memory": "two"}]))
    (tmp_path / "c.txt").write_text("ignored")
    recs, rep = run(tmp_path)
    assert [r.source_id for r in recs] == ["1", "2"] and rep.skipped == 0


def test_an_unreadable_file_in_a_folder_is_skipped(tmp_path: Path,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "a.json").write_text(json.dumps([{"id": "1", "memory": "one"}]))
    (tmp_path / "b.json").write_text("[]")
    real = Path.read_bytes

    def locked(self: Path) -> bytes:
        if self.name == "b.json":
            raise PermissionError(self)
        return real(self)
    monkeypatch.setattr(Path, "read_bytes", locked)
    recs, rep = run(tmp_path)
    assert [r.source_id for r in recs] == ["1"] and rep.reasons == {"unreadable": 1}


def test_missing_path(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        list(mem_memos.read(tmp_path / "nope"))


def test_manifest() -> None:
    m = mem_memos.manifest(FIX / "graph_dump.json")
    assert m["source_tool"] == "memos" and m["counts"]["page"] == 2
    assert m["counts"]["history_rows"] == 1
