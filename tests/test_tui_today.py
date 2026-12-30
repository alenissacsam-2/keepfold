"""The shell's Today page and Study mode (tui/study.py, tui/pages/today.py): the plan and cards read
from a fixture vault, the keys, grading through the app's own path (one grade event, the app's
client, nothing the shell stamps), a card not offered, the joined and empty cases, and a golden
frame at 120x34. The fixture vault is a copy; conftest points ~/.keepfold at a temp home."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_tui_app import NOW, quiet_config, run_shell, screen_text, short_boot, typed  # noqa: F401  (autouse fixtures)

from keepfold.events import EventLog, local_day
from keepfold.levels import APP_CLIENT
from keepfold.tools import owner_call
from keepfold.tui import canvas, data, study
from keepfold.tui.boot import Ctx
from keepfold.tui.state import Shell
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"
GOLDEN = FIXTURES / "tui" / "today-120x34.txt"
KEY = "Move the pointer on the smaller side"
QUESTION = "Which side moves?"


@pytest.fixture
def shown(monkeypatch):
    """Every canvas the screen is asked to show, by the driver that is reading them."""
    box: dict = {"driver": None}
    original = canvas.Screen.show

    def show(self, frame):
        if box["driver"] is not None:
            box["driver"].last = frame
        original(self, frame)

    monkeypatch.setattr(canvas.Screen, "show", show)
    return box


def _event(log: EventLog, kind: str, **fields) -> None:
    log.append(
        session="cli",
        kind=kind,
        source="external",
        now=datetime.now(UTC) - timedelta(days=9),
        fields={"object": "concept:two-pointers", "item_type": "recall", **fields},
    )


@pytest.fixture
def due_root(tmp_path):
    """two-pointers asked with an answer key and graded wrong long ago: one card is due."""
    root = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", root)
    (root / ".keepfold").mkdir()
    log = EventLog(Vault(root))
    _event(log, "ask", question=QUESTION, answer_key=KEY)
    _event(log, "grade", question=QUESTION, verdict="wrong")
    return root


def _grades(root: Path) -> list[dict]:
    return [e for e in EventLog(Vault(root)).iter_events() if e["kind"] == "grade"]


def _first_title(root: Path) -> str:
    return study.read_plan(root, datetime.now(UTC)).cards[0]["title"]


# ---------- the data ----------


def test_the_plan_cards_and_forecast_come_from_the_fixture_vault(due_root):
    plan = study.read_plan(due_root, datetime.now(UTC))
    assert plan.due == 1 and [c["id"] for c in plan.cards] == ["two-pointers"]
    assert plan.cards[0]["question"] == QUESTION and plan.cards[0]["answer"] == KEY
    assert any(item["id"] == "two-pointers" for item in plan.items)
    assert len(plan.forecast) == 7 and plan.forecast[0] >= 1 and plan.minutes >= 2
    assert {item["section"] for item in plan.items} <= {"check", "refresh", "learn", "more"}
    assert plan.day == local_day(datetime.now(UTC))  # the 4 h rollover day, not the calendar date


def test_reading_the_plan_writes_nothing_and_never_touches_today_md(due_root):
    before = {p: p.stat().st_mtime_ns for p in due_root.rglob("*") if p.is_file()}
    study.read_plan(due_root, datetime.now(UTC))
    assert not (due_root / "Today.md").exists() or (due_root / "Today.md") in before
    after = {p: p.stat().st_mtime_ns for p in due_root.rglob("*") if p.is_file()}
    assert {p for p in after if "index" not in p.name} == {
        p for p in before if "index" not in p.name
    }


def test_home_lists_the_first_due_titles(due_root):
    facts = data.home(due_root, datetime.now(UTC))
    assert facts["due"] == 1 and facts["due_titles"] == [_first_title(due_root)]


# ---------- the keys ----------


def test_today_lists_the_plan_and_its_summary(shown, due_root):
    _code, _fake, driver = run_shell(shown, due_root, [["F2"], []])
    page = driver.frames[1]
    assert "Today" in page and "to review" in page and "min" in page
    assert _first_title(due_root) in page
    assert "Check" in page or "Refresh" in page


def test_enter_studies_space_reveals_a_rating_grades_once(shown, due_root, monkeypatch):
    seen = []
    real = owner_call.call_as_owner

    def spy(holder, root, tool, kwargs, summary, **extra):
        seen.append((tool, kwargs, summary, extra))
        return real(holder, root, tool, kwargs, summary, **extra)

    monkeypatch.setattr(owner_call, "call_as_owner", spy)
    title = _first_title(due_root)
    before = {e["id"] for e in _grades(due_root)}
    _code, _fake, driver = run_shell(
        shown, due_root, [["F2"], ["ENTER"], [" "], ["3"], [], ["ENTER"], []]
    )
    asked, shown_answer, done, back = (
        driver.frames[2],
        driver.frames[3],
        driver.frames[5],
        driver.frames[6],
    )
    assert "card 1 of 1" in asked and QUESTION in asked and KEY not in asked
    assert "space shows the answer" in asked
    assert KEY in shown_answer and "1 again" not in shown_answer and "good" in shown_answer
    assert "1 reviewed" in done and "Nothing to review now." in done
    assert "Study" not in back.split("\n")[4] and title in back
    new = [g for g in _grades(due_root) if g["id"] not in before]
    assert len(new) == 1
    assert new[0]["grader"] == {"client": APP_CLIENT, "model": "self"}
    assert new[0]["verdict"] == "correct" and new[0]["confidence"] == 3
    # the shell passed no verdict override and no stamped field: the tool's own kwargs only
    ((tool, kwargs, summary, extra),) = seen
    assert tool == "keepfold_grade" and summary == "Review in the keepfold shell"
    assert extra == {"client": APP_CLIENT}
    assert set(kwargs) == {
        "concept",
        "question",
        "item_type",
        "learner_answer",
        "verdict",
        "confidence",
    }


def test_a_rating_key_before_the_answer_is_shown_does_nothing(shown, due_root):
    before = len(_grades(due_root))
    _code, _fake, driver = run_shell(shown, due_root, [["F2"], ["ENTER"], ["3", "4"], []])
    assert "card 1 of 1" in driver.frames[3] and len(_grades(due_root)) == before


def test_escape_leaves_study_and_slash_commands_still_work(shown, due_root):
    _code, _fake, driver = run_shell(
        shown, due_root, [["F2"], ["ENTER"], ["/", "h"], ["ESC"], ["ESC"], []]
    )
    assert "card 1 of 1" in driver.frames[2]
    assert "\u25b8 /home" in driver.frames[3]  # `/` went to the input box, not the card
    assert "card 1 of 1" in driver.frames[4]  # the first Esc cleared the typed command
    assert "card 1 of 1" not in driver.frames[5] and "Study" not in driver.frames[5].split("\n")[4]


def test_the_slash_study_command_opens_study(shown, due_root):
    _code, _fake, driver = run_shell(shown, due_root, [typed("/study"), []])
    assert "card 1 of 1" in driver.frames[1] and QUESTION in driver.frames[1]


def test_a_card_that_is_no_longer_offered_is_not_graded(shown, due_root):
    """Another process graded it first: the review no longer offers it, so nothing is written."""
    other = {"done": False}

    def graded_elsewhere():
        if not other["done"]:
            other["done"] = True
            study.grade_card(due_root, owner_holder(), "two-pointers", 3)

    def owner_holder():
        from types import SimpleNamespace

        return SimpleNamespace(core=None)

    _code, _fake, driver = run_shell(
        shown, due_root, [["F2"], ["ENTER"], [" ", graded_elsewhere], ["3"], []]
    )
    assert "That card is no longer due." in driver.frames[4] or "reviewed" in driver.frames[4]
    assert len(_grades(due_root)) == 2  # the ask's wrong grade and the one made elsewhere
    assert "0 reviewed" in driver.frames[4]


def test_grade_card_returns_none_when_not_offered_and_writes_nothing(due_root):
    from types import SimpleNamespace

    holder = SimpleNamespace(core=None)
    assert study.grade_card(due_root, holder, "nope", 3) is None
    assert study.grade_card(due_root, holder, "secret-diary", 3) is None
    assert len(_grades(due_root)) == 1 and holder.core is None


def test_a_graded_session_is_closed_and_the_summary_names_the_shell(due_root):
    from types import SimpleNamespace

    holder = SimpleNamespace(core=None)
    assert study.grade_card(due_root, holder, "two-pointers", 4) == 0
    assert holder.core[1].sessions.current is None  # committed: `keepfold undo` can take it back
    events = list(EventLog(Vault(due_root)).iter_events())
    assert any(e.get("summary") == study.SUMMARY for e in events), [e["kind"] for e in events][-6:]


# ---------- empty, missing, joined ----------


def test_with_nothing_due_enter_says_so(shown, root_committed):
    _code, _fake, driver = run_shell(shown, root_committed, [["F2"], ["ENTER"], []])
    assert "card 1 of" not in driver.frames[2]
    assert "Nothing to review now." in driver.frames[2]


def test_no_vault_says_to_set_one_up():
    shell = Shell(Ctx(root=None), version="x")
    shell.goto("today", NOW)
    page = screen_text(shell.canvas(120, 34, NOW))
    assert "No vault yet." in page and "/setup" in page
    assert shell.handle("ENTER", NOW) is None  # no study, no crash


def test_joined_to_a_hub_study_is_off_with_one_line():
    shell = Shell(Ctx(joined=True), version="x")
    shell.goto("today", NOW)
    page = screen_text(shell.canvas(120, 34, NOW))
    assert page.count("Study on the hub: keepfold app there") == 1
    assert shell.handle("ENTER", NOW) is None and shell.today.study is None


def test_an_unreadable_plan_shows_one_line_not_a_crash(shown, due_root, monkeypatch):
    def broken(root, now):
        raise OSError("disk")

    monkeypatch.setattr(study, "read_plan", broken)
    _code, _fake, driver = run_shell(shown, due_root, [["F2"], []])
    assert "Could not read your plan" in driver.frames[1]


# ---------- the picture ----------


def _plan() -> study.Plan:
    items = [
        {"id": "a", "title": "Rust lifetimes", "why": "1 asked, not graded", "state": "learning",
         "p": 0.72, "section": "check"},
        {"id": "b", "title": "Bayes' theorem", "why": "due for a refresh", "state": "needs_refresh",
         "p": 0.55, "section": "refresh"},
        {"id": "c", "title": "Krebs cycle", "why": "due for a refresh", "state": "learning",
         "p": 0.81, "section": "refresh"},
        {"id": "d", "title": "Quicksort cost", "why": "Ready to learn", "state": "not_started",
         "p": None, "section": "learn"},
    ]  # fmt: skip
    cards = [
        {
            "id": "a",
            "title": "Rust lifetimes",
            "question": "What does 'a promise?",
            "answer": "A bound.",
        }
    ]
    return study.Plan(items, 9, [12, 9, 14, 7, 11, 6, 10], cards, 12, "2026-12-30")


def _shell(plan: study.Plan) -> Shell:
    shell = Shell(Ctx(root=Path.home() / "LearnerVault"), version="0.22.0")
    shell.page, shell.today.plan = "today", plan
    return shell


def test_the_today_picture_at_120_by_34_is_stable(monkeypatch):
    monkeypatch.setattr(Shell, "vault_label", property(lambda self: "~/LearnerVault"))
    text = screen_text(_shell(_plan()).canvas(120, 34, NOW))
    import os

    if os.environ.get("KEEPFOLD_UPDATE_GOLDEN") == "1":
        GOLDEN.write_text(text + "\n", encoding="utf-8", newline="\n")
    assert text + "\n" == GOLDEN.read_text(encoding="utf-8")
    assert not [ch for ch in text if ord(ch) < 32 and ch != "\n"]
    assert "Next 7 days" in text and "Today" in text  # 2026-12-30 is a Wednesday: Thu follows
    assert "Thu" in text


@pytest.mark.parametrize("size", [(150, 40), (120, 34), (80, 24), (60, 20)])
def test_list_and_study_draw_at_every_size_without_a_control_character(size, monkeypatch):
    shell = _shell(_plan())
    page = screen_text(shell.canvas(*size, NOW))
    assert "Rust lifetimes" in page
    shell.today.study = study.Study(shell.today.plan.cards)
    assert "card 1 of 1" in screen_text(shell.canvas(*size, NOW))
    assert screen_text(shell.canvas(*size, NOW)).count("0 done") == 1  # the head only
    shell.today.study.revealed = True
    assert "A bound." in screen_text(shell.canvas(*size, NOW))
    shell.today.study.pos = 1
    assert "0 reviewed" in screen_text(shell.canvas(*size, NOW))


def test_too_small_a_window_says_so_instead_of_drawing():
    page = screen_text(_shell(_plan()).canvas(40, 10, NOW))
    assert "Make the window a little bigger" in page


def test_a_hostile_title_and_card_text_cannot_reach_the_terminal():
    plan = _plan()
    plan.items[0]["title"] = "Evil \x1b[31mred \u202ereversed \x9b"
    plan.cards[0]["question"] = "Q \x1b]0;pwn\x07 text \u2066x"
    shell = _shell(plan)
    page = screen_text(shell.canvas(120, 34, NOW))
    shell.today.study = study.Study(plan.cards)
    page += screen_text(shell.canvas(120, 34, NOW))
    assert not [ch for ch in page if ord(ch) < 32 and ch != "\n" or ch in "\u202e\u2066\x9b"]
    assert "Evil" in page


# ---------- paste ----------


def test_a_paste_in_study_never_reveals_or_grades_a_card():
    from test_tui_keys import win_read

    shell = _shell(_plan())
    shell.today.study = study.Study(shell.today.plan.cards)
    for key in win_read(*"  3 3\r3 "):  # a burst of spaces, digits and line breaks
        shell.handle(key, NOW)
    state = shell.today.study
    assert state and not state.revealed and not state.grading and not shell.spawner.running
    assert shell.text == ""
    shell.handle(" ", NOW)  # a typed space still reveals
    assert state.revealed


def test_a_paste_after_the_answer_is_shown_grades_nothing():
    shell = _shell(_plan())
    shell.today.study = study.Study(shell.today.plan.cards)
    shell.handle(" ", NOW)
    shell.handle("PASTE:3 3 3", NOW)
    assert not shell.today.study.grading and not shell.spawner.running
