"""bearing.py: the recorded decisions a proposed edit to a shared page shows (propose's reply and
the steward's pending row), their privacy, order, cap and the team switch."""

from __future__ import annotations

from dataclasses import replace

import kit
import pytest
from keepfold_business import access, bearing, config, queue, spaces
from test_queue import ADD, World

from keepfold import seams
from keepfold.vault import Vault

PAGE = "pg"
EDIT = {"id": PAGE, "op": "append_to_section", "target": "Notes", "text": "- uses Postgres"}


@pytest.fixture
def w(team_root):
    return World(team_root)


def make(w, sid, kind, pid, fields, body):
    with seams.acting_as(access.SYSTEM):
        spaces_root = spaces.space_root(w.root, sid)

        Vault(spaces_root).create_note(kind, pid, {"title": pid.title(), **fields}, body)


def decision(w, pid, date, status="accepted", links=PAGE, sid="ops", field="related"):
    make(
        w,
        sid,
        "decision",
        pid,
        {"date": date, "status": status, field: [f"[[{links}]]"]},
        f"# {pid}\n",
    )


@pytest.fixture
def page(w):
    make(w, "ops", "note", PAGE, {}, "# Pg\n\n## Notes\n- a line [[some-other]]\n")
    return w


def patch(w, uid=None, **kw):
    return w.propose(uid, tool="keepfold_patch", args={**EDIT, **kw})


def test_a_linked_decision_shows_on_the_proposal_and_in_the_steward_row(page):
    decision(page, "use-postgres", "2026-03-01")
    got = patch(page)
    assert got["decisions"] == [
        {
            "id": "@ops/use-postgres",
            "title": "Use-Postgres",
            "date": "2026-03-01",
            "status": "accepted",
        }
    ]
    [row] = queue.pending(page.root, page.view(page.a), "ops")
    assert row["decisions"] == got["decisions"]
    assert "decisions" not in queue.mine(page.root, page.view(page.b))[0]


def test_a_decision_whose_project_is_the_page_counts_and_a_page_link_does_too(page):
    decision(page, "by-project", "2026-02-01", field="project")
    make(
        page, "ops", "note", "linker", {}, "# Linker\n\n## Notes\n- see [[pg]]\n"
    )  # not a decision
    make(page, "ops", "decision", "body-link", {"date": "2026-01-01"}, "# B\n\nSee [[pg]].\n")
    assert [d["id"] for d in patch(page)["decisions"]] == ["@ops/by-project", "@ops/body-link"]


def test_newest_first_and_at_most_three(page):
    for i, day in enumerate(("2026-01-05", "2026-04-01", "2026-02-10", "2026-03-15")):
        decision(page, f"d{i}", day)
    assert [d["date"] for d in patch(page)["decisions"]] == [
        "2026-04-01",
        "2026-03-15",
        "2026-02-10",
    ]


def test_a_decision_in_another_space_never_shows(page):
    make(page, "hr", "note", PAGE, {}, "# Pg\n")
    decision(page, "hr-only", "2026-05-01", sid="hr")
    assert patch(page)["decisions"] == []  # bob has no grant on hr
    with seams.acting_as(access.SYSTEM):
        idx = spaces.Indexes(page.root)
    for uid in (page.b, page.r):  # writer and reader of ops: hr is not in their View
        assert bearing.for_page(idx, page.view(uid), "hr", PAGE) == []


def test_a_caller_without_read_gets_nothing_and_a_missing_page_looks_like_a_bare_one(page):
    decision(page, "use-postgres", "2026-03-01")
    d = kit.user(page.st, "dan")
    assert bearing.for_page(spaces.Indexes(page.root), page.view(d), "ops", PAGE) == []
    bare, missing = patch(page, id="note-no-decisions"), patch(page, id="not-there")
    assert bare["decisions"] == missing["decisions"] == []
    assert set(bare) == set(missing)  # same keys: no oracle for a page, a decision or a hidden one


def test_the_team_can_switch_it_off(page):
    decision(page, "use-postgres", "2026-03-01")
    cfg = config.load(page.root)
    config.save(page.root, replace(cfg, extra={**cfg.extra, bearing.KEY: False}))
    assert "decisions" not in patch(page)
    assert "decisions" not in queue.pending(page.root, page.view(page.a), "ops")[0]


def test_an_add_carries_no_decisions_key(page):
    assert "decisions" not in page.propose(args=dict(ADD))
