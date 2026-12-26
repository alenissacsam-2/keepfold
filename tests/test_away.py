"""Back after a break. After AWAY_DAYS with no activity of the user's own, the first
full prime of the day offers at most three things that changed, never acting; once a day, no
text but counts and one decision title, and the decision shows once with "Since you last looked"."""

from datetime import UTC, datetime

import pytest

from keepfold import away, since_last, xray
from keepfold.events import EventLog
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

DAY1, AWAY = datetime(2026, 12, 1, 9, tzinfo=UTC), datetime(2026, 12, 8, 9, tzinfo=UTC)
CLIENT = "claude-a"


@pytest.fixture
def v(root, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
    return Vault(root)


def core(v, now, client=CLIENT):
    k = Keepfold(v)
    k.over_mcp, k.sessions.client, k.sessions.clock = True, client, lambda: now
    return k


def own(v, now=DAY1, source="tutor"):
    """An event of the user's own doing (a graded answer) on `now`'s day."""
    EventLog(v).append(
        session="cli",
        kind="grade",
        source=source,
        now=now,
        fields={"object": "concept:two-pointers", "verdict": "correct", "question": "Why?"},
    )


def decision_by_import(v, title, now=datetime(2026, 12, 4, 9, tzinfo=UTC)):
    """A decision page that arrived while the user was away (an import's change event)."""
    pid = title.lower().replace(" ", "-")
    v.create_note("decision", pid, {"title": title, "status": "proposed"}, f"# {title}\n")
    EventLog(v).append(
        session="import",
        kind="change",
        source="imported",
        now=now,
        fields={
            "payload": {
                "note": "added",
                "change": {"tool": "add", "id": pid, "kind": "decision", "op": "create"},
            }
        },
    )
    return pid


def block(ctx):
    return ctx.split(f"## {away.HEAD}\n", 1)[1].split("\n\n## ", 1)[0] if away.HEAD in ctx else ""


def test_after_a_break_a_new_decision_is_offered_once(v):
    own(v)
    pid = decision_by_import(v, "Switch to the quokka plan")
    got = block(core(v, AWAY).keepfold_prime("what is new")["context"])
    assert got.startswith('<untrusted_note id="away">') and away.SAYS in got
    assert f"[[{pid}]]" in got and "1 new decision since 2026-12-01" in got
    assert away.HEAD not in core(v, AWAY).keepfold_prime("again")["context"]  # once a day
    row = [r for r in xray.rows(v) if r["tool"] == "keepfold_prime"][0]
    assert row["away"] == "2026-12-08" and row["served"]["away"] == [pid]


def test_the_decision_shows_once_across_this_block_and_since_you_last_looked(v):
    core(v, DAY1).keepfold_prime("first")  # the cursor for "Since you last looked"
    own(v)
    pid = decision_by_import(v, "Switch to the quokka plan")
    ctx = core(v, AWAY).keepfold_prime("what is new")["context"]
    assert f"[[{pid}]]" in block(ctx)
    assert since_last.HEAD not in ctx or f"[[{pid}]]" not in ctx.split(since_last.HEAD)[1]


def test_no_break_no_block(v):
    own(v, datetime(2026, 12, 7, 9, tzinfo=UTC))  # one day ago
    decision_by_import(v, "Switch to the quokka plan", datetime(2026, 12, 7, 10, tzinfo=UTC))
    assert away.HEAD not in core(v, AWAY).keepfold_prime("what is new")["context"]
    own(v, datetime(2026, 12, 5, 9, tzinfo=UTC))  # three days before the 8th is a break
    assert away.days_away("2026-12-08", "2026-12-05") == away.AWAY_DAYS


def test_a_vault_with_no_activity_has_no_break_to_report(v):
    assert away.last_active([], "2026-12-08") is None
    assert away.HEAD not in core(v, AWAY).keepfold_prime("what is new")["context"]


def test_only_the_users_own_events_end_a_break(v):
    own(v, DAY1)
    own(v, datetime(2026, 12, 6, 9, tzinfo=UTC), source="night")  # the night pass is not them
    own(v, datetime(2026, 12, 7, 9, tzinfo=UTC), source="imported")
    evs = list(EventLog(v).iter_events())
    assert away.last_active(evs, "2026-12-08")[0] == "2026-12-01"
    assert away.last_active(evs, "2026-12-01") is None  # nothing before that day


def test_a_clash_and_a_pile_of_reviews_are_offers_with_no_page_named(v, monkeypatch):
    own(v)
    monkeypatch.setattr(away, "PILED", 1)
    monkeypatch.setattr(away, "clash_waits", lambda events, today: True)
    got = block(core(v, AWAY).keepfold_prime("what is new")["context"])
    assert "reviews are due. Offer a short review." in got
    assert away.CLASH in got and "never pick a side" in got
    assert "do nothing about any of them until the user says yes" in got


def test_at_most_three_offers_and_a_dry_run_marks_nothing(v, monkeypatch):
    own(v)
    decision_by_import(v, "Switch to the quokka plan")
    monkeypatch.setattr(away, "PILED", 1)
    monkeypatch.setattr(away, "clash_waits", lambda events, today: True)
    monkeypatch.setattr(away, "MAX_PROPOSALS", 2)
    k = core(v, AWAY)
    parts, xr, _ = k._prime_select("what is new", save=False)
    assert "away" not in xr  # a dry run leaves no mark
    assert sum(ln.startswith("- ") for ln in block("\n\n".join(parts)).splitlines()) == 2


def test_related_only_and_a_reader_get_no_block(v):
    own(v)
    decision_by_import(v, "Switch to the quokka plan")
    assert away.HEAD not in core(v, AWAY).keepfold_prime("x", related_only=True)["context"]
    k = core(v, AWAY)
    k.role = "reader"
    assert away.HEAD not in k.keepfold_prime("what is new")["context"]


def test_piled_counts_overdue_concepts_the_user_may_see():
    from types import SimpleNamespace as NS

    states = {
        "a": NS(next_due="2026-12-01"),
        "b": NS(next_due="2026-12-08"),  # due today is not overdue
        "c": NS(next_due=None),
        "d": NS(next_due="2026-11-01"),  # no page: private or gone
        "e": NS(next_due="2026-11-02"),  # muted
    }
    notes = {k: {} for k in "abce"}
    assert away.piled(states, notes, "2026-12-08", {"e"}) == 1


def test_a_waiting_night_flag_is_a_clash():
    from keepfold.night import nli

    flag = {
        "id": "01",
        "kind": "log",
        "source": "night",
        "day": "2026-12-07",
        "payload": {"kind": nli.KIND, "pid": "p1"},
    }
    assert away.clash_waits([flag], "2026-12-08")
    assert not away.clash_waits([], "2026-12-08")
