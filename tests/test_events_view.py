"""T1: the shared View of the merged log (events.View, EventLog.view, changed_from).

The oracle for the log's content is the old way (`_merged` + sort over every file); the oracles for
the digests and the kind sub-sequences are plain recomputes."""

import bisect
import hashlib
import json
import os
import random
import shutil
import statistics
import tempfile
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from keepfold import events, tombstone
from keepfold.events import EventLog, kind_key
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"
BASE = datetime(2026, 11, 13, 6, 0, tzinfo=UTC)
KINDS = [
    ("log", "touch"),
    ("log", "chat_saved"),
    ("log", None),
    ("grade", None),
    ("ask", None),
    ("void", None),
]


@pytest.fixture
def ev(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    return EventLog(Vault(root))


def ts(sec):
    return (BASE + timedelta(seconds=sec)).strftime("%Y-%m-%dT%H:%M:%SZ")


def row(n, sec, kind="log", pk="touch", session="cli", **more):
    eid = f"01JD{n:022d}"
    e = {
        "id": eid,
        "key": eid,
        "ts": ts(sec),
        "day": ts(sec)[:10],
        "session": session,
        "kind": kind,
        "source": "self",
        "schema": 1,
        **more,
    }
    if pk is not None:
        e["payload"] = {"kind": pk}
    return e


def put(ev, evs, name="cli", month="2026/11"):
    """Lines appended to events/<month>/<name>.jsonl the way another process writes them."""
    path = ev.vault.root / "events" / month / f"{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "ab") as f:
        f.write(b"".join((json.dumps(e, separators=(",", ":")) + "\n").encode() for e in evs))
    return path


def reference(ev):
    """The log as iter_events built it before the View: every file merged, then sorted."""
    files = ev._files()
    tomb = events._ledger(files)
    evs = events._merged(events._unforgotten(ev.vault.root, files, tomb) if tomb else files)
    evs.sort(key=lambda e: (e["ts"], e["id"]))
    return evs


def chain(ids):
    h = bytes(16)
    for i in ids:
        h = hashlib.blake2b(
            h + hashlib.blake2b(i.encode(), digest_size=16).digest(), digest_size=16
        ).digest()
    return h.hex()


def lcp(a, b):
    n = 0
    while n < min(len(a), len(b)) and a[n] == b[n]:
        n += 1
    return n


def ids(view):
    return [e["id"] for e in view.events]


def check_view(ev, view):
    """What every View must be, whatever happened to the log before it."""
    assert view.events == reference(ev) and view.n == len(view.events)
    assert view.digest() == chain(ids(view))
    for k in {0, 1, 255, 256, 257, 512, view.n // 2, view.n - 1} & set(range(view.n + 1)):
        assert view.digest(k) == chain(ids(view)[:k]), k
    keys = {kind_key(e) for e in view.events}
    for k in keys | {"nothing"}:
        assert view.of_kinds([k]) == [e for e in view.events if kind_key(e) == k]
    assert view.of_kinds(keys) == view.events
    assert view.of_kinds([]) == []


# ---- iter_events is unchanged ---------------------------------------------------------------


@pytest.mark.parametrize("zname", ["v0.6.1", "v0.7.0"])
def test_iter_events_is_what_the_old_merge_gave_on_the_fixture_vaults(tmp_path, zname):
    zipfile.ZipFile(FIXTURES / "vaults" / f"{zname}.zip").extractall(tmp_path / "v")
    ev = EventLog(Vault(tmp_path / "v"))
    got = list(ev.iter_events())
    assert got and got == reference(ev)
    check_view(ev, ev.view())
    got[0]["kind"] = "edited"  # callers get copies
    assert list(ev.iter_events()) == reference(ev)


def test_iter_events_on_an_empty_log(ev):
    assert list(ev.iter_events()) == [] and ev.view().n == 0
    assert ev.view().digest() == chain([]) and ev.view().of_kinds(["grade"]) == []


def test_a_session_read_is_not_the_view(ev):
    put(ev, [row(2, 5, session="import")], name="import")
    put(ev, [row(1, 0), row(3, 10)])
    assert [e["id"] for e in ev.iter_events("import")] == [row(2, 5)["id"]]
    assert ev.view().n == 3


# ---- append-only growth keeps gen -------------------------------------------------------------


def test_a_tail_append_keeps_gen_and_the_old_view(ev):
    put(ev, [row(i, i) for i in range(1, 6)])
    v1 = ev.view()
    put(ev, [row(6, 6, "grade", None), row(7, 7, "ask", None)])
    v2 = ev.view()
    assert v2 is not v1 and v2.gen == v1.gen and v2.n == 7
    assert v2.stable(v1.token) == v1.n == 5 and ev.changed_from(v1.token) is None
    assert v2.digest(5) == v1.digest() and v2.digest() != v1.digest()
    assert v1.n == 5 and len(v1.events) == 5 and v1.of_kinds(["grade"]) == []  # never mutated
    assert [e["id"] for e in v2.of_kinds(["grade", "ask"])] == [row(6, 6)["id"], row(7, 7)["id"]]
    check_view(ev, v2)
    assert ev.view() is v2  # nothing changed: the same object


def test_the_appends_of_the_event_log_itself_keep_gen(ev):
    ev.append(
        session="cli", kind="log", source="self", fields={"payload": {"kind": "touch"}}, now=BASE
    )
    v1 = ev.view()
    for i in range(5):
        ev.append(
            session="cli",
            kind="grade",
            source="self",
            now=BASE + timedelta(minutes=i + 1),
            fields={"object": "concept:edit-distance", "verdict": "correct"},
        )
        v2 = ev.view()
        assert v2.gen == v1.gen and v2.stable(v1.token) == v1.n
    check_view(ev, v2)


def test_a_new_session_file_and_a_new_month_are_appends(ev):
    put(ev, [row(1, 0), row(2, 1)])
    v1 = ev.view()
    put(ev, [row(3, 2, session="import")], name="import")
    put(ev, [row(4, 3600 * 24 * 40)], month="2026/12")
    v2 = ev.view()
    assert v2.gen == v1.gen and v2.stable(v1.token) == 2 and v2.n == 4
    check_view(ev, v2)


def test_kinds_changes_only_with_its_own_kinds(ev):
    put(ev, [row(1, 0, "grade", None), row(2, 1)])
    v1 = ev.view()
    put(ev, [row(3, 2), row(4, 3, "log", "chat_saved")])
    v2 = ev.view()
    assert v2.kinds(["grade"]) == v1.kinds(["grade"])
    assert v2.kinds(["log:touch"]) != v1.kinds(["log:touch"])
    assert v2.kinds(["log:touch", "grade"]) != v1.kinds(["log:touch", "grade"])
    assert v2.kinds(["grade", "log:touch"]) == v2.kinds(["log:touch", "grade"])
    assert kind_key({"kind": "log"}) == "log:" and kind_key({"kind": "log", "payload": 3}) == "log:"
    assert kind_key({"kind": "void"}) == "void" and kind_key({}) == ""


def test_pos_is_the_first_index_past_a_key(ev):
    put(ev, [row(i, i * 10) for i in range(1, 6)])
    v = ev.view()
    assert v.pos(("", "")) == 0 and v.pos((ts(30), "")) == 2
    assert v.pos((ts(30), row(3, 0)["id"])) == 3
    assert v.pos(("9", "")) == 5


# ---- changes that are not appends -----------------------------------------------------------


def test_a_late_older_event_bumps_gen_and_names_where(ev):
    put(ev, [row(i, i * 10) for i in range(1, 6)])
    v1 = ev.view()
    put(ev, [row(6, 25)])  # sorts between the 2nd and 3rd
    v2 = ev.view()
    assert v2.gen == v1.gen + 1 and v2.stable(v1.token) == 2
    assert ev.changed_from(v1.token) == (ts(25), row(6, 0)["id"])
    assert v2.events[2]["id"] == row(6, 0)["id"]
    check_view(ev, v2)
    put(ev, [row(7, 100)])  # a plain append after it: gen stays, the older token still sees it
    v3 = ev.view()
    assert v3.gen == v2.gen and v3.stable(v2.token) == 6 and v3.stable(v1.token) == 2
    assert ev.changed_from(v2.token) is None and ev.changed_from(v1.token)[0] == ts(25)
    put(ev, [row(8, 15)])
    v4 = ev.view()
    assert v4.stable(v1.token) == 1 and v4.stable(v3.token) == 1
    assert v4.changed_from(v1.token) == (ts(15), row(8, 0)["id"])
    check_view(ev, v4)


def test_an_event_with_the_last_timestamp_and_a_smaller_id_is_late(ev):
    put(ev, [row(5, 50), row(9, 50)])
    v1 = ev.view()
    put(ev, [row(7, 50)])
    v2 = ev.view()
    assert v2.gen == v1.gen + 1 and v2.stable(v1.token) == 1
    assert [e["id"] for e in v2.events][1] == row(7, 0)["id"]


def test_a_conflict_copy_is_a_change_only_below_the_end(ev):
    put(ev, [row(i, i * 10) for i in range(1, 4)])
    v1 = ev.view()
    put(ev, [row(4, 40)], name="cli (conflict copy)")  # a later event: an append
    v2 = ev.view()
    assert v2.gen == v1.gen and v2.stable(v1.token) == 3 and v2.n == 4
    put(ev, [row(5, 15)], name="cli (conflict copy)")  # an older one
    v3 = ev.view()
    assert v3.gen == v2.gen + 1 and v3.stable(v2.token) == 1
    assert ev.changed_from(v2.token) == (ts(15), row(5, 0)["id"])
    check_view(ev, v3)
    put(ev, [row(6, 50)])
    v4 = ev.view()
    assert v4.gen == v3.gen and v4.stable(v3.token) == 5
    check_view(ev, v4)


def test_a_conflict_copy_that_leaves_does_not_double_the_log(ev):
    # a view built with a copy keeps no per-file records, so the next one is a rebuild
    put(ev, [row(i, i * 10) for i in range(5)])
    copy = put(ev, [row(100 + i, 5 + i * 10) for i in range(3)], name="cli (conflict copy)")
    v1 = ev.view()
    assert v1.n == 8
    copy.unlink()
    v2 = ev.view()
    assert v2.n == 5 and len(set(ids(v2))) == 5 and v2.gen == v1.gen + 1
    check_view(ev, v2)
    put(ev, [row(5, 60)])
    v3 = ev.view()
    assert v3.n == 6 and v3.gen == v2.gen
    check_view(ev, v3)


def test_a_shrunk_file_is_a_change_at_the_first_missing_event(ev):
    path = put(ev, [row(i, i * 10) for i in range(1, 6)])
    v1 = ev.view()
    keep = path.read_bytes().splitlines(keepends=True)[:3]
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(b"".join(keep))
    os.replace(tmp, path)  # as undo does
    v2 = ev.view()
    assert v2.n == 3 and v2.gen == v1.gen + 1 and v2.stable(v1.token) == 3
    assert ev.changed_from(v1.token) == (ts(40), row(4, 0)["id"])
    check_view(ev, v2)
    os.remove(path)  # the file gone altogether
    v3 = ev.view()
    assert (
        v3.n == 0
        and v3.stable(v2.token) == 0
        and ev.changed_from(v2.token) == (ts(10), row(1, 0)["id"])
    )


def test_a_rewritten_file_of_the_same_size_is_a_change(ev):
    path = put(ev, [row(i, i * 10, "grade", None, verdict="correct") for i in range(1, 6)])
    v1 = ev.view()
    data = path.read_bytes()
    lines = data.splitlines(keepends=True)
    lines[2] = lines[2].replace(b"correct", b"wrongss")
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(b"".join(lines))
    assert len(b"".join(lines)) == len(data)
    os.replace(tmp, path)
    os.utime(path, (time.time() + 5, time.time() + 5))
    v2 = ev.view()
    assert v2.gen == v1.gen + 1 and v2.stable(v1.token) == 2
    assert v2.events[2]["verdict"] == "wrongss"
    check_view(ev, v2)


def test_a_ledger_change_is_a_change_at_zero(ev, home):
    put(ev, [row(i, i * 10) for i in range(1, 4)])
    v1 = ev.view()
    assert v1.ledger == ""
    ps = {"Royal Enfield Hunter 350"}
    tombstone.add(ev.vault, tombstone.phrases(ps, ps))
    v2 = ev.view()
    assert v2.ledger != "" and v2.gen == v1.gen + 1 and v2.n == 4  # the ledger event too
    assert v2.stable(v1.token) == 0 and ev.changed_from(v1.token) == ("", "")
    check_view(ev, v2)
    ps2 = {"Farah Siddiqui"}
    tombstone.add(ev.vault, tombstone.phrases(ps2, ps2))
    v3 = ev.view()
    assert v3.ledger != v2.ledger and v3.stable(v2.token) == 0
    put(ev, [row(9, 99 * 86400)])  # after the ledger events, stamped now
    v4 = ev.view()
    assert v4.gen == v3.gen and v4.ledger == v3.ledger and v4.stable(v3.token) == v3.n
    check_view(ev, v4)


def test_a_tail_event_is_redacted_like_the_rest(ev, home):
    put(ev, [row(1, 10)])
    ps = {"Royal Enfield Hunter 350"}
    tombstone.add(ev.vault, tombstone.phrases(ps, ps))
    v1 = ev.view()
    put(ev, [row(2, 99 * 86400, "log", "note_saved", text="My Royal Enfield Hunter 350 is red")])
    v2 = ev.view()
    assert v2.gen == v1.gen and "Royal Enfield" not in json.dumps(v2.events)
    assert v2.events == reference(ev)


def test_a_token_from_another_chain_is_stable_for_nothing(ev):
    put(ev, [row(1, 1), row(2, 2)])
    v1 = ev.view()
    events._VIEWS.clear()  # a fresh chain, as a restarted process has
    v2 = ev.view()
    assert v2.n == 2 and v2.stable(v1.token) == 0 and v2.changed_from(v1.token) == ("", "")
    assert v2.stable(v2.token) == 2 and v2.changed_from(v2.token) is None


def test_the_change_history_is_bounded(ev):
    put(ev, [row(1, 1000)])
    first = ev.view().token
    for i in range(events._HIST + 5):
        put(ev, [row(10 + i, i)])
        ev.view()
    v = ev.view()
    assert v.stable(first) == 0 and v.changed_from(first) == ("", "")  # too old to say
    mid = v.token
    put(ev, [row(500, 0)])  # sorts after id 10 at ts 0: index 1
    assert ev.view().stable(mid) == 1


# ---- properties -------------------------------------------------------------------------------

op = st.tuples(
    st.sampled_from(["tail", "late", "copy"]),
    st.integers(0, len(KINDS) - 1),
    st.integers(1, 40),
    st.integers(0, 3),
)


@settings(max_examples=60, deadline=None, suppress_health_check=list(HealthCheck))
@given(st.lists(op, min_size=1, max_size=30), st.lists(st.integers(0, 1200), max_size=6))
def test_digests_kinds_and_stable_hold_after_random_appends_and_inserts(ops, probes):
    with tempfile.TemporaryDirectory() as d:
        ev = EventLog(Vault(Path(d)))
        n, top, seen = 0, 0, []
        for what, ki, back, count in ops:
            kind, pk = KINDS[ki]
            batch = []
            for _ in range(count + 1):
                n += 1
                if what == "tail":
                    top += back % 3  # ties in ts are fine: the id then orders
                    batch.append(row(n, top, kind, pk))
                else:
                    batch.append(row(n, max(0, top - back), kind, pk))
            put(ev, batch, name="cli (copy)" if what == "copy" else "cli")
            view = ev.view()
            check_view(ev, view)
            seen.append(
                (
                    view.token,
                    ids(view),
                    view.kinds(["grade", "log:touch"]),
                    view.of_kinds(["grade", "log:touch"]),
                )
            )
            for tok, old, kd, sub in seen:
                k = lcp(old, ids(view))
                assert view.stable(tok) == k
                assert (view.changed_from(tok) is None) == (k == len(old))
                if k < len(old):
                    assert view.changed_from(tok) == (view.events[k]["ts"], view.events[k]["id"])
                assert (view.kinds(["grade", "log:touch"]) == kd) == (
                    view.of_kinds(["grade", "log:touch"]) == sub
                )
            for p in probes:
                assert view.digest(p % (view.n + 1)) == chain(ids(view)[: p % (view.n + 1)])


def counts(evs):
    out = {}
    for e in evs:
        out[kind_key(e)] = out.get(kind_key(e), 0) + 1
    return out


@settings(max_examples=60, deadline=None, suppress_health_check=list(HealthCheck))
@given(st.lists(st.lists(op, min_size=1, max_size=4), min_size=1, max_size=12))
def test_an_incremental_fold_matches_the_full_fold(batches):
    """'s test_incremental_fold_matches_the_full_fold on the View: a counting fold resumed at
    stable(token), from a state kept at the last token, equals the full fold after every batch."""
    with tempfile.TemporaryDirectory() as d:
        ev = EventLog(Vault(Path(d)))
        n, top, cp = 0, 0, None  # cp: (token, count of events folded, state)
        for batch in batches:
            for what, ki, back, count in batch:
                kind, pk = KINDS[ki]
                evs = []
                for _ in range(count + 1):
                    n += 1
                    top += back % 3 if what == "tail" else 0
                    evs.append(row(n, top if what == "tail" else max(0, top - back), kind, pk))
                put(ev, evs, name="cli (copy)" if what == "copy" else "cli")
            view = ev.view()
            if cp is not None and (k := view.stable(cp[0])) == cp[1]:
                state = dict(cp[2])
                for e in view.events[k:]:
                    state[kind_key(e)] = state.get(kind_key(e), 0) + 1
            else:  # a change inside what was folded: start again
                state = counts(view.events)
            assert state == counts(reference(ev))
            cp = (view.token, view.n, state)


# ---- bench ------------------------------------------------------------------------------------


@pytest.mark.slow
@pytest.mark.perf
def test_view_and_iter_events_after_an_append_at_50k(tmp_path):
    """T1 gate: view() under 20 ms and iter_events no slower than 283 ms after an append at 50k
    events (730 days, the probe's event mix), with a ledger-free vault."""
    rnd = random.Random(7)
    root = tmp_path / "v"
    start, total = datetime(2024, 12, 2, tzinfo=UTC), 50_000
    mix = (
        [("log", "touch")] * 47
        + [("ask", None)] * 12
        + [("grade", None)] * 12
        + [("log", "chat_saved")] * 10
        + [("log", "change")] * 15
        + [("log", "taught")] * 4
    )
    files: dict[str, list[bytes]] = {}
    for i in range(total):
        t = start + timedelta(seconds=i * (730 * 86400) // total)
        kind, pk = rnd.choice(mix)
        e = {
            "id": f"01JD{i:022d}",
            "key": f"01JD{i:022d}",
            "ts": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "day": t.date().isoformat(),
            "session": "cli",
            "kind": kind,
            "source": "self",
            "schema": 1,
            "object": f"concept:c{rnd.randrange(300)}",
            "verdict": "correct",
        }
        if pk:
            e["payload"] = {"kind": pk, "text": "x" * 60}
        files.setdefault(f"{t:%Y}/{t:%m}", []).append(
            (json.dumps(e, separators=(",", ":")) + "\n").encode()
        )
    for month, lines in files.items():
        p = root / "events" / month / "cli.jsonl"
        p.parent.mkdir(parents=True)
        p.write_bytes(b"".join(lines))
    ev = EventLog(Vault(root))
    t0 = time.perf_counter()
    v0 = ev.view()
    cold = time.perf_counter() - t0
    assert v0.n == total
    views, iters = [], []
    for i in range(15):
        ev.append(
            session="cli",
            kind="log",
            source="self",
            fields={"payload": {"kind": "touch"}},
            now=datetime(2026, 12, 8, 9, tzinfo=UTC) + timedelta(seconds=2 * i),
        )
        t0 = time.perf_counter()
        v = ev.view()
        views.append(time.perf_counter() - t0)
        assert v.n == total + 1 + 2 * i and v.gen == v0.gen
        ev.append(
            session="cli",
            kind="log",
            source="self",
            fields={"payload": {"kind": "touch"}},
            now=datetime(2026, 12, 8, 9, tzinfo=UTC) + timedelta(seconds=2 * i + 1),
        )
        t0 = time.perf_counter()
        n = len(list(ev.iter_events()))
        iters.append(time.perf_counter() - t0)
        assert n == total + 2 + 2 * i
    print(
        f"cold view {cold * 1000:.0f} ms; view after an append: median "
        f"{statistics.median(views) * 1000:.1f} ms, max {max(views) * 1000:.1f} ms; "
        f"iter_events after an append: median {statistics.median(iters) * 1000:.0f} ms, "
        f"max {max(iters) * 1000:.0f} ms"
    )
    assert statistics.median(views) < 0.020
    assert statistics.median(iters) < 0.283


@pytest.mark.parametrize("n", [255, 256, 257, 512])
def test_a_copy_of_the_last_event_rewinds_at_a_digest_block_edge(n):
    """SECREV6 L2: with len(log) a multiple of _STEP the copy's position is len, past the last
    mark: `_rewind` raised IndexError on every view. The rewound index equals a fresh one."""
    evs = [
        {"id": f"e{i:04d}", "ts": f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}", "kind": "ask"}
        for i in range(n)
    ]
    evs.sort(key=events._ev_key)
    marks, pos, sums = [], {}, {}
    head = events._index(evs, 0, marks, events._H0, pos, sums)
    prev = events.View(evs, 0, "", "u", (), marks, head, pos, sums, None)
    dup = dict(evs[-1])
    lp = bisect.bisect_right(evs, events._ev_key(dup), key=events._ev_key)
    new = evs[:lp] + sorted(evs[lp:] + [dup], key=events._ev_key)
    marks2, head2, pos2, sums2, start = events._rewind(prev, lp)
    got = events._index(new, start, marks2, head2, pos2, sums2)
    want_marks, want_pos, want_sums = [], {}, {}
    want = events._index(new, 0, want_marks, events._H0, want_pos, want_sums)
    assert (got, marks2, pos2, sums2) == (want, want_marks, want_pos, want_sums)
