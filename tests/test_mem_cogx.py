"""COGX adapter (R81 T10): goldens, one example per mapping rule, archive safety."""

from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path
from typing import Any

import pytest

from keepfold import mem_cogx, memrec
from keepfold.memrec import Record, Report

FIX = Path(__file__).parent / "fixtures" / "memimport" / "cogx"
CASES = ("archive", "legacy", "poisoned", "bundle.zip")
MEM = b'{"external_id":"m","content":"c"}\n'


def golden_of(case: str) -> Path:
    return FIX / (("archive" if case == "bundle.zip" else case) + ".records.jsonl")


def run(p: Path) -> tuple[list[Record], Report]:
    rep = Report()
    return list(mem_cogx.read(p, rep)), rep


def folder(tmp_path: Path, **files: Any) -> Path:
    """An archive folder: `facts_jsonl=[{...}]` writes facts.jsonl; `manifest_json` a dict."""
    for name, body in files.items():
        stem, ext = name.rsplit("_", 1)
        text = json.dumps(body) if ext == "json" else "\n".join(json.dumps(x) for x in body)
        (tmp_path / f"{stem}.{ext}").write_text(text, encoding="utf-8")
    return tmp_path


def one(kind_file: str, obj: dict[str, Any], tmp_path: Path) -> Record:
    recs, rep = run(folder(tmp_path, **{kind_file: [obj]}))
    assert len(recs) == 1 and rep.skipped == 0
    return recs[0]


@pytest.mark.parametrize("case", CASES)
def test_golden(case: str) -> None:
    recs, _ = run(FIX / case)
    golden = golden_of(case)
    if os.environ.get("KEEPFOLD_WRITE_GOLDEN") == "1" and case != "bundle.zip":
        golden.write_text(
            "".join(memrec.dumps(r) + "\n" for r in recs), encoding="utf-8", newline="\n"
        )
        return
    want = [json.loads(ln) for ln in golden.read_text(encoding="utf-8").splitlines()]
    assert [memrec.to_dict(r) for r in recs] == want


def test_zip_reads_like_the_folder() -> None:
    a, ra = run(FIX / "archive")
    b, rb = run(FIX / "bundle.zip")
    assert [memrec.to_dict(r) for r in a] == [memrec.to_dict(r) for r in b]
    assert (ra.skips, ra.blank) == (rb.skips, rb.blank)


def test_report_and_permissions_never_read() -> None:
    recs, rep = run(FIX / "archive")
    assert (rep.skips[0], rep.skips[-1]) == ((2, "no text"), (22, "permissions.json is never read"))
    assert rep.lines == rep.blank + rep.yielded + rep.skipped == 26
    assert "asha@example.test" not in json.dumps([memrec.to_dict(r) for r in recs])


def test_manifest_matches_read() -> None:
    m = mem_cogx.manifest(FIX / "archive")
    assert (m["source_tool"], m["tool_version"], m["exported_at"]) == (
        "cogx",
        "0.2",
        "2026-12-01T09:30:00Z",
    )
    assert m["counts"] == {"page": 6, "chat": 1, "person": 2, "claim": 6, "link": 3, "playbook": 1}


# ---- mapping rules ----


def test_document_is_a_page_with_time_and_no_hashes(tmp_path: Path) -> None:
    r = one(
        "documents_jsonl",
        {
            "external_id": "d",
            "content": "T",
            "title": "H",
            "created_at": "2026-03-01",
            "content_hash": "sha256:1",
            "checksum": "x",
            "metadata": {"topological_rank": 3, "k": "v"},
        },
        tmp_path,
    )
    assert (r.kind, r.text, r.title, r.time_source, r.source_time) == (
        "page",
        "T",
        "H",
        "created",
        "2026-03-01",
    )
    assert r.extra == {"meta.k": "v"}  # the ranking number is dropped


def test_episode_is_a_chat(tmp_path: Path) -> None:
    r = one(
        "episodes_jsonl",
        {
            "external_id": "e",
            "turns": [
                {"role": "User", "content": "hi", "occurred_at": 1772359200},
                {"role": "a", "content": ""},
            ],
        },
        tmp_path,
    )
    assert r.kind == "chat"
    assert [(t.role, t.text, t.time) for t in r.turns] == [("user", "hi", "2026-03-01T10:00:00Z")]


@pytest.mark.parametrize(
    ("etype", "kind"), [("Person", "person"), ("Subject", "page"), (None, "page")]
)
def test_entity_person_or_summary_page(etype: str | None, kind: str, tmp_path: Path) -> None:
    r = one(
        "entities_jsonl",
        {
            "external_id": "e",
            "name": "N",
            "entity_type": etype,
            "description": "D",
            "aliases": ["Al"],
        },
        tmp_path,
    )
    assert (r.kind, r.title, r.text, r.kind_hint, r.tags) == (
        kind,
        "N",
        "D",
        "summary",
        ("alias:Al",),
    )


def test_entity_without_description_is_skipped_but_names_a_fact(tmp_path: Path) -> None:
    d = folder(
        tmp_path,
        entities_jsonl=[{"external_id": "a", "name": "Ann"}, {"external_id": "b", "name": "Bo"}],
        facts_jsonl=[
            {"external_id": "f", "subject_ref": "a", "predicate": "knows", "object_ref": "b"}
        ],
    )
    recs, rep = run(d)
    assert [r.text for r in recs if r.kind != "link"] == ["Ann knows Bo"]
    assert rep.reasons["entities.jsonl: no description"] == 2


def test_fact_is_a_claim_and_a_link(tmp_path: Path) -> None:
    d = folder(
        tmp_path,
        facts_jsonl=[
            {
                "external_id": "f",
                "subject_ref": "a",
                "predicate": "p",
                "object_ref": "b",
                "fact_text": "A p B",
                "valid_at": "2026-01-02",
            }
        ],
    )
    claim, link = run(d)[0]
    assert (claim.kind, claim.text, claim.valid_from, claim.time_source) == (
        "claim",
        "A p B",
        "2026-01-02",
        "world",
    )
    assert (link.kind, link.source_id, link.links) == ("link", "a->b", (memrec.Link("b", "p"),))


def test_fact_without_text_or_predicate_is_skipped(tmp_path: Path) -> None:
    recs, rep = run(folder(tmp_path, facts_jsonl=[{"external_id": "f", "subject_ref": "a"}]))
    assert recs == [] and rep.reasons == {"facts.jsonl: no text": 1}


def test_status_and_inference_rules(tmp_path: Path) -> None:
    def m(**kw: Any) -> Record:
        d = tmp_path / str(len(list(tmp_path.iterdir())))
        d.mkdir()
        return one("memories_jsonl", {"external_id": "m", "content": "c", **kw}, d)

    assert m(invalidated_by="n").links == (memrec.Link("n", "invalidated_by"),)
    assert m(invalidated_by="n").status == "past"
    assert m(valid_to="2026-01-01").status == "past"
    assert m(invalid_at="2026-01-01").valid_to == "2026-01-01"
    assert m(confidence={"outcome": "contradicted"}).status == "held"
    assert m(confidence=0.4).status == "live"  # the 0.1 bare number
    assert m(evidence=[{"role": "inferred", "ref": "x"}]).inference
    assert m(ai_involvement="none").origin == "human" and m().origin == "ai"
    assert m(semantic_kind="procedure").kind == "playbook"
    assert (m(semantic_kind="commitment").kind_hint, m(categories=["Health"]).tier_hint) == (
        "goal",
        "private",
    )
    assert m(scope={"user_id": "u", "run_id": "r"}).scope == {"user": "u", "session": "r"}


def test_memory_block_is_a_page(tmp_path: Path) -> None:
    r = one(
        "memory_blocks_jsonl",
        {"external_id": "b", "label": "human", "value": "V", "limit": 5},
        tmp_path,
    )
    assert (r.kind, r.title, r.text, r.kind_hint, r.extra["limit"]) == (
        "page",
        "human",
        "V",
        "profile",
        "5",
    )


def test_raw_nodes(tmp_path: Path) -> None:
    d = folder(
        tmp_path,
        nodes_jsonl=[
            {"id": "1", "type": "Entity", "name": "N", "description": "D", "is_a": "person"},
            {"kind": "raw_node", "properties": {"id": "2", "type": "Triplet", "text": "A b C"}},
            {"id": "3", "type": "DocumentChunk"},
            {"id": "4", "type": "TextDocument"},
        ],
    )
    recs, rep = run(d)
    assert [(r.kind, r.text) for r in recs] == [("person", "D"), ("claim", "A b C")]
    assert dict(rep.reasons) == {
        "nodes.jsonl: chunk dropped": 1,
        "nodes.jsonl: node type not mapped": 1,
    }


def test_unknown_kind_and_odd_lines(tmp_path: Path) -> None:
    (tmp_path / "memories.jsonl").write_bytes(
        b'{"kind":"gizmo","external_id":"1"}\n\n[1]\n{"external_id":"2","content":"ok"}\n'
    )
    recs, rep = run(tmp_path)
    assert [r.text for r in recs] == ["ok"] and rep.unknown_kinds == {"gizmo": 1}
    assert (rep.blank, rep.lines, rep.skipped) == (1, 4, 2)


def test_newer_major_version_is_refused(tmp_path: Path) -> None:
    d = folder(
        tmp_path,
        manifest_json={"cogx_version": "1.0"},
        memories_jsonl=[{"external_id": "m", "content": "c"}],
    )
    recs, rep = run(d)
    assert recs == [] and rep.reasons == {"newer cogx version": 1}


def test_odd_version_is_read_on(tmp_path: Path) -> None:
    d = folder(
        tmp_path,
        manifest_json={"cogx_version": "beta"},
        memories_jsonl=[{"external_id": "m", "content": "c"}],
    )
    assert len(run(d)[0]) == 1


# ---- poisoned and bounded ----


def test_poisoned_archive_yields_only_safe_records() -> None:
    recs, rep = run(FIX / "poisoned")
    assert sorted(rep.reasons) == [
        "memories.jsonl: bad json",
        "memories.jsonl: not utf-8",
        "nodes.jsonl: node type not mapped",
    ]
    assert {"embedding", "vector", "password", "token", "api_key", "tool_code"} <= set(
        rep.forbidden
    )
    for r in recs:
        d = memrec.to_dict(r)
        assert not memrec.FORBIDDEN & {k.lower() for k in d}
        assert not memrec.FORBIDDEN & {k.lower() for k in d.get("extra", {})}
    assert max(len(t) for r in recs for t in r.tags) <= memrec.MAX_FIELD
    assert all(len(v) <= memrec.MAX_FIELD for r in recs for v in r.scope.values())


def test_missing_path_is_oserror(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        list(mem_cogx.read(tmp_path / "nope"))


def test_a_file_that_is_not_a_zip(tmp_path: Path) -> None:
    p = tmp_path / "x.zip"
    p.write_bytes(b"not a zip")
    recs, rep = run(p)
    assert recs == [] and rep.reasons == {"not a cogx archive": 1}


def zipped(tmp_path: Path, members: list[tuple[str, bytes] | zipfile.ZipInfo]) -> Path:
    p = tmp_path / "a.zip"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        for m in members:
            z.writestr(*((m, b"x") if isinstance(m, zipfile.ZipInfo) else m))
    return p


@pytest.mark.parametrize(
    "name",
    [
        "../memories.jsonl",
        "/memories.jsonl",
        "a/../../memories.jsonl",
        "C:/memories.jsonl",
        "..\\memories.jsonl",
    ],
)
def test_zip_unsafe_names_are_refused(name: str, tmp_path: Path) -> None:
    recs, rep = run(zipped(tmp_path, [(name, MEM), ("memories.jsonl", MEM)]))
    assert len(recs) == 1 and rep.reasons == {"unsafe path in archive": 1}


def test_zip_link_member_is_refused(tmp_path: Path) -> None:
    zi = zipfile.ZipInfo("memories.jsonl")
    zi.external_attr = 0o120777 << 16
    recs, rep = run(zipped(tmp_path, [zi]))
    assert recs == [] and rep.reasons == {"link in archive": 1}


def test_zip_layout_depth_and_duplicates(tmp_path: Path) -> None:
    recs, rep = run(
        zipped(
            tmp_path,
            [("top/memories.jsonl", MEM), ("a/b/facts.jsonl", MEM), ("memories.jsonl", MEM)],
        )
    )
    assert len(recs) == 1 and rep.reasons == {"duplicate member": 1}  # a/b/ is too deep


def test_zip_permissions_member_is_not_read(tmp_path: Path) -> None:
    recs, rep = run(zipped(tmp_path, [("permissions.json", b'{"owner":{"email":"x@y.test"}}')]))
    assert recs == [] and rep.reasons == {"permissions.json is never read": 1}


def test_zip_entry_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mem_cogx, "MAX_ENTRIES", 1)
    recs, rep = run(zipped(tmp_path, [("a", b""), ("b", b"")]))
    assert recs == [] and rep.truncated


def test_zip_bomb_stops_at_the_total_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    p = zipped(tmp_path, [("memories.jsonl", MEM * 2000)])
    monkeypatch.setattr(memrec, "MAX_TOTAL", 5000)
    recs, rep = run(p)
    assert rep.truncated and 0 < len(recs) < 2000


def test_swallowed_long_lines_count_against_the_shared_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(memrec, "MAX_LINE", 100)
    monkeypatch.setattr(memrec, "MAX_TOTAL", 1000)
    (tmp_path / "documents.jsonl").write_bytes(b"x" * 800 + b"\n")
    (tmp_path / "memories.jsonl").write_bytes(b"y" * 800 + b"\n" + MEM)
    recs, rep = run(tmp_path)
    assert rep.truncated and recs == []


def test_folder_symlink_is_not_followed(tmp_path: Path) -> None:
    target = tmp_path / "outside.jsonl"
    target.write_bytes(MEM)
    d = tmp_path / "arc"
    d.mkdir()
    try:
        (d / "memories.jsonl").symlink_to(target)
    except OSError:
        pytest.skip("no symlinks here")
    recs, rep = run(d)
    assert recs == [] and rep.reasons == {"link not followed": 1}
