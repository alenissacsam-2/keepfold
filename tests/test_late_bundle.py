"""E1.7: a sync bundle that arrives 30 days late. Its events sort deep inside the log, so the next
view and the levels fold must resume near the insert and still equal a full replay of the merged
log (the 50k-page, 1M-event timing is `scripts/bench_late_sync.py`, `docs/benchmarks/scale.md`)."""

import json
import shutil
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from conftest import FIXTURES

from keepfold import events, foldcache, levels
from keepfold.events import EventLog
from keepfold.sync import apply, bundle, state
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
TODAY = "2026-12-08"
START = datetime(2026, 1, 1, tzinfo=UTC)


def _ev(i: int, t: datetime, session: str, kind: str, **more) -> dict:
    eid = f"01JD{i:022d}"
    return {
        "id": eid,
        "key": eid,
        "ts": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "day": t.date().isoformat(),
        "session": session,
        "kind": kind,
        "source": "self",
        "schema": 1,
        **more,
    }


def _log(root, n: int) -> datetime:
    """`n` ask/grade/touch events over 300 days in one session file a month; the last one's time."""
    files: dict[str, list[str]] = {}
    for i in range(n):
        t = START + timedelta(seconds=i * 300 * 86400 // n)
        kind = ("log", "ask", "grade")[i % 3]
        obj = f"concept:c{i % 40}"
        more = {"payload": {"kind": "touch", "text": "x"}} if kind == "log" else {"object": obj}
        if kind == "ask":
            more["question"] = f"question {i}?"
        if kind == "grade":
            more |= {"verdict": ("correct", "partial", "wrong")[i % 3], "confidence": 3}
        e = _ev(i, t, "s_01J00000000000000000000001", kind, **more)
        files.setdefault(f"{t:%Y/%m}", []).append(json.dumps(e, separators=(",", ":")))
    for month, lines in files.items():
        p = root / "events" / month / "s_01J00000000000000000000001.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return t


def _late(last: datetime, n: int, days: int = 30) -> list[dict]:
    """Another device's events, `days` before `last`: asks and the grades that name them."""
    out = []
    for i in range(n):
        t = last - timedelta(days=days, seconds=3600 * 24 - i * 60)
        if i % 2 == 0:
            out.append(
                _ev(
                    10**6 + i,
                    t,
                    "s_01K00000000000000000000000",
                    "ask",
                    object=f"concept:c{i % 40}",
                    question=f"late {i}?",
                )
            )
        else:
            out.append(
                _ev(
                    10**6 + i,
                    t,
                    "s_01K00000000000000000000000",
                    "grade",
                    ref=out[-1]["id"],
                    verdict="correct",
                    confidence=3,
                )
            )
    return out


def _clear() -> None:
    foldcache.clear()
    events._VIEWS.clear()
    events._BUILDS.clear()


def test_a_late_bundle_resumes_the_index_and_the_fold_and_equals_a_full_replay(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    vault = Vault(root)
    last = _log(root, 3000)
    with patch.object(foldcache, "CKPT_EVERY", 200):
        warm = EventLog(vault).view()
        levels._folded(vault, TODAY)  # the warm state, with its checkpoints
        got = bundle.Bundle("0" * 16, 1, [], {}, "2026-12-01T00:00:00Z", events=_late(last, 60))
        starts = []
        real = events._index
        with patch.object(events, "_index", lambda e, s, *a: (starts.append(s), real(e, s, *a))[1]):
            counts = apply.apply_bundle(vault, state.blank(), got)
            view = EventLog(vault).view()
        assert counts["events"] == 60 and view.n == warm.n + 60
        assert view.gen == warm.gen + 1 and 0 < view.stable(warm.token) < warm.n
        assert starts and starts[-1] >= 256  # re-indexed from the insert's block, not from zero
        out = levels._folded(vault, TODAY)
        want_view = view
    _clear()
    with patch.dict("os.environ", {"KEEPFOLD_FOLDCACHE": "0"}):
        fresh = EventLog(vault).view()
        want = levels._folded(vault, TODAY)
    assert [e["id"] for e in want_view.events] == [e["id"] for e in fresh.events]
    assert want_view.digest() == fresh.digest() and want_view._sum == fresh._sum
    assert want_view._pos == fresh._pos and want_view._marks == fresh._marks
    assert repr(out) == repr(want)


def _new_process() -> None:
    """No warm state, parsed files or view: what a process started now holds."""
    _clear()
    levels._MEMO.clear()
    levels._FACTS.clear()
    events._PARSED.clear()


def _after_a_late_bundle(root, vault, days: int):
    """A slot and its checkpoints on disk, then a bundle `days` before the log's end applied by a
    new process: the vault's levels fold read without a view, and the fold of a process with no
    cache (the full replay)."""
    last = _log(root, 3000)
    with patch.object(foldcache, "CKPT_EVERY", 200):
        foldcache.persist(True)
        try:
            levels._folded(vault, TODAY)
            foldcache.flush()
        finally:
            foldcache.persist(False)
    assert any("-c" in p.name for p in foldcache.slots(vault, "levels")), "no checkpoint slot"
    _new_process()
    got = bundle.Bundle("0" * 16, 1, [], {}, "2026-12-01T00:00:00Z", events=_late(last, 60, days))
    assert apply.apply_bundle(vault, state.blank(), got)["events"] == 60
    _new_process()
    pcs = levels.problem_concepts(vault)
    with patch.object(EventLog, "view", side_effect=AssertionError("built the view")):
        cold = foldcache.cold(vault, levels.SPEC, levels._Ctx(None, pcs, frozenset()), TODAY)
    _new_process()
    with patch.dict("os.environ", {"KEEPFOLD_FOLDCACHE": "0"}):
        want = levels._folded(vault, TODAY)
    return cold, want


def test_a_new_process_after_a_late_bundle_resumes_from_a_checkpoint_slot(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    cold, want = _after_a_late_bundle(root, Vault(root), 30)
    assert cold is not None  # the latest slot is refused, an older state takes the rest
    assert repr(cold) == repr(want)


def test_a_bundle_older_than_every_checkpoint_is_a_full_replay_that_is_still_equal(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    vault = Vault(root)
    cold, want = _after_a_late_bundle(root, vault, 299)
    assert cold is None
    _new_process()
    assert repr(levels._folded(vault, TODAY)) == repr(want)
