"""A typed `//forget: Royal Enfield Hunter 350` (lifecycle w6-del-01/02): the line retires at once;
the sweep waits GRACE_H, then takes the phrase out of every Keepfold store. The lifecycle bench
once ran its sweep inside the grace and saw nothing swept."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from keepfold import forget, tags, verify_forgotten
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

PHRASE = "Royal Enfield Hunter 350"
PROFILE = (
    "# Who I am\n\n## Background\n"
    f"- I ride a {PHRASE}\n- My blood group is AB positive\n\n## Past\n\n## Not me\n"
)


def _vault(root):
    (root / "me" / "profile.md").write_text(PROFILE, encoding="utf-8")
    (root / "log.md").write_text(f"# Log\n\n- 2026-03-10 I ride a {PHRASE}\n", encoding="utf-8")
    return Vault(root)


def _check(root):
    return verify_forgotten.verify(root, "Hunter 350", home=root.parent / "nohome")["found"]


def test_the_sweep_waits_out_the_grace_then_takes_every_form(root):
    v = _vault(root)
    (said,) = tags.apply_in(v, [("forget", PHRASE, "2026-11-03")])
    assert said.startswith("//forget retired a line")
    assert PHRASE in (root / "me" / "profile.md").read_text("utf-8").split("## Past")[1]
    events = list(EventLog(v).iter_events())
    assert forget.due(events) == []  # the day is not up: nothing to sweep yet
    assert forget.run_due(v) == [] and _check(root)  # the phrase is still in the stores

    later = datetime.now(UTC) + timedelta(hours=forget.entry.GRACE_H + 1)
    assert len(forget.due(events, later)) == 1


def test_after_the_grace_the_phrase_is_in_no_store(root, monkeypatch):
    v = _vault(root)
    tags.apply_in(v, [("forget", PHRASE, "2026-11-03")])
    monkeypatch.setattr(forget.entry, "GRACE_H", 0)
    assert len(forget.run_due(v)) == 1
    assert _check(root) == [], _check(root)  # profile, log.md, the ledger, the index
    assert "AB positive" in (root / "me" / "profile.md").read_text("utf-8")  # the rest stays
