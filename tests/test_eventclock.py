"""The event clock reads the end of one event file, never the whole log."""

import json
import time
from datetime import UTC, datetime, timedelta

import pytest

from keepfold import eventclock

FMT = "%Y-%m-%dT%H:%M:%SZ"


def ts(delta: timedelta) -> str:
    return (datetime.now(UTC) + delta).strftime(FMT)


def write(folder, name, stamps, month="2026/12"):
    path = folder / month / f"{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({"id": f"e{i}", "ts": t}) + "\n" for i, t in enumerate(stamps)]
    path.write_bytes("".join(lines).encode())
    return path


def test_an_empty_log_gives_the_clock(tmp_path):
    before = datetime.now(UTC)
    assert before <= eventclock.server_now(tmp_path / "events") <= datetime.now(UTC)
    (tmp_path / "events" / "2026" / "12").mkdir(parents=True)
    assert eventclock.newest_ts(tmp_path / "events") is None


def test_the_newest_of_the_last_lines_counts_even_out_of_order(tmp_path):
    soon = ts(timedelta(minutes=50))
    write(tmp_path, "s1", [ts(timedelta(minutes=-5)), soon, ts(timedelta(minutes=-30))])
    assert eventclock.newest_ts(tmp_path) == soon
    assert eventclock.server_now(tmp_path).strftime(FMT) == soon


def test_a_log_more_than_an_hour_ahead_or_a_torn_last_line_is_ignored(tmp_path):
    path = write(tmp_path, "s1", [ts(timedelta(days=3))])
    assert abs(eventclock.server_now(tmp_path) - datetime.now(UTC)) < timedelta(seconds=5)
    path.write_bytes(path.read_bytes() + b'{"id": "torn", "ts": "2026-')
    assert eventclock.newest_ts(tmp_path) == json.loads(path.read_bytes().split(b"\n")[0])["ts"]


def test_a_newest_stamp_23_hours_ahead_is_ignored(tmp_path):
    write(tmp_path, "s1", [ts(timedelta(hours=23))])
    assert abs(eventclock.server_now(tmp_path) - datetime.now(UTC)) < timedelta(seconds=5)
    assert eventclock.too_far(ts(timedelta(hours=2)))
    assert not eventclock.too_far(ts(timedelta(minutes=50)))


def test_the_file_written_last_is_the_one_read(tmp_path):
    old = write(tmp_path, "s1", [ts(timedelta(minutes=-50))])
    new = write(tmp_path, "s2", [ts(timedelta(minutes=-10))])
    time.sleep(0.05)
    new.touch()
    assert eventclock.newest_ts(tmp_path) == json.loads(new.read_bytes())["ts"]
    assert old.exists()


@pytest.mark.perf
def test_a_50k_line_log_is_read_in_milliseconds(tmp_path):
    base = datetime.now(UTC) - timedelta(days=30)
    stamps = [(base + timedelta(seconds=i)).strftime(FMT) for i in range(50_000)]
    soon = ts(timedelta(minutes=50))
    stamps[-3] = soon  # a merged line out of order near the end
    write(tmp_path, "s1", stamps)
    t0 = time.perf_counter()
    got = eventclock.server_now(tmp_path)
    took = time.perf_counter() - t0
    print(f"server_now on 50k lines: {took * 1000:.1f} ms")
    assert got.strftime(FMT) == soon and took < 0.25
