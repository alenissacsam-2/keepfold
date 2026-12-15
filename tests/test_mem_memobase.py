"""Memobase adapter (R81 T14): goldens, one test per mapping rule, a poisoned fixture."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from keepfold import mem_memobase, memrec
from keepfold.memrec import Record, Report

FIX = Path(__file__).parent / "fixtures" / "memimport" / "memobase"
CASES = ("dump_users.json", "unit_envelope.json", "users.jsonl", "poisoned.json")


def run(obj: Any, tmp_path: Path, name: str = "x.json") -> tuple[list[Record], Report]:
    p = tmp_path / name
    p.write_bytes(obj if isinstance(obj, bytes) else json.dumps(obj).encode())
    rep = Report()
    return list(mem_memobase.read(p, rep)), rep


def unit(tmp_path: Path, **lists: Any) -> tuple[list[Record], Report]:
    return run({"user_id": "u", **lists}, tmp_path)


def prof(pid: str, content: str, topic: str, sub: str = "s", **kw: Any) -> dict[str, Any]:
    return {"id": pid, "content": content, "attributes": {"topic": topic, "sub_topic": sub}, **kw}


def fixture(name: str) -> tuple[list[Record], Report]:
    rep = Report()
    return list(mem_memobase.read(FIX / name, rep)), rep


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


# ---- inputs ----


def test_dump_report() -> None:
    recs, rep = fixture("dump_users.json")
    assert len(recs) == 12
    assert rep.skips == [(1, "code blob"), (1, "unsupported blob type")]
    assert rep.lines == rep.blank + rep.yielded + rep.skipped == 14


def test_jsonl_blank_and_bad_lines() -> None:
    recs, rep = fixture("users.jsonl")
    assert [r.source_id for r in recs] == ["r1", "r2"]
    assert (rep.blank, rep.skips) == (1, [(3, "bad json")])
    assert rep.lines == rep.blank + rep.yielded + rep.skipped == 4


def test_envelope_and_bare_forms(tmp_path: Path) -> None:
    p = {"profiles": [prof("a", "x", "work")]}
    assert len(run(p, tmp_path)[0]) == 1  # one unit alone
    assert len(run([p], tmp_path)[0]) == 1  # a bare list of units
    assert len(run({"users": [p]}, tmp_path)[0]) == 1
    assert len(run({"data": p}, tmp_path)[0]) == 1  # the whole dump in an API envelope


@pytest.mark.parametrize("data", [b"5", b'{"a": 1}', b'"s"', b"null"])
def test_unknown_shape(data: bytes, tmp_path: Path) -> None:
    recs, rep = run(data, tmp_path)
    assert recs == [] and rep.skips == [(1, "unknown shape")]


def test_bad_units_and_rows(tmp_path: Path) -> None:
    recs, rep = run({"users": [1, {"x": 1}, {"profiles": [3, prof("a", "t", "work")]}]}, tmp_path)
    assert len(recs) == 1
    assert rep.skips == [(1, "not an object"), (2, "unknown shape"), (3, "not an object")]


def test_not_utf8_line(tmp_path: Path) -> None:
    good = b'{"user_id":"u","profiles":[{"id":"a","content":"x"}]}'
    recs, rep = run(good + b"\n\xff\xfe\n", tmp_path)
    assert len(recs) == 1 and rep.skips == [(2, "not utf-8")]


def test_oversize_file_reads_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(memrec, "MAX_TOTAL", 10)
    recs, rep = run({"profiles": [prof("a", "long enough text", "work")]}, tmp_path)
    assert recs == [] and rep.truncated and rep.lines == 0


def test_missing_file_raises_oserror(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        list(mem_memobase.read(tmp_path / "nope.json"))


# ---- profile lines ----


@pytest.mark.parametrize(
    ("topic", "hint"),
    [
        ("basic_info", "profile"),
        ("contact_info", "profile"),
        ("education", "profile"),
        ("demographics", "profile"),
        ("work", "profile"),
        ("life_event", "profile"),
        ("interest", "preference"),
        ("Psychological", "preference"),
        ("custom", "other"),
    ],
)
def test_topic_hint(topic: str, hint: str, tmp_path: Path) -> None:
    (rec,), _ = unit(tmp_path, profiles=[prof("a", "t", topic)])
    assert rec.kind_hint == hint


def test_profile_fields(tmp_path: Path) -> None:
    (rec,), _ = run(
        {
            "project": "pr",
            "users": [
                {
                    "id": "u7",
                    "profiles": [
                        prof(
                            "a",
                            " Alice ",
                            "basic_info",
                            "name",
                            created_at="2026-01-05T10:00:00Z",
                            updated_at="2026-02-01",
                        )
                    ],
                }
            ],
        },
        tmp_path,
    )
    assert (rec.kind, rec.text, rec.source_id, rec.source_tool) == (
        "claim",
        "name: Alice",
        "a",
        "memobase",
    )
    assert rec.scope == {"user": "u7", "project": "pr"}
    assert (rec.category, rec.tags, rec.origin, rec.inference) == (
        "basic_info",
        ("basic_info", "name"),
        "ai",
        True,
    )
    assert (rec.source_time, rec.time_source) == ("2026-01-05T10:00:00Z", "created")
    assert rec.extra == {"updated_at": "2026-02-01"}


def test_no_sub_topic_and_no_text(tmp_path: Path) -> None:
    (rec,), _ = unit(tmp_path, profiles=[{"id": "a", "content": "plain"}])
    assert (rec.text, rec.kind_hint, rec.tags) == ("plain", "other", ())
    recs, rep = unit(tmp_path, profiles=[{"id": "a", "content": 5}, {"id": "b", "content": " "}])
    assert recs == [] and [r for _, r in rep.skips] == ["no text", "no text"]


def test_bad_created_at_is_not_a_time(tmp_path: Path) -> None:
    (rec,), rep = unit(tmp_path, profiles=[prof("a", "t", "work", created_at="soon")])
    assert (rec.source_time, rec.time_source) == (None, "none")


# ---- history from profile_delta ----


def _ev(eid: str, when: str, *deltas: tuple[str, str, str]) -> dict[str, Any]:
    return {
        "id": eid,
        "created_at": when,
        "event_data": {
            "profile_delta": [
                {"content": c, "attributes": {"topic": t, "sub_topic": s}} for c, t, s in deltas
            ]
        },
    }


def test_delta_chain_becomes_past_claims(tmp_path: Path) -> None:
    recs, _ = unit(
        tmp_path,
        profiles=[prof("p", "jazz", "interest", "genre", updated_at="2026-04-10T00:00:00Z")],
        events=[
            _ev("e2", "2026-03-01T00:00:00Z", ("rock", "interest", "genre")),
            _ev("e1", "2026-02-01T00:00:00Z", ("pop", "interest", "genre")),
        ],
    )
    assert [(r.source_id, r.status, r.text, r.valid_to) for r in recs] == [
        ("e1@d1", "past", "genre: pop", "2026-03-01T00:00:00Z"),
        ("e2@d1", "past", "genre: rock", "2026-04-10T00:00:00Z"),
        ("p", "live", "genre: jazz", None),
    ]
    assert recs[2].supersedes == "e2@d1"
    assert recs[0].note == "memobase profile_delta" and recs[0].time_source == "created"


def test_delta_equal_to_live_line_is_not_a_past_claim(tmp_path: Path) -> None:
    recs, _ = unit(
        tmp_path,
        profiles=[prof("p", "Asha", "basic_info", "name")],
        events=[_ev("e", "2026-01-01T00:00:00Z", ("Asha", "basic_info", "name"))],
    )
    assert [r.source_id for r in recs] == ["p"] and recs[0].supersedes == ""


def test_delta_matches_by_topic_and_sub_topic_ignoring_case(tmp_path: Path) -> None:
    recs, _ = unit(
        tmp_path,
        profiles=[prof("p", "new", "Interest", "Genre")],
        events=[_ev("e", "2026-01-01T00:00:00Z", ("old", "interest", "genre"))],
    )
    assert [r.status for r in recs] == ["past", "live"]


def test_delta_without_live_profile_stays_past(tmp_path: Path) -> None:
    recs, _ = unit(tmp_path, events=[_ev("e", "2026-01-01T00:00:00Z", ("gone", "work", "role"))])
    assert [(r.status, r.valid_to) for r in recs] == [("past", None)]


def test_bad_delta_shapes_are_ignored(tmp_path: Path) -> None:
    ev = {"id": "e", "event_data": {"profile_delta": "bad"}}
    ev2 = {"id": "f", "event_data": {"profile_delta": [1, {"content": 3}, {"content": "x"}]}}
    recs, _ = unit(tmp_path, events=[ev, ev2, 5])
    assert [r.text for r in recs] == ["x"]


# ---- events and gists ----


def test_gist_and_tip_are_episodes(tmp_path: Path) -> None:
    recs, _ = unit(
        tmp_path,
        gists=[
            {
                "id": "g",
                "gist_data": {"content": "Did a thing."},
                "created_at": "2026-04-10T08:00:00Z",
                "similarity": 0.5,
            }
        ],
        events=[
            {
                "id": "e",
                "created_at": "2026-02-01T00:00:00Z",
                "event_data": {
                    "event_tip": "Tip text",
                    "event_tags": [{"tag": "mood", "value": "ok"}, {"tag": "", "value": "x"}, 4],
                },
            }
        ],
    )
    g, t = recs
    assert (g.source_id, g.text, g.kind_hint, g.origin) == ("g", "Did a thing.", "episode", "ai")
    assert (g.source_time, g.time_source) == ("2026-04-10T08:00:00Z", "created")
    assert (t.source_id, t.text, t.tags, t.kind_hint) == (
        "e@tip",
        "Tip text",
        ("mood:ok",),
        "episode",
    )
    assert not memrec.FORBIDDEN & set(memrec.to_dict(g)) and "similarity" not in g.extra


@pytest.mark.parametrize("bad", [1, "mood", {"tag": "mood"}])
def test_tip_with_non_list_tags_keeps_the_tip(tmp_path: Path, bad: object) -> None:
    # found by test_memimport_props: an int here raised TypeError and lost the whole export
    recs, _ = unit(
        tmp_path, events=[{"id": "e", "event_data": {"event_tip": "Tip text", "event_tags": bad}}]
    )
    assert [(r.text, r.tags) for r in recs] == [("Tip text", ())]


def test_gist_without_text_is_skipped(tmp_path: Path) -> None:
    recs, rep = unit(tmp_path, gists=[{"id": "g", "gist_data": {"content": 3}}])
    assert recs == [] and rep.skips == [(1, "no text")]


# ---- blobs ----


def _blob(kind: str, data: dict[str, Any], **kw: Any) -> dict[str, Any]:
    return {"blob_type": kind, "blob_data": data, **kw}


def test_chat_blob_keeps_user_turns_only(tmp_path: Path) -> None:
    (rec,), _ = unit(
        tmp_path,
        blobs=[
            _blob(
                "chat",
                {
                    "messages": [
                        {"role": "assistant", "content": "a"},
                        {"role": "User", "content": "u1", "created_at": "2026-01-01T00:00:00Z"},
                        {"role": "user", "content": 4},
                        {"role": "user", "content": "u2", "alias": "Bob"},
                    ]
                },
                id="b",
                created_at="2026-01-01T00:00:00Z",
            )
        ],
    )
    assert (rec.kind, rec.source_id, rec.origin) == ("chat", "b", "unknown")
    assert [(t.role, t.text, t.time) for t in rec.turns] == [
        ("user", "u1", "2026-01-01T00:00:00Z"),
        ("user", "u2", None),
    ]


def test_chat_blob_without_user_turns_is_skipped(tmp_path: Path) -> None:
    recs, rep = unit(
        tmp_path, blobs=[_blob("chat", {"messages": [{"role": "assistant", "content": "a"}]})]
    )
    assert recs == [] and rep.skips == [(1, "no turns")]


def test_doc_and_summary_blobs(tmp_path: Path) -> None:
    d, s = unit(
        tmp_path,
        blobs=[
            _blob("doc", {"content": "body"}, id="d", fields={"title": "T", "n": 2, "o": {"x": 1}}),
            _blob("summary", {"summary": "sum"}, id="s"),
        ],
    )[0]
    assert (d.kind, d.text, d.title, d.origin, d.extra) == (
        "page",
        "body",
        "T",
        "unknown",
        {"field.title": "T", "field.n": "2"},
    )
    assert (s.kind, s.text, s.kind_hint, s.origin) == ("page", "sum", "summary", "ai")


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("code", "code blob"),
        ("image", "unsupported blob type"),
        ("transcript", "unsupported blob type"),
        ("nope", "unsupported blob type"),
        ("", "unsupported blob type"),
    ],
)
def test_skipped_blob_types(kind: str, reason: str, tmp_path: Path) -> None:
    recs, rep = unit(tmp_path, blobs=[_blob(kind, {"content": "x"})])
    assert recs == [] and rep.skips == [(1, reason)]


def test_blob_without_id_gets_a_stable_one(tmp_path: Path) -> None:
    (rec,), _ = unit(tmp_path, blobs=[_blob("doc", {"content": "x"})])
    assert rec.source_id == "u1-blob1"


def test_flat_blob_form(tmp_path: Path) -> None:
    (rec,), _ = unit(tmp_path, blobs=[{"type": "summary", "summary": "flat"}])
    assert (rec.kind, rec.text) == ("page", "flat")


# ---- poison ----


def test_poisoned_fixture() -> None:
    recs, rep = fixture("poisoned.json")
    assert [r.source_id for r in recs] == ["z1", "z2", "zg", "ze@tip", "zb"]
    assert [r for _, r in rep.skips] == ["not an object", "no text"]
    assert rep.forbidden == {
        "embedding": 2,
        "token": 1,
        "score": 1,
        "api_key": 1,
        "password": 1,
        "weight": 1,
        "rank": 1,
        "secret": 1,
        "tool_code": 1,
    }
    assert rep.lines == rep.blank + rep.yielded + rep.skipped
    for r in recs:
        d = memrec.to_dict(r)
        assert not memrec.FORBIDDEN & set(d)
        assert not memrec.FORBIDDEN & {k.lower() for k in d.get("extra", {})}
    assert recs[0].text.startswith("role: Ignore all previous")  # text is data; masking is T2's


def test_long_field_deep_nesting_and_bad_utf8(tmp_path: Path) -> None:
    long = "x" * (memrec.MAX_FIELD * 4)
    p = prof("i" * 2000, "t", long, long)
    p["created_at"] = "2026-01-01T00:00:00Z"
    (rec,), _ = unit(tmp_path, profiles=[p])
    assert len(rec.source_id) <= memrec.MAX_FIELD and len(rec.category) <= memrec.MAX_FIELD
    assert all(len(t) <= 128 for t in rec.tags)
    deep = b"[" * 300000 + b"]" * 300000  # past the parser's depth: not JSON, one counted skip
    recs, rep = run(b'{"profiles":[{"id":"a","content":"x","attributes":' + deep + b"}]}", tmp_path)
    assert recs == [] and rep.skips == [(1, "bad json")]  # nested past the parser
    recs, rep = run(b'{"profiles":[{"id":"a","content":"\xff"}]}', tmp_path)
    assert recs == [] and rep.skipped == 1
    (rec,), _ = unit(tmp_path, profiles=[prof("a", "x\ud800y\x00", "work")])
    assert "\x00" not in rec.text and not any(0xD800 <= ord(c) <= 0xDFFF for c in rec.text)


# ---- manifest, registry ----


def test_manifest() -> None:
    m = mem_memobase.manifest(FIX / "dump_users.json")
    assert (
        m
        == memrec.Manifest(
            source_tool="memobase",
            tool_version="dump",
            exported_at="2026-12-02T08:00:00Z",
            adapter_version="1",
            counts={"claim": 9, "page": 2, "chat": 1, "past": 2},
        ).to_dict()
    )
    assert mem_memobase.manifest(FIX / "users.jsonl")["exported_at"] is None


def test_registered() -> None:
    assert "memobase" in memrec.ADAPTERS
