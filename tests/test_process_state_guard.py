"""The guard in conftest (`_aa_no_leaked_process_state`) sees a clock, zone, pinned config or
shared view a test leaves behind, and `restore_process_state` puts them back."""

import datetime as dt
import time

from conftest import process_state, restore_process_state

from keepfold import events, taint
from keepfold.levels import items


def _changed(before: dict, now: dict) -> list[str]:
    return [k for k in now if now[k] is not before[k] and now[k] != before[k]]


def test_every_leak_is_seen_and_restored():
    before = process_state()
    try:
        time.time = lambda: 0.0
        dt.date = dt.datetime  # a stand-in class: only its identity matters
        events.local_day = lambda ts, tz=None: "2000-01-01"
        items._share.set({})
        taint._PINNED.set({"study": {"holdout": True}})
        assert _changed(before, process_state()) == [
            "time.time",
            "datetime.date",
            "taint pinned config",
            "levels.sharing() block",
            "events.local_day",
        ]
    finally:
        restore_process_state(before)
    assert _changed(before, process_state()) == []
