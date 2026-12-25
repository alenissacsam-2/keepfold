"""The Wrap-up page's 12-week grid and "Your year in Keepfold" card feed (keepfold.activity,
GET /api/activity, GET /api/share-card): the grid's counts and fixed steps on a seeded log, and
the privacy kill criterion: 50 private strings in a vault never reach either payload. The card's
drawing is test_web_wrapup_card.py. Fixture vaults only."""

import json
from datetime import UTC, date, datetime, timedelta

import pytest
from test_app import app as app
from test_app import call
from test_app import vault as vault

from keepfold import activity
from keepfold.events import EventLog, local_day
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

TODAY = date(2026, 12, 24)  # a Thursday: this week's Monday is the 21st


def at(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 12).astimezone()  # local noon: that day anywhere


def add(log, day, kind, **fields):
    log.append(session="cli", kind=kind, source="tutor", now=at(day), fields=fields)


def kept(log, day, n=1):
    for i in range(n):
        add(log, day, "change", payload={"note": "added", "change": {"tool": "add", "id": f"p{i}"}})


def reviews(log, day, n=1):
    for _ in range(n):
        add(log, day, "grade", object="concept:arrays-basics", verdict="correct")


def lessons(log, day, n=1):
    for _ in range(n):
        add(log, day, "taught", object="concept:arrays-basics")


def events(root):
    return list(EventLog(Vault(root)).iter_events())


def cell(out, day):
    return next(c for c in out["days"] if c["day"] == day.isoformat())


def test_a_day_counts_kept_reviews_and_lessons(root):
    log = EventLog(Vault(root))
    kept(log, TODAY, 2)
    reviews(log, TODAY, 5)
    lessons(log, TODAY)
    add(log, TODAY, "ask", object="concept:arrays-basics", question="Why?")  # not activity
    add(log, TODAY, "change", payload={"note": "patched", "change": {"tool": "patch", "id": "x"}})
    got = cell(activity.activity(events(root), TODAY), TODAY)
    assert (got["kept"], got["reviews"], got["lessons"], got["level"]) == (2, 5, 1, 3)


def test_a_voided_page_is_not_kept(root):
    log = EventLog(Vault(root))
    kept(log, TODAY)
    first = events(root)[0]["id"]
    log.append(session="cli", kind="void", source="tutor", now=at(TODAY), fields={"ref": first})
    assert cell(activity.activity(events(root), TODAY), TODAY)["kept"] == 0


def test_the_grid_runs_monday_of_week_one_to_today(root):
    out = activity.activity(events(root), TODAY)
    days = [date.fromisoformat(c["day"]) for c in out["days"]]
    assert days[0] == date(2026, 10, 5) and days[0].weekday() == 0  # 11 weeks before the 21st
    assert days[-1] == TODAY and len(days) == 11 * 7 + 4  # the last column ends at Thursday
    assert days == [days[0] + timedelta(days=i) for i in range(len(days))]
    assert out["weeks"] == 12 and out["today"] == TODAY.isoformat()


@pytest.mark.parametrize(
    ("total", "step"), [(0, 0), (1, 1), (2, 1), (3, 2), (7, 2), (8, 3), (40, 3)]
)
def test_the_steps_are_fixed(total, step):
    assert activity.level(total) == step


def test_the_steps_do_not_move_with_the_month(root):
    log = EventLog(Vault(root))
    kept(log, date(2026, 11, 2), 3)  # a quiet month's best day
    kept(log, TODAY, 3)  # a busy month's same count
    out = activity.activity(events(root), TODAY)
    assert cell(out, date(2026, 11, 2))["level"] == cell(out, TODAY)["level"] == 2


def test_the_card_counts_this_year_only(root):
    log = EventLog(Vault(root))
    kept(log, date(2025, 12, 30), 4)  # last year
    kept(log, date(2026, 3, 1), 2)
    reviews(log, date(2026, 3, 1), 5)
    lessons(log, date(2026, 3, 2))
    reviews(log, TODAY)
    card = activity.year_card(events(root), TODAY, solid=3)
    assert {k: v for k, v in card.items() if k != "grid"} == {
        "year": 2026,
        "kept": 2,
        "solid": 3,
        "days_active": 3,
        "reviews": 6,
    }
    assert len(card["grid"]) == 11 * 7 + 4 and set(card["grid"]) <= {0, 1, 2, 3}


def seed_private(root) -> list[str]:
    """50 distinctive strings in titles, bodies, tags, people, topics and cluster names."""
    v = Vault(root)
    words = [f"zqx{i:02d}secret" for i in range(50)]
    for i, w in enumerate(words[:10]):
        v.create_note(
            "note",
            f"priv-note-{i}",
            {"title": f"Title {w}", "tags": [words[10 + i]]},
            f"Body {words[20 + i]}\n",
        )
    for i, w in enumerate(words[30:40]):
        v.create_note("person", f"priv-person-{i}", {"title": f"Person {w}"}, "")
    for i, w in enumerate(words[40:45]):
        v.create_note("domain", f"priv-domain-{i}", {"title": f"Cluster {w}"}, "")
    for i, w in enumerate(words[45:]):
        v.create_note("area", f"priv-area-{i}", {"title": f"Topic {w}"}, "")
    return words


def test_no_private_string_reaches_either_payload(app, vault):
    words = seed_private(vault)
    log = EventLog(Vault(vault))
    today = date.fromisoformat(local_day(datetime.now(UTC)))
    kept(log, today, 2)
    reviews(log, today)
    for path in ("/api/activity", "/api/share-card"):
        status, js, raw, _ = call(app, "GET", path)
        assert status == 200
        assert not [w for w in words if w in raw.decode()], path
    card = call(app, "GET", "/api/share-card")[1]
    assert set(card) == {"year", "kept", "solid", "days_active", "reviews", "grid"}
    assert all(isinstance(v, int) for k, v in card.items() if k != "grid")
    assert all(isinstance(n, int) for n in card["grid"])
    day = call(app, "GET", "/api/activity")[1]["days"][0]
    assert set(day) == {"day", "kept", "reviews", "lessons", "level"}
    assert json.loads(json.dumps(card)) == card
