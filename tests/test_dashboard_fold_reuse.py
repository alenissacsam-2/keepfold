"""R58 T8e: a dashboard rebuild resolves the event log once (`levels.sharing`): the shared item
stream, the fold over it and the cut-day mistakes (`levels.mistakes_as_of`) equal the old ones
(the oracle in test_levels_resume: `old_items`, `old_fold`) over generated histories with voids,
regrades, remap chains and cycles, problem links, late events and skewed clocks, and over a
dashboard built both ways. Made-up vaults only."""

from __future__ import annotations

import json
import shutil
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from foldgen import histories
from hypothesis import given, settings
from hypothesis import strategies as st
from test_foldcache import PROPS
from test_levels_resume import DAYS, ask, grade_ev, old_fold, old_items, pcs_of

from keepfold import dashboard, levels
from keepfold.events import EventLog
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"
CUTS = [*DAYS, "2025-12-31", "2026-01-01", "2026-01-03", "2026-01-10", "2026-02-15"]
CONCEPTS = ["c0", "c1", "c2", "c3", "c4"]


def old_mistakes(events, cut, pcs):
    old = [e for e in events if str(e.get("day", "")) <= cut]
    return old_fold(old, cut, pcs, set())[1]


def same(got, want):
    assert got == want
    assert list(got) == list(want)  # in the same order


@settings(**PROPS)
@given(
    histories(min_size=0, max_size=45),
    st.sampled_from(DAYS),
    st.sets(st.sampled_from(CONCEPTS), max_size=3),
)
def test_the_shared_stream_and_fold_equal_the_old_ones(hist, today, high):
    pcs = pcs_of()
    want_items = list(old_items(hist, pcs))
    want = old_fold(hist, today, pcs, set(high))
    assert list(levels._items(hist, pcs)) == want_items  # no block: nothing shared
    assert levels.fold(hist, today, pcs, set(high)) == want
    with levels.sharing():
        assert list(levels._items(hist, pcs)) == want_items
        assert levels.fold(hist, today, pcs, set(high)) == want  # a hit
        # a filtered copy of the same events (planner's) and a generator are hits too
        assert list(levels._items([e for e in hist if "ts" in e and "id" in e], pcs)) == want_items
        assert levels.fold(iter(hist), today, dict(pcs), set(high)) == want
        assert levels._share.get()["s"][0] == hist


@settings(**PROPS)
@given(histories(min_size=0, max_size=45), st.sampled_from(CUTS))
def test_the_cut_day_mistakes_equal_the_fold_of_the_events_up_to_it(hist, cut):
    pcs = pcs_of()
    want = old_mistakes(hist, cut, pcs)
    same(levels.mistakes_as_of(hist, cut, pcs), want)
    with levels.sharing():
        same(levels.mistakes_as_of(hist, cut, pcs), want)  # no stream yet
        levels.fold(hist, "2026-03-01", pcs)
        same(levels.mistakes_as_of(hist, cut, pcs), want)  # from the shared stream
        assert list(levels._items(hist, pcs)) == list(old_items(hist, pcs))  # still whole


@settings(**PROPS)
@given(histories(min_size=1, max_size=45), st.sampled_from(CUTS))
def test_the_same_events_with_other_problem_links_are_not_a_hit(hist, cut):
    with levels.sharing():
        for pcs in ({"p0": ["c0", "c1"], "p1": "c2"}, {}, {"p0": ["c3"], "p2": ["c4", "c0"]}):
            want = old_fold(hist, "2026-03-01", pcs, set())
            assert levels.fold(hist, "2026-03-01", pcs) == want
            same(levels.mistakes_as_of(hist, cut, pcs), old_mistakes(hist, cut, pcs))


# ---- the shapes the generator may miss, by hand --------------------------------------------


def test_the_usual_log_cuts_from_the_shared_stream_without_a_second_resolve(monkeypatch):
    hist = [
        ask(1, "2026-01-01T08:00:00Z", "concept:c0"),
        grade_ev(2, "2026-01-01T08:01:00Z", "wrong", ref="0" * 23 + "001", mistakes=["m1"]),
        grade_ev(
            3, "2026-01-02T08:01:00Z", "correct", object="concept:c0", targets_mistakes=["m1"]
        ),
        grade_ev(4, "2026-01-09T08:01:00Z", "wrong", object="concept:c1", mistakes=["m2"]),
    ]
    calls = []
    real = levels._stream
    monkeypatch.setattr(levels, "_stream", lambda *a, **k: (calls.append(k), real(*a, **k))[1])
    with levels.sharing():
        got = levels.mistakes_as_of(hist, "2026-01-05", {})
    assert calls == [{}]  # one stream, the whole log's
    same(got, old_mistakes(hist, "2026-01-05", {}))
    assert [(m.id, m.count, m.status) for m in got.values()] == [("m1", 1, "open")]


@pytest.mark.parametrize("late", ["void", "remap", "regrade", "ask"])
def test_a_later_void_remap_regrade_or_ask_is_not_known_at_the_cut(late):
    """The fold of the old events has not seen what is written after the cut day: those events
    are not a prefix of the whole log's items, and the cut is resolved by itself."""
    a, g = (
        ask(1, "2026-01-01T08:00:00Z", "concept:c0"),
        grade_ev(2, "2026-01-01T08:01:00Z", "wrong", ref="0" * 23 + "001", mistakes=["m1"]),
    )
    tail = {
        "void": [{**grade_ev(3, "2026-01-20T08:00:00Z"), "kind": "void", "ref": g["id"]}],
        "remap": [
            {
                **grade_ev(3, "2026-01-20T08:00:00Z"),
                "kind": "remap",
                "ref": "concept:c0",
                "object": "concept:c1",
            }
        ],
        "regrade": [
            {**grade_ev(3, "2026-01-20T08:00:00Z"), "kind": "void", "ref": g["id"]},
            {
                **grade_ev(4, "2026-01-20T08:01:00Z", "correct"),
                "kind": "log",
                "payload": {"kind": "self_report", "regrade_of": g["id"], "verdict": "correct"},
            },
        ],
        "ask": [ask(3, "2026-01-20T08:00:00Z", "concept:c9")],
    }[late]
    hist = [a, g, *tail]
    for pcs in ({}, pcs_of()):
        want = old_mistakes(hist, "2026-01-05", pcs)
        with levels.sharing():
            levels.fold(hist, "2026-02-01", pcs)
            same(levels.mistakes_as_of(hist, "2026-01-05", pcs), want)
        assert [m.status for m in want.values()] == ["open"]  # the grade still counts then


def test_a_grade_naming_an_ask_written_after_the_cut_day_reads_without_it():
    """A device clock behind: the grade is old, its ask is not. The old fold has no ask to merge
    (so no item_type or mistake targets from it); the cut is resolved by itself."""
    g = grade_ev(1, "2026-01-01T08:00:00Z", "wrong", ref="0" * 23 + "002", mistakes=["m1"])
    a = ask(2, "2026-01-20T08:00:00Z", "concept:c0", targets_mistakes=["m2"])
    hist = [g, a]
    with levels.sharing():
        levels.fold(hist, "2026-02-01", {})
        same(levels.mistakes_as_of(hist, "2026-01-05", {}), old_mistakes(hist, "2026-01-05", {}))


def test_an_event_log_changed_inside_a_block_is_not_served_from_the_old_stream():
    hist = [
        ask(1, "2026-01-01T08:00:00Z", "concept:c0"),
        grade_ev(2, "2026-01-01T08:01:00Z", "wrong", ref="0" * 23 + "001"),
    ]
    with levels.sharing():
        assert len(list(levels._items(hist, {}))) == 2
        hist = [*hist, grade_ev(3, "2026-01-02T08:01:00Z", "correct", object="concept:c0")]
        assert len(list(levels._items(hist, {}))) == 3
        hist[1] = {**hist[1], "verdict": "correct"}  # one event replaced by another object
        assert list(levels._items(hist, {})) == list(old_items(hist, {}))
    assert levels._share.get() is None


# ---- the dashboard, built both ways --------------------------------------------------------

NOW = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)


@pytest.fixture
def vault(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    v = Vault(r)
    log = EventLog(v)
    # the cut is 30 days back (dashboard.MISTAKE_DAYS): m1 resolved before it and open again
    # after it, m2 open at it and resolved after it
    rows = [
        (45, "wrong", "two-pointers", ["m1"], None),
        (44, "partial", "arrays-basics", ["m2"], None),
        (36, "correct", "two-pointers", None, ["m1"]),
        (35, "correct", "two-pointers", None, ["m1"]),
        (34, "correct", "two-pointers", None, ["m1"]),
        (28, "correct", "arrays-basics", None, ["m2"]),
        (27, "correct", "arrays-basics", None, ["m2"]),
        (26, "correct", "arrays-basics", None, ["m2"]),
        (20, "wrong", "two-pointers", ["m1"], None),
    ]
    for ago, verdict, concept, mistakes, targets in rows:
        f = {"object": f"concept:{concept}", "verdict": verdict, "item_type": "recall"}
        if mistakes:
            f["mistakes"] = mistakes
        if targets:
            f["targets_mistakes"] = targets
        log.append(
            session="cli",
            kind="grade",
            source="external",
            now=NOW - timedelta(days=ago, hours=1),
            fields=f,
        )
    return v


def _build(v: Vault) -> str:
    return json.dumps(dashboard.build_data(v, now=NOW), sort_keys=True, default=str)


def test_a_dashboard_built_with_one_resolve_equals_one_built_with_one_per_pass(vault, monkeypatch):
    _build(vault)  # the first build lays the brain out and stores it; the next ones read it
    shared = _build(vault)
    # the old build: no shared stream, and the cut-day board from a fold of the old events
    monkeypatch.setattr(levels, "sharing", nullcontext)
    monkeypatch.setattr(
        levels, "mistakes_as_of", lambda events, cut, pcs: old_mistakes(events, cut, pcs)
    )
    assert _build(vault) == shared
    assert json.loads(shared)["history"]["mistakes"] == {"opened": 1, "resolved": 1}


def test_hidden_walks_the_vault_once_in_a_block_and_hands_out_copies(vault, monkeypatch):
    from keepfold import planner
    from keepfold.catalog import Catalog

    cat = Catalog.load(vault)
    want = planner.hidden(vault, cat)
    walks = []
    real = planner._hidden
    monkeypatch.setattr(
        "keepfold.planner.visibility._hidden", lambda *a: (walks.append(a), real(*a))[1]
    )
    with levels.sharing():
        got = planner.hidden(vault, cat)
        got.add("mine")  # a caller's own set
        assert planner.hidden(vault, cat) == want and len(walks) == 1
        assert planner.hidden(vault, Catalog.load(vault)) == want and len(walks) == 2  # new one
        assert planner.hidden(vault, cat, {"x"}) >= {"x"} and len(walks) == 3  # `private` given
    assert planner.hidden(vault, cat) == want and len(walks) == 4  # no block: no memo


def test_a_pages_mtime_from_the_folder_listing_is_its_stat(vault):
    listed = {}
    paths = [p for p in vault.root.rglob("*") if p.is_file()]
    assert len(paths) > 10
    for p in paths:
        assert dashboard._mtime(p, listed) == p.stat().st_mtime
    assert len(listed) > 1
    late = paths[0].parent / "written-after-the-listing.md"
    late.write_text("x", encoding="utf-8")  # its folder is listed already
    assert dashboard._mtime(late, listed) == late.stat().st_mtime
    with pytest.raises(FileNotFoundError):
        dashboard._mtime(paths[0].parent / "nope.md", listed)
    with pytest.raises(FileNotFoundError):
        dashboard._mtime(vault.root / "no-such-folder" / "x.md", listed)
