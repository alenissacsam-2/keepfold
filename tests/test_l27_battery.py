"""L27 battery guard: the embedding drain must not run on battery (TRIAGE-R4 line 245).

The night tick has a guard: `night.tick._calm` needs the PC idle and on mains. The search-time
drain (`semantic.vector_fill.fill_later`, started by `search_vectors`) uses the same power rule.
Battery state is mocked; nothing is embedded.
"""

import types
from pathlib import Path
from unittest import mock

import pytest

from keepfold.browse import titles
from keepfold.night import tick
from keepfold.semantic import vector_fill


@pytest.fixture
def windows_power(monkeypatch):
    """Power is read on Windows only (tick.POWER_KNOWN); the test pins that path."""
    monkeypatch.setattr(tick, "POWER_KNOWN", True)


def test_the_night_tick_is_not_calm_on_battery(windows_power):
    with (
        mock.patch.object(titles, "idle_seconds", return_value=9999.0),
        mock.patch.object(titles, "idle", return_value=True),
        mock.patch.object(titles, "plugged_in", return_value=False),
    ):
        assert tick._calm() is False


def test_the_night_tick_is_calm_on_mains_when_idle(windows_power):
    with (
        mock.patch.object(titles, "idle_seconds", return_value=9999.0),
        mock.patch.object(titles, "idle", return_value=True),
        mock.patch.object(titles, "plugged_in", return_value=True),
    ):
        assert tick._calm() is True


def _drain(plugged: bool):
    """Start fill_later with its work mocked; the thread's joined, its calls returned."""
    index = types.SimpleNamespace(
        vault=types.SimpleNamespace(root=Path("nowhere")), _notes={}, _ids={}, _stats={}, _memo={}
    )
    started = []
    with (
        mock.patch.object(titles, "plugged_in", return_value=plugged),
        mock.patch.object(vector_fill, "_fill", side_effect=lambda *a, **k: started.append(1)),
    ):
        t = vector_fill.fill_later(index, mock.Mock(), 384)
        if t is not None:
            t.join(5)
    return t, started


def test_the_search_drain_does_not_start_on_battery(windows_power):
    t, started = _drain(plugged=False)
    assert t is None
    assert started == []


def test_the_search_drain_still_starts_on_mains(windows_power):
    t, started = _drain(plugged=True)
    assert t is not None
    assert started == [1]
