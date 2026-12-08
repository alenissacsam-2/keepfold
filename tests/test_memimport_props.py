"""R81 T21: one Hypothesis property suite for every memory-import adapter in memrec.ADAPTERS."""

from __future__ import annotations

import threading

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from memimport_kit import adapter, fixtures, mutated_bytes, tmp_file

from keepfold import memrec

PROP = settings(max_examples=150, deadline=None,
                suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
NAMES = pytest.mark.parametrize("name", memrec.ADAPTERS)


def contents(name: str) -> st.SearchStrategy[bytes]:
    """Arbitrary bytes, or a mutated real fixture of this adapter."""
    return st.one_of(st.binary(max_size=300),
                     st.sampled_from(fixtures(name)).flatmap(mutated_bytes))


def run(name: str, data: bytes) -> tuple[list[memrec.Record], memrec.Report]:
    rep = memrec.Report()
    with tmp_file(data) as p:
        return list(adapter(name).read(p, rep)), rep


@NAMES
@PROP
@given(data=st.data())
def test_never_raises(name, data):
    run(name, data.draw(contents(name)))


@NAMES
def test_missing_file_is_oserror(name, tmp_path):
    with pytest.raises(OSError):
        list(adapter(name).read(tmp_path / "nope"))


@NAMES
@PROP
@given(data=st.data())
def test_report_accounting(name, data):
    recs, rep = run(name, data.draw(contents(name)))
    assert rep.lines == rep.blank + rep.yielded + rep.skipped
    assert rep.yielded == len(recs)


@NAMES
@PROP
@given(data=st.data())
def test_no_forbidden_keys(name, data):
    recs, _ = run(name, data.draw(contents(name)))
    for r in recs:
        d = memrec.to_dict(r)
        assert not memrec.FORBIDDEN & {k.lower() for k in d}
        assert not memrec.FORBIDDEN & {k.lower() for k in d.get("extra", {})}


@NAMES
@PROP
@given(data=st.data())
def test_kind_and_content(name, data):
    recs, _ = run(name, data.draw(contents(name)))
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
    b = data.draw(contents(name))
    with tmp_file(b) as p:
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
    b = data.draw(contents(name))
    with tmp_file(b) as p:
        before = threading.active_count()
        seen = [threading.active_count() for _ in adapter(name).read(p)]
        assert threading.active_count() == before
        assert all(n == before for n in seen)


@NAMES
def test_manifest_matches_read_on_fixtures(name):
    for p in fixtures(name):
        counts = adapter(name).manifest(p)["counts"]
        assert all(isinstance(c, int) and not isinstance(c, bool) and c >= 0
                   for c in counts.values())
        recs = list(adapter(name).read(p))
        for k in memrec.KINDS:
            assert counts.get(k, 0) == sum(r.kind == k for r in recs), (p.name, k)


@NAMES
@PROP
@given(data=st.data())
def test_manifest_counts_are_nonnegative_ints(name, data):
    b = data.draw(contents(name))
    with tmp_file(b) as p:
        counts = adapter(name).manifest(p)["counts"]
    assert all(isinstance(c, int) and not isinstance(c, bool) and c >= 0
               for c in counts.values())
