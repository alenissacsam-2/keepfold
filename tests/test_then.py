"""B2-036 / B5-041, "Then and now": `then.then` folds the pages and the log once and cuts them at a
past day (lines that held and are gone, lines added since, concepts whose level moved, projects
and tracks begun since, that day's journal), `keepfold then <date>` prints it, and nothing is
stored."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from test_fact_dates import NEW, OLD, World
from typer.testing import CliRunner

from keepfold import events, levels, then
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home", "relayed_yes_counts")

TODAY = "2026-12-05"
FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def lived(tmp_path):
    """Kochi from 10 Jun, Bengaluru from 1 Sep (a revise), a goal from 15 Oct (a plain add)."""
    w = World(tmp_path / "vault").at("2026-06-10")
    w.old = w.say(OLD)["claim"]
    w.at("2026-09-01")
    w.new = w(
        "keepfold_patch", id="me/profile", op="revise", target=w.old, text=NEW, user_confirmed=True
    )["claim"]
    w.at("2026-10-15")
    w(
        "keepfold_patch",
        id="me/goals",
        op="append_to_section",
        target="Now",
        text="- Clear the GATE exam",
        user_confirmed=True,
    )
    return w.at(TODAY)


def asof(w: World, day: str, **kw) -> dict:
    return then.then(Vault(w.root), day, TODAY, **kw)


# ---- about-you lines -----------------------------------------------------------------------


def test_a_replaced_line_is_gone_and_names_the_line_that_replaced_it(lived):
    out = asof(lived, "2026-07-15")
    [gone] = out["gone"]
    assert "Edappally" in gone["text"] and gone["until"] == "2026-09-01"
    assert "HSR" in gone["now"]
    assert [a["text"] for a in out["added"]] == ["Clear the GATE exam"]  # not HSR a second time


def test_a_line_retired_after_the_day_shows_as_gone_and_one_retired_before_does_not(lived):
    assert [g["id"] for g in asof(lived, "2026-09-01")["gone"]] == [lived.old]  # its last day
    assert asof(lived, "2026-09-02")["gone"] == []


def test_a_line_that_began_after_the_day_is_added_not_gone(lived):
    out = asof(lived, "2026-06-01")
    assert out["gone"] == []
    assert [a["since"] for a in out["added"]] == ["2026-09-01", "2026-10-15"]


def test_today_has_nothing_to_compare(lived):
    out = asof(lived, TODAY)
    assert out["gone"] == out["added"] == out["moved"] == out["started"] == []


def test_a_line_with_its_own_until_that_has_passed_is_gone(lived):
    lived.at("2026-10-16")
    lived.say("Finish the lab report (until 2026-10-20)")
    lived.at(TODAY)
    out = asof(lived, "2026-10-16")
    assert [g["text"] for g in out["gone"]] == ["Finish the lab report"]
    assert asof(lived, "2026-10-21")["gone"] == []  # it had run out by then


# ---- concepts ------------------------------------------------------------------------------


@pytest.fixture
def studied(tmp_path, monkeypatch):
    """vault_mini: `arrays-basics` passed on 1 and 8 Nov (spaced: two pass days), `two-pointers`
    and the private `secret-diary` first passed on 8 Nov."""
    monkeypatch.setattr(
        events, "local_day", lambda ts, tz=None: ts.astimezone(UTC).date().isoformat()
    )
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    v = Vault(root)

    def grade(concept, day):
        fields = {
            "object": f"concept:{concept}",
            "verdict": "correct",
            "question": "q",
            "item_type": "application",
            "confidence": 4,
        }
        now = datetime.fromisoformat(f"2026-11-{day:02d}T12:00:00+00:00")
        EventLog(v).append(session="cli", kind="grade", source="tutor", now=now, fields=fields)

    grade("arrays-basics", 1)
    for concept in ("arrays-basics", "two-pointers", "secret-diary"):
        grade(concept, 8)
    return v


def test_a_concept_graded_after_the_day_shows_its_old_state(studied):
    moved = {m["id"]: m for m in then.then(studied, "2026-11-05", "2026-11-30")["moved"]}
    cut = [e for e in EventLog(studied).iter_events() if e["day"] <= "2026-11-05"]
    old, _ = levels.fold(cut, "2026-11-05", levels.problem_concepts(studied))
    assert moved["two-pointers"]["then"] == "not_started"  # no evidence yet on the 5th
    assert moved["arrays-basics"]["then"] == levels.state_name(old["arrays-basics"]) == "learning"
    assert moved["arrays-basics"]["now"] != "learning" and moved["arrays-basics"]["title"]


def test_a_concept_that_did_not_move_is_not_listed(studied):
    assert then.then(studied, "2026-11-08", "2026-11-09")["moved"] == []


def test_a_private_subject_is_never_named(studied):
    ids = [m["id"] for m in then.then(studied, "2026-11-05", "2026-11-30")["moved"]]
    assert "secret-diary" not in ids and "two-pointers" in ids


def test_a_log_handed_in_is_folded_as_given(studied):
    log = list(EventLog(studied).iter_events())[:2]  # the two arrays-basics passes
    held = then.then(studied, "2026-11-05", "2026-11-30", events=log)
    assert [m["id"] for m in held["moved"]] == ["arrays-basics"]  # the rest of the log is not read


# ---- projects, tracks, journal -------------------------------------------------------------


def test_projects_and_tracks_begun_after_the_day_are_started(lived):
    lived.at("2026-10-01")
    lived("keepfold_add", kind="project", title="Mess app", fields={"summary": "an app"})
    lived.at(TODAY)
    out = asof(lived, "2026-09-15")
    assert [(s["kind"], s["title"], s["day"]) for s in out["started"]] == [
        ("project", "Mess app", "2026-10-01")
    ]
    assert asof(lived, "2026-10-01")["started"] == []  # begun that very day: it was there


def test_a_private_project_is_never_named(lived):
    lived.at("2026-10-01")
    made = lived("keepfold_add", kind="project", title="Quiet one", fields={"summary": "x"})
    page = Vault(lived.root).path_for("project", made["id"])
    page.write_bytes(page.read_bytes().replace(b"---\n", b"---\nprivate: true\n", 1))
    assert asof(lived, "2026-09-15")["started"] == []


def test_the_journal_lines_of_the_day_come_without_their_time(lived):
    lived.at("2026-07-15")
    lived("keepfold_log", kind="journal", payload={"text": "Moved into the PG"})
    lived.at(TODAY)
    assert asof(lived, "2026-07-15")["journal"] == ["Moved into the PG"]
    assert asof(lived, "2026-07-16")["journal"] == []


# ---- the call itself -----------------------------------------------------------------------


def test_first_is_the_day_of_the_first_event(lived):
    assert asof(lived, "2026-07-15")["first"] <= "2026-06-10"
    assert then.then(Vault(lived.root), "2026-01-01", TODAY, events=[])["first"] is None


def test_a_long_list_keeps_twenty_and_counts_the_rest(lived):
    for i in range(23):
        lived.at("2026-11-01")
        lived.say(f"I own gadget number {i}")
    out = asof(lived, "2026-10-20")
    assert len(out["added"]) == then.MAX and out["more"] == {"added": 3}


@pytest.mark.parametrize("bad", ["2026-13-01", "yesterday", "2026-9-1", ""])
def test_a_value_that_is_no_day_is_refused(lived, bad):
    with pytest.raises(VaultError, match="day like 2026-09-01"):
        asof(lived, bad)


def test_a_day_after_today_is_refused(lived):
    with pytest.raises(VaultError, match="not come yet"):
        asof(lived, "2026-12-06")


def test_nothing_is_stored(lived):
    before = sorted(p.stat().st_mtime_ns for p in lived.root.rglob("*") if p.is_file())
    asof(lived, "2026-07-15")
    assert before == sorted(p.stat().st_mtime_ns for p in lived.root.rglob("*") if p.is_file())


# ---- the date parser and the command -------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("2026-09-01", "2026-09-01"),
        (" 2026-09-01 ", "2026-09-01"),
        ("1 September", "2026-09-01"),
        ("last month", "2026-11-30"),
        ("September 2026", "2026-09-30"),
        ("this month", TODAY),  # a range that runs past today is cut at today
    ],
)
def test_parse_day_reads_a_day_a_phrase_or_a_range(text, day):
    assert then.parse_day(text, TODAY) == day


def test_parse_day_refuses_what_it_cannot_read():
    with pytest.raises(VaultError, match="Could not read that as a day"):
        then.parse_day("whenever", TODAY)


def test_the_command_prints_the_sections_and_json(lived, monkeypatch):
    monkeypatch.setattr(events, "local_day", lambda ts, tz=None: TODAY)
    run = lambda *a: CliRunner().invoke(app, ["then", *a, "--vault", str(lived.root)])  # noqa: E731
    out = run("15 July")
    assert out.exit_code == 0, out.output
    assert "You on 2026-07-15, and now (2026-12-05)" in out.output
    assert "Lines that held then and are gone now:" in out.output
    assert "Edappally" in out.output and "now: I live in Bengaluru" in out.output
    got = json.loads(run("2026-07-15", "--json").output)
    assert got["gone"][0]["until"] == "2026-09-01" and got["day"] == "2026-07-15"
    assert date.fromisoformat(got["today"]) == date(2026, 12, 5)


def test_the_command_says_so_when_keepfold_did_not_know_you_yet(lived, monkeypatch):
    monkeypatch.setattr(events, "local_day", lambda ts, tz=None: TODAY)
    out = CliRunner().invoke(app, ["then", "2026-01-01", "--vault", str(lived.root)])
    assert out.exit_code == 0 and "did not know you yet" in out.output


def test_the_command_refuses_a_bad_day_on_one_line(lived):
    out = CliRunner().invoke(app, ["then", "whenever", "--vault", str(lived.root)])
    assert out.exit_code == 1 and "Could not read that as a day" in out.output


def test_the_command_is_listed_in_help():
    assert "then" in CliRunner().invoke(app, ["--help"]).output


def test_the_app_route_serves_the_fold_and_answers_a_bad_day_with_a_value_error(lived):
    from keepfold.app import server

    app = server.App(lived.root)
    got = app.then_view({"day": ["2026-07-15"]})
    assert got["gone"][0]["until"] == "2026-09-01" and got["day"] == "2026-07-15"
    for bad in ({}, {"day": ["nonsense"]}, {"day": ["2999-01-01"]}):
        with pytest.raises(ValueError):  # the handler turns it into a 400 with the sentence
            app.then_view(bad)
