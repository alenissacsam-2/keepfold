"""3 Dec: an AI app can start a study plan (a track), finish it and date it, and an interview it
logs reads "InMobi interview". A finished or dropped plan leaves the plans and the deadlines."""

from datetime import date

import pytest
from conftest import run

from keepfold import planner
from keepfold.catalog import Catalog
from keepfold.events import EventLog, log_assessment
from keepfold.vault import Vault, VaultError


def test_a_track_is_added_finished_and_leaves_the_plans(root):
    async def body(call):
        out = await call(
            "keepfold_add",
            {
                "kind": "track",
                "title": "Placement phase 2 sprint",
                "fields": {"deadline": "2027-01-01", "summary": "30 days before phase 2"},
            },
        )
        assert out["id"] == "placement-phase-2-sprint"
        await call(
            "keepfold_patch",
            {
                "id": "placement-phase-2-sprint",
                "op": "append_to_section",
                "target": "Steps",
                "text": "- [ ] [[lc-1]] Two Sum again",
            },
        )
        await call(
            "keepfold_patch",
            {"id": "sprint-test", "op": "set_field", "target": "status", "text": "done"},
        )

    run(root, body)
    v = Vault(root)
    page = (root / "tracks/placement-phase-2-sprint.md").read_text(encoding="utf-8")
    assert "## Steps\n- [ ] [[lc-1]] Two Sum again" in page
    ids = [p["id"] for p in planner.plans(v, Catalog.load(v))]
    assert ids == ["placement-phase-2-sprint"]  # the finished Test sprint is gone
    [d] = planner.deadlines(v, date(2026, 12, 3))
    assert (d["id"], d["date"]) == ("placement-phase-2-sprint", "2027-01-01")
    v.set_field("track", "placement-phase-2-sprint", "status", "dropped")
    assert planner.plans(v, Catalog.load(v)) == [] and planner.deadlines(v, "2026-12-03") == []


def test_a_track_status_and_deadline_are_checked(root):
    v = Vault(root)
    with pytest.raises(VaultError, match="status must be one of active, done, dropped"):
        v.set_field("track", "sprint-test", "status", "finished")
    with pytest.raises(VaultError):
        v.set_field("track", "sprint-test", "deadline", "next friday")
    v.set_field("track", "sprint-test", "deadline", "2027-01-01")
    assert v.read("track", "sprint-test").fields["deadline"] == "2027-01-01"


@pytest.mark.parametrize(
    ("kind", "title"), [("interview", "InMobi interview"), ("oa", "InMobi OA"), (None, "InMobi")]
)
def test_a_logged_assessment_page_has_a_plain_title(root, kind, title):
    v = Vault(root)
    log_assessment(
        EventLog(v),
        session="cli",
        source="external",
        assessment="inmobi-x",
        outcome="taken",
        company="InMobi",
        kind=kind,
        date="2026-11-30",
    )
    assert v.read("assessment", "inmobi-x").body.startswith(f"# {title}\n")


def test_a_track_takes_a_path_and_the_next_text_says_where_it_went(root):
    async def body(call):
        out = await call(
            "keepfold_add",
            {"kind": "track", "title": "Auditor sprint", "fields": {"path": "security-auditor"}},
        )
        assert "Filed under path security-auditor" in out["next"]
        bare = await call("keepfold_add", {"kind": "track", "title": "Loose sprint"})
        assert "set fields.path" in bare["next"]

    run(root, body)
    v = Vault(root)
    assert v.read("track", "auditor-sprint").fields["path"] == "security-auditor"
    assert "path" not in v.read("track", "loose-sprint").fields
    v.set_field("track", "loose-sprint", "path", "placement")
    assert v.read("track", "loose-sprint").fields["path"] == "placement"


def test_a_track_path_must_be_a_string_and_unknown_track_fields_stay_refused(root):
    from keepfold.tools.add import _note_problems

    assert _note_problems("track", {"path": "placement"}) == []
    unknown, not_str = _note_problems("track", {"path": ["placement"], "bogus": 1})
    assert unknown.startswith("Fields not allowed on a track: bogus;")
    assert "path" in unknown and "subject" in unknown
    assert not_str == "path must be a short string, such as placement."
    assert _note_problems("track", {"path": 3}) == [
        "path must be a short string, such as placement."
    ]
    with pytest.raises(VaultError, match="'bogus' cannot be set on a track"):
        Vault(root).set_field("track", "sprint-test", "bogus", "x")
