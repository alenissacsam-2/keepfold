"""R16: decay orders "worth a look again" prompts only (never search, levels or truth), and the
night lint pass hands orphans and recorded contradictions to the morning letter."""

import os
import time
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from conftest import note
from hypothesis import given
from hypothesis import strategies as st

from keepfold import decay, levels
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.index import Index
from keepfold.lint import lint_report, worth_a_look
from keepfold.night import letter
from keepfold.night import lint as night_lint
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

TODAY = date.today().isoformat()


def age(path, days):
    t = time.time() - days * 86400
    os.utime(path, (t, t))


@given(st.integers(0, 3000), st.integers(0, 3000))
def test_forgotten_rises_with_age_and_stays_in_unit_range(a, b):
    today = date(2026, 12, 7)
    fa = decay.forgotten((today - timedelta(days=a)).isoformat(), today.isoformat())
    fb = decay.forgotten((today - timedelta(days=b)).isoformat(), today.isoformat())
    assert 0.0 <= fa <= 1.0 and 0.0 <= fb <= 1.0  # saturates at 1.0 in floats for huge ages
    if a <= b:
        assert fa <= fb


def test_decay_orders_old_note_above_fresh_and_skips_private_and_concepts(root_plain):
    r = root_plain
    old = note(r, "notes/old-idea.md", 'id: "old-idea"\n', "x")
    note(r, "notes/fresh-idea.md", 'id: "fresh-idea"\n', "x")
    age(old, 90)
    hid = note(r, "notes/hidden.md", 'id: "hidden"\nprivate: true\n', "x")
    age(hid, 400)
    got = [i for i, _ in worth_a_look(Vault(r), TODAY, limit=50)]
    assert got.index("old-idea") < got.index("fresh-idea")
    assert "hidden" not in got and "two-pointers" not in got  # private; an FSRS concept


def test_a_touch_event_makes_an_old_page_fresh(root_plain):
    r = root_plain
    age(note(r, "notes/touched.md", 'id: "touched"\n', "x"), 90)
    age(note(r, "notes/left.md", 'id: "left"\n', "x"), 90)
    ev = [{"kind": "log", "day": TODAY, "payload": {"kind": "touch", "ids": ["touched"]}}]
    got = [i for i, _ in worth_a_look(Vault(r), TODAY, events=ev, limit=50)]
    assert got.index("left") < got.index("touched")


def test_decay_changes_nothing_else(root_plain, monkeypatch):
    """Search and the fold never call decay: with it made to explode they answer as before."""
    r = root_plain
    age(note(r, "notes/old-idea.md", 'id: "old-idea"\ntitle: "Old idea"\n', "two pointers"), 90)
    v = Vault(r)

    def snap():
        hits = Index(v, Catalog.load(v)).find("pointers")
        return (
            [h["id"] for h in hits],
            {k: (s.level, s.confidence) for k, s in levels.fold([], TODAY)[0].items()},
        )

    before = snap()

    def boom(*a, **k):
        raise AssertionError("decay reached search or levels")

    monkeypatch.setattr(decay, "forgotten", boom)
    monkeypatch.setattr(decay, "last_touched", boom)
    assert snap() == before


def test_night_pass_reports_orphan_and_recorded_contradiction_not_private(root_plain):
    r = root_plain
    note(r, "notes/lonely.md", 'id: "lonely"\ntitle: "Lonely"\nnote_type: "fleeting"\n', "alone")
    note(r, "notes/secret-lonely.md", 'id: "secret-lonely"\nprivate: true\n', "alone")
    note(
        r,
        "me/preferences.md",
        'id: "preferences"\n',
        "## Food\n- Likes spicy food ^c-aaaaa\n- Hates spicy food ^c-bbbbb\n",
    )
    EventLog(Vault(r)).append(
        session="cli",
        kind="change",
        source="self",
        fields={
            "payload": {
                "change": {
                    "id": "preferences",
                    "claim": "c-bbbbb",
                    "update_of": {"page": "preferences", "claim": "c-aaaaa"},
                }
            }
        },
    )
    findings, _ = lint_report(Vault(r))
    assert {f["kind"] for f in findings} >= {"orphan", "contradiction"}
    assert "secret-lonely" not in {f["id"] for f in findings}

    out = night_lint.run(SimpleNamespace(root=r), time.monotonic() + 30)
    assert out["orphan"] >= 1 and out["contradiction"] == 1 and out["revisit"] >= 1
    whys = [x["why"] for x in night_lint.rows(Vault(r))]
    assert whys.count("contradiction") == 1 and "orphan" in whys
    lines = {ln["id"]: ln for ln in letter.build(Vault(r))["lines"]}
    assert lines["tidy"]["n"] >= 2 and lines["revisit"]["n"] >= 1
    # a second night replaces the rows, it does not stack them
    night_lint.run(SimpleNamespace(root=r), time.monotonic() + 30)
    assert len(night_lint.rows(Vault(r))) == len(whys)
