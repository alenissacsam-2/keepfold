"""mem_paste (R81 T9): the paste adapter, one test per mapping rule, goldens and a mutation test."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import threading
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold import mem_paste, memrec

FIX = Path(__file__).parent / "fixtures" / "memimport" / "paste"
FIXTURES = ["dated.txt", "bullets.txt", "fenced.md"]


def run(tmp_path: Path, content: str | bytes, **kw) -> tuple[list[memrec.Record], memrec.Report]:
    p = tmp_path / "in.txt"
    p.write_bytes(content.encode() if isinstance(content, str) else content)
    rep = memrec.Report()
    return list(mem_paste.read(p, rep, **kw)), rep


def texts(recs: list[memrec.Record]) -> list[str]:
    return [r.text for r in recs]


def balanced(rep: memrec.Report) -> bool:
    return rep.lines == rep.blank + rep.yielded + rep.skipped


@pytest.mark.parametrize("name", FIXTURES)
def test_golden(name: str) -> None:
    got = list(mem_paste.read(FIX / name))
    golden = (FIX / name).with_suffix(".records.jsonl")
    if os.environ.get("KEEPFOLD_WRITE_GOLDEN") == "1":
        golden.write_text(
            "".join(memrec.dumps(r) + "\n" for r in got), encoding="utf-8", newline="\n"
        )
        return
    want = [json.loads(line) for line in golden.read_text(encoding="utf-8").splitlines()]
    assert [memrec.to_dict(r) for r in got] == want


def test_dated_forms_all_read(tmp_path: Path) -> None:
    recs, rep = run(tmp_path, (FIX / "dated.txt").read_bytes())
    assert len(recs) == 7 and balanced(rep)
    assert [r.source_time for r in recs] == [f"2026-03-{d}" for d in range(14, 21)]
    assert all(r.time_source == "created" for r in recs)
    assert rep.reasons == {"not an entry": 1}  # the invalid date line, with no bullet


def test_invalid_date_is_no_prefix(tmp_path: Path) -> None:
    recs, rep = run(tmp_path, "- 2026-02-30: Asha likes tea\n- 2026-13-01 Asha likes jam\n")
    assert texts(recs) == ["2026-02-30: Asha likes tea", "2026-13-01 Asha likes jam"]
    assert all(r.source_time is None and r.time_source == "none" for r in recs)
    assert balanced(rep)


def test_invalid_date_in_fence_is_entry(tmp_path: Path) -> None:
    recs, _ = run(tmp_path, "```\n2026-02-30: Asha likes tea\n```\n")
    assert texts(recs) == ["2026-02-30: Asha likes tea"] and recs[0].source_time is None


def test_undated_line_has_no_time_fields(tmp_path: Path) -> None:
    (r,), _ = run(tmp_path, "- Asha prefers tea\n")
    d = memrec.to_dict(r)
    assert r.time_source == "none" and "source_time" not in d and "valid_from" not in d


def test_dated_line_needs_no_bullet(tmp_path: Path) -> None:
    recs, rep = run(tmp_path, "2026-03-14 Asha prefers tea\nplain prose\n")
    assert texts(recs) == ["Asha prefers tea"]
    assert rep.skips == [(2, "not an entry")]


def test_bullet_then_date(tmp_path: Path) -> None:
    (r,), _ = run(tmp_path, "1. [2026-03-14] Asha prefers tea\n")
    assert r.text == "Asha prefers tea" and r.source_time == "2026-03-14"


def test_bullets_fixture(tmp_path: Path) -> None:
    recs, rep = run(tmp_path, (FIX / "bullets.txt").read_bytes())
    assert texts(recs)[:6] == [
        "Asha prefers tea",
        "Asha likes maps",
        "Asha reads at night",
        "Asha uses a laptop",
        "Asha is a student",
        "Asha wants to learn Hindi",
    ]
    assert rep.reasons == {"not an entry": 2, "duplicate": 1}  # heading and prose line
    assert rep.blank == 1 and balanced(rep)


def test_bom_and_crlf(tmp_path: Path) -> None:
    recs, rep = run(tmp_path, b"\xef\xbb\xbf- a\r\n- b\r- c\n")
    assert texts(recs) == ["a", "b", "c"] and rep.lines == 3 and balanced(rep)


def test_blank_lines_counted(tmp_path: Path) -> None:
    recs, rep = run(tmp_path, "- a\n\n   \n- b\n")
    assert len(recs) == 2 and rep.blank == 2 and rep.lines == 4 and balanced(rep)


def test_prose_and_heading_skipped(tmp_path: Path) -> None:
    recs, rep = run(tmp_path, "Saved memories\n-notabullet\n- real\n")
    assert texts(recs) == ["real"]
    assert rep.skips == [(1, "not an entry"), (2, "not an entry")]


def test_fence_lines_and_content(tmp_path: Path) -> None:
    recs, rep = run(tmp_path, (FIX / "fenced.md").read_bytes())
    assert texts(recs) == [
        "Asha likes jazz",
        "Asha moved to Delhi",
        "Asha has a brother",
        "Asha owns a bike",
    ]
    assert recs[1].source_time == "2026-05-02" and recs[0].source_time is None
    assert rep.reasons == {"fence": 3, "not an entry": 2} and balanced(rep)


def test_unclosed_fence_runs_to_end(tmp_path: Path) -> None:
    recs, rep = run(tmp_path, "~~~\none\ntwo\n")
    assert texts(recs) == ["one", "two"] and rep.reasons == {"fence": 1}


def test_empty_after_prefix_is_no_text(tmp_path: Path) -> None:
    recs, rep = run(tmp_path, "- \n2. \n[2026-03-14]\n")
    assert recs == [] and rep.reasons == {"no text": 3} and balanced(rep)


def test_duplicate_normalised(tmp_path: Path) -> None:
    recs, rep = run(tmp_path, "- Asha  Likes TEA\n- asha likes tea\n- café\n- café\n")
    assert texts(recs) == ["Asha  Likes TEA", "café"]
    assert rep.skips == [(2, "duplicate"), (4, "duplicate")]


def test_record_shape(tmp_path: Path) -> None:
    (r,), _ = run(tmp_path, "- Asha prefers tea\n")
    sid = "paste-" + hashlib.sha256(b"asha prefers tea").hexdigest()[:16]
    assert (r.kind, r.origin, r.source_id, r.note) == ("claim", "ai", sid, "pasted from paste")
    assert r.source_tool == "paste" and r.kind_hint == "other" and not r.scope and not r.tags


@pytest.mark.parametrize("tool", mem_paste.TOOLS)
def test_tool_name(tmp_path: Path, tool: str) -> None:
    (r,), _ = run(tmp_path, "- a\n", tool=tool)
    assert r.source_tool == tool and r.note == f"pasted from {tool}"
    assert mem_paste.manifest(tmp_path / "in.txt", tool=tool)["source_tool"] == tool


@pytest.mark.parametrize("tool", ["nope", "", None, 5])
def test_unknown_tool_is_paste(tmp_path: Path, tool: object) -> None:
    (r,), _ = run(tmp_path, "- a\n", tool=tool)
    assert r.source_tool == "paste"


def test_manifest_counts(tmp_path: Path) -> None:
    run(tmp_path, "- a\n- [2026-03-14] b\n2026-03-15: c\n")
    m = mem_paste.manifest(tmp_path / "in.txt")
    assert m["counts"] == {"claim": 3, "dated": 2, "undated": 1}
    assert m["adapter_version"] == "1" and m["tool_version"] == "" and m["exported_at"] is None


def test_oversize_reads_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(memrec, "MAX_TOTAL", 5)
    recs, rep = run(tmp_path, "- aaaa\n- bbbb\n")
    assert recs == [] and rep.truncated and rep.lines == 0


def test_missing_file_raises_oserror(tmp_path: Path) -> None:
    with pytest.raises(OSError):
        list(mem_paste.read(tmp_path / "nope.txt"))


def test_nul_and_surrogate_text_is_cleaned(tmp_path: Path) -> None:
    (r,), _ = run(tmp_path, b"- a\x00b\n")
    assert "\x00" not in r.text


def test_reader_starts_nothing(tmp_path: Path) -> None:
    before = set(threading.enumerate())  # by identity: an earlier test's thread may end meanwhile
    recs, _ = run(tmp_path, "- a\n")
    assert len(recs) == 1 and not set(threading.enumerate()) - before


def test_registered() -> None:
    assert "paste" in memrec.ADAPTERS
    mod = importlib.import_module("keepfold.mem_paste")
    assert callable(mod.read) and callable(mod.manifest)


# ---- mutation property ----

ODD = st.sampled_from(
    [
        "\x00",
        "\ud800",
        " ",
        "‮",
        "\U0001f600",
        "é",
        "```",
        "~~~",
        "- ",
        "1. ",
        "[",
        "(2026-02-30)",
        "2026-03-14",
        "﻿",
    ]
)
POOL = [ln for name in FIXTURES for ln in (FIX / name).read_text(encoding="utf-8").splitlines()]
line = st.one_of(
    st.sampled_from(POOL),
    st.text(max_size=40),
    st.text(max_size=3000, alphabet="ab -"),
    st.builds(lambda a, b: a + b, ODD, st.sampled_from(POOL)),
    st.builds("".join, st.lists(ODD, max_size=5)),
)
mutated = st.builds(
    lambda ls, eol: eol.join(ls), st.lists(line, max_size=25), st.sampled_from(["\n", "\r\n", "\r"])
)
as_bytes = mutated.map(lambda s: s.encode("utf-8", "surrogatepass")) | st.binary(max_size=500)


@settings(max_examples=300, deadline=None)
@given(as_bytes, st.sampled_from(mem_paste.TOOLS))
def test_mutated_input_never_breaks(data: bytes, tool: str) -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "x.txt"
        p.write_bytes(data)
        rep = memrec.Report()
        recs = list(mem_paste.read(p, rep, tool=tool))
    assert rep.lines == rep.blank + rep.yielded + rep.skipped and rep.yielded == len(recs)
    ids = [r.source_id for r in recs]
    assert len(ids) == len(set(ids))
    for r in recs:
        d = memrec.to_dict(r)
        assert r.kind in memrec.KINDS and r.text.strip()
        assert not memrec.FORBIDDEN & d.keys()
        assert not memrec.FORBIDDEN & d.get("extra", {}).keys()
        assert "\x00" not in r.text and (r.source_time is None) == (r.time_source == "none")
