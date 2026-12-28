"""foldcache (T2): the warm K memo and the resumable fold equal the full fold under late
events, new session files and ledger changes; the debug self-checks catch a planted mutation, a
planted wrong `kinds` and a planted drift. Every test runs on the real events.View, built by
EventLog.view over session files in a tmp vault."""

import json
import re
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from foldgen import histories
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from keepfold import events, foldcache, tombstone
from keepfold.events import EventLog, kind_key
from keepfold.foldcache import FoldMismatch, Spec
from keepfold.vault import Vault


class Lab:
    """A tmp vault whose events are written as session files, the way other processes write
    them. `view()` is the shared View; `fresh()` is a full rebuild that leaves the chain alone."""

    def __init__(self, root):
        self.vault = Vault(Path(root))
        self.log = EventLog(self.vault)
        self.forgets = 0

    def append(self, evs):
        for ev in evs:
            ts = ev["ts"]
            path = self.vault.root / "events" / ts[:4] / ts[5:7] / f"{ev['session']}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "ab") as f:
                f.write((json.dumps(ev, separators=(",", ":")) + "\n").encode())

    def forget(self):
        """A forget through the normal tombstone API: the ledger changes."""
        self.forgets += 1
        p = f"Zyxwv{self.forgets}"
        tombstone.add(self.vault, tombstone.phrases({p}, {p}))

    def view(self):
        return self.log.view()

    def fresh(self):
        keep = dict(events._VIEWS), dict(events._BUILDS)
        events._VIEWS.clear()
        events._BUILDS.clear()
        try:
            return EventLog(self.vault).view()
        finally:
            events._VIEWS.clear()
            events._BUILDS.clear()
            events._VIEWS.update(keep[0])
            events._BUILDS.update(keep[1])


@pytest.fixture
def lab(tmp_path, home):
    return Lab(tmp_path / "vault")


def ctx(today="2026-02-01"):
    return SimpleNamespace(today=today, index=SimpleNamespace(gen=0))


def row(n, ts, kind="grade", session="cli", **extra):
    """An event as EventLog.append writes it, with an id that sorts by `n` among equal ts."""
    eid = f"{'0' * 23}{n:03d}"
    return {
        "id": eid,
        "key": eid,
        "ts": ts,
        "day": ts[:10],
        "session": session,
        "kind": kind,
        "source": "self",
        "schema": 1,
        **extra,
    }


def grade(n, ts, verdict="correct"):
    return row(n, ts, verdict=verdict)


# ---- the generator ----


@settings(max_examples=60, deadline=None)
@given(histories(max_size=60))
def test_generator_yields_valid_real_shaped_events(hist):
    assert len({e["id"] for e in hist}) == len(hist)
    for e in hist:
        assert re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{26}", e["id"])
        assert e["kind"] in events.KINDS and e["source"] in events.SOURCES
        assert events.SESSION_RE.fullmatch(e["session"])
        assert events.parse_ts(e["ts"]).strftime("%Y-%m-%dT%H:%M:%SZ") == e["ts"]
        assert e["day"][:7] == e["ts"][:7] or e["day"] <= e["ts"][:10]
        events._check_fields({k: v for k, v in e.items() if k in events.CLIENT_FIELDS})
        if e["kind"] == "void":
            assert e["ref"] and "reason" in e["payload"]


def test_generator_covers_every_shape_and_skews_the_clock():
    seen, late = set(), False

    @settings(max_examples=40, deadline=None, database=None)
    @given(histories(min_size=40, max_size=40))
    def collect(hist):
        nonlocal late
        seen.update(kind_key(e) for e in hist)
        late |= any(a["ts"] > b["ts"] for a, b in zip(hist, hist[1:], strict=False))

    collect()
    assert {
        "ask",
        "grade",
        "taught",
        "void",
        "remap",
        "change",
        "log:self_report",
        "log:problem_status",
        "log:touch",
        "log:chat_saved",
        "log:reconfirm",
    } <= seen
    assert late


# ---- a toy resumable fold: the live-grade count and the streak of correct ones at the end ----

SPEC = Spec("toy_c", ("keepfold.foldcache",), frozenset({"grade", "void"}), "none", False)


class Toy:
    starts = 0

    def start(self, ctx):
        Toy.starts += 1
        return {"grades": [], "voided": set()}

    def feed(self, s, ev):
        if ev["kind"] == "grade":
            s["grades"].append((ev["id"], ev.get("verdict")))
        else:
            s["voided"].add(ev["ref"])

    def back_ref(self, s, ev):
        return ev["kind"] == "void" and any(g == ev["ref"] for g, _ in s["grades"])

    def finish(self, s, ctx, today):
        live = [v for g, v in s["grades"] if g not in s["voided"]]
        streak = 0
        for v in reversed(live):
            if v != "correct":
                break
            streak += 1
        return {"count": len(live), "streak": streak, "today": today}

    def dump(self, s):
        return {"grades": s["grades"], "voided": sorted(s["voided"])}

    def load(self, d):
        return {"grades": [tuple(g) for g in d["grades"]], "voided": set(d["voided"])}

    def inputs(self, ctx):
        return "in"


def toy_full(view, today="2026-02-01"):
    t = Toy()
    s = {"grades": [], "voided": set()}  # not t.start: that one is counted
    for e in view.of_kinds(SPEC.kinds):
        t.feed(s, e)
    return t.finish(s, None, today)


@pytest.fixture(autouse=True)
def _clean():
    foldcache.clear()
    foldcache.register(SPEC, Toy())
    yield
    foldcache.clear()


def batches(hist, cuts):
    """`hist` (arrival order) as the consecutive slices a log grows by."""
    marks = sorted({*cuts, len(hist)})
    return [hist[a:b] for a, b in zip([0, *marks], marks, strict=False)]


PROPS = {
    "max_examples": 60,
    "deadline": None,
    "suppress_health_check": [HealthCheck.too_slow, HealthCheck.function_scoped_fixture],
}


def drive(hist, cuts, ledger_at, check):
    """Append `hist` batch by batch to a real vault, forget at batch `ledger_at`, and `check`
    the view after each batch against a full rebuild of the log."""
    with tempfile.TemporaryDirectory() as root:
        lab = Lab(root)
        for i, batch in enumerate(batches(hist, [c % (len(hist) + 1) for c in cuts])):
            lab.append(batch)
            if ledger_at is not None and i == ledger_at:
                lab.forget()
            view, want = lab.view(), lab.fresh()
            assert view.events == want.events and view.digest() == want.digest()
            check(view, want)


@settings(**{**PROPS, "max_examples": 80})
@given(
    histories(min_size=1, max_size=50),
    st.lists(st.integers(0, 50), max_size=6),
    st.one_of(st.none(), st.integers(0, 4)),
    st.integers(1, 6),
)
def test_resumable_equals_full_fold_over_a_rebuild(home, hist, cuts, ledger_at, every):
    foldcache.clear()

    def check(view, want):
        assert foldcache.get(view, SPEC, ctx(), "2026-02-01") == toy_full(want)

    with (
        patch.object(foldcache, "CKPT_EVERY", every),
        patch.dict("os.environ", {"KEEPFOLD_DEBUG": "1"}),
        patch.object(foldcache, "CHECK_EVERY", 1),
    ):  # the self-check runs on every call
        drive(hist, cuts, ledger_at, check)


def test_tail_appends_feed_only_the_new_events(lab):
    lab.append([grade(0, "2026-01-01T00:00:01Z"), grade(1, "2026-01-01T00:00:02Z")])
    Toy.starts = 0
    foldcache.get(lab.view(), SPEC, ctx(), "d")
    lab.append([grade(2, "2026-01-01T00:00:09Z", "wrong")])
    v = lab.view()
    out = foldcache.get(v, SPEC, ctx(), "d")
    assert Toy.starts == 1 and out["count"] == 3 and out["streak"] == 0
    assert out == toy_full(lab.fresh(), "d")


def test_late_older_event_back_ref_and_ledger_change_refold(lab):
    h = [grade(0, "2026-01-01T00:00:01Z"), grade(1, "2026-01-01T00:00:03Z")]
    lab.append(h)
    Toy.starts = 0
    foldcache.get(lab.view(), SPEC, ctx(), "d")
    lab.append([grade(5, "2026-01-01T00:00:02Z", "wrong")])  # a late older event
    v2 = lab.view()
    assert foldcache.get(v2, SPEC, ctx(), "d") == toy_full(lab.fresh(), "d")
    assert Toy.starts == 2  # refold from zero (no checkpoint yet)
    lab.append(
        [row(6, "2026-01-01T00:00:09Z", "void", ref=h[0]["id"], payload={"reason": "mistake"})]
    )
    v3 = lab.view()
    assert foldcache.get(v3, SPEC, ctx(), "d") == toy_full(lab.fresh(), "d")
    assert Toy.starts == 3  # back_ref
    lab.forget()
    v4 = lab.view()
    assert v4.ledger != v3.ledger
    assert foldcache.get(v4, SPEC, ctx(), "d") == toy_full(lab.fresh(), "d")
    assert Toy.starts == 4  # ledger change


def test_a_new_session_file_is_a_pure_append(lab):
    lab.append([grade(0, "2026-01-01T00:00:01Z")])
    Toy.starts = 0
    foldcache.get(lab.view(), SPEC, ctx(), "d")
    lab.append(
        [row(1, "2026-01-01T00:00:05Z", session="s_01J00000000000000000000001", verdict="wrong")]
    )
    out = foldcache.get(lab.view(), SPEC, ctx(), "d")
    assert Toy.starts == 1 and out["count"] == 2 and out == toy_full(lab.fresh(), "d")


def test_late_event_restarts_from_a_checkpoint(lab):
    lab.append([grade(i, f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z") for i in range(20)])
    with patch.object(foldcache, "CKPT_EVERY", 4):
        foldcache.get(lab.view(), SPEC, ctx(), "d")
        lab.append([grade(999, "2026-01-01T00:00:15Z", "wrong")])
        Toy.starts = 0
        v = lab.view()
        assert foldcache.get(v, SPEC, ctx(), "d") == toy_full(lab.fresh(), "d")
        assert Toy.starts == 0  # loaded the checkpoint at 16 events, not a refold


def test_same_view_and_day_returns_the_cached_result(lab):
    lab.append([grade(0, "2026-01-01T00:00:01Z")])
    v = lab.view()
    a = foldcache.get(v, SPEC, ctx(), "d1")
    assert foldcache.get(v, SPEC, ctx(), "d1") is a
    assert foldcache.get(v, SPEC, ctx(), "d2")["today"] == "d2"


def test_one_view_on_two_days_and_two_views_with_one_token(lab):
    lab.append([grade(0, "2026-01-01T00:00:01Z")])
    v = lab.view()
    Toy.starts = 0
    a = foldcache.get(v, SPEC, ctx(), "d1")
    b = foldcache.get(v, SPEC, ctx(), "d2")
    assert (a["today"], b["today"]) == ("d1", "d2")
    assert foldcache.get(v, SPEC, ctx(), "d1")["today"] == "d1"
    twin = events.View(
        v.events, v.gen, v.ledger, v._uid, v._hist, v._marks, v._head, v._pos, v._sum, v._files
    )
    assert twin is not v and twin.token == v.token
    out = foldcache.get(twin, SPEC, ctx(), "d1")
    assert out is foldcache.get(v, SPEC, ctx(), "d1") and Toy.starts == 1  # the warm state


def test_an_inputs_change_refolds(lab):
    lab.append([grade(0, "2026-01-01T00:00:01Z")])
    impl = Toy()
    foldcache.register(SPEC, impl)
    Toy.starts = 0
    foldcache.get(lab.view(), SPEC, ctx(), "d")
    impl.inputs = lambda c: "other"
    foldcache.get(lab.view(), SPEC, ctx(), "d")
    assert Toy.starts == 2


# ---- a toy K fold ----

KSPEC = Spec("toy_k", ("keepfold.foldcache",), frozenset({"grade", "void"}), "none", False)
calls = []


def k_compute(evs, ctx):
    calls.append(len(evs))
    voided = {e["ref"] for e in evs if e["kind"] == "void"}
    return [e["id"] for e in evs if e["kind"] == "grade" and e["id"] not in voided]


@settings(**PROPS)
@given(
    histories(min_size=1, max_size=50),
    st.lists(st.integers(0, 50), max_size=6),
    st.one_of(st.none(), st.integers(0, 4)),
)
def test_k_memo_equals_full_fold_over_a_rebuild(home, hist, cuts, ledger_at):
    foldcache.clear()
    run = foldcache.memo(KSPEC, k_compute)

    def check(view, want):
        assert run(view, ctx()) == k_compute(list(want.events), ctx())

    with (
        patch.dict("os.environ", {"KEEPFOLD_DEBUG": "1"}),
        patch.object(foldcache, "CHECK_EVERY", 1),
    ):
        drive(hist, cuts, ledger_at, check)


def test_k_hit_after_an_unrelated_kind_appends(lab):
    run = foldcache.memo(KSPEC, k_compute)
    lab.append([grade(0, "2026-01-01T00:00:01Z")])
    calls.clear()
    a = run(lab.view(), ctx())
    lab.append([row(1, "2026-01-01T00:00:09Z", "log", payload={"kind": "touch", "ids": ["c"]})])
    assert run(lab.view(), ctx()) is a and len(calls) == 1
    lab.forget()
    run(lab.view(), ctx())
    assert len(calls) == 2  # the ledger is in the key


def test_k_key_holds_today_and_page_generation(lab):
    spec = Spec("toy_k2", ("keepfold.foldcache",), frozenset({"grade"}), "day", True)
    run = foldcache.memo(spec, k_compute)
    lab.append([grade(0, "2026-01-01T00:00:01Z")])
    v = lab.view()
    calls.clear()
    run(v, ctx("d1"))
    run(v, ctx("d1"))
    assert len(calls) == 1
    run(v, ctx("d2"))
    c = ctx("d2")
    c.index.gen = 1
    run(v, c)
    assert len(calls) == 3


def test_get_dispatches_to_a_k_fold(lab):
    foldcache.memo(KSPEC, k_compute)
    lab.append([grade(0, "2026-01-01T00:00:01Z")])
    v = lab.view()
    assert foldcache.get(v, KSPEC, ctx(), "d") == k_compute(v.events, None)


# ---- KEEPFOLD_FOLDCACHE=0 ----


def test_cache_off_is_a_full_fold_every_time(lab):
    lab.append([grade(0, "2026-01-01T00:00:01Z")])
    run = foldcache.memo(KSPEC, k_compute)
    v = lab.view()
    with patch.dict("os.environ", {"KEEPFOLD_FOLDCACHE": "0"}):
        Toy.starts = 0
        calls.clear()
        assert foldcache.get(v, SPEC, ctx(), "d") == toy_full(v, "d")
        assert foldcache.get(v, SPEC, ctx(), "d") == toy_full(v, "d")
        assert Toy.starts == 2
        assert run(v, ctx()) == run(v, ctx()) == k_compute(v.events, None) and len(calls) == 3
        assert not foldcache._C and not foldcache._K


# ---- the debug self-checks ----


def test_self_check_catches_a_planted_mutation(lab):
    def mutating(evs, ctx):
        evs[0]["verdict"] = "wrong"  # writes into the shared view
        return len(evs)

    run = foldcache.memo(
        Spec("toy_mut", ("keepfold.foldcache",), frozenset({"grade"}), "none", False), mutating
    )
    lab.append([grade(0, "2026-01-01T00:00:01Z")])
    v = lab.view()
    with patch.dict("os.environ", {"KEEPFOLD_DEBUG": "1"}):
        run(v, ctx())  # the sample is taken before the fold writes
        with pytest.raises(FoldMismatch, match="mutated"):
            run(v, ctx())
    assert not foldcache._K


def test_self_check_catches_a_planted_wrong_kinds(lab):
    wrong = Spec("toy_wrong", ("keepfold.foldcache",), frozenset({"ask"}), "none", False)
    run = foldcache.memo(wrong, lambda evs, c: sum(e["kind"] == "grade" for e in evs))
    lab.append([grade(0, "2026-01-01T00:00:01Z")])
    v = lab.view()
    assert run(v, ctx()) == 0  # silently stale without the check
    with (
        patch.dict("os.environ", {"KEEPFOLD_DEBUG": "1"}),
        patch.object(foldcache, "CHECK_EVERY", 1),
        pytest.raises(FoldMismatch, match="Spec.kinds"),
    ):
        run(v, ctx())


def test_self_check_catches_a_drifted_resume(lab):
    class Drift(Toy):
        def feed(self, s, ev):  # a planted bug: a resumed state ignores the tail
            if not s.get("seeded"):
                super().feed(s, ev)

        def finish(self, s, ctx, today):
            s["seeded"] = True  # (impure on purpose)
            return super().finish(s, ctx, today)

    foldcache.register(SPEC, Drift())
    with (
        patch.dict("os.environ", {"KEEPFOLD_DEBUG": "1"}),
        patch.object(foldcache, "CHECK_EVERY", 1),
    ):
        lab.append([grade(0, "2026-01-01T00:00:00Z")])
        foldcache.get(lab.view(), SPEC, ctx(), "d")
        lab.append([grade(i, f"2026-01-01T00:00:0{i}Z") for i in range(1, 4)])
        with pytest.raises(FoldMismatch, match="resumed"):
            foldcache.get(lab.view(), SPEC, ctx(), "d")


# ---- code_hash ----


def test_code_hash_covers_modules_and_is_stable():
    a = foldcache.code_hash(("keepfold.foldcache",))
    assert a == foldcache.code_hash(("keepfold.foldcache",)) and len(a) == 32
    assert a != foldcache.code_hash(("keepfold.foldcache", "keepfold.tombstone"))
    with pytest.raises(ValueError):
        foldcache.code_hash(("keepfold.no_such_module_x",))


def test_a_feed_that_raises_midway_leaves_no_half_advanced_state(lab):
    class Flaky(Toy):
        armed = True

        def feed(self, s, ev):
            if ev.get("verdict") == "boom" and Flaky.armed:
                raise ValueError("malformed event")
            super().feed(s, ev)

    foldcache.register(SPEC, Flaky())
    lab.append([grade(0, "2026-01-01T00:00:01Z"), grade(1, "2026-01-01T00:00:02Z")])
    foldcache.get(lab.view(), SPEC, ctx(), "d")
    lab.append([grade(2, "2026-01-01T00:00:03Z"), grade(3, "2026-01-01T00:00:04Z", "boom")])
    with pytest.raises(ValueError, match="malformed"):
        foldcache.get(lab.view(), SPEC, ctx(), "d")  # event 2 was fed, then 3 raised
    Flaky.armed = False
    out = foldcache.get(lab.view(), SPEC, ctx(), "d")
    assert out["count"] == 4  # not 5: event 2 is not fed twice
    assert out == toy_full(lab.fresh(), "d")


def test_a_rewritten_prefix_with_a_trusting_token_still_refolds(lab):
    """L14 mutant: the warm resume must check the id digest at slot.n itself, not lean on
    view.stable alone. A file rewritten in place (same count, one id swapped) is a new log; if
    stable() wrongly vouches for it, the digest guard is the only thing that refolds."""
    lab.append([grade(0, "2026-01-01T00:00:01Z"), grade(1, "2026-01-01T00:00:02Z")])
    foldcache.get(lab.view(), SPEC, ctx(), "d")
    path = next((lab.vault.root / "events").rglob("*.jsonl"))
    path.write_bytes(
        path.read_bytes()
        .replace(grade(1, "x")["id"].encode(), row(7, "x")["id"].encode())
        .replace(b'"verdict":"correct"}', b'"verdict":"wrong"}')
    )
    v = lab.fresh()
    with patch.object(events.View, "stable", lambda self, token: min(token.n, self.n)):
        out = foldcache.get(v, SPEC, ctx(), "d")
    assert out == toy_full(lab.fresh(), "d")
