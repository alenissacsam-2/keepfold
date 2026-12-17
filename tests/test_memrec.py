"""memrec (R81 T1): the interchange record, its tolerant reader, the manifest and ADAPTERS.

Examples only; the properties over any input are in test_memrec_props.py."""

from __future__ import annotations

import json
import threading

import pytest

from keepfold import importers, memrec
from keepfold.memrec import Link, Manifest, Record, Report, Turn

FULL = {
    "v": 1,
    "kind": "claim",
    "source_tool": "supermemory",
    "source_id": "mem_1",
    "source_version": "v5",
    "scope": {
        "user": "u1",
        "agent": "a",
        "session": "s",
        "namespace": "ns",
        "org": "o",
        "project": "p",
    },
    "text": "Prefers tea over coffee",
    "title": "Drinks",
    "kind_hint": "preference",
    "category": "food",
    "tags": ["drink", "food"],
    "valid_from": "2026-03-14",
    "valid_to": "2026-09-01T10:30:00+05:30",
    "source_time": 1_700_000_000,
    "expires": "2027-01-01",
    "time_source": "world",
    "status": "held",
    "supersedes": "mem_0",
    "links": [{"id": "mem_2", "rel": "about"}, "mem_3"],
    "origin": "ai",
    "inference": True,
    "tier_hint": "private",
    "extra": {"lang": "en"},
    "note": "no time in source",
}


def line(obj: object) -> bytes:
    return json.dumps(obj).encode()


def read(data: bytes, **caps: int) -> tuple[list[Record], Report]:
    rep = Report()
    return list(memrec.read_bytes(data, rep, **caps)), rep


def test_every_field_round_trips() -> None:
    (rec,), rep = read(line(FULL))
    assert rep.skipped == 0 and rep.yielded == 1
    assert rec == Record(
        v=1,
        kind="claim",
        source_tool="supermemory",
        source_id="mem_1",
        source_version="v5",
        scope=FULL["scope"],
        text="Prefers tea over coffee",
        title="Drinks",
        kind_hint="preference",
        category="food",
        tags=("drink", "food"),
        valid_from="2026-03-14",
        valid_to="2026-09-01T05:00:00Z",
        source_time="2023-11-14T22:13:20Z",
        expires="2027-01-01",
        time_source="world",
        status="held",
        supersedes="mem_0",
        links=(Link("mem_2", "about"), Link("mem_3")),
        origin="ai",
        inference=True,
        tier_hint="private",
        extra={"lang": "en"},
        note="no time in source",
    )
    (again,), _ = read(memrec.dumps(rec).encode())
    assert again == rec


def test_chat_turns() -> None:
    obj = {
        "kind": "chat",
        "source_id": "c1",
        "turns": [
            {"role": "User", "text": "hi", "time": "2026-01-02T03:04:05Z"},
            {"role": "assistant", "text": "  "},
            {"text": "no role"},
            "junk",
            {"role": "user", "text": "late", "time": "not a time"},
        ],
    }
    (rec,), rep = read(line(obj))
    assert rec.turns == (
        Turn("user", "hi", "2026-01-02T03:04:05Z"),
        Turn("unknown", "no role", None),
        Turn("user", "late", None),
    )
    assert rep.bad_times == 1
    (again,), _ = read(memrec.dumps(rec).encode())
    assert again == rec


def test_defaults_are_the_safe_ones() -> None:
    (rec,), _ = read(line({"kind": "claim", "text": "x"}))
    assert (rec.time_source, rec.status, rec.origin, rec.tier_hint, rec.inference) == (
        "none",
        "live",
        "unknown",
        "normal",
        False,
    )
    assert rec.valid_from is None and rec.kind_hint == "other"
    (rec,), _ = read(
        line(
            {
                "kind": "claim",
                "text": "x",
                "status": "archived",
                "tier_hint": "secret",
                "origin": "bot",
                "time_source": "guess",
                "kind_hint": "nonsense",
                "inference": "yes",
            }
        )
    )
    assert (
        rec.status,
        rec.tier_hint,
        rec.origin,
        rec.time_source,
        rec.kind_hint,
        rec.inference,
    ) == ("held", "private", "unknown", "none", "other", False)


@pytest.mark.parametrize(
    "key",
    [
        "id",
        "ts",
        "day",
        "source",
        "predicted_p",
        "grader",
        "grader.client",
        "embedding",
        "score",
        "token",
        "api_key",
        "password",
        "tool_code",
    ],
)
def test_forbidden_keys_are_dropped_and_counted(key: str) -> None:
    obj = {"kind": "claim", "text": "x", "source_id": "s1", key: "FORGED", "extra": {key: "Z"}}
    (rec,), rep = read(line(obj))
    assert rep.forbidden[key] == 2
    assert rec.source_id == "s1" and rec.extra == {}
    assert key not in memrec.to_dict(rec)
    assert "FORGED" not in memrec.dumps(rec) and "Z" not in json.loads(memrec.dumps(rec))


def test_server_stamped_fields_in_a_skipped_line_are_counted_too() -> None:
    _, rep = read(line({"kind": "nope", "id": "01HX", "ts": 1}))
    assert rep.forbidden == {"id": 1, "ts": 1} and rep.skipped == 1


def test_unknown_top_level_scalars_go_to_extra() -> None:
    (rec,), _ = read(
        line(
            {
                "kind": "claim",
                "text": "x",
                "color": "red",
                "n": 3,
                "ok": True,
                "deep": {"a": 1},
                "list": [1],
                "nothing": None,
                "extra": {"color": "blue"},
            }
        )
    )
    assert rec.extra == {"color": "blue", "n": "3", "ok": "True"}


def test_unknown_kind_is_skipped_and_counted() -> None:
    data = b"\n".join(
        [
            line({"kind": "claim", "text": "a"}),
            line({"kind": "Weird", "text": "b"}),
            line({"kind": "weird", "text": "c"}),
            line({"text": "no kind"}),
        ]
    )
    recs, rep = read(data)
    assert len(recs) == 1
    assert rep.unknown_kinds == {"weird": 2}
    assert rep.reasons == {"unknown kind": 2, "no kind": 1}


def test_newer_schema_still_yields_known_fields() -> None:
    (rec,), rep = read(
        line(
            {
                "v": 7,
                "kind": "claim",
                "text": "x",
                "from_the_future": "yes",
                "status": "past",
                "tags": ["t"],
            }
        )
    )
    assert (rec.v, rec.text, rec.status, rec.tags) == (7, "x", "past", ("t",))
    assert rec.extra == {"from_the_future": "yes"} and rep.newer_v == 1


@pytest.mark.parametrize(
    "obj,reason",
    [
        ({"kind": "claim"}, "no text"),
        ({"kind": "claim", "text": "  \n"}, "no text"),
        ({"kind": "claim", "text": 5}, "no text"),
        ({"kind": "page", "title": "t"}, "no text"),
        ({"kind": "chat", "text": "t"}, "no turns"),
        ({"kind": "chat", "turns": []}, "no turns"),
        ({"kind": "link", "text": "t"}, "no links"),
        ({"v": 0, "kind": "claim", "text": "x"}, "bad v"),
        ({"v": "1", "kind": "claim", "text": "x"}, "bad v"),
        ({"v": True, "kind": "claim", "text": "x"}, "bad v"),
        ({"kind": 3, "text": "x"}, "no kind"),
        ([1, 2], "not an object"),
        ("text", "not an object"),
    ],
)
def test_records_that_cannot_be_used_are_skipped(obj: object, reason: str) -> None:
    recs, rep = read(line(obj))
    assert recs == [] and rep.skips == [(1, reason)]


def test_bad_lines_are_numbered_and_the_rest_still_read() -> None:
    data = b"\n".join(
        [
            line({"kind": "claim", "text": "one"}),
            b"{not json",
            b"",
            b"\xff\xfe",
            b'{"kind": "claim", "text": NaN, "x": Infinity}',
            b"[" * 100_000,
            line({"kind": "claim", "text": "two"}),
            b"{}",
        ]
    )
    recs, rep = read(data)
    assert [r.text for r in recs] == ["one", "two"]
    assert rep.skips == [
        (2, "bad json"),
        (4, "not utf-8"),
        (5, "bad json"),
        (6, "bad json"),
        (8, "no kind"),
    ]
    assert (rep.lines, rep.blank, rep.yielded, rep.skipped) == (8, 1, 2, 5)


def test_crlf_bom_and_unicode_line_separators() -> None:
    a = json.dumps({"kind": "claim", "text": "a b"}, ensure_ascii=False).encode()
    data = b"\xef\xbb\xbf" + a + b"\r\n" + line({"kind": "claim", "text": "c"}) + b"\r\n"
    recs, rep = read(data)
    assert [r.text for r in recs] == ["a b", "c"] and rep.blank == 1


def test_text_is_cleaned_not_trusted() -> None:
    (rec,), _ = read(
        line(
            {
                "kind": "claim",
                "text": "a\x00b\ud800c",
                "title": " \x00 t ",
                "source_id": 12,
                "tags": ["", "x", "x", 3, None],
            }
        )
    )
    assert rec.text == "a�b�c" and rec.title == "� t"
    assert rec.source_id == "12" and rec.tags == ("x", "3")
    rec.text.encode("utf-8")


def test_times_are_normalised() -> None:
    cases = {
        "2026-03-14": "2026-03-14",
        "2026-03-14T10:00:00": "2026-03-14T10:00:00Z",
        "2026-03-14T10:00:00.5+02:00": "2026-03-14T08:00:00Z",
        1_700_000_000_000: "2023-11-14T22:13:20Z",
        0: "1970-01-01T00:00:00Z",
    }
    for given, want in cases.items():
        (rec,), _ = read(line({"kind": "claim", "text": "x", "valid_from": given}))
        assert rec.valid_from == want, given
    for bad in ["soon", "2026-13-45", "", True, [1], 1e300, -1e300, "9999-12-31T23:59:59-05:00"]:
        (rec,), rep = read(line({"kind": "claim", "text": "x", "valid_from": bad}))
        assert rec.valid_from is None and rep.bad_times == 1, bad


def test_caps_on_lists_and_maps() -> None:
    obj = {
        "kind": "claim",
        "text": "x",
        "tags": [f"t{i}" for i in range(500)],
        "links": [f"l{i}" for i in range(5000)],
        "title": "t" * 5000,
        "extra": {f"k{i}": "v" * 999 for i in range(100)},
    }
    (rec,), _ = read(line(obj))
    assert len(rec.tags) == memrec.MAX_TAGS and len(rec.links) == memrec.MAX_LINKS
    assert len(rec.title) == memrec.MAX_FIELD and len(rec.extra) == memrec.MAX_EXTRA
    assert all(len(v) == memrec.MAX_EXTRA_VALUE for v in rec.extra.values())


def test_line_cap_and_total_cap() -> None:
    big, ok = line({"kind": "claim", "text": "x" * 300}), line({"kind": "claim", "text": "ok"})
    recs, rep = read(b"\n".join([big, ok]), max_line=200)
    assert [r.text for r in recs] == ["ok"] and rep.skips == [(1, "line too long")]
    recs, rep = read(b"\n".join([ok, ok, ok]), max_total=len(ok) * 2)
    assert len(recs) == 1 and rep.truncated and rep.lines == 1


def test_file_and_folder(tmp_path) -> None:
    ok = line({"kind": "claim", "text": "ok"})
    big = line({"kind": "claim", "text": "x" * 5000})
    (tmp_path / "records.jsonl").write_bytes(
        b"\n".join([big, ok, big + b"\r", ok + b"\r", b"x" * 6000, ok]) + b"\n"
    )
    for target in (tmp_path, tmp_path / "records.jsonl"):
        rep = Report()
        recs = list(memrec.read(target, rep, max_line=len(big) - 1))
        assert [r.text for r in recs] == ["ok"] * 3
        assert rep.skips == [(1, "line too long"), (3, "line too long"), (5, "line too long")]
        assert rep.lines == 6 and rep.blank == 0  # a closing newline adds no line
    with pytest.raises(FileNotFoundError):
        list(memrec.read(tmp_path / "nope.jsonl"))


def test_total_cap_bounds_a_file_of_over_long_lines(tmp_path, monkeypatch) -> None:
    class Counting:
        def __init__(self, fh) -> None:
            self.fh, self.n = fh, 0

        def readline(self, size: int = -1) -> bytes:
            b = self.fh.readline(size)
            self.n += len(b)
            return b

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> None:
            self.fh.close()

    path = tmp_path / "records.jsonl"
    path.write_bytes((b"x" * 49 + b"\n") * 100)
    counted = []
    real_open = type(path).open

    def spy(self, *a, **k):
        counted.append(Counting(real_open(self, *a, **k)))
        return counted[-1]

    rep = Report()
    monkeypatch.setattr(type(path), "open", spy)
    assert list(memrec.read(path, rep, max_line=10, max_total=200)) == []
    monkeypatch.undo()
    assert rep.truncated and 0 < rep.lines < 100 and rep.skipped == rep.lines
    assert counted[0].n < 400
    assert not list(memrec.read(path, max_line=10, max_total=10**6))  # no report: no error


def test_line_exactly_at_the_cap_is_kept(tmp_path) -> None:
    ok = line({"kind": "claim", "text": "ok"})
    for tail in (b"\n", b"\r\n", b""):
        (tmp_path / "records.jsonl").write_bytes(ok + tail)
        assert len(list(memrec.read(tmp_path, max_line=len(ok)))) == 1
        assert list(memrec.read(tmp_path, max_line=len(ok) - 1)) == []


def test_manifest_round_trips(tmp_path) -> None:
    man = Manifest("t", "1.2", "2026-12-08", "a1", {"claim": 2, "page": 1})
    (tmp_path / "manifest.json").write_text(json.dumps(man.to_dict()), encoding="utf-8")
    assert memrec.read_manifest(tmp_path) == man
    assert memrec.read_manifest(tmp_path / "manifest.json") == man


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"[]",
        b"{bad",
        b"\xff",
        b"null",
        b'{"counts": 3}',
        b'{"counts": {"a": -1, "b": true, "c": "x", "d": 4}}',
    ],
)
def test_broken_manifest_never_raises(tmp_path, content: bytes) -> None:
    (tmp_path / "manifest.json").write_bytes(content)
    man = memrec.read_manifest(tmp_path)
    assert isinstance(man, Manifest) and man.counts in ({}, {"d": 4})
    assert memrec.read_manifest(tmp_path / "missing") == Manifest()


def test_from_items_counts_adapter_skips_at_their_source_position() -> None:
    rep = Report()
    items = [
        (3, {"kind": "claim", "text": "a", "id": "x"}),
        (7, "forgotten"),
        (9, {"kind": "claim"}),
        (12, ["not", "a", "dict"]),
    ]
    recs = list(memrec.from_items(items, rep))
    assert [r.text for r in recs] == ["a"] and rep.forbidden["id"] == 1
    assert rep.skips == [(7, "forgotten"), (9, "no text"), (12, "not an object")]
    assert rep.lines == rep.blank + rep.yielded + rep.skipped == 4


def test_adapters_is_a_plain_tuple_of_names() -> None:
    assert type(memrec.ADAPTERS) is tuple
    assert all(isinstance(n, str) and n.isidentifier() for n in memrec.ADAPTERS)
    assert len(set(memrec.ADAPTERS)) == len(memrec.ADAPTERS)


def test_caps_match_importers() -> None:
    # memrec cannot import importers (T2 makes importers import memrec); keep the number equal
    assert memrec.MAX_TOTAL == importers.MAX_STREAM


def test_reader_starts_nothing(tmp_path) -> None:
    before = set(threading.enumerate())  # by identity: an earlier test's thread may end meanwhile
    (tmp_path / "records.jsonl").write_bytes(memrec.dumps(Record(kind="claim", text="a")).encode())
    assert len(list(memrec.read(tmp_path))) == 1
    assert not set(threading.enumerate()) - before
