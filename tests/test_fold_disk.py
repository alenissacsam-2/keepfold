"""T6: the fold checkpoints on disk. A slot (`.keepfold/folds/levels-latest.json.z`) plus the
event files' tails gives the same answer as a full fold, through every invalidation row of the
plan: a ledger change, a late older event, a conflict copy, a shrunk file, an mtime change
with the same bytes, a torn temp file, corrupt JSON, a wrong sum, a code change, an inputs change,
a read-only folder. A slot is untrusted on load. Made-up vaults only."""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import zlib
from pathlib import Path
from unittest.mock import patch

import pytest
from foldgen import histories
from hypothesis import given, settings
from hypothesis import strategies as st
from test_foldcache import PROPS, Lab
from test_levels_resume import FIXTURES, ask, ev, grade_ev, old_last_questions

from keepfold import atomic, events, foldcache, levels
from keepfold.events import EventLog

TODAY = "2026-02-01"
SPEC = levels.SPEC
FROZEN = frozenset()


@pytest.fixture(autouse=True)
def _clean():
    reset()
    foldcache.persist(False)
    yield
    reset()
    foldcache.persist(False)


@pytest.fixture
def lab(tmp_path, home):
    root = tmp_path / "labvault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    return Lab(root)


def reset():
    """A new process: no warm state, no parsed files, no view."""
    foldcache.clear()
    levels._MEMO.clear()
    levels._FACTS.clear()
    events._PARSED.clear()
    events._VIEWS.clear()
    events._BUILDS.clear()


def ctx(lab, view=None):
    return levels._Ctx(view, levels.problem_concepts(lab.vault), FROZEN)


def write_slot(lab):
    """Fold through `get` as the brain does and write the slot; then a new process."""
    foldcache.persist(True)
    view = lab.view()
    foldcache.get(view, SPEC, ctx(lab, view), TODAY, lab.vault)
    foldcache.flush()
    foldcache.persist(False)
    reset()


def want(lab):
    """The full fold of the log as a fresh process reads it."""
    reset()
    evs = list(EventLog(lab.vault).view().events)
    pcs = levels.problem_concepts(lab.vault)
    states, mistakes = levels.fold(evs, TODAY, pcs)
    reset()
    return states, mistakes, old_last_questions(evs, pcs)


def cold(lab):
    """The slot and the tails, with the view build forbidden."""
    reset()
    with patch.object(EventLog, "view", side_effect=AssertionError("built the view")):
        return foldcache.cold(lab.vault, SPEC, ctx(lab), TODAY)


def same(got, expected):
    assert got[0] == expected[0] and got[1] == expected[1] and got[2] == expected[2]


def check(lab, usable: bool):
    """`cold` uses a slot (or does not), and the fold through `_folded` is the full fold's."""
    expected = want(lab)
    got = cold(lab)
    if usable:
        assert got is not None
        same(got, expected)
    else:
        assert got is None
    reset()
    same(levels._folded(lab.vault, TODAY), expected)
    reset()


def slot_files(lab):
    return [p.name for p in foldcache.slots(lab.vault, "levels")]  # latest, then months


def day(i):
    return f"2026-01-{i:02d}T09:00:{i:02d}Z"


def base(lab, n=8):
    lab.append(
        [grade_ev(i, day(i), object=f"concept:c{i % 3}") for i in range(1, n + 1)]
        + [ask(40, "2026-01-09T08:00:00Z", "concept:c1", problem="problem:p0")]
    )


def plant(lab, mutate=None, body=None):
    """Rewrite the latest slot after `mutate(header)` / with another `body`, as a valid file."""
    p = foldcache.slots(lab.vault, "levels")[0]
    h, old = foldcache._unpack(p.read_bytes())
    if mutate:
        mutate(h)
    p.write_bytes(zlib.compress(json.dumps(h).encode() + b"\n" + (body or old)))
    return p


# ---- a slot and a tail ---------------------------------------------------------------------


def test_a_slot_and_a_tail_equal_the_full_fold_without_building_the_view(lab):
    base(lab)
    write_slot(lab)
    assert slot_files(lab) == ["levels-latest.json.z"]
    lab.append(
        [
            grade_ev(60, "2026-01-12T09:00:00Z", object="concept:c0"),
            ev(61, "2026-01-12T09:00:01Z", "log", payload={"kind": "touch", "ids": ["c"]}),
        ]
    )
    lab.append(
        [
            ev(
                62,
                "2026-01-13T09:00:00Z",
                "grade",
                session="s_01J00000000000000000000009",
                verdict="wrong",
                object="concept:c2",
            )
        ]
    )  # a new session file
    with patch.object(levels._Levels, "start", side_effect=AssertionError("refolded")):
        check(lab, True)


def test_a_slot_with_no_tail_and_a_tail_of_one_touch(lab):
    base(lab)
    write_slot(lab)
    check(lab, True)
    lab.append([ev(61, "2026-01-12T09:00:01Z", "log", payload={"kind": "touch", "ids": ["c"]})])
    check(lab, True)


def test_a_process_that_does_not_persist_writes_nothing(lab):
    base(lab)
    view = lab.view()
    foldcache.get(view, SPEC, ctx(lab, view), TODAY, lab.vault)
    assert foldcache.flush() == 0 and not (lab.vault.root / ".keepfold" / "folds").exists()


def test_the_view_path_resumes_from_the_slot_too(lab):
    base(lab)
    write_slot(lab)
    lab.append([grade_ev(60, "2026-01-12T09:00:00Z", object="concept:c0")])
    expected = want(lab)
    reset()
    view = lab.view()
    with patch.object(levels._Levels, "start", side_effect=AssertionError("refolded")):
        got = foldcache.get(view, SPEC, ctx(lab, view), TODAY, lab.vault)
    same(got, expected)


def test_the_view_path_refolds_when_the_id_chain_does_not_match(lab):
    base(lab)
    write_slot(lab)
    lab.append([grade_ev(99, "2026-01-02T12:00:00Z", object="concept:c0")])  # inside the prefix
    expected = want(lab)
    reset()
    view = lab.view()
    same(foldcache.get(view, SPEC, ctx(lab, view), TODAY, lab.vault), expected)


# ---- every invalidation row ----------------------------------------------------------------


def test_a_ledger_change_drops_the_slot(lab):
    base(lab)
    write_slot(lab)
    lab.forget()
    check(lab, False)
    assert slot_files(lab) == []  # it holds text the forget may have taken


def test_a_late_older_event_in_an_old_month_file(lab):
    base(lab)
    write_slot(lab)
    lab.append([grade_ev(70, "2026-01-03T10:00:00Z", object="concept:c2")])  # inside what it folded
    check(lab, False)


def test_a_conflict_copy_is_not_read_as_a_tail(lab):
    base(lab)
    write_slot(lab)
    copy = lab.vault.root / "events" / "2026" / "01" / "cli.sync-conflict-20260105.jsonl"
    copy.write_text(
        json.dumps(grade_ev(71, "2026-01-20T09:00:00Z", object="concept:c0")) + "\n",
        encoding="utf-8",
    )
    check(lab, False)


def test_a_shrunk_file(lab):
    base(lab)
    write_slot(lab)
    f = lab.vault.root / "events" / "2026" / "01" / "cli.jsonl"
    lines = f.read_bytes().splitlines(keepends=True)
    f.write_bytes(b"".join(lines[:-1]))
    check(lab, False)


def test_a_rewritten_file_end(lab):
    base(lab)
    write_slot(lab)
    f = lab.vault.root / "events" / "2026" / "01" / "cli.jsonl"
    data = bytearray(f.read_bytes())
    data[-5] ^= 1  # inside the last 64 bytes the slot recorded
    f.write_bytes(bytes(data) + b'{"x":1}\n')
    check(lab, False)


def test_an_mtime_change_with_the_same_bytes_keeps_the_slot(lab):
    base(lab)
    write_slot(lab)
    f = lab.vault.root / "events" / "2026" / "01" / "cli.jsonl"
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    check(lab, True)


def test_a_torn_temp_file_is_not_a_slot_and_a_torn_slot_is_dropped(lab):
    base(lab)
    write_slot(lab)
    d = lab.vault.root / ".keepfold" / "folds"
    (d / ".levels-latest.json.z.x1y2.tmp").write_bytes(b"half")
    assert slot_files(lab) == ["levels-latest.json.z"]
    check(lab, True)
    p = d / "levels-latest.json.z"
    p.write_bytes(p.read_bytes()[:-40])
    check(lab, False)
    assert slot_files(lab) == []


def test_corrupt_files_are_deleted_and_refolded(lab, caplog):
    base(lab)
    for junk in (
        b"not zlib at all",
        zlib.compress(b"no newline here"),
        zlib.compress(b"{not json\n{}"),
        zlib.compress(b"[1,2]\n{}"),
        b"",
    ):
        write_slot(lab)
        p = foldcache.slots(lab.vault, "levels")[0]
        p.write_bytes(junk)
        with caplog.at_level(logging.WARNING, logger="keepfold.foldcache"):
            check(lab, False)
        assert slot_files(lab) == []
    assert "dropped" in caplog.text and "concept" not in caplog.text


def test_a_wrong_sum_is_dropped(lab):
    base(lab)
    write_slot(lab)
    p = foldcache.slots(lab.vault, "levels")[0]
    _, body = foldcache._unpack(p.read_bytes())
    plant(lab, body=body.replace(b'"n":', b'"n" :', 1))
    check(lab, False)
    assert slot_files(lab) == []


@pytest.mark.parametrize(
    "mutate",
    [
        lambda h: h.update(fmt=2),
        lambda h: h.update(fold="other"),
        lambda h: h.update(files=[]),
        lambda h: h.update(files={"a": [1, 2]}),
        lambda h: h.update(upto=["x"]),
        lambda h: h.update(n="3"),
        lambda h: h.update(n=True),
        lambda h: h.pop("prefix"),
        lambda h: h.update(sum=5),
    ],
)
def test_a_forged_header_is_dropped(lab, mutate):
    base(lab)
    write_slot(lab)
    plant(lab, mutate)
    check(lab, False)
    assert slot_files(lab) == []


def test_a_state_that_does_not_load_is_dropped(lab):
    base(lab)
    write_slot(lab)
    body = b'{"pcs": 1}'
    plant(
        lab,
        lambda h: h.update(sum=foldcache.hashlib.blake2b(body, digest_size=16).hexdigest()),
        body,
    )
    check(lab, False)
    assert slot_files(lab) == []


def test_a_decompression_bomb_is_refused_by_size(lab):
    base(lab)
    write_slot(lab)
    p = foldcache.slots(lab.vault, "levels")[0]
    p.write_bytes(zlib.compress(b"\0" * 200_000))
    with patch.object(foldcache, "MAX_RAW", 10_000):
        check(lab, False)
    assert slot_files(lab) == []
    with pytest.raises(foldcache._Bad, match="size"), patch.object(foldcache, "MAX_RAW", 10_000):
        foldcache._unpack(zlib.compress(b"\0" * 200_000))


def test_a_code_change_drops_the_slot(lab):
    base(lab)
    write_slot(lab)
    with patch.object(foldcache, "code_hash", lambda modules: "another code"):
        assert cold(lab) is None
    assert slot_files(lab) == []


def test_an_inputs_change_drops_the_slot(lab):
    base(lab)
    write_slot(lab)
    reset()
    other = levels._Ctx(None, {"p9": ["c9"]}, FROZEN)
    assert foldcache.cold(lab.vault, SPEC, other, TODAY) is None
    assert slot_files(lab) == []


def test_a_void_or_an_ask_after_its_grade_in_the_tail_is_not_resumed(lab):
    base(lab)
    write_slot(lab)
    lab.append(
        [
            ev(
                80,
                "2026-01-14T09:00:00Z",
                "void",
                ref=events_id(lab, 2),
                payload={"reason": "mistake"},
            )
        ]
    )
    check(lab, False)
    write_slot(lab)
    lab.append([ev(81, "2026-01-15T09:00:00Z", "remap", ref="concept:c0", object="concept:c1")])
    check(lab, False)
    write_slot(lab)
    g = grade_ev(82, "2026-01-16T09:00:00Z", ref="late-ask", object="concept:c0")
    lab.append([g])
    write_slot(lab)
    lab.append([ask(83, "2026-01-17T09:00:00Z", "concept:c0")])
    check(lab, True)  # an ask nothing names yet is an ordinary tail


def events_id(lab, n):
    return f"{'0' * 23}{n:03d}"


def test_a_regrade_in_the_tail_is_not_resumed(lab):
    base(lab)
    write_slot(lab)
    lab.append(
        [
            ev(
                84,
                "2026-01-14T09:00:00Z",
                "log",
                object="concept:c0",
                payload={
                    "kind": "self_report",
                    "verdict": "correct",
                    "regrade_of": events_id(lab, 1),
                },
            )
        ]
    )
    check(lab, False)


def test_a_read_only_folder_never_fails_a_call(lab, caplog):
    base(lab)
    expected = want(lab)
    foldcache.persist(True)
    reset()
    view = lab.view()
    with (
        patch.object(atomic, "replace", side_effect=PermissionError("read-only")),
        caplog.at_level(logging.WARNING, logger="keepfold.foldcache"),
    ):
        same(foldcache.get(view, SPEC, ctx(lab, view), TODAY, lab.vault), expected)
        foldcache.flush()
        foldcache.flush()
    assert caplog.text.count("could not be written") == 1  # once
    assert slot_files(lab) == []


def test_a_forget_between_the_dump_and_the_replace_leaves_no_slot(lab):
    base(lab)
    foldcache.persist(True)
    view = lab.view()
    foldcache.get(view, SPEC, ctx(lab, view), TODAY, lab.vault)
    lab.forget()  # the ledger changed after the state was dumped
    foldcache.flush()
    assert slot_files(lab) == []


def racing_forget(lab):
    """`atomic.replace` as another process's forget sees it: the ledger changes after the writer's
    guard passed and before its os.replace (that forget's `drop` already ran)."""
    real = atomic.replace

    def replace(path, data, **kw):
        g = kw.get("guard")
        if g is not None:

            def guard():
                ok = g()
                lab.forget()
                return ok

            kw["guard"] = guard
        return real(path, data, **kw)

    return patch.object(atomic, "replace", replace)


def test_a_forget_after_the_guard_passed_leaves_no_slot(lab):
    base(lab)
    foldcache.persist(True)
    view = lab.view()
    foldcache.get(view, SPEC, ctx(lab, view), TODAY, lab.vault)
    with racing_forget(lab):
        foldcache.flush()
    assert slot_files(lab) == []
    assert list(foldcache._dir(lab.vault).iterdir()) == []  # no temp file either


def test_a_forget_after_the_guard_takes_the_month_copy_too(lab):
    lab.append([grade_ev(i, f"2025-11-{i:02d}T09:00:00Z", object="concept:c0") for i in (1, 2, 3)])
    write_slot(lab)
    lab.append(
        [grade_ev(10 + i, f"2025-12-{i:02d}T09:00:00Z", object="concept:c1") for i in (1, 2, 3)]
    )
    foldcache.persist(True)
    view = lab.view()
    foldcache.get(view, SPEC, ctx(lab, view), TODAY, lab.vault)
    with racing_forget(lab):
        foldcache.flush()  # rotates November's latest into its month slot, then the forget lands
    assert list(foldcache._dir(lab.vault).iterdir()) == []


def test_drop_removes_every_file_of_the_folder_temp_files_too(lab):
    d = foldcache._dir(lab.vault)
    d.mkdir(parents=True)
    for n in ("levels-latest.json.z", "levels-2025-11.json.z", ".levels-latest.json.z.ab12.tmp"):
        (d / n).write_bytes(b"x")
    assert foldcache.drop(lab.vault) == 3
    assert list(d.iterdir()) == []


# ---- a miss costs the header, never the body ------------------------------------------------


def no_body():
    return patch.object(foldcache, "_unpack", side_effect=AssertionError("inflated the body"))


def test_a_ledger_inputs_or_code_miss_reads_only_the_header(lab):
    base(lab)
    write_slot(lab)
    p = foldcache.slots(lab.vault, "levels")[0]
    keep = p.read_bytes()
    with no_body():
        reset()
        other = levels._Ctx(None, {"p9": ["c9"]}, FROZEN)
        assert foldcache.cold(lab.vault, SPEC, other, TODAY) is None  # inputs
        assert slot_files(lab) == []
        p.write_bytes(keep)
        with patch.object(foldcache, "code_hash", lambda modules: "another code"):
            assert cold(lab) is None  # code
        assert slot_files(lab) == []
        p.write_bytes(keep)
        lab.forget()
        assert cold(lab) is None  # ledger
    assert slot_files(lab) == []


def test_a_refused_tail_or_a_moved_file_reads_only_the_header(lab):
    base(lab)
    write_slot(lab)
    f = lab.vault.root / "events" / "2026" / "01" / "cli.jsonl"
    keep = f.read_bytes()
    f.write_bytes(b"".join(keep.splitlines(keepends=True)[:-1]))  # a file shrunk under the manifest
    with no_body():
        assert cold(lab) is None
    f.write_bytes(keep)
    lab.append(
        [
            ev(
                80,
                "2026-01-14T09:00:00Z",
                "void",
                ref=events_id(lab, 2),
                payload={"reason": "mistake"},
            )
        ]
    )
    with no_body():
        assert cold(lab) is None  # cold_ok refuses a void
        reset()
        levels._folded(lab.vault, TODAY)  # the view path refuses it too, and folds in full
    assert slot_files(lab) == ["levels-latest.json.z"]  # a refused tail is no bad file


def test_the_view_path_with_another_id_chain_reads_only_the_header(lab):
    base(lab)
    write_slot(lab)
    plant(lab, lambda h: h.update(prefix="0" * 32))
    reset()
    view = lab.view()
    with no_body():
        foldcache.get(view, SPEC, ctx(lab, view), TODAY, lab.vault)
    assert slot_files(lab) == ["levels-latest.json.z"]


_REAL_OBJ = zlib.decompressobj


class _Counting:
    """A zlib.decompressobj that adds up the bytes it has produced."""

    total = 0

    def __init__(self):
        self.d = _REAL_OBJ()

    def __getattr__(self, name):
        return getattr(self.d, name)

    def decompress(self, data, max_length=0):
        out = self.d.decompress(data, max_length)
        _Counting.total += len(out)
        return out


def test_the_header_is_read_without_inflating_the_body():
    head = json.dumps({"fmt": 1, "pad": "h" * 100_000}).encode()
    raw = zlib.compress(head + b"\n" + b"\0" * 30_000_000, 1)
    _Counting.total = 0
    with patch.object(zlib, "decompressobj", _Counting):
        h = foldcache._header(raw)
    assert h["fmt"] == 1
    assert _Counting.total < len(head) + 2 * foldcache.HEAD_CHUNK  # not the 30 MB behind it


def test_a_header_that_never_ends_or_is_not_json_is_refused():
    with (
        patch.object(foldcache, "HEAD_CHUNK", 1000),
        patch.object(foldcache, "HEAD_MAX", 5000),
        pytest.raises(foldcache._Bad, match="shape"),
    ):
        foldcache._header(zlib.compress(b"x" * 100_000))  # no newline within the cap
    with pytest.raises(foldcache._Bad, match="shape"):
        foldcache._header(zlib.compress(b"no newline"))
    with pytest.raises(foldcache._Bad, match="zlib"):
        foldcache._header(b"not zlib")
    with pytest.raises(foldcache._Bad, match="json"):
        foldcache._header(zlib.compress(b"{nope\nbody"))
    with pytest.raises(foldcache._Bad, match="shape"):
        foldcache._header(zlib.compress(b"[1]\nbody"))


# ---- cold_ok and the facts read the same kinds ---------------------------------------------

BACK = {
    "void": {"kind": "void", "id": "a", "ref": "b"},
    "remap": {"kind": "remap", "id": "a", "ref": "x", "object": "y"},
    "log:self_report": {
        "kind": "log",
        "id": "a",
        "payload": {"kind": "self_report", "regrade_of": "b"},
    },
    "log:spot_check": {
        "kind": "log",
        "id": "a",
        "payload": {"kind": "spot_check", "event": "b", "verdict": "correct", "was": "correct"},
    },
    "grade": {"kind": "grade", "id": "a"},
    "ask": {"kind": "ask", "id": "a"},
}


def test_cold_ok_refuses_exactly_the_kinds_the_facts_read_back():
    """`levels._FACT_KINDS` (what `_facts` reads) and `cold_ok` (what a disk slot cannot take)
    come from one set; a kind added to the facts needs a row here and a decision."""
    assert set(BACK) == set(levels._FACT_KINDS)
    impl = levels._Levels()
    for k, e in BACK.items():
        assert events.kind_key(e) == k
        assert impl.cold_ok([e]) == (k not in levels._BACK_KINDS), k
    plain = {"kind": "log", "id": "a", "payload": {"kind": "self_report", "verdict": "correct"}}
    assert impl.cold_ok([plain, BACK["grade"], BACK["ask"]])  # an ordinary self_report resumes


# ---- the write policy ----------------------------------------------------------------------


def test_a_write_is_due_after_a_tail_and_at_most_once_a_minute(lab):
    base(lab)
    foldcache.persist(True)
    wrote = []
    real = foldcache._commit

    def counted(*a):
        wrote.append(1)
        return real(*a)

    with patch.object(foldcache, "TAIL_MIN", 3), patch.object(foldcache, "_commit", counted):
        view = lab.view()
        foldcache.get(view, SPEC, ctx(lab, view), TODAY, lab.vault)
        foldcache._WRITER.join()
        assert wrote == [1]
        for i in range(4):  # a tail of 4 over the slot: due by size, not by time
            lab.append([grade_ev(100 + i, f"2026-01-2{i}T09:00:00Z", object="concept:c0")])
        view = lab.view()
        foldcache.get(view, SPEC, ctx(lab, view), TODAY, lab.vault)
        assert wrote == [1]  # a minute has not passed
        with patch.object(foldcache, "WRITE_GAP_S", 0):
            lab.append([grade_ev(110, "2026-01-25T09:00:00Z", object="concept:c0")])
            view = lab.view()
            foldcache.get(view, SPEC, ctx(lab, view), TODAY, lab.vault)
            foldcache._WRITER.join()
        assert wrote == [1, 1]


def test_a_small_tail_waits_for_idle_or_close(lab):
    base(lab)
    foldcache.persist(True)
    view = lab.view()
    foldcache.get(view, SPEC, ctx(lab, view), TODAY, lab.vault)
    assert slot_files(lab) == []  # under TAIL_MIN: not written by the call
    with patch.object(foldcache, "IDLE_S", 10_000):
        foldcache._tick()  # called a moment ago: not idle yet
    assert slot_files(lab) == []
    with patch.object(foldcache, "IDLE_S", 0):
        foldcache._tick()
    assert slot_files(lab) == ["levels-latest.json.z"]
    lab.append([grade_ev(120, "2026-01-26T09:00:00Z", object="concept:c0")])
    view = lab.view()
    foldcache.get(view, SPEC, ctx(lab, view), TODAY, lab.vault)
    assert foldcache.flush() == 1 and foldcache.flush() == 0  # close writes; then nothing dirty


def test_a_later_month_keeps_the_old_latest_as_its_month_slot(lab):
    lab.append([grade_ev(i, f"2025-11-{i:02d}T09:00:00Z", object="concept:c0") for i in (1, 2, 3)])
    write_slot(lab)
    lab.append(
        [grade_ev(10 + i, f"2025-12-{i:02d}T09:00:00Z", object="concept:c1") for i in (1, 2, 3)]
    )
    write_slot(lab)
    assert slot_files(lab) == ["levels-latest.json.z", "levels-2025-11.json.z"]
    # a late event in December: `latest` is out, the November slot takes the rest as its tail
    lab.append([grade_ev(30, "2025-12-02T10:00:00Z", object="concept:c2")])
    check(lab, True)
    with patch.object(foldcache, "MONTHS", 1):
        lab.append([grade_ev(40, "2026-01-02T10:00:00Z", object="concept:c2")])
        write_slot(lab)
        lab.append([grade_ev(41, "2026-02-02T10:00:00Z", object="concept:c2")])
        write_slot(lab)
    assert slot_files(lab) == ["levels-latest.json.z", "levels-2026-01.json.z"]


# ---- the in-memory checkpoints are bounded -------------------------------------------------


def test_a_refold_dumps_a_few_states_not_one_per_chunk(lab):
    lab.append(
        [
            grade_ev(
                i,
                f"2026-01-{1 + i // 200:02d}T09:{i // 60 % 60:02d}:{i % 60:02d}Z",
                object=f"concept:c{i % 5}",
            )
            for i in range(1, 801)
        ]
    )
    dumps = []
    real = levels._Levels.dump
    with (
        patch.object(foldcache, "CKPT_EVERY", 10),
        patch.object(levels._Levels, "dump", lambda self, s: dumps.append(1) or real(self, s)),
    ):
        view = lab.view()
        foldcache.get(view, SPEC, ctx(lab, view), TODAY)
    assert len(dumps) <= 30  # a fixed spacing of 10 would dump 80
    assert len(foldcache._C["levels"].ckpts) <= foldcache.CKPT_KEEP


# ---- the property: a slot and any tail equal the full fold ---------------------------------


@settings(**{**PROPS, "max_examples": 50})
@given(
    histories(min_size=2, max_size=40),
    st.integers(1, 40),
    st.integers(0, 3),
    st.one_of(st.none(), st.integers(0, 1)),
)
def test_a_slot_at_any_position_plus_any_tail_equals_the_full_fold(
    home, hist, cut, batches, forget
):
    _slot_plus_tail(hist, cut, batches, forget)


@settings(**{**PROPS, "max_examples": 50})
@given(
    histories(min_size=8, max_size=60),
    st.integers(4, 60),
    st.integers(1, 3),
    st.one_of(st.none(), st.integers(0, 1)),
)
def test_checkpoint_slots_plus_any_tail_equal_the_full_fold(home, hist, cut, batches, forget):
    """Late older events in the tail (the generator skews clocks) may restart from a checkpoint
    slot: whatever `_folded` reads (cold or the view) equals the full fold."""
    with patch.object(foldcache, "CKPT_EVERY", 3):
        _slot_plus_tail(hist, cut, batches, forget)


def _slot_plus_tail(hist, cut, batches, forget):
    cut = min(cut, len(hist))
    with tempfile.TemporaryDirectory() as root:
        shutil.copytree(FIXTURES / "vault_mini", Path(root) / "v")
        lab = Lab(Path(root) / "v")
        reset()
        lab.append(hist[:cut])
        if cut:
            write_slot(lab)
        rest = hist[cut:]
        step = max(1, len(rest) // (batches + 1))
        for i in range(0, len(rest), step):
            lab.append(rest[i : i + step])
            if forget is not None and i == 0:
                lab.forget()
            expected = want(lab)
            same(levels._folded(lab.vault, TODAY), expected)  # cold when usable, else the view
            reset()
            view = lab.view()
            same(foldcache.get(view, SPEC, ctx(lab, view), TODAY, lab.vault), expected)
            reset()
