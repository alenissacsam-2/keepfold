"""XB2: About you's gap map and mood line, the series field and undated-fact lint, and the
task list (a loop ticked from Home). Tmp vaults only."""

from datetime import date, timedelta

import pytest
from conftest import FakeEmbed
from test_app import _serve, call
from test_home import _note

from keepfold import gaps, semantic
from keepfold.events import EventLog, local_day
from keepfold.lint import lint_report
from keepfold.lint_facts import series_gaps, series_parts, undated_fact
from keepfold.mcp_server import Keepfold
from keepfold.planner.energy import series
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def app(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    (root / ".keepfold").mkdir(exist_ok=True)
    srv, a = _serve(root)
    yield a
    srv.shutdown()
    srv.server_close()


def _page(root, page, body, front=""):
    (root / "me").mkdir(exist_ok=True)
    (root / "me" / f"{page}.md").write_bytes(f"---\n{front}---\n{body}".encode())


def _today(root):
    return local_day(Keepfold(Vault(root))._now())


# ---- B5-020 gap map ----


def test_gaps_count_live_lines_per_area_thinnest_first(root):
    _page(root, "goals", "# G\n## Now\n- Clear GATE\n- Finish OS notes\n## Later\n- Master DP\n")
    _page(root, "profile", "# P\n## Background\n- Studying CSE\n")
    out = gaps.gaps(Vault(root), [], _today(root))
    live = {a["area"]: a["live"] for a in out}
    assert live["goals"] == 3 and live["study_work"] == 1 and live["career"] == 0
    assert [a["live"] for a in out] == sorted(a["live"] for a in out)
    assert all(a["last"] is None for a in out)  # no change event wrote these by hand


def test_gaps_name_the_day_a_line_was_written_and_never_a_private_page(root):
    v = Vault(root)
    k = Keepfold(v)
    args = {"id": "me/goals", "op": "append_to_section", "target": "Now", "text": "Clear GATE"}
    k._call("keepfold_patch", k.keepfold_patch, {**args, "user_confirmed": True})
    today = _today(root)
    got = {a["area"]: a for a in gaps.gaps(v, EventLog(v).iter_events(), today)}
    assert got["goals"]["live"] == 1 and got["goals"]["last"] == today
    _page(root, "profile", "# P\n## Background\n- Studying CSE\n", front="private: true\n")
    assert "study_work" not in {a["area"] for a in gaps.gaps(v, [], today)}


def test_about_answer_carries_gaps_and_mood(app):
    root = app.root
    today = _today(root)
    out = call(app, "GET", "/api/about")[1]
    assert (
        {a["area"] for a in out["gaps"]} >= {"goals", "career"}
        and out["mood"] == []
        and out["today"] == today
    )
    Vault(root).append_journal(today, "09:00", "ok day · mood 4 · energy 2")
    assert call(app, "GET", "/api/about")[1]["mood"] == [{"day": today, "mood": 4, "energy": 2}]


# ---- B5-050 mood and energy ----


def test_series_reads_mood_and_energy_oldest_first_within_the_window(root):
    v, today = Vault(root), _today(root)
    day = lambda n: (date.fromisoformat(today) - timedelta(days=n)).isoformat()  # noqa: E731
    v.append_journal(day(20), "09:00", "too old · mood 1")
    v.append_journal(day(3), "09:00", "a · mood 2")
    v.append_journal(day(3), "18:00", "b · mood 5 · energy 3")  # the last line of a day wins
    v.append_journal(day(1), "09:00", "c · energy 1")
    v.append_journal(day(0), "09:00", "no reading here")
    assert series(v, today) == [
        {"day": day(3), "mood": 5, "energy": 3},
        {"day": day(1), "mood": None, "energy": 1},
    ]


# ---- B3-037 series, B4-046 undated fast facts ----


@pytest.mark.parametrize(
    ("value", "want"),
    [
        ("Operating systems, 3 of 12", ("Operating systems", 3, 12)),
        ("OS, 13 of 12", None),
        ("OS, 0 of 12", None),
        ("OS 3/12", None),
        (3, None),
    ],
)
def test_series_parts(value, want):
    assert series_parts(value) == want


def test_a_series_note_needs_the_form_and_a_gap_is_found(root):
    k = Keepfold(Vault(root))
    for n in (1, 3):
        fields = {"series": f"OS, {n} of 12"}
        k._call(
            "keepfold_add",
            k.keepfold_add,
            {"kind": "note", "title": f"OS lecture {n}", "fields": fields},
        )
    bad = {"kind": "note", "title": "Bad", "fields": {"series": "lecture three"}}
    refused = k._call("keepfold_add", k.keepfold_add, bad)
    assert "series must read like" in str(refused)
    found = [f for f in lint_report(Vault(root))[0] if f["kind"] == "series_gap"]
    assert len(found) == 1 and found[0]["detail"] == "OS: part 2 is missing"


def test_series_gaps_ignore_a_complete_run_and_the_parts_still_to_come():
    class N:
        kind, fields, id = "note", {}, "x"

    def note(id, s):
        n = N()
        n.id, n.fields = id, {"series": s}
        return n

    assert series_gaps([note("a", "OS, 1 of 5"), note("b", "OS, 2 of 5")]) == []
    assert series_gaps([note("a", "OS, 1 of 5"), note("c", "OS, 4 of 5")])[0][0] == "a"


@pytest.mark.parametrize(
    ("body", "flagged"),
    [
        ("The laptop costs ₹55,000 now.\n", True),
        ("Python is currently 3.14.\n", True),
        ("Latest release is v2.3 on the site.\n", True),
        ("Python 3.14 is the latest (as of Dec 2026).\n", False),
        ("Fee is $20 in 2026.\n", False),
        ("I like the latest lecture.\n", False),  # no number: nothing to go stale
        ("```\nprice = $5\n```\n", False),
    ],
)
def test_undated_fact(body, flagged):
    assert bool(undated_fact(body)) is flagged


def test_lint_flags_an_undated_fact_on_a_note(root):
    _note(root, "notes", "price", {"title": "Price"}, "The book costs $20 these days.\n")
    kinds = {(f["kind"], f["id"]) for f in lint_report(Vault(root))[0]}
    assert ("undated_fact", "price") in kinds


# ---- A-031 / A-067 task list ----


def test_ticking_a_loop_closes_it_in_an_app_session(app):
    root = app.root
    _note(root, "loops", "buy-book", {"title": "Buy the book", "status": "open"})
    v = Vault(root)
    before = {e["id"] for e in EventLog(v).iter_events()}
    code, out, _, _ = call(app, "POST", "/api/home/settle", {"id": "buy-book", "task": "done"})
    assert code == 200 and out == {"id": "buy-book", "kind": "loop", "task": "done"}
    assert str(v.read("loop", "buy-book").fields["status"]) == "done"
    assert {e["id"] for e in EventLog(v).iter_events()} - before


def test_a_task_tick_refuses_a_test_and_a_loop_takes_no_date(app):
    root = app.root
    _note(root, "loops", "x-loop", {"title": "X", "status": "open"})
    _note(root, "assessments", "a-test", {"title": "A", "company": "A", "kind": "oa"})
    assert call(app, "POST", "/api/home/settle", {"id": "a-test", "task": "done"})[0] == 400
    assert call(app, "POST", "/api/home/settle", {"id": "x-loop", "task": "later"})[0] == 400
    assert call(app, "POST", "/api/home/settle", {"id": "x-loop", "date": "2099-01-01"})[0] == 400
