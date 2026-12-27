"""B1: a claim line of me/ is written event-first, so a crash never leaves an AI-written line that
reads as typed by the user (keepfold.vault.pending, claims.tiers)."""

import pytest
from conftest import pipeline_patch

from keepfold import claims
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

LINE = {"id": "me/profile", "op": "append_to_section", "target": "Brief", "text": "- Is a night owl"}


class Crash(BaseException):
    """A process dying: no `except Exception` cleanup sees it."""


def baseline(root):
    """Record the claims_baseline, as the first `keepfold claims` does, so a new un-evented line
    reads typed rather than legacy."""
    v = Vault(root)
    claims.tiers(v, EventLog(v).iter_events(), log=EventLog(v))


def tier_of(root, needle="night owl"):
    v = Vault(root)
    rows = [r for r in claims.tiers(v, EventLog(v).iter_events()) if needle in r["text"]]
    return rows[0]["tier"] if rows else None


def test_a_crash_between_the_page_and_the_event_never_reads_as_typed(root, monkeypatch):
    """The bug: the page was written first and the change event after, so a crash between them
    left an agent's line with no event, which `claims.tiers` reads as the user's own (typed)."""

    def crash(self, **kw):
        if kw.get("kind") == "change":
            raise Crash
        return real(self, **kw)

    baseline(root)
    real = EventLog.append
    monkeypatch.setattr(EventLog, "append", crash)
    with pytest.raises(Crash):
        pipeline_patch(root, **LINE)
    monkeypatch.setattr(EventLog, "append", real)
    assert "night owl" in (root / "me" / "profile.md").read_text("utf-8")
    assert tier_of(root) in ("agent", "exposed")  # not typed: that reads as the user's own words
