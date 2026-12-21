"""The blob's `subjects`: one row per active study plan (several subjects at once)."""

import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from keepfold import dashboard, events
from keepfold.events import EventLog
from keepfold.vault import Vault

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 11, 13, 12, 0, tzinfo=UTC)
DAY = events.local_day(NOW)


def track(root, id, title, body, **fields):
    extra = "".join(f'{k}: "{v}"\n' for k, v in fields.items())
    (root / "tracks" / f"{id}.md").write_text(
        f'---\nid: "{id}"\ntitle: "{title}"\ndate: "{DAY}"\n{extra}---\n# {title}\n\n{body}',
        encoding="utf-8",
    )


def modules(n, done=0):
    return "## Steps\n" + "".join(
        f"- [{'x' if i < done else ' '}] Module {i + 1}\n" for i in range(n)
    )


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURES / "vault_mini", r)
    (r / "tracks" / "sprint-test.md").unlink()  # the fixture's old sprint: not a subject here
    return r


def rows(root):
    return {r["id"]: r for r in dashboard.build_data(Vault(root), now=NOW)["subjects"]}


def test_each_active_plan_is_a_row_with_its_module_and_its_start_day(root):
    track(root, "history", "History", modules(6))
    track(root, "economics", "Economics", modules(5, done=1))
    s = rows(root)
    assert s["history"]["step"] == {"n": 1, "of": 6}
    assert s["economics"]["step"] == {"n": 2, "of": 5}
    assert s["history"]["started"] == DAY and s["history"]["last_day"] is None


def test_a_real_world_track_with_no_steps_has_no_step_and_keeps_its_plain_summary(root):
    track(
        root,
        "cp",
        "Placement prep",
        "Notes only.",
        summary="Daily drills [[x]] <b>and</b> mocks. More.",
    )
    r = rows(root)["cp"]
    assert r["step"] is None
    assert r["summary"] == "Daily drills x and mocks. More."


def test_done_dropped_private_finished_and_stale_plans_are_not_shown(root):
    track(root, "ok", "Open", modules(2))
    track(root, "done", "Done", modules(2), status="done")
    track(root, "dropped", "Dropped", modules(2), status="dropped")
    track(root, "secret", "Secret", modules(2), private="true")
    track(root, "ticked", "All ticked", modules(3, done=3))
    track(root, "old", "Old", modules(2))
    text = (root / "tracks/old.md").read_text(encoding="utf-8")
    (root / "tracks/old.md").write_text(text.replace(DAY, "2026-09-01"), encoding="utf-8")
    assert list(rows(root)) == ["ok"]
    assert "Secret" not in str(dashboard.build_data(Vault(root), now=NOW)["subjects"])


def test_an_old_plan_studied_this_week_is_shown_with_the_day_it_was_studied(root):
    track(root, "dsa-plan", "DSA plan", modules(3), subject="dsa")
    text = (root / "tracks/dsa-plan.md").read_text(encoding="utf-8")
    (root / "tracks/dsa-plan.md").write_text(text.replace(DAY, "2026-09-01"), encoding="utf-8")
    EventLog(Vault(root)).append(
        session="cli",
        kind="grade",
        source="tutor",
        now=NOW - timedelta(days=2),
        fields={"object": "concept:two-pointers", "verdict": "wrong"},
    )
    r = rows(root)["dsa-plan"]
    assert r["last_day"] == events.local_day(NOW - timedelta(days=2))


def test_due_counts_the_subjects_concepts_that_are_due_and_rows_run_latest_first(root):
    track(root, "dsa-plan", "DSA plan", modules(3), subject="dsa")
    track(root, "history", "History", modules(6))
    v = Vault(root)
    EventLog(v).append(
        session="cli",
        kind="grade",
        source="tutor",
        now=NOW - timedelta(days=3),
        fields={"object": "concept:two-pointers", "verdict": "wrong"},
    )
    data = dashboard.build_data(v, now=NOW)
    by = {r["id"]: r for r in data["subjects"]}
    assert by["dsa-plan"]["due"] == 1 and by["history"]["due"] == 0
    # History was started today, DSA last studied 3 days ago: the later of the two comes first
    assert [r["id"] for r in data["subjects"]] == ["history", "dsa-plan"]
