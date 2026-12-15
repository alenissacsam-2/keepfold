"""memrec (R81 T1): properties of the reader over any input, 300 examples each."""

from __future__ import annotations

import json
import re

from hypothesis import given, settings
from hypothesis import strategies as st

from keepfold import memrec
from keepfold.memrec import Report

PROP = settings(max_examples=300, deadline=None)

scalars = (
    st.none()
    | st.booleans()
    | st.integers()
    | st.text(max_size=40)
    | st.floats(allow_nan=False, allow_infinity=False)
)
junk = st.recursive(
    scalars,
    lambda c: st.lists(c, max_size=4) | st.dictionaries(st.text(max_size=10), c, max_size=4),
    max_leaves=12,
)
FIELDS = (
    "v",
    "kind",
    "source_tool",
    "source_id",
    "source_version",
    "scope",
    "text",
    "title",
    "turns",
    "kind_hint",
    "category",
    "tags",
    "valid_from",
    "valid_to",
    "source_time",
    "expires",
    "time_source",
    "status",
    "supersedes",
    "links",
    "origin",
    "inference",
    "tier_hint",
    "extra",
    "note",
)
keys = st.sampled_from(FIELDS + tuple(sorted(memrec.FORBIDDEN)) + ("Id", " TS", "color"))
# mostly shaped lines (so records really come out), with junk values and keys mixed in
shaped = st.fixed_dictionaries(
    {"kind": st.sampled_from(memrec.KINDS + ("other",)), "text": st.text(max_size=60)},
    optional={
        "v": st.integers(-1, 5),
        "status": st.text(max_size=8) | st.sampled_from(memrec.STATUSES),
        "valid_from": junk,
        "source_time": junk,
        "tags": junk,
        "links": junk,
        "turns": junk,
        "scope": junk,
        "extra": junk,
        "source_id": junk,
        "time_source": junk,
        "inference": junk,
        "tier_hint": junk,
    },
).flatmap(lambda d: st.dictionaries(keys, junk, max_size=6).map(lambda m: {**m, **d}))
json_lines = st.one_of(shaped, junk).map(lambda o: json.dumps(o).encode())
raw_lines = st.binary(max_size=80)
contents = st.lists(json_lines | raw_lines, max_size=12).map(b"\n".join)


def run(data: bytes, **caps: int) -> tuple[list[memrec.Record], Report]:
    rep = Report()
    return list(memrec.read_bytes(data, rep, **caps)), rep


@PROP
@given(st.binary(max_size=2000))
def test_never_raises_on_any_bytes(data: bytes) -> None:
    run(data)


@PROP
@given(contents)
def test_every_line_is_counted_exactly_once(data: bytes) -> None:
    recs, rep = run(data)
    assert rep.lines == len(data.split(b"\n"))
    assert rep.lines == rep.blank + rep.yielded + rep.skipped
    assert rep.yielded == len(recs) and rep.skipped == sum(rep.reasons.values())
    assert len(rep.skips) == rep.skipped and not rep.truncated
    assert [n for n, _ in rep.skips] == sorted({n for n, _ in rep.skips})
    assert all(1 <= n <= rep.lines for n, _ in rep.skips)


@PROP
@given(contents)
def test_forbidden_keys_never_reach_a_record(data: bytes) -> None:
    recs, _ = run(data)
    for rec in recs:
        assert not set(rec.extra) & memrec.FORBIDDEN
        assert not {k.lower() for k in rec.extra} & memrec.FORBIDDEN
        assert not set(memrec.to_dict(rec)) & {
            "id",
            "ts",
            "day",
            "source",
            "predicted_p",
            "grader",
            "grader.client",
        }


@PROP
@given(
    st.dictionaries(st.sampled_from(sorted(memrec.FORBIDDEN)), scalars, min_size=1),
    st.text(min_size=1, max_size=20),
)
def test_an_input_id_never_becomes_the_record_id(forged: dict, sid: str) -> None:
    obj = {"kind": "claim", "text": "x", "source_id": sid, **forged}
    (rec,), rep = run(json.dumps(obj).encode())
    assert rec.source_id == sid.strip()[: memrec.MAX_FIELD].replace("\x00", "\ufffd")
    assert sum(rep.forbidden.values()) == len(forged)
    assert not hasattr(rec, "id") and not hasattr(rec, "ts") and not hasattr(rec, "day")


@PROP
@given(contents)
def test_normalising_twice_is_normalising_once(data: bytes) -> None:
    recs, _ = run(data)
    again, rep = run("\n".join(memrec.dumps(r) for r in recs).encode())
    assert again == recs and rep.skipped == 0


@PROP
@given(contents)
def test_output_is_clean(data: bytes) -> None:
    recs, _ = run(data)
    stamp = re.compile(r"\d{4}-\d\d-\d\d(T\d\d:\d\d:\d\dZ)?")
    for rec in recs:
        memrec.dumps(rec).encode("utf-8")  # no lone surrogate survives
        assert "\x00" not in memrec.dumps(rec)
        for t in (
            rec.valid_from,
            rec.valid_to,
            rec.source_time,
            rec.expires,
            *(t.time for t in rec.turns),
        ):
            assert t is None or stamp.fullmatch(t)
        assert rec.kind in memrec.KINDS and rec.status in memrec.STATUSES
        assert rec.origin in memrec.ORIGINS and rec.time_source in memrec.TIME_SOURCES
        assert rec.tier_hint in memrec.TIERS and rec.kind_hint in memrec.KIND_HINTS
        assert rec.kind == "chat" and rec.turns or rec.kind != "chat"


@PROP
@given(shaped)
def test_unknown_kind_is_skipped_and_the_rest_unaffected(obj: dict) -> None:
    obj["v"] = 1
    obj["kind"] = "zz" + str(obj["kind"]).strip().lower()
    good = {"kind": "claim", "text": "good"}
    recs, rep = run(json.dumps(obj).encode() + b"\n" + json.dumps(good).encode())
    assert [r.text for r in recs] == ["good"]
    assert rep.skips == [(1, "unknown kind")] and sum(rep.unknown_kinds.values()) == 1


@PROP
@given(shaped, st.integers(2, 10**6))
def test_a_newer_schema_still_yields_the_known_fields(obj: dict, v: int) -> None:
    obj.update(v=v, kind="claim", text="kept", future_field="x")
    obj.pop("status", None)
    (rec,), rep = run(json.dumps(obj).encode())
    assert (rec.v, rec.text, rep.newer_v) == (v, "kept", 1)


@PROP
@given(st.integers(1, 60_000), st.sampled_from(["[", '{"a":', '["a",']))
def test_deep_nesting_is_skipped_not_fatal(depth: int, opener: str) -> None:
    deep = (opener * depth).encode()
    recs, rep = run(deep + b"\n" + b'{"kind":"claim","text":"ok"}')
    assert [r.text for r in recs] == ["ok"] and rep.skipped == 1


@PROP
@given(st.lists(st.integers(0, 300), max_size=8), st.integers(1, 200))
def test_a_line_over_the_cap_is_skipped_whole(sizes: list[int], cap: int) -> None:
    lines = [b'{"kind":"claim","text":"x' + b"x" * n + b'"}' for n in sizes]
    recs, rep = run(b"\n".join(lines), max_line=cap)
    assert rep.yielded + rep.skipped == len(lines)
    assert rep.skipped == sum(len(x) > cap for x in lines)
    assert all(len(r.text) <= cap for r in recs)


@PROP
@given(contents, st.integers(0, 400))
def test_the_total_cap_stops_cleanly(data: bytes, cap: int) -> None:
    _, rep = run(data, max_total=cap)
    assert rep.lines == rep.blank + rep.yielded + rep.skipped
    assert rep.truncated == (sum(len(x) + 1 for x in data.split(b"\n")) > cap)
