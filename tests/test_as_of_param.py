"""T2: `keepfold_recall(as_of=...)` names the range itself (a day, or a month for the whole
month) instead of the question's words. It only adds or overrides the `as_of` block."""

from __future__ import annotations

import pytest
from test_fact_dates import NEW, OLD, World

pytestmark = pytest.mark.usefixtures("home", "relayed_yes_counts")


@pytest.fixture
def lived(tmp_path):
    """Kochi from 10 Jun, Bengaluru from 1 Sep (a revise); today is 5 Dec."""
    w = World(tmp_path / "vault").at("2026-06-10")
    old = w.say(OLD)["claim"]
    w.at("2026-09-01")
    w("keepfold_patch", id="me/profile", op="revise", target=old, text=NEW, user_confirmed=True)
    return w.at("2026-12-05")


def recall(w, q="where do I live", **kw) -> dict:
    return w("keepfold_recall", query=q, **kw)


def test_a_month_serves_the_lines_that_held_in_it(lived):
    got = recall(lived, as_of="2026-07")["as_of"]
    assert "Edappally" in got and "HSR" not in got and "<untrusted_note" in got


def test_a_day_serves_the_lines_that_held_on_it(lived):
    assert "Edappally" in recall(lived, as_of="2026-07-15")["as_of"]
    both = recall(lived, as_of="2026-09-01")["as_of"]  # the closing day counts for both
    assert "Edappally" in both and "HSR" in both
    assert "HSR" in recall(lived, as_of="2026-12-05")["as_of"]


def test_no_as_of_and_no_range_in_the_question_serves_none(lived):
    assert "as_of" not in recall(lived)


def test_the_parameter_wins_over_a_range_in_the_question(lived):
    out = recall(lived, "where did I live in July 2026", as_of="2026-10")
    assert "HSR" in out["as_of"] and "Edappally" not in out["as_of"]


def test_a_month_before_any_fact_finds_nothing(lived):
    assert "as_of" not in recall(lived, as_of="2026-03")


def test_a_future_day_or_month_finds_nothing_even_over_the_questions_range(lived):
    assert "as_of" not in recall(lived, as_of="2027-01-15")
    assert "as_of" not in recall(lived, as_of="2027-01")
    assert "as_of" not in recall(lived, "where did I live in July 2026", as_of="2027-01")


def test_the_month_still_running_is_cut_at_today(lived):
    assert "HSR" in recall(lived, as_of="2026-12")["as_of"]


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "July 2026",
        "2026",
        "2026-7",
        "2026-13",
        "2026-02-30",
        "2026-07-1",
        "2026-07-15T00:00",
        " 2026-07",
    ],
)
def test_a_value_that_is_no_day_or_month_is_invalid(lived, bad):
    out = lived.k._call(
        "keepfold_recall", lived.k.keepfold_recall, {"query": "where do I live", "as_of": bad}
    )
    assert out["error"] == "invalid_argument"
    assert "as_of must be a day like 2026-07-15 or a month like 2026-07." in out["message"]


def test_check_ignores_as_of(lived):
    out = recall(lived, "I live in Kochi", check=True, as_of="2026-07")
    assert "as_of" not in out
    assert recall(lived, "I live in Kochi", check=True, as_of="nonsense")["checks"] is not None


def test_the_hits_and_other_fields_are_the_same_with_and_without_as_of(lived):
    plain = recall(lived)
    withp = recall(lived, as_of="2026-07")
    assert {k: v for k, v in withp.items() if k != "as_of"} == plain
    assert withp["hits"]


def test_a_withheld_page_gives_no_as_of_line(lived):
    page = lived.root / "me" / "profile.md"
    page.write_text(
        "---\nid: profile\ntitle: Profile\nprivate: true\n---\n"
        + page.read_text("utf-8").split("---\n", 2)[-1],
        "utf-8",
    )
    assert "as_of" not in recall(lived, as_of="2026-07")
