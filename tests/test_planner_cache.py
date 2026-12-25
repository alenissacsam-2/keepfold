"""`planner.current_states(..., keep=(gen, ttl))` keeps its answer while the caller's
generation (this process's writes and event appends) and the day are the same and `ttl` seconds
have not passed; the answer is the uncached fold's every time the generation moves. Without
`keep`, or with `events`, nothing is kept."""

import os
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from keepfold import events, levels, planner
from keepfold.catalog import Catalog
from keepfold.events import EventLog, local_day
from keepfold.mcp_server import Keepfold
from keepfold.tools import engine
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

FIXTURES = Path(__file__).parent / "fixtures"


def today() -> str:
    """The app's day now (read at each call: a run can cross the 04:00 rollover)."""
    return local_day(datetime.now(UTC))


@pytest.fixture
def vault(tmp_path):
    planner._KEPT.clear()
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    return Vault(root)


def grade(v, obj, verdict, days_ago=0):
    EventLog(v).append(
        session="cli",
        kind="grade",
        source="external",
        now=datetime.now(UTC) - timedelta(days=days_ago),
        fields={"object": obj, "verdict": verdict, "item_type": "recall"},
    )


def gen(v):
    return (v.changes(), events.appended())


def kept(v, day=None, ttl=3600.0):
    return planner.current_states(v, day or today(), Catalog.load(v), keep=(gen(v), ttl))


def fold(v, day=None):
    return planner.current_states(v, day or today(), Catalog.load(v))


def counting(monkeypatch):
    calls = []
    real = levels.replay
    monkeypatch.setattr(levels, "replay", lambda *a, **k: calls.append(1) or real(*a, **k))
    return calls


def test_a_hit_folds_nothing_and_is_the_same_answer(vault, monkeypatch):
    grade(vault, "concept:two-pointers", "correct", 3)
    first = kept(vault)
    assert first == fold(vault)
    calls = counting(monkeypatch)
    assert kept(vault) == first and kept(vault) is kept(vault)
    assert calls == []


def test_the_answer_follows_an_event_appended_and_a_note_written(vault):
    grade(vault, "concept:two-pointers", "correct", 9)
    before = kept(vault)
    grade(vault, "concept:two-pointers", "wrong", 1)  # appended through EventLog
    after = kept(vault)
    assert after == fold(vault) and after != before
    oa = vault.root / "assessments" / "acme-oa-2026.md"  # an assessment moved into the window
    text = oa.read_text(encoding="utf-8")
    soon = (date.fromisoformat(today()) + timedelta(days=5)).isoformat()
    vault.write_text(oa, text.replace('date: "2026-11-20"', f'date: "{soon}"'))
    moved = kept(vault)
    assert moved == fold(vault)
    assert "two-pointers" in planner.exam_concepts(vault, Catalog.load(vault), today())
    vault.write_text(oa, text)
    assert kept(vault) == fold(vault)


def test_a_new_day_is_a_new_answer(vault):
    grade(vault, "concept:two-pointers", "correct", 3)
    now = kept(vault)
    later = kept(vault, (date.fromisoformat(today()) + timedelta(days=30)).isoformat())
    assert later == fold(vault, (date.fromisoformat(today()) + timedelta(days=30)).isoformat())
    assert later != now
    assert kept(vault) == now  # and back


def test_an_outside_edit_waits_for_the_ttl_only(vault, monkeypatch):
    grade(vault, "concept:two-pointers", "correct", 3)
    held = kept(vault)
    path = next((vault.root / "events").glob("*/*/cli.jsonl"))
    path.write_bytes(path.read_bytes().replace(b'"verdict":"correct"', b'"verdict":"wrong"'))
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000))
    assert kept(vault) == held  # same generation, inside the ttl: the kept answer
    assert kept(vault, ttl=0.0) == fold(vault) != held  # the ttl over (RESCAN_S 0 in tests)


def test_no_keep_and_events_given_never_keep(vault, monkeypatch):
    grade(vault, "concept:two-pointers", "correct", 3)
    calls = counting(monkeypatch)
    cat = Catalog.load(vault)
    planner.current_states(vault, today(), cat)
    planner.current_states(vault, today(), cat)
    evs = list(EventLog(vault).iter_events())
    planner.current_states(vault, today(), cat, evs, keep=(gen(vault), 3600.0))
    planner.current_states(vault, today(), cat, evs, keep=(gen(vault), 3600.0))
    assert len(calls) == 4


def test_refresh_index_keeps_states_until_something_is_written(vault, monkeypatch):
    monkeypatch.setattr(engine, "RESCAN_S", 3600.0)
    core = Keepfold(vault)
    core._refresh_index()
    grade(vault, "concept:two-pointers", "correct", 3)
    core._refresh_index()
    calls = counting(monkeypatch)
    core._refresh_index()
    core._refresh_index()
    assert calls == []  # nothing written: no fold
    assert core.index.states == fold(vault)[0]
    calls.clear()
    grade(vault, "concept:two-pointers", "wrong", 0)  # an append of this process
    core._refresh_index()
    assert len(calls) == 1
    calls.clear()
    assert core.index.states == fold(vault)[0]
