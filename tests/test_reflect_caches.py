"""REFLECTPERF: the reflect pack and lint keep their pure work, and give the same answer."""

import datetime as dt
from datetime import UTC, datetime

import pytest

from keepfold import lint, loops, planner, reflect
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.planner import states
from keepfold.vault import Vault, read_notes

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def root(root_plain):
    return root_plain


def _log(vault, kind="log", **fields):
    return EventLog(vault).append(
        session="cli", kind=kind, source="tutor", fields={"payload": {"kind": "touch", **fields}}
    )


def test_kept_answers_are_not_made_twice_and_an_edited_text_misses():
    made = []
    lint._MEMOS["links"].clear()
    first = lint._kept("links", "a [[b]]", lambda: made.append(1) or "x")
    assert lint._kept("links", "a [[b]]", lambda: made.append(1) or "y") == first == "x"
    assert lint._kept("links", "a [[c]]", lambda: made.append(1) or "z") == "z"
    assert len(made) == 2
    assert lint._kept("links", "a [[b]]", lambda: "w", salt=b"s") == "w"  # another salt: apart


def test_lint_report_is_the_same_cold_and_warm_and_follows_an_edit(root):
    vault, now = Vault(root), datetime(2026, 12, 1, 12, 0)
    (root / "notes").mkdir(exist_ok=True)
    page = root / "notes" / "zz-edit.md"
    page.write_text('---\nid: "zz-edit"\ntitle: "E"\n---\nSee [[ghost-one]]\n', encoding="utf-8")
    for memo in lint._MEMOS.values():
        memo.clear()
    cold = lint.lint_report(vault, now)
    assert lint.lint_report(vault, now) == cold  # served from the kept answers
    assert any(f["id"] == "zz-edit" for f in cold[0])
    page.write_text('---\nid: "zz-edit"\ntitle: "E"\n---\nNo link now\n', encoding="utf-8")
    after = lint.lint_report(vault, now)
    assert not any(f["id"] == "zz-edit" and "ghost-one" in f["detail"] for f in after[0])
    for memo in lint._MEMOS.values():
        memo.clear()
    assert lint.lint_report(vault, now) == after  # a cold run agrees


def test_states_over_log_equals_the_explicit_fold_and_follows_the_log(root, monkeypatch):
    vault, cat = Vault(root), Catalog.load(Vault(root))
    _log(vault)
    today = datetime.now(UTC).date().isoformat()
    events = list(EventLog(vault).iter_events())
    for upto in (None, today, "2000-01-01"):
        want = states.current_states(
            vault, today, cat, events if upto is None else [e for e in events if e["day"] <= upto]
        )
        got = states.states_over_log(vault, today, cat, events, upto=upto)
        assert got == want
    folds = []
    real = states.current_states
    monkeypatch.setattr(states, "current_states", lambda *a, **k: folds.append(1) or real(*a, **k))
    states.states_over_log(vault, today, cat, events)
    states.states_over_log(vault, today, cat, events)
    assert folds == []  # kept: the log is the same
    _log(vault)
    events = list(EventLog(vault).iter_events())
    states.states_over_log(vault, today, cat, events)
    assert len(folds) == 1  # a new event folds again
    states.states_over_log(vault, today, cat, events[:-1])  # not the whole log: folded as given
    assert len(folds) == 2


def test_a_shared_page_walk_gives_the_same_pack_and_resurface(root):
    vault, cat = Vault(root), Catalog.load(Vault(root))
    (root / "notes").mkdir(exist_ok=True)
    for i in "abc":
        (root / "notes" / f"n-{i}.md").write_text(
            f'---\nid: "n-{i}"\ntitle: "N {i}"\ntags: ["ml", "stats"]\nnote_type: "permanent"\n'
            "---\nbody\n",
            encoding="utf-8",
        )
    now = datetime.now(UTC)
    notes = list(read_notes(vault))
    assert reflect.reflect(vault, cat, now, notes) == reflect.reflect(vault, cat, now)
    day = (dt.date.today() + dt.timedelta(days=400)).isoformat()
    assert loops.resurface(vault, day, 5, notes=notes) == loops.resurface(vault, day, 5)
    assert planner.states_over_log is states.states_over_log
