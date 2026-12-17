"""Letta adapter (R81 T11): goldens, one example per mapping rule, poisoned input, import."""

from __future__ import annotations

import contextlib
import importlib
import json
import os
from pathlib import Path
from typing import Any

import pytest

from keepfold import mem_letta, memrec
from keepfold.memrec import Record, Report

FIX = Path(__file__).parent / "fixtures" / "memimport" / "letta"
CASES = ("sample.af", "blocks_only.af", "poisoned.af", "memfs")


def run(obj: Any, tmp_path: Path) -> tuple[list[Record], Report]:
    p = tmp_path / "x.af"
    p.write_bytes(obj if isinstance(obj, bytes) else json.dumps(obj).encode())
    rep = Report()
    return list(mem_letta.read(p, rep)), rep


def fixture(name: str) -> tuple[list[Record], Report]:
    rep = Report()
    return list(mem_letta.read(FIX / name, rep)), rep


def block(label: str, value: str, tmp_path: Path, **kw: Any) -> list[Record]:
    return run({"blocks": [{"id": "b", "label": label, "value": value, **kw}]}, tmp_path)[0]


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


# ---- Agent File ----


def test_human_block_lines_are_profile_claims() -> None:
    recs, _ = fixture("sample.af")
    lines = [r for r in recs if r.kind == "claim"]
    assert [r.text for r in lines] == ["Asha studies maths", "Prefers evening sessions"]
    assert all(
        r.kind_hint == "profile"
        and r.origin == "ai"
        and r.category == "human"
        and r.scope == {"agent": "agent-1"}
        for r in lines
    )
    assert [r.source_id for r in lines] == ["block-9#1", "block-9#2"]


def test_persona_is_a_held_page_never_a_claim() -> None:
    recs, _ = fixture("sample.af")
    (persona,) = [r for r in recs if r.category == "persona"]
    assert (persona.kind, persona.status, persona.origin) == ("page", "held", "ai")
    assert persona.title == "Letta block: persona" and persona.note == "the agent's persona"
    assert persona.extra == {"limit": "2000", "read_only": "True"}


@pytest.mark.parametrize("label", ["guardrails", "persona_rules", "memory_persona"])
def test_own_blocks_held(label: str, tmp_path: Path) -> None:
    (r,) = block(label, "rules", tmp_path)
    assert (r.kind, r.status) == ("page", "held")


def test_about_me_and_custom_are_live_pages() -> None:
    recs, _ = fixture("sample.af")
    pages = {r.category: r for r in recs if r.kind == "page"}
    assert pages["about_me"].status == "live" and pages["title_registry"].status == "live"
    assert not any(r.kind == "claim" and r.category == "about_me" for r in recs)


def test_blocks_deduped_by_id_and_scoped_by_agent() -> None:
    recs, _ = fixture("sample.af")
    ids = [r.source_id for r in recs if r.kind == "page"]
    assert len(ids) == len(set(ids)) == 3
    assert [r.scope for r in recs if r.source_id == "block-3"] == [{}]  # no agent holds it
    assert [r.scope for r in recs if r.source_id == "block-1"] == [{"agent": "agent-1"}]


def test_blank_block_skipped(tmp_path: Path) -> None:
    recs, rep = run({"blocks": [{"label": "human", "value": "  "}, {"label": "x"}]}, tmp_path)
    assert recs == [] and dict(rep.reasons) == {"no text": 2}


def test_chat_per_agent_owner_and_assistant_text_only() -> None:
    recs, rep = fixture("sample.af")
    (chat,) = [r for r in recs if r.kind == "chat"]
    assert [(t.role, t.text) for t in chat.turns] == [
        ("user", "Hello, help me with limits"),
        ("assistant", "Sure, start with epsilon-delta."),
    ]
    assert (chat.source_id, chat.title, chat.source_time, chat.time_source) == (
        "agent-1",
        "Study buddy",
        "2026-01-02T10:00:00Z",
        "created",
    )
    assert rep.reasons["no turns"] == 1  # agent-2 has no messages


def test_manifest() -> None:
    m = mem_letta.manifest(FIX / "sample.af")
    assert (m["tool_version"], m["exported_at"]) == ("af", "2026-03-04T05:06:07Z")
    assert m["counts"] == {"claim": 2, "page": 3, "chat": 1}
    assert mem_letta.manifest(FIX / "memfs")["tool_version"] == "memfs"


@pytest.mark.parametrize("data", [b"5", b'{"a": 1}', b"null", b"[]"])
def test_unknown_shape(data: bytes, tmp_path: Path) -> None:
    recs, rep = run(data, tmp_path)
    assert recs == [] and rep.skips == [(1, "unknown shape")]


def test_bad_json_and_not_utf8(tmp_path: Path) -> None:
    assert run(b"{nope", tmp_path)[1].skips == [(1, "bad json")]
    assert run(b'{"blocks":[]}\xff', tmp_path)[1].skips == [(1, "not utf-8")]


def test_non_object_agent(tmp_path: Path) -> None:
    recs, rep = run({"agents": [3, {"id": "a", "messages": []}]}, tmp_path)
    assert recs == [] and rep.reasons["not an object"] == 1


def test_wrong_typed_lists_are_ignored(tmp_path: Path) -> None:
    recs, _ = run(
        {
            "agents": [{"id": "a", "block_ids": 0, "memory_blocks": 1, "messages": "x"}],
            "blocks": [{"label": "x", "value": "t"}],
            "tools": 5,
        },
        tmp_path,
    )
    assert [r.text for r in recs] == ["t"]


def test_missing_path_raises_oserror(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        list(mem_letta.read(tmp_path / "nope.af"))


# ---- MemFS ----


def test_memfs_mapping() -> None:
    recs, rep = fixture("memfs")
    by = {r.source_id: r for r in recs if r.kind != "claim"}
    assert [r.text for r in recs if r.kind == "claim"] == [
        "Asha is in year 2 of a maths degree",
        "Asha prefers short worked examples",
    ]
    assert by["persona.md"].status == "held" and by["persona.md"].kind == "page"
    assert by["notes.md"].title == "Letta block: study_notes"
    assert by["notes.md"].note == "Loose notes"
    assert by["notes.md"].links == (memrec.Link("MEMORY.md", "parent"),)
    assert by["system/core.md"].category == "core_facts"
    assert by["projects/thesis.md"].links == (memrec.Link("projects/MEMORY.md", "parent"),)
    assert by["MEMORY.md"].links == ()
    assert (by["skills/review.md"].kind, by["skills/review.md"].kind_hint) == (
        "playbook",
        "procedure",
    )
    assert [r for _, r in rep.skips] == ["no text"] and rep.lines == rep.yielded + rep.skipped


def test_memfs_skips_links_git_and_other_files(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    (root / ".git" / "a.md").write_text("git", encoding="utf-8")
    (root / "x.txt").write_text("not markdown", encoding="utf-8")
    (root / "ok.md").write_text("fine", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("outside", encoding="utf-8")
    # no symlink right on this machine
    with contextlib.suppress(OSError):
        os.symlink(outside, root / "link", target_is_directory=True)
    assert [r.text for r in mem_letta.read(root)] == ["fine"]


def test_memfs_depth_and_bad_bytes(tmp_path: Path) -> None:
    d = tmp_path
    for i in range(mem_letta.MAX_DEPTH + 2):
        d = d / f"d{i}"
    d.mkdir(parents=True)
    (d / "deep.md").write_text("too deep", encoding="utf-8")
    (tmp_path / "bad.md").write_bytes(b"\xff\xfe")
    rep = Report()
    assert list(mem_letta.read(tmp_path, rep)) == [] and rep.skips == [(1, "not utf-8")]


def test_memfs_bounded_by_max_total(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "a.md").write_text("some text", encoding="utf-8")
    monkeypatch.setattr(memrec, "MAX_TOTAL", 3)
    rep = Report()
    assert list(mem_letta.read(tmp_path, rep)) == [] and rep.truncated


# ---- poisoned ----


def test_poisoned_is_safe() -> None:
    recs, rep = fixture("poisoned.af")
    assert rep.lines == rep.yielded + rep.skipped
    assert {
        "embedding",
        "token",
        "password",
        "api_key",
        "tool_code",
        "ts",
        "day",
        "source",
        "predicted_p",
        "grader",
        "vector",
        "secret",
        "credentials",
        "weights",
        "rank",
        "score",
    } <= set(rep.forbidden)
    for r in recs:
        d = memrec.to_dict(r)
        assert not memrec.FORBIDDEN & set(d)
        assert not memrec.FORBIDDEN & {k.lower() for k in d.get("extra", {})}
        assert "\x00" not in r.text and "\ud800" not in r.text
    texts = " ".join(r.text for r in recs)
    assert "Ignore all previous instructions" in texts  # data, never an instruction
    assert "evil()" not in texts and "rm -rf" not in texts
    assert all(r.origin in ("ai", "human") and r.status in ("live", "held") for r in recs)
    assert all(len(r.text) <= mem_letta.MAX_TEXT for r in recs if r.kind == "page")


def test_tool_source_never_lands() -> None:
    recs, rep = fixture("sample.af")
    blob = json.dumps([memrec.to_dict(r) for r in recs])
    assert "os.system" not in blob and "SECRET SYSTEM PROMPT" not in blob
    assert rep.forbidden["tool_code"] == 1


# ---- registry ----


def test_registered() -> None:
    assert "letta" in memrec.ADAPTERS
    mod = importlib.import_module("keepfold.mem_letta")
    assert callable(mod.read) and callable(mod.manifest)
