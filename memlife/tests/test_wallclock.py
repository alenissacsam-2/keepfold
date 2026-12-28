import datetime as dt
import time

from memlife import wallclock


def test_pin_shifts_now_and_unpin_restores():
    real = dt.datetime.now(dt.UTC)
    try:
        wallclock.pin("2026-07-21")
        assert dt.date.today() == dt.date(2026, 7, 21)
        assert dt.datetime.now(dt.UTC).date() == dt.date(2026, 7, 21)
        assert abs(time.time() - dt.datetime(2026, 7, 21, 6, tzinfo=dt.UTC).timestamp()) < 5
        assert isinstance(dt.datetime.now(), dt.datetime) and isinstance(real, dt.datetime)
        a = time.time()
        time.sleep(0.02)
        assert time.time() > a  # moving, not frozen
    finally:
        wallclock.unpin()
    assert abs((dt.datetime.now(dt.UTC) - real).total_seconds()) < 60
    assert dt.datetime is wallclock._REAL_DATETIME
