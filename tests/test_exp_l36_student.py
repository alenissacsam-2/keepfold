"""The L36 fixture student is deterministic (same seed, same student and same outcome)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import exp_l36_student as l36


def test_fixture_is_deterministic():
    assert l36.generate_student(3) == l36.generate_student(3)
    assert l36.generate_student(3) != l36.generate_student(4)
    fx = l36.generate_student(3)
    assert l36.run(fx, "current") == l36.run(l36.generate_student(3), "current")


def test_a_run_leaves_the_planner_as_it_found_it():
    """The run swaps `daily.assessments` for a fixture exam; that must not outlive it (a leak made
    test_planner's failed-assessment boost fail on the xdist worker that ran this test first)."""
    from keepfold.planner import daily

    before = daily.assessments
    l36.run(l36.generate_student(3), "current")
    assert daily.assessments is before
