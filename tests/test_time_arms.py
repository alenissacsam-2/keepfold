"""E-TIME arms (docs/benchmarks/prereg/E-TIME.md): the as-of held order (B), the cosine floor
bypass for dated pages with a content term (C), and "next week" with the OS first day of the
week (D). Every arm is off under A, so the default reading does not move."""

import ctypes
from datetime import date

import pytest

from keepfold import dates, query
from keepfold.semantic import rank
from keepfold.tools.read.filters import PageFilters

TODAY = date(2026, 12, 30)  # a Wednesday


@pytest.fixture
def arm(monkeypatch):
    def set_arm(name):
        monkeypatch.setattr(query, "TIME_ARM", name)

    return set_arm


class _FakeOS:
    """ctypes.windll stand-in: GetLocaleInfoEx writes `value` as the first day of the week."""

    def __init__(self, value):
        self.value = value
        self.kernel32 = self

    def GetLocaleInfoEx(self, name, lctype, buf, size):
        assert lctype == 0x100C  # LOCALE_IFIRSTDAYOFWEEK
        buf.value = self.value
        return len(self.value) + 1


def test_next_week_is_no_date_under_the_default_arm(arm):
    arm("A")
    assert dates.when("heaps next week", TODAY) is None


def test_next_week_is_the_monday_to_sunday_week_after_under_arm_d(arm, monkeypatch):
    arm("D")
    monkeypatch.setattr(ctypes, "windll", _FakeOS("0"), raising=False)
    lo, hi = dates.when("next week", TODAY)
    assert (lo, hi) == (date(2027, 1, 4), date(2027, 1, 10))  # this week starts Mon 28 Dec


def test_arm_d_week_starts_on_the_os_first_day(arm, monkeypatch):
    arm("D")
    monkeypatch.setattr(ctypes, "windll", _FakeOS("6"), raising=False)  # Sunday
    assert dates._monday(TODAY) == date(2026, 12, 27)
    assert dates.when("last week", TODAY) == (date(2026, 12, 20), date(2026, 12, 26))


def test_week_start_is_monday_when_the_os_is_unknown(arm, monkeypatch):
    arm("D")
    monkeypatch.delattr(ctypes, "windll", raising=False)  # not Windows
    assert dates._week_first() == 0
    assert dates._monday(TODAY) == date(2026, 12, 28)


def test_the_os_week_is_never_read_outside_arm_d(arm, monkeypatch):
    monkeypatch.setattr(ctypes, "windll", _FakeOS("6"), raising=False)
    for name in ("A", "B", "C"):
        arm(name)
        assert dates._monday(TODAY) == date(2026, 12, 28), name


def test_parse_reads_next_week_into_a_range_under_arm_d(arm, monkeypatch):
    arm("D")
    monkeypatch.delattr(ctypes, "windll", raising=False)
    q = query.parse("heaps next week", TODAY)
    # a range after today is a future one: kept for deadlines, no page search (query.Query.future)
    assert (q.lo, q.end, q.future) == ("2027-01-04", "2027-01-10", True)


def test_as_of_held_order_has_no_score_cut_under_arm_b(arm):
    # x is strong and old; y is weak and newest, under the 0.35 cut of the default arm
    rows = [
        {"id": "x", "day": "2026-10-01", "score": 0.9},
        {"id": "y", "day": "2026-12-09", "score": 0.1},
    ]
    q = query.Query(
        text="x", topic="x", lo="2026-09-01", hi="2026-12-10", end="2026-12-10", sort="new"
    )

    class Stub(PageFilters):
        def __init__(self):
            self.index = type("I", (), {"_notes": {}})()

        def _hit_day(self):
            return lambda h: h["day"]

    arm("A")
    assert [h["id"] for h in Stub()._held_first(q, rows)] == ["x", "y"]
    arm("B")
    assert [h["id"] for h in Stub()._held_first(q, rows)] == ["y", "x"]


def test_a_dated_page_with_no_content_term_stays_under_the_floor():
    # the floor bypass (arms C and D) keeps dated pages that hold a content term, exact or phonetic
    keyword = {"hit": 1.0, "fuzzy": 0.2}
    phonetic = {"sound": 0.4}
    dated = {"hit", "sound", "absent"}  # "absent" is dated in range but holds no content term
    pins = rank._time_pins(keyword, phonetic, lambda i: i in dated)
    assert pins == {"hit": 1.0, "sound": 0.4}
    assert "fuzzy" not in pins  # not dated in range: no bypass


def test_time_pins_come_best_first_whatever_the_set_order():
    # the pins are read "best first" (`_reserve_rare`); a set's order changes with the process
    keyword = {f"p{i}": i / 10 for i in range(10)}
    phonetic = {"q": 0.35, "r": 0.35}
    pins = rank._time_pins(keyword, phonetic, lambda i: True)
    assert list(pins) == [*(f"p{i}" for i in (9, 8, 7, 6, 5, 4)), "q", "r", "p3", "p2", "p1", "p0"]
