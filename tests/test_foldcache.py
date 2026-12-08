"""foldcache (R72 T2): the warm K memo and the resumable fold equal the full fold under late
events, ledger changes and back-refs; the debug self-checks catch a planted mutation and a
planted wrong `kinds`. Runs against a small list-backed fake of the §3.1 View."""

import hashlib
import re
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from foldgen import histories, view_order
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from keepfold import events, foldcache
from keepfold.foldcache import FoldMismatch, Spec, kind_key


class FakeView:
    """The §3.1 View over a list: gen, n, events, ledger, digest, pos, kinds, of_kinds, stable.
    A token is the earlier FakeView."""

    def __init__(self, evs, ledger="L1", gen=0):
        self.events, self.ledger, self.gen, self.n = list(evs), ledger, gen, len(evs)

    @staticmethod
    def _chain(ids):
        h = hashlib.blake2b(digest_size=16)
        for i in ids:
            h.update(i.encode())
        return h.hexdigest()

    def digest(self, k=None):
        return self._chain(e["id"] for e in self.events[:self.n if k is None else k])

    def pos(self, key):
        return sum(1 for e in self.events if (e["ts"], e["id"]) <= key)

    def of_kinds(self, keys):
        return [e for e in self.events if kind_key(e) in keys]

    def kinds(self, keys):
        return self._chain(e["id"] for e in self.of_kinds(keys))

    def stable(self, token):
        if token.ledger != self.ledger:
            return 0
        k = 0
        for a, b in zip(token.events, self.events, strict=False):
            if a["id"] != b["id"]:
                break
            k += 1
        return k


def ctx(today="2026-02-01"):
    return SimpleNamespace(today=today, index=SimpleNamespace(gen=0))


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
    assert {"ask", "grade", "taught", "void", "remap", "change", "log:self_report",
            "log:problem_status", "log:touch", "log:chat_saved", "log:reconfirm"} <= seen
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


def grow(hist, cuts, ledger_at=None):
    """The view after each batch of `hist` (arrival order) arrived; the ledger changes (and
    the grades it hit are redacted) from batch `ledger_at`."""
    for i, cut in enumerate(sorted({*cuts, len(hist)})):
        seen = view_order(hist[:cut])
        led = "L1"
        if ledger_at is not None and i >= ledger_at:
            led = "L2"
            seen = [{**e, "verdict": "wrong"} if e["kind"] == "grade" else e for e in seen]
        yield FakeView(seen, led)


@settings(max_examples=80, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(histories(min_size=1, max_size=50), st.lists(st.integers(0, 50), max_size=6),
       st.one_of(st.none(), st.integers(0, 4)), st.integers(1, 6))
def test_resumable_equals_full_fold_at_random_positions(hist, cuts, ledger_at, every):
    foldcache.clear()
    with patch.object(foldcache, "CKPT_EVERY", every), \
            patch.dict("os.environ", {"KEEPFOLD_DEBUG": "1"}), \
            patch.object(foldcache, "CHECK_EVERY", 1):  # the self-check runs on every call
        for view in grow(hist, [c % (len(hist) + 1) for c in cuts], ledger_at):
            assert foldcache.get(view, SPEC, ctx(), "2026-02-01") == toy_full(view)


def hist_of(*specs):
    out = []
    for i, (kind, ts, extra) in enumerate(specs):
        out.append({"id": f"{'0' * 25}{i}", "ts": ts, "kind": kind, "day": ts[:10], **extra})
    return out


G = lambda v: {"verdict": v}  # noqa: E731


def test_tail_appends_feed_only_the_new_events():
    h = hist_of(("grade", "2026-01-01T00:00:01Z", G("correct")),
                ("grade", "2026-01-01T00:00:02Z", G("correct")))
    Toy.starts = 0
    foldcache.get(FakeView(h), SPEC, ctx(), "d")
    more = [*h, *hist_of(*[("grade", "2026-01-01T00:00:09Z", G("correct"))])[:0],
            {"id": "0" * 24 + "ZZ", "ts": "2026-01-01T00:00:09Z", "kind": "grade",
             "day": "2026-01-01", "verdict": "wrong"}]
    out = foldcache.get(FakeView(more), SPEC, ctx(), "d")
    assert Toy.starts == 1 and out["count"] == 3 and out["streak"] == 0


def test_late_older_event_back_ref_and_ledger_change_refold():
    h = hist_of(("grade", "2026-01-01T00:00:01Z", G("correct")),
                ("grade", "2026-01-01T00:00:03Z", G("correct")))
    Toy.starts = 0
    foldcache.get(FakeView(h), SPEC, ctx(), "d")
    late = {"id": "0" * 24 + "ZZ", "ts": "2026-01-01T00:00:02Z", "kind": "grade",
            "day": "2026-01-01", "verdict": "wrong"}
    v2 = FakeView(view_order([*h, late]))
    assert foldcache.get(v2, SPEC, ctx(), "d") == toy_full(v2, "d")
    assert Toy.starts == 2  # a late event: refold from zero (no checkpoint yet)
    void = {"id": "0" * 24 + "ZY", "ts": "2026-01-01T00:00:09Z", "kind": "void",
            "day": "2026-01-01", "ref": h[0]["id"]}
    v3 = FakeView(view_order([*h, late, void]))
    assert foldcache.get(v3, SPEC, ctx(), "d") == toy_full(v3, "d")
    assert Toy.starts == 3  # back_ref
    v4 = FakeView(v3.events, ledger="L2")
    foldcache.get(v4, SPEC, ctx(), "d")
    assert Toy.starts == 4  # ledger change


def test_late_event_restarts_from_a_checkpoint():
    h = [{"id": f"{'0' * 23}{i:03d}", "ts": f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}Z",
          "kind": "grade", "day": "2026-01-01", "verdict": "correct"} for i in range(20)]
    with patch.object(foldcache, "CKPT_EVERY", 4):
        foldcache.get(FakeView(h), SPEC, ctx(), "d")
        late = {**h[0], "id": "0" * 23 + "999", "ts": "2026-01-01T00:00:15Z", "verdict": "wrong"}
        Toy.starts = 0
        v = FakeView(view_order([*h, late]))
        assert foldcache.get(v, SPEC, ctx(), "d") == toy_full(v, "d")
        assert Toy.starts == 0  # loaded the checkpoint at 12 events, not a refold


def test_same_view_and_day_returns_the_cached_result():
    v = FakeView(hist_of(("grade", "2026-01-01T00:00:01Z", G("correct"))))
    a = foldcache.get(v, SPEC, ctx(), "d1")
    assert foldcache.get(v, SPEC, ctx(), "d1") is a
    assert foldcache.get(v, SPEC, ctx(), "d2")["today"] == "d2"


def test_an_inputs_change_refolds():
    h = hist_of(("grade", "2026-01-01T00:00:01Z", G("correct")))
    impl = Toy()
    foldcache.register(SPEC, impl)
    Toy.starts = 0
    foldcache.get(FakeView(h), SPEC, ctx(), "d")
    impl.inputs = lambda c: "other"
    foldcache.get(FakeView(h), SPEC, ctx(), "d")
    assert Toy.starts == 2


# ---- a toy K fold ----

KSPEC = Spec("toy_k", ("keepfold.foldcache",), frozenset({"grade", "void"}), "none", False)
calls = []


def k_compute(evs, ctx):
    calls.append(len(evs))
    voided = {e["ref"] for e in evs if e["kind"] == "void"}
    return [e["id"] for e in evs if e["kind"] == "grade" and e["id"] not in voided]


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(histories(min_size=1, max_size=50), st.lists(st.integers(0, 50), max_size=6),
       st.one_of(st.none(), st.integers(0, 4)))
def test_k_memo_equals_full_fold(hist, cuts, ledger_at):
    foldcache.clear()
    run = foldcache.memo(KSPEC, k_compute)
    with patch.dict("os.environ", {"KEEPFOLD_DEBUG": "1"}), \
            patch.object(foldcache, "CHECK_EVERY", 1):
        for view in grow(hist, [c % (len(hist) + 1) for c in cuts], ledger_at):
            assert run(view, ctx()) == k_compute(list(view.events), ctx())


def test_k_hit_after_an_unrelated_kind_appends():
    run = foldcache.memo(KSPEC, k_compute)
    h = hist_of(("grade", "2026-01-01T00:00:01Z", G("correct")))
    calls.clear()
    a = run(FakeView(h), ctx())
    touch = {"id": "0" * 24 + "ZZ", "ts": "2026-01-01T00:00:09Z", "kind": "log", "day": "x",
             "payload": {"kind": "touch", "ids": ["c"]}}
    assert run(FakeView([*h, touch]), ctx()) is a and len(calls) == 1
    run(FakeView(h, ledger="L2"), ctx())
    assert len(calls) == 2  # the ledger is in the key


def test_k_key_holds_today_and_page_generation():
    spec = Spec("toy_k2", ("keepfold.foldcache",), frozenset({"grade"}), "day", True)
    run = foldcache.memo(spec, k_compute)
    v = FakeView(hist_of(("grade", "2026-01-01T00:00:01Z", G("correct"))))
    calls.clear()
    run(v, ctx("d1"))
    run(v, ctx("d1"))
    assert len(calls) == 1
    run(v, ctx("d2"))
    c = ctx("d2")
    c.index.gen = 1
    run(v, c)
    assert len(calls) == 3


def test_get_dispatches_to_a_k_fold():
    foldcache.memo(KSPEC, k_compute)
    v = FakeView(hist_of(("grade", "2026-01-01T00:00:01Z", G("correct"))))
    assert foldcache.get(v, KSPEC, ctx(), "d") == k_compute(v.events, None)


# ---- KEEPFOLD_FOLDCACHE=0 ----

def test_cache_off_is_a_full_fold_every_time():
    h = hist_of(("grade", "2026-01-01T00:00:01Z", G("correct")))
    run = foldcache.memo(KSPEC, k_compute)
    with patch.dict("os.environ", {"KEEPFOLD_FOLDCACHE": "0"}):
        Toy.starts = 0
        calls.clear()
        v = FakeView(h)
        assert foldcache.get(v, SPEC, ctx(), "d") == toy_full(v, "d")
        assert foldcache.get(v, SPEC, ctx(), "d") == toy_full(v, "d")
        assert Toy.starts == 2
        assert run(v, ctx()) == run(v, ctx()) == k_compute(h, None) and len(calls) == 3
        assert not foldcache._C and not foldcache._K


# ---- the debug self-checks ----

def test_self_check_catches_a_planted_mutation():
    def mutating(evs, ctx):
        evs[0]["verdict"] = "wrong"  # writes into the shared view
        return len(evs)

    run = foldcache.memo(Spec("toy_mut", ("keepfold.foldcache",), frozenset({"grade"}), "none",
                              False), mutating)
    v = FakeView(hist_of(("grade", "2026-01-01T00:00:01Z", G("correct"))))
    with patch.dict("os.environ", {"KEEPFOLD_DEBUG": "1"}):
        run(v, ctx())  # the sample is taken before the fold writes
        with pytest.raises(FoldMismatch, match="mutated"):
            run(v, ctx())
    assert not foldcache._K


def test_self_check_catches_a_planted_wrong_kinds():
    wrong = Spec("toy_wrong", ("keepfold.foldcache",), frozenset({"ask"}), "none", False)
    run = foldcache.memo(wrong, lambda evs, c: sum(e["kind"] == "grade" for e in evs))
    v = FakeView(hist_of(("grade", "2026-01-01T00:00:01Z", G("correct"))))
    assert run(v, ctx()) == 0  # silently stale without the check
    with patch.dict("os.environ", {"KEEPFOLD_DEBUG": "1"}), \
            patch.object(foldcache, "CHECK_EVERY", 1):
        with pytest.raises(FoldMismatch, match="Spec.kinds"):
            run(v, ctx())


def test_self_check_catches_a_drifted_resume():
    class Drift(Toy):
        def feed(self, s, ev):  # a planted bug: a resumed state ignores the tail
            if not s.get("seeded"):
                super().feed(s, ev)

        def finish(self, s, ctx, today):
            s["seeded"] = True  # (impure on purpose)
            return super().finish(s, ctx, today)

    foldcache.register(SPEC, Drift())
    h = hist_of(*[("grade", f"2026-01-01T00:00:0{i}Z", G("correct")) for i in range(4)])
    with patch.dict("os.environ", {"KEEPFOLD_DEBUG": "1"}), \
            patch.object(foldcache, "CHECK_EVERY", 1):
        foldcache.get(FakeView(h[:1]), SPEC, ctx(), "d")
        with pytest.raises(FoldMismatch, match="resumed"):
            foldcache.get(FakeView(h), SPEC, ctx(), "d")


# ---- code_hash ----

def test_code_hash_covers_modules_and_is_stable():
    a = foldcache.code_hash(("keepfold.foldcache",))
    assert a == foldcache.code_hash(("keepfold.foldcache",)) and len(a) == 32
    assert a != foldcache.code_hash(("keepfold.foldcache", "keepfold.tombstone"))
    with pytest.raises(ValueError):
        foldcache.code_hash(("keepfold.no_such_module_x",))


def test_kind_key():
    assert kind_key({"kind": "grade"}) == "grade"
    assert kind_key({"kind": "log", "payload": {"kind": "touch"}}) == "log:touch"
    assert kind_key({"kind": "log"}) == "log:"
