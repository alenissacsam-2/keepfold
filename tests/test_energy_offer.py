"""B4-010: a low energy on yesterday's or today's journal line is read back and the short plan
is offered in prime's Today block; a high one says nothing; nothing is ever switched."""

from datetime import date, timedelta

import pytest

from keepfold import planner, semantic
from keepfold.events import local_day
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def v(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", None)
    return Vault(root)


def _journal(v, day, energy):
    v.append_journal(day, "09:00", f"slept badly · energy {energy}")


def _prime(v):
    k = Keepfold(v)
    return k._call("keepfold_prime", k.keepfold_prime, {"prompt": "plan my day"})


def test_low_energy_yesterday_is_offered(v):
    today = local_day(Keepfold(v)._now())
    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    _journal(v, yesterday, 1)
    assert planner.energy_offer(v, today) == (
        "Low energy yesterday: a 5-item day is ready if you want it."
    )
    assert "## Today\nLow energy yesterday: a 5-item day is ready" in _prime(v)["context"]


def test_good_energy_or_a_recovery_today_offers_nothing(v):
    today = local_day(Keepfold(v)._now())
    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    _journal(v, yesterday, 4)
    assert planner.energy_offer(v, today) == ""
    assert "Low energy" not in _prime(v)["context"]
    _journal(v, yesterday, 2)
    _journal(v, today, 4)  # today's own reading wins
    assert planner.energy_offer(v, today) == ""


def test_low_energy_today_says_today(v):
    today = local_day(Keepfold(v)._now())
    _journal(v, today, 2)
    assert planner.energy_offer(v, today).startswith("Low energy today:")
