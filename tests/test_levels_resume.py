"""The levels fold as a resumable fold on foldcache. The old implementation of `fold`
(and `_items`) is copied below as the oracle: the new `levels.fold` equals it on every fixture
and prefix, and the cached fold (a tail on the warm state, a checkpoint restart, a refold, the
cache off) equals it at random positions over generated histories with voids, regrades, remap
chains and cycles, problem links, exams, day changes, late events and a forget. Made-up vaults
only."""

from __future__ import annotations

import hashlib
import json
import random
import shutil
import statistics
import tempfile
from collections.abc import Iterable, Iterator
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import pytest
from foldgen import histories
from hypothesis import given, settings
from hypothesis import strategies as st
from test_foldcache import PROPS, Lab, drive

from keepfold import events, foldcache, levels, planner
from keepfold.events import EventLog
from keepfold.levels import (
    DEPTH,
    EVIDENCE_LOG_KINDS,
    FOLD_KINDS,
    HIGH_RETENTION,
    RESOLVE_DAYS,
    RESOLVE_EXPOSURES,
    RETENTION,
    SOLID_GAP_DAYS,
    SOLID_PASS_DAYS,
    SOLID_REST_DAYS,
    SOLID_STABILITY,
    ConceptState,
    MistakeState,
    _credit,
    _Item,
    _jitter,
    _pass_day,
    _prefixed,
    _retrievability,
    _schedule,
    placed,
)
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"
SCENARIOS = sorted(p.stem for p in (FIXTURES / "events").glob("*.jsonl"))
_local_day = events.local_day


@pytest.fixture
def lab(tmp_path, home):
    root = tmp_path / "labvault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    return Lab(root)


# ---- the oracle: levels.py before ------------------------------------------------------


def old_items(
    events: Iterable[dict],
    problem_concepts: dict[str, str | list[str]] | None,
) -> Iterator[_Item]:
    """Apply void, regrade and remap, resolve each event's concept, and pull out its verdict."""
    evs = placed(events)
    remap = {
        e["ref"]: e["object"]
        for e in evs
        if e.get("kind") == "remap" and e.get("ref") and e.get("object")
    }
    asks = {e["id"]: e for e in evs if e.get("kind") == "ask"}
    problems = problem_concepts or {}
    touched: set[tuple[str | None, str | None]] = set()  # (concept, day) taught or graded
    primed: set[tuple[str | None, str | None]] = set()  # (concept, day) taught or also-credited
    solved: dict[str, str] = {}  # problem id -> first day it had a correct item
    graded: set[tuple[str | None, str | None]] = set()  # (problem id, day) with a grade

    def follow(obj: str | None) -> str | None:
        seen = set()
        while obj in remap and obj not in seen:  # transitive, cycle-safe
            seen.add(obj)
            obj = remap[obj]
        return obj

    def concept_of(obj: str | None) -> str | None:
        obj = follow(obj)
        return obj.split(":", 1)[1] if isinstance(obj, str) and obj.startswith("concept:") else None

    def linked(pid: str | None) -> list[str]:  # a problem's concepts, primary first
        cs = problems.get(pid.split(":", 1)[1]) if pid else None
        return [cs] if isinstance(cs, str) else list(cs or [])

    for ev in evs:
        kind = ev.get("kind")
        if kind not in FOLD_KINDS:  # remap, resume, close, open, change and any future kind
            continue
        if kind == "grade" and ev.get("ref") in asks:  # grade of a registered ask item
            ask = asks[ev["ref"]]
            ev = {
                **{
                    k: ask[k]
                    for k in (
                        "object",
                        "problem",
                        "also",
                        "targets_mistakes",
                        "item_type",
                        "answer_key",
                    )
                    if k in ask
                },
                **ev,
            }
            if ask.get("targets_mistakes"):  # a grade may name its own too: take the union
                ev["targets_mistakes"] = list(
                    dict.fromkeys([*ask["targets_mistakes"], *(ev.get("targets_mistakes") or [])])
                )
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        pkind = payload.get("kind") if kind == "log" else None
        if pkind is not None and pkind not in EVIDENCE_LOG_KINDS:
            pkind = None  # touch, need, journal...: never taught, verdict or problem evidence

        def get(name, ev=ev, payload=payload):
            return ev.get(name, payload.get(name))

        obj = (
            ev.get("object")
            or _prefixed(payload.get("concept"), "concept")
            or ev.get("problem")
            or _prefixed(payload.get("problem"), "problem")
        )
        obj = follow(obj)
        on_problem = isinstance(obj, str) and obj.startswith("problem:")
        pid = obj if on_problem else _prefixed(get("problem"), "problem")
        concept = concept_of(
            _prefixed((linked(pid) or [None])[0], "concept") if on_problem else obj
        )
        raw = get("also") if isinstance(get("also"), list) else []
        also = [concept_of(_prefixed(a, "concept")) for a in [*raw, *linked(pid)[1:]]]

        item = _Item(
            ev,
            concept,
            taught=kind == "taught" or pkind == "taught",
            also=[a for a in dict.fromkeys(also) if a and a != concept],
        )
        day = ev.get("day")
        if kind == "grade" or pkind == "self_report":
            item.verdict = get("verdict")
            graded.add((pid, day))
        elif pkind == "problem_status" and payload.get("status") == "solved":
            # after that day's graded answer (a mock code phase) it is bookkeeping (board L2)
            item.verdict = None if pid and (pid, day) in graded else "correct"
        elif pkind == "problem_status" and payload.get("status") == "todo":
            continue  # a plan, not evidence
        if item.verdict not in ("correct", "partial", "wrong"):
            item.verdict = None
        item.hints = get("hints") if isinstance(get("hints"), int) else 0
        item.confidence = get("confidence")
        item.item_type = ev.get("item_type")
        if item.item_type is None and (get("problem") or pkind == "problem_status"):
            # solving a problem applies the concept; re-solving one already solved correctly
            # on an earlier day recalls a remembered solution (LEARN-7)
            item.item_type = (
                "recall" if day and pid in solved and solved[pid] < day else "application"
            )
        if kind != "ask":
            item.warm = (concept, day) in touched
            item.primed = (concept, day) in primed
            if item.taught or item.verdict is not None:
                touched.add((concept, day))
            if item.taught:
                primed.add((concept, day))
            if item.verdict == "correct":
                touched.update((a, day) for a in item.also)
                primed.update((a, day) for a in item.also)
                if pid:
                    solved.setdefault(pid, day)
        yield item


def old_fold(
    events: Iterable[dict],
    today: str,
    problem_concepts: dict[str, str | list[str]] | None = None,
    high_retention: set[str] | None = None,
) -> tuple[dict[str, ConceptState], dict[str, MistakeState]]:
    """Replay events into concept and mistake states as of local day `today`.

    `problem_concepts` maps a problem id to its concepts (primary first) or just its primary.

    Concepts in `high_retention` (tested by an exam soon) are scheduled at 0.90, others 0.85.
    """
    events = list(events)
    concepts: dict[str, ConceptState] = {}
    mistakes: dict[str, MistakeState] = {}
    days: dict[str, dict[str, list[_Item]]] = {}  # concept -> day -> verdict/credit items
    evidence: set[str] = set()
    last_taught: dict[str, int] = {}
    last_verdict: dict[str, int] = {}
    # a voided grade still settles its ask: a void or a flip must not reopen it for good
    graded_asks = {e.get("ref") for e in events if e.get("kind") == "grade"}
    asks: list[_Item] = []

    for n, it in enumerate(old_items(events, problem_concepts)):
        ev, c = it.ev, it.concept
        kind, day = ev.get("kind"), ev.get("day")
        if c is None:
            st = None
        else:
            st = concepts.setdefault(c, ConceptState(c))
            st.last_seen = max(filter(None, (st.last_seen, day)), default=None)
        if kind == "ask":
            asks.append(it)
            continue
        if c is not None:
            evidence.add(c)
        if it.taught and c is not None:
            last_taught[c] = n
            st.last_taught_day = day
        if it.verdict is None:
            continue
        if st is not None:
            st.attempts += 1
            last_verdict[c] = n
            days.setdefault(c, {}).setdefault(day, []).append(it)
        if it.verdict == "correct":  # a wrong never touches the also-concepts
            for a in it.also:
                sa = concepts.setdefault(a, ConceptState(a))
                sa.last_seen = max(filter(None, (sa.last_seen, day)), default=None)
                evidence.add(a)
                days.setdefault(a, {}).setdefault(day, []).append(_credit(it, a))
        if it.verdict in ("wrong", "partial"):
            for m in ev.get("mistakes") or []:
                ms = mistakes.setdefault(m, MistakeState(m))
                ms.status, ms.count, ms.last_day, ms.exposures = "open", ms.count + 1, day, []
                if c is not None and c not in ms.concepts:
                    ms.concepts.append(c)
        elif it.verdict == "correct":
            for m in ev.get("targets_mistakes") or []:
                ms = mistakes.get(m)
                if ms is None or ms.status != "open":
                    continue
                ms.exposures.append(day)
                if (
                    len(ms.exposures) >= RESOLVE_EXPOSURES
                    and len(set(ms.exposures)) >= RESOLVE_DAYS
                ):
                    ms.status = "resolved"

    for it in asks:
        if it.concept is not None and it.ev["id"] not in graded_asks:
            concepts[it.concept].asked_not_graded += 1

    today_d = date.fromisoformat(today)
    noon = datetime.combine(today_d, time(12)).astimezone(UTC)  # naive -> system zone
    high = high_retention or set()
    for c, st in concepts.items():
        last_graded = None  # last day with primary items; `also` credit never passes a day
        first_pass = None
        for day in sorted(days.get(c, {})):
            items = [i for i in days[c][day] if not i.credit]
            if not items:
                continue
            d = date.fromisoformat(day)
            # a gap pass: ≥ 7 days after the first pass day and ≥ 3 days off before it
            gap = first_pass is not None and (
                (d - date.fromisoformat(first_pass)).days >= SOLID_GAP_DAYS
                and (d - date.fromisoformat(last_graded)).days >= SOLID_REST_DAYS
            )
            last_graded = day
            for i in items:  # a correct on a later day clears a confident miss
                if i.verdict == "wrong" and i.confidence == 4:
                    st.confident_miss = day
                elif (
                    i.verdict == "correct"
                    and i.hints <= 1
                    and st.confident_miss
                    and day > st.confident_miss
                ):
                    st.confident_miss = None
                if i.verdict == "correct" and i.hints <= 1 and i.item_type in DEPTH:
                    st.depth_pass = True
            if _pass_day(items):
                st.pass_days, st.last_pass_day = st.pass_days + 1, day
                st.gap_pass = st.gap_pass or gap
                first_pass = first_pass or day
        if st.confident_miss and (today_d - date.fromisoformat(st.confident_miss)).days >= 7:
            st.confident_miss = None
        if c in days:
            scheduler, card, st.lapses = _schedule(
                days[c], HIGH_RETENTION if c in high else RETENTION
            )
            last = date.fromisoformat(max(days[c]))
            interval = (card.due.date() - last).days  # due is _review_at(last) + interval
            st.interval_days = interval + _jitter(c, len(days[c]), interval)
            st.next_due = (last + timedelta(days=st.interval_days)).isoformat()
            st.stability = round(card.stability, 2)
            st.retrievability = round(_retrievability(scheduler, card, noon), 3)  # unjittered
            st.last_review = card.last_review
        st.unchecked = c in last_taught and last_taught[c] > last_verdict.get(c, -1)
        st.open_mistakes = sorted(
            m for m, ms in mistakes.items() if ms.status == "open" and c in ms.concepts
        )
        if c not in evidence:
            st.state = "not_started"
        elif c not in days:
            st.state = "unverified"
        elif (
            st.stability >= SOLID_STABILITY
            and st.pass_days >= SOLID_PASS_DAYS
            and last_graded is not None
            and st.last_pass_day == last_graded
            and st.depth_pass
        ):
            if st.gap_pass:  # Solid is shown after a real gap, not only predicted (LEARN-1)
                st.state = (
                    "solid" if today_d <= date.fromisoformat(st.next_due) else "needs_refresh"
                )
            else:  # the label waits for the check, and the check is due on solid_after
                st.state = "learning"
                st.solid_after = max(
                    date.fromisoformat(first_pass) + timedelta(days=SOLID_GAP_DAYS),
                    date.fromisoformat(last_graded) + timedelta(days=SOLID_REST_DAYS),
                ).isoformat()
                if st.solid_after < st.next_due:  # one place, so every due view agrees
                    st.next_due = st.solid_after
                    st.interval_days = (
                        date.fromisoformat(st.next_due) - date.fromisoformat(max(days[c]))
                    ).days
        else:
            st.state = "learning"
    # `ai_only` (Solid on the model's word alone) postdates this oracle and needs the verified
    # grades its items never carried: take it from the live fold, test_mastery_verified pins it
    live = levels.fold(events, today, problem_concepts, high_retention)[0]
    for c, st in concepts.items():
        if c in live:
            st.ai_only = live[c].ai_only
    return concepts, mistakes


# ---- helpers ------------------------------------------------------------------------------

DAYS = ["2026-01-02", "2026-01-20", "2026-03-01"]  # the generator's events span a few days


def old_last_questions(events, pcs):
    out = {}
    for it in old_items(events, pcs):
        q = it.ev.get("question")
        if it.concept and isinstance(q, str) and q.strip():
            out[it.concept] = q
    return out


def pcs_of(view_events=None):
    return {"p0": ["c0", "c1"], "p1": "c2", "p2": ["c3"]}


def token(today, high):
    return (
        today
        if not high
        else f"{today}|"
        + hashlib.blake2b("\n".join(sorted(high)).encode(), digest_size=8).hexdigest()
    )


def resumed(view, today, pcs, high=frozenset()):
    """The fold through foldcache (the warm state, checkpoints, a refold)."""
    return foldcache.get(view, levels.SPEC, levels._Ctx(view, pcs, high), token(today, high))


def assert_equal_to_old(view, want_events, pcs, high, today):
    got = resumed(view, today, pcs, high)
    want = old_fold(want_events, today, pcs, set(high))
    assert got[0] == want[0] and got[1] == want[1]
    assert list(got[0]) == list(want[0])  # concepts in the same order
    assert got[2] == old_last_questions(want_events, pcs)
    assert levels.fold(want_events, today, pcs, set(high)) == want


@pytest.fixture(autouse=True)
def _clean():
    foldcache.clear()
    levels._MEMO.clear()
    levels._FACTS.clear()
    yield
    foldcache.clear()


# ---- fold == the old implementation, on every fixture scenario ----------------------------


def build_scenario(log, name):
    appended = []
    for line in (FIXTURES / "events" / f"{name}.jsonl").read_text("utf-8").splitlines():
        if not line.strip():
            continue
        spec = json.loads(line)
        fields = {
            k: appended[int(v[1:])]["id"] if isinstance(v, str) and v.startswith("@") else v
            for k, v in spec["fields"].items()
        }
        appended.append(
            log.append(
                session="cli",
                kind=spec["kind"],
                source=spec.get("source", "tutor"),
                fields=fields,
                mode=spec.get("mode"),
                now=datetime.fromisoformat(spec["at"]),
            )
        )
    expected = json.loads((FIXTURES / "events" / f"{name}.expected.json").read_text("utf-8"))
    return appended, expected


@pytest.fixture
def log(tmp_path, monkeypatch):
    monkeypatch.setattr(events, "local_day", lambda ts, tz=None: _local_day(ts, UTC))
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    return EventLog(Vault(root))


@pytest.mark.parametrize("name", SCENARIOS)
def test_fold_equals_the_old_fold_on_every_fixture_prefix(log, name):
    appended, expected = build_scenario(log, name)
    pcs = expected.get("problem_concepts")
    todays = sorted({cp["today"] for cp in expected["checkpoints"]} | {"2027-01-01"})
    for k in range(len(appended) + 1):
        for today in todays:
            assert levels.fold(appended[:k], today, pcs) == old_fold(appended[:k], today, pcs)
            high = {"two-pointers"}
            assert levels.fold(appended[:k], today, pcs, high) == old_fold(
                appended[:k], today, pcs, high
            )


@pytest.mark.parametrize("name", SCENARIOS)
def test_resume_equals_full_on_every_fixture_at_five_positions(log, lab, name):
    """The vault grows event by event; at 5 positions the cached fold (a tail on the warm
    state, from a checkpoint or a refold) equals the old full fold and `last_questions` the
    old one."""
    appended, expected = build_scenario(log, name)
    pcs = expected.get("problem_concepts")
    assert appended, name
    cuts = sorted({max(1, len(appended) * i // 5) for i in range(1, 6)})
    for lo, hi in zip([0, *cuts], cuts, strict=False):
        lab.append(appended[lo:hi])
        view = lab.view()
        for today in (expected["checkpoints"][-1]["today"], "2027-01-01"):
            for high in (frozenset(), frozenset({"two-pointers"})):
                assert_equal_to_old(view, list(view.events), pcs, high, today)


# ---- resume == full over generated histories ----------------------------------------------


@settings(**{**PROPS, "max_examples": 120})
@given(
    histories(min_size=1, max_size=45),
    st.lists(st.integers(0, 45), max_size=6),
    st.one_of(st.none(), st.integers(0, 4)),
    st.integers(1, 6),
    st.sets(st.sampled_from(["c0", "c1", "c2", "c3", "c4"]), max_size=3),
)
def test_resume_equals_full_fold_at_random_positions(home, hist, cuts, ledger_at, every, high):
    """Voids, regrades, remap chains and cycles, problem links (`also` credit), exams that move
    retention, day changes with the confident-miss expiry, late events and a forget, with a
    checkpoint every few events and the debug self-check on every call."""
    pcs = pcs_of()

    def check(view, want):
        for today in DAYS:
            assert_equal_to_old(view, list(want.events), pcs, frozenset(high), today)

    with (
        patch.object(foldcache, "CKPT_EVERY", every),
        patch.dict("os.environ", {"KEEPFOLD_DEBUG": "1"}),
        patch.object(foldcache, "CHECK_EVERY", 1),
    ):
        drive(hist, cuts, ledger_at, check)


@settings(**{**PROPS, "max_examples": 60})
@given(histories(min_size=1, max_size=40), st.lists(st.integers(0, 40), max_size=4))
def test_the_cache_off_is_the_same_fold(home, hist, cuts):
    pcs = pcs_of()

    def check(view, want):
        with patch.dict("os.environ", {"KEEPFOLD_FOLDCACHE": "0"}):
            assert_equal_to_old(view, list(want.events), pcs, frozenset(), DAYS[1])

    drive(hist, cuts, None, check)


@settings(**{**PROPS, "max_examples": 80})
@given(histories(min_size=1, max_size=45), st.integers(0, 45))
def test_a_state_dumped_and_loaded_feeds_on_like_the_original(home, hist, cut):
    """dump -> JSON -> load in the middle of a pass changes nothing."""
    pcs = pcs_of()
    with tempfile.TemporaryDirectory() as root:
        lab = Lab(root)
        lab.append(hist)
        view = lab.view()
        impl, ctx = levels._Levels(), levels._Ctx(view, pcs, frozenset())
        s = impl.start(ctx)
        feed = [e for e in view.events if events.kind_key(e) in levels.SPEC.kinds]
        for i, ev in enumerate(feed):
            if i == cut:
                s = impl.load(json.loads(json.dumps(impl.dump(s))))
            impl.feed(s, ev)
        for today in DAYS:
            want = old_fold(list(view.events), today, pcs)
            assert impl.finish(s, ctx, today)[:2] == want
        assert impl.finish(s, ctx, None)[2] == old_last_questions(list(view.events), pcs)


# ---- the shapes the generator may miss, by hand -------------------------------------------


def ev(n, ts, kind, session="cli", **extra):
    eid = f"{'0' * 23}{n:03d}"
    return {
        "id": eid,
        "key": eid,
        "ts": ts,
        "day": ts[:10],
        "session": session,
        "kind": kind,
        "source": "tutor",
        "schema": 1,
        **extra,
    }


def ask(n, ts, obj, q=None, **extra):
    return ev(n, ts, "ask", object=obj, question=q or f"q{n}?", **extra)


def grade_ev(n, ts, verdict="correct", **extra):
    return ev(n, ts, "grade", verdict=verdict, **extra)


def run(lab, hist, today="2026-02-01", pcs=None, high=frozenset()):
    lab.append(hist)
    view = lab.view()
    assert_equal_to_old(view, list(lab.fresh().events), pcs or {}, high, today)
    return view


def test_a_void_of_a_folded_grade_at_the_tail_refolds_to_the_same_answer(lab):
    g = grade_ev(1, "2026-01-01T09:00:00Z", object="concept:c0", verdict="wrong", confidence=4)
    run(
        lab,
        [
            ask(0, "2026-01-01T08:00:00Z", "concept:c0"),
            g,
            grade_ev(2, "2026-01-02T09:00:00Z", object="concept:c0"),
        ],
    )
    run(lab, [ev(3, "2026-01-03T09:00:00Z", "void", ref=g["id"], payload={"reason": "mistake"})])
    run(lab, [grade_ev(4, "2026-01-04T09:00:00Z", object="concept:c0")], today="2026-01-20")


def test_a_regrade_of_a_voided_grade_lands_on_the_grades_day(lab):
    g = grade_ev(1, "2026-01-01T09:00:00Z", object="concept:c0", verdict="wrong")
    other = grade_ev(2, "2026-01-02T09:00:00Z", object="concept:c0", verdict="correct")
    run(lab, [g, other])
    void = ev(3, "2026-01-03T09:00:00Z", "void", ref=g["id"], payload={"reason": "flip"})
    regrade = ev(
        4,
        "2026-01-03T09:00:01Z",
        "log",
        object="concept:c0",
        payload={
            "kind": "self_report",
            "concept": "c0",
            "verdict": "correct",
            "regrade_of": g["id"],
        },
    )
    run(lab, [void, regrade])
    run(lab, [grade_ev(5, "2026-01-04T09:00:00Z", object="concept:c0", verdict="partial")])


def test_remap_chains_and_cycles_apply_to_what_came_before(lab):
    hist = [
        grade_ev(1, "2026-01-01T09:00:00Z", object="concept:a"),
        grade_ev(2, "2026-01-02T09:00:00Z", object="concept:b", verdict="wrong"),
    ]
    run(lab, hist)
    run(lab, [ev(3, "2026-01-03T09:00:00Z", "remap", ref="concept:a", object="concept:b")])
    run(lab, [ev(4, "2026-01-03T10:00:00Z", "remap", ref="concept:b", object="concept:c")])
    run(lab, [ev(5, "2026-01-03T11:00:00Z", "remap", ref="concept:c", object="concept:a")])
    run(lab, [grade_ev(6, "2026-01-04T09:00:00Z", object="concept:a")])


def test_a_grade_before_the_ask_it_names_is_still_merged(lab):
    """A device clock behind: the grade sorts before its ask. Only the full fold places it."""
    a = ask(
        5,
        "2026-01-01T10:00:00Z",
        "concept:c0",
        problem="problem:p0",
        also=["concept:c1"],
        item_type="transfer",
    )
    g = grade_ev(2, "2026-01-01T09:00:00Z", ref=a["id"], confidence=4)
    run(lab, [g, ask(1, "2026-01-01T08:00:00Z", "concept:c2")], pcs=pcs_of())  # same pcs: a tail
    run(lab, [a], pcs=pcs_of())
    run(lab, [grade_ev(9, "2026-01-02T09:00:00Z", ref=a["id"])], pcs=pcs_of())


def test_exams_and_problem_links_and_the_confident_miss_expiry(lab):
    h = [
        grade_ev(1, "2026-01-01T09:00:00Z", object="concept:c0", verdict="wrong", confidence=4),
        grade_ev(2, "2026-01-01T09:05:00Z", object="problem:p0", item_type="application"),
        ev(
            3,
            "2026-01-02T09:00:00Z",
            "log",
            object="problem:p1",
            payload={"kind": "problem_status", "problem": "p1", "status": "solved"},
        ),
        ev(4, "2026-01-02T09:00:30Z", "taught", object="concept:c3"),
    ]
    view = run(lab, h, today="2026-01-02", pcs=pcs_of())
    for today in ("2026-01-05", "2026-01-09", "2026-02-01"):
        for high in (frozenset(), frozenset({"c0", "c2"})):
            assert_equal_to_old(view, list(view.events), pcs_of(), high, today)


def test_a_log_of_any_kind_with_an_object_lands_on_its_concept(lab):
    run(
        lab,
        [
            ev(
                1,
                "2026-01-01T09:00:00Z",
                "log",
                object="concept:z",
                payload={"kind": "some_future_kind", "question": "why?"},
            )
        ],
    )


# ---- planner.last_questions and the replay path -------------------------------------------


def test_planner_last_questions_and_current_states_match_the_old_ones(lab):
    h = [
        ask(1, "2026-01-01T09:00:00Z", "concept:c0", "first?"),
        grade_ev(2, "2026-01-01T09:01:00Z", object="concept:c0", question="graded as asked?"),
        ask(3, "2026-01-02T09:00:00Z", "concept:c1", "  "),
        ask(4, "2026-01-02T09:00:01Z", "concept:c1", "second?"),
        ev(5, "2026-01-03T09:00:00Z", "log", payload={"kind": "touch", "ids": ["c0"]}),
    ]
    lab.append(h)
    want = old_last_questions(list(lab.fresh().events), levels.problem_concepts(lab.vault))
    assert planner.last_questions(lab.vault) == want == {"c0": "graded as asked?", "c1": "second?"}
    assert list(planner.last_questions(lab.vault)) == list(want)
    assert planner.last_questions(lab.vault, list(lab.fresh().events)) == want
    pcs = levels.problem_concepts(lab.vault)
    got = planner.current_states(lab.vault, "2026-01-05")
    assert got == old_fold(list(lab.fresh().events), "2026-01-05", pcs, set())
    got[0]["c0"].state = "solid"  # a caller's own copy
    assert planner.current_states(lab.vault, "2026-01-05")[0]["c0"].state != "solid"
    assert planner.last_questions(lab.vault) is not planner.last_questions(lab.vault)


# ---- what a resume does not redo ----------------------------------------------------------


@pytest.fixture
def counted(monkeypatch):
    calls = []
    real = levels._schedule

    def count(per_day, retention=levels.RETENTION):
        calls.append((len(per_day), retention))
        return real(per_day, retention)

    monkeypatch.setattr(levels, "_schedule", count)
    return calls


def test_a_new_day_or_an_unrelated_append_reruns_no_schedule(lab, counted):
    lab.append(
        [grade_ev(i, f"2026-01-0{i}T09:00:00Z", object=f"concept:c{i % 3}") for i in range(1, 8)]
    )
    foldcache.clear()
    view = lab.view()
    resumed(view, "2026-01-10", {})
    first = len(counted)
    assert first == 3  # one per concept
    resumed(view, "2026-01-30", {})  # a new day: the today step only
    assert len(counted) == first
    lab.append([ev(30, "2026-01-09T09:00:00Z", "log", payload={"kind": "touch", "ids": ["c0"]})])
    resumed(lab.view(), "2026-01-30", {})  # a touch: no new state at all
    assert len(counted) == first
    lab.append([grade_ev(31, "2026-01-09T10:00:00Z", object="concept:c1")])
    resumed(lab.view(), "2026-01-30", {})  # one grade: that concept's schedule alone
    assert len(counted) == first + 1


def test_an_exam_date_reruns_only_the_concepts_it_moves(lab, counted):
    lab.append(
        [grade_ev(i, f"2026-01-0{i}T09:00:00Z", object=f"concept:c{i % 3}") for i in range(1, 8)]
    )
    view = lab.view()
    resumed(view, "2026-01-10", {})
    n = len(counted)
    resumed(view, "2026-01-10", {}, frozenset({"c0"}))
    assert len(counted) == n + 1 and counted[-1][1] == levels.HIGH_RETENTION
    resumed(view, "2026-01-10", {}, frozenset())  # back: both memoised
    assert len(counted) == n + 1


def test_a_tail_is_fed_without_a_refold_and_a_touch_is_not_fed_at_all(lab):
    lab.append([grade_ev(i, f"2026-01-0{i}T09:00:00Z", object="concept:c0") for i in range(1, 6)])
    starts = []
    real = levels._Levels.start
    with patch.object(
        levels._Levels, "start", lambda self, ctx: starts.append(1) or real(self, ctx)
    ):
        resumed(lab.view(), "2026-01-10", {})
        lab.append(
            [
                grade_ev(9, "2026-01-08T09:00:00Z", object="concept:c0"),
                ev(10, "2026-01-08T09:00:01Z", "log", payload={"kind": "touch", "ids": ["c"]}),
            ]
        )
        view = lab.view()
        assert resumed(view, "2026-01-10", {})[0] == old_fold(list(view.events), "2026-01-10")[0]
        assert len(starts) == 1


# ---- bench gate (not run by the quick suites) ---------------------------------------------


@pytest.mark.slow
@pytest.mark.perf
def test_levels_after_a_touch_and_a_full_refold_at_50k(tmp_path):
    """T3 gate: at 50k events (730 days, 300 concepts, the probe's mix) current_states after one
    appended touch is under 30 ms, and a full refold is no slower than 2155 ms + 10%."""
    rnd = random.Random(7)
    root = tmp_path / "v"
    shutil.copytree(FIXTURES / "vault_mini", root)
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
            "verdict": rnd.choice(["correct", "correct", "partial", "wrong"]),
        }
        if kind == "ask":
            e["question"] = f"question {i}?"
        if pk:
            e["payload"] = {"kind": pk, "text": "x" * 60}
            if pk != "taught":
                e.pop("object")
        files.setdefault(f"{t:%Y}/{t:%m}", []).append(
            (json.dumps(e, separators=(",", ":")) + "\n").encode()
        )
    for month, lines in files.items():
        p = root / "events" / month / "cli.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"".join(lines))
    vault, today = Vault(root), "2026-12-08"
    log = EventLog(vault)
    log.view()
    t0 = perf_counter()
    planner.current_states(vault, today)
    full = perf_counter() - t0
    times = []
    for i in range(15):
        log.append(
            session="cli",
            kind="log",
            source="self",
            fields={"payload": {"kind": "touch"}},
            now=datetime(2026, 12, 8, 9, tzinfo=UTC) + timedelta(seconds=i),
        )
        t0 = perf_counter()
        planner.current_states(vault, today)
        times.append(perf_counter() - t0)
    print(
        f"full refold {full * 1000:.0f} ms; current_states after a touch: median "
        f"{statistics.median(times) * 1000:.1f} ms, max {max(times) * 1000:.1f} ms"
    )
    assert statistics.median(times) < 0.030
    assert full < 2.155 * 1.10


# ---- review fixes -------------------------------------------------------------------------


def test_a_grade_before_its_ask_costs_no_refold_on_a_later_touch(lab):
    """A clock behind puts a grade before the ask it names. The fold places it like `fold`
    does, so a touch after it is fed to the warm state: no restart, no full fold."""
    a = ask(5, "2026-01-01T10:00:00Z", "concept:c0", problem="problem:p0", also=["concept:c1"])
    g = grade_ev(2, "2026-01-01T09:00:00Z", ref=a["id"], confidence=4)
    run(lab, [g, a], pcs=pcs_of())
    starts = []
    real = levels._Levels.start
    with patch.object(
        levels._Levels, "start", lambda self, ctx: starts.append(1) or real(self, ctx)
    ):
        for i in range(3):
            lab.append(
                [
                    ev(
                        20 + i,
                        f"2026-01-02T09:00:0{i}Z",
                        "log",
                        payload={"kind": "touch", "ids": ["c"]},
                    )
                ]
            )
            view = lab.view()
            assert_equal_to_old(view, list(view.events), pcs_of(), frozenset(), "2026-01-10")
        assert starts == []
        lab.append([grade_ev(30, "2026-01-03T09:00:00Z", object="concept:c1")])
        view = lab.view()
        assert_equal_to_old(view, list(view.events), pcs_of(), frozenset(), "2026-01-10")
        assert starts == []


def test_a_finish_that_raises_leaves_no_stale_result(lab):
    lab.append([grade_ev(1, "2026-01-01T09:00:00Z", object="concept:c0")])
    assert resumed(lab.view(), "2026-01-10", {})[0]["c0"].attempts == 1
    bad = grade_ev(2, "2026-01-02T09:00:00Z", object="concept:c0")
    bad["day"] = "oops"
    lab.append([bad])
    view = lab.view()
    for _ in range(2):  # the second call must raise too, not return the first view's result
        with pytest.raises(ValueError):
            resumed(view, "2026-01-10", {})


def test_the_levels_spec_hashes_its_inputs():
    assert {"keepfold.events", "keepfold.foldcache"} <= set(levels.SPEC.modules)
