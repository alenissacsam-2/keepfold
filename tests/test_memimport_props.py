"""R81 T21: one Hypothesis property suite for every memory-import adapter in memrec.ADAPTERS."""

from __future__ import annotations

import threading

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from memimport_kit import adapter, fixtures, materialize, mutated_case

from keepfold import memrec

PROP = settings(
    max_examples=150,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
NAMES = pytest.mark.parametrize("name", memrec.ADAPTERS)


def cases(name: str) -> st.SearchStrategy[tuple]:
    """A mutated real fixture (file with its own suffix, or folder), or random bytes under a
    fixture's suffix."""
    sfx = sorted({p.suffix for p in fixtures(name) if p.is_file()})
    raw = st.tuples(st.sampled_from(sfx), st.binary(max_size=300)).map(lambda t: ("file", t))
    return st.one_of(raw, st.sampled_from(fixtures(name)).flatmap(mutated_case))


def run(name: str, case: tuple) -> tuple[list[memrec.Record], memrec.Report]:
    rep = memrec.Report()
    with materialize(case) as p:
        return list(adapter(name).read(p, rep)), rep


@NAMES
@PROP
@given(data=st.data())
def test_never_raises(name, data):
    run(name, data.draw(cases(name)))


@NAMES
def test_missing_file_is_oserror(name, tmp_path):
    with pytest.raises(OSError):
        list(adapter(name).read(tmp_path / "nope"))


@NAMES
@PROP
@given(data=st.data())
def test_report_accounting(name, data):
    recs, rep = run(name, data.draw(cases(name)))
    assert rep.lines == rep.blank + rep.yielded + rep.skipped
    assert rep.yielded == len(recs)


@NAMES
@PROP
@given(data=st.data())
def test_no_forbidden_keys(name, data):
    recs, _ = run(name, data.draw(cases(name)))
    for r in recs:
        d = memrec.to_dict(r)
        assert not memrec.FORBIDDEN & {k.lower() for k in d}
        assert not memrec.FORBIDDEN & {k.lower() for k in d.get("extra", {})}


@NAMES
@PROP
@given(data=st.data())
def test_kind_and_content(name, data):
    recs, _ = run(name, data.draw(cases(name)))
    for r in recs:
        assert r.kind in memrec.KINDS
        if r.kind == "chat":
            assert r.turns
        elif r.kind == "link":
            assert r.links
        else:
            assert r.text.strip()


@NAMES
@PROP
@given(data=st.data())
def test_deterministic(name, data):
    with materialize(data.draw(cases(name))) as p:
        one = [memrec.to_dict(r) for r in adapter(name).read(p)]
        two = [memrec.to_dict(r) for r in adapter(name).read(p)]
    assert one == two


@NAMES
def test_bounded_by_max_total(name, monkeypatch):
    for p in (f for f in fixtures(name) if f.is_file()):
        with monkeypatch.context() as m:
            m.setattr(memrec, "MAX_TOTAL", p.stat().st_size - 1)
            rep = memrec.Report()
            assert list(adapter(name).read(p, rep)) == [], p.name
            assert rep.truncated, p.name


@NAMES
@PROP
@given(data=st.data())
def test_starts_no_thread(name, data):
    with materialize(data.draw(cases(name))) as p:
        # by identity, not count: another test's lingering thread may end while this one reads
        before = set(threading.enumerate())
        seen = [set(threading.enumerate()) - before for _ in adapter(name).read(p)]
        assert not set(threading.enumerate()) - before
        assert not any(seen)


@NAMES
def test_manifest_matches_read_on_fixtures(name):
    for p in fixtures(name):
        counts = adapter(name).manifest(p)["counts"]
        assert all(
            isinstance(c, int) and not isinstance(c, bool) and c >= 0 for c in counts.values()
        )
        recs = list(adapter(name).read(p))
        for k in memrec.KINDS:
            assert counts.get(k, 0) == sum(r.kind == k for r in recs), (p.name, k)


@NAMES
@PROP
@given(data=st.data())
def test_manifest_counts_are_nonnegative_ints(name, data):
    with materialize(data.draw(cases(name))) as p:
        counts = adapter(name).manifest(p)["counts"]
    assert all(isinstance(c, int) and not isinstance(c, bool) and c >= 0 for c in counts.values())


# Floors: derandomized 60 mutated examples, how many still yield >= 1 record.
# Observed counts: mem0 58, paste 60, supermemory 54, mempalace 46, basicmem 60, cogx 56,
# letta 48, langmem 46, memobase 44, memos 44, redis 54 of 60.
# about half the observed
FLOOR = {
    "mem0": 29,
    "paste": 30,
    "supermemory": 27,
    "zep": 29,
    "mempalace": 23,
    "basicmem": 30,
    "cogx": 28,
    "letta": 24,
    "langmem": 23,
    "memobase": 22,
    "memos": 22,
    "redis": 27,
}
FLOOR_NEW = 15  # an adapter with no measured floor yet (a quarter of 60); measure and add it


@NAMES
def test_mutations_are_not_vacuous(name):
    hits: list[bool] = []

    @settings(
        derandomize=True, max_examples=60, deadline=None, suppress_health_check=list(HealthCheck)
    )
    @given(case=st.sampled_from(fixtures(name)).flatmap(mutated_case))
    def probe(case):
        with materialize(case) as p:
            hits.append(any(True for _ in adapter(name).read(p)))

    probe()
    print(f"VACUITY {name} {sum(hits)}/{len(hits)}")
    assert sum(hits) >= FLOOR.get(name, FLOOR_NEW), (sum(hits), len(hits))
