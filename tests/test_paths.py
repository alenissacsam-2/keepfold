"""Learning paths: tracks, applications and tests grouped by the journey they belong to, as a
read-time fold (planner.paths) and as the dashboard's `paths` rows."""

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import note

from keepfold import dashboard, events, levels, planner
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
DAY = events.local_day(NOW)
DOMAINS = {  # domain id -> (title, concept ids)
    "dsa": ("Data structures and algorithms", ["two-pointers", "segment-trees", "stacks"]),
    "sql": ("SQL", ["joins", "indexes"]),
    "politics": ("Politics", ["political-theory", "elections"]),
    "web3": ("Blockchain and Web3", ["consensus"]),
    "corrosion": ("Corrosion", ["galvanic-cell", "pitting"]),
    "from-chats": ("From chats", ["sql-left-join"]),  # the junk drawer
    "hidden-d": ("Diary", ["secret-diary"]),
}


def catalog_yaml() -> str:
    lines = ["schema: 1", "domains:"]
    for d, (title, concepts) in DOMAINS.items():
        lines += [f'  - id: "{d}"', f'    title: "{title}"', "    areas:"]
        lines += [f'      - id: "{d}.all"', f'        title: "{title} all"', "        concepts:"]
        lines += [
            f'          - id: "{c}"\n            title: "{c}"\n            requires: []'
            for c in concepts
        ]
    return "\n".join(lines) + "\n"


def _yaml(value) -> str:
    """A front matter value: a flow map or list stays as written, any other is quoted."""
    return str(value) if str(value).startswith(("{", "[")) else f'"{value}"'


def make(root, rel, body="", **front):
    pid = Path(rel).stem
    text = "".join(f"{k}: {_yaml(v)}\n" for k, v in front.items())
    note(root, rel, f'id: "{pid}"\n{text}', body)


def day_by_day(done: int) -> str:
    out = ""
    for n in range(13, 16):
        out += f"\n## Day {n}\n"
        for i in range(3):
            out += f"- [{'x' if done else ' '}] Drill {n}.{i}\n"
            done = max(done - 1, 0)
    return out


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    (r / "events").mkdir(parents=True)
    (r / "catalog.yaml").write_text(catalog_yaml(), encoding="utf-8")
    note(r, "domains/hidden-d.md", 'id: "hidden-d"\nprivate: true\n', "Diary")
    # the three tracks of the owner's shape: a done day-by-day sprint, an active empty sprint,
    # and a personal syllabus whose subject is a sentence
    make(
        r,
        "tracks/placement-sprint-2026.md",
        day_by_day(2),
        title="Placement sprint 2026",
        status="done",
        date="2026-10-20",
    )
    make(
        r,
        "tracks/placement-phase-2-sprint.md",
        "## Steps\n",
        title="Placement phase 2 sprint",
        status="active",
        date="2026-11-20",
        deadline="2027-01-01",
    )
    make(
        r,
        "tracks/political-syllabus.md",
        "## Steps\n",
        title="Political mind master syllabus",
        status="active",
        date="2026-11-01",
        summary="Seventy lessons in an outside document.",
        subject="History, politics and economics from zero, to become a sharp observer",
    )
    # applications at two companies, one closed; tests of both and an end-semester exam
    make(r, "applications/acme-sde.md", title="Acme SDE", company="Acme", status="oa")
    make(
        r,
        "applications/globex-intern.md",
        title="Globex intern",
        company="Globex",
        status="rejected",
    )
    make(
        r,
        "assessments/acme-oa.md",
        company="Acme",
        kind="oa",
        date="2026-12-24",
        outcome="pending",
        application="[[acme-sde]]",
        tests='{"concept:two-pointers": 1}',
    )
    make(
        r,
        "assessments/globex-interview.md",
        "# Globex interview\n\n## Notes\nFirst line\n\n"
        "Asked [joins](http://x.test) vs <b>indexes</b>\n",
        company="Globex",
        kind="interview",
        date="2026-12-01",
        outcome="fail",
        tests='{"domain:sql": 1}',
    )
    make(
        r,
        "assessments/end-sem.md",
        title="End semester",
        date="2026-12-30",
        outcome="pending",
        tests='{"domain:corrosion": 1}',
    )
    return r


def grade(root, concept, days_ago, verdict="correct"):
    when = NOW - timedelta(days=days_ago)
    EventLog(Vault(root)).append(
        session="cli",
        kind="grade",
        source="tutor",
        now=when,
        fields={"object": f"concept:{concept}", "verdict": verdict},
    )


def status_change(root, track_id, days_ago):
    EventLog(Vault(root)).append(
        session="cli",
        kind="change",
        source="tutor",
        now=NOW - timedelta(days=days_ago),
        fields={
            "payload": {
                "note": "patched",
                "change": {
                    "tool": "patch",
                    "id": track_id,
                    "kind": "track",
                    "op": "set_field",
                    "target": "status",
                },
            }
        },
    )


def found(root, **kw):
    vault = Vault(root)
    catalog = Catalog.load(vault)
    pcs = levels.problem_concepts(vault)
    activity = planner.study_activity(list(EventLog(vault).iter_events()), pcs)
    return {
        p.id: p
        for p in planner.paths(
            vault,
            catalog,
            hide={"hidden-d", "secret-diary"},
            pcs=pcs,
            today=NOW.date(),
            activity=lambda: activity,
            **kw,
        )
    }


def rows(root):
    return {r["id"]: r for r in dashboard.build_data(Vault(root), now=NOW)["paths"]}


def snapshot(root):
    """Every page, event file and the catalog by hash; the tool-owned `.keepfold` caches (the
    dashboard's brain layout) are not the vault's content."""
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".keepfold" not in p.relative_to(root).parts
    }


def test_the_three_shapes_make_a_placement_a_plan_and_a_coursework_path(root):
    got = found(root)
    assert {k: p.kind for k, p in got.items()} == {
        "placement": "placement",
        "political-syllabus": "plan",
        "coursework": "coursework",
    }
    assert got["placement"].title == "Placement prep"
    assert got["political-syllabus"].title == "Political mind master syllabus"
    assert got["coursework"].tests == ["end-sem"]


def test_phases_run_in_creation_order_and_a_finished_one_stays_with_its_end_day(root):
    status_change(root, "placement-sprint-2026", days_ago=10)
    phases = found(root)["placement"].phases
    assert [p.id for p in phases] == ["placement-sprint-2026", "placement-phase-2-sprint"]
    first, second = phases
    assert (first.status, first.ended) == ("done", (NOW - timedelta(days=10)).date().isoformat())
    assert (second.status, second.ended) == ("active", None)
    assert (first.done, first.left) == (2, 7)
    assert found(root)["placement"].current.id == "placement-phase-2-sprint"


def test_the_current_step_names_the_heading_above_it(root):
    make(
        root,
        "tracks/placement-phase-2-sprint.md",
        "## Week 3\n- [x] A\n- [ ] [[stacks]] Stacks\n",
        title="Placement phase 2 sprint",
        status="active",
        date="2026-11-20",
    )
    phase = found(root)["placement"].phases[1]
    assert (phase.section, phase.step) == ("Week 3", "Stacks")
    empty = found(root)["political-syllabus"].phases[0]
    assert (empty.section, empty.step) == (None, None)


def test_applications_group_into_companies_and_a_closed_one_stays_listed(root):
    companies = {c.name: c for c in found(root)["placement"].companies}
    assert companies["Acme"].tests == ["acme-oa"] and not companies["Acme"].closed
    assert companies["Globex"].tests == ["globex-interview"] and companies["Globex"].closed
    assert [a["id"] for a in companies["Globex"].applications] == ["globex-intern"]
    assert list(companies) == ["Acme", "Globex"]  # open companies first


def test_a_concept_can_sit_in_two_paths_and_each_path_keeps_only_its_own(root):
    make(
        root,
        "tracks/sql-deep.md",
        "- [ ] [[joins]] Joins\n",
        title="SQL deep dive",
        subject="sql",
        date="2026-12-01",
    )
    got = found(root)
    assert "joins" in got["sql-deep"].concepts and "indexes" in got["sql-deep"].concepts
    assert "joins" in got["placement"].concepts  # the Globex interview tests domain sql
    assert "two-pointers" in got["placement"].concepts
    assert "two-pointers" not in got["sql-deep"].concepts
    assert not {"political-theory", "elections", "pitting"} & set(got["placement"].concepts)


def test_a_sentence_subject_matches_a_domain_by_word_stem_and_an_explicit_one_wins(root):
    got = found(root)
    assert set(got["political-syllabus"].concepts) == {"political-theory", "elections"}
    make(
        root,
        "tracks/political-syllabus.md",
        title="Political mind master syllabus",
        subject="web3",
        date="2026-11-01",
    )
    assert found(root)["political-syllabus"].concepts == ["consensus"]


def test_the_junk_drawer_and_a_tie_give_no_subject_concepts(root):
    # "from" no longer pulls in the From chats drawer, nor does it expand through `learned`
    grade(root, "sql-left-join", days_ago=1)
    assert "sql-left-join" not in found(root)["political-syllabus"].concepts
    # two domains tie on one whole word each: no guess
    make(
        root,
        "tracks/political-syllabus.md",
        title="Political mind master syllabus",
        subject="politics and corrosion",
        date="2026-11-01",
    )
    assert found(root)["political-syllabus"].concepts == []


def test_the_coursework_exam_a_track_links_goes_to_that_tracks_path(root):
    make(
        root,
        "tracks/corrosion-notes.md",
        "Exam: [[end-sem]]\n",
        title="Corrosion notes",
        date="2026-12-02",
    )
    got = found(root)
    assert got["corrosion-notes"].tests == ["end-sem"]
    assert "coursework" not in got


def test_the_path_field_overrides_the_guess_and_equal_keys_are_phases_of_one_path(root):
    make(root, "tracks/chain-1.md", title="Learn blockchain", path="blockchain", date="2026-12-01")
    make(root, "tracks/chain-2.md", title="Smart contracts", path="blockchain", date="2026-12-10")
    make(
        root,
        "tracks/placement-phase-2-sprint.md",
        title="Placement phase 2 sprint",
        path="security-auditor",
        date="2026-11-20",
    )
    got = found(root)
    assert [p.id for p in got["blockchain"].phases] == ["chain-1", "chain-2"]
    assert [p.id for p in got["security-auditor"].phases] == ["placement-phase-2-sprint"]
    assert [p.id for p in got["placement"].phases] == ["placement-sprint-2026"]


def test_a_placement_title_or_link_files_a_track_under_placement_without_a_path_field(root):
    make(
        root,
        "tracks/acme-prep.md",
        "Round one: [[acme-oa]]\n",
        title="Acme drills",
        date="2026-12-05",
    )
    got = found(root)
    assert "acme-prep" in [p.id for p in got["placement"].phases]
    assert got["placement"].companies[0].plans == ["acme-prep"]


def test_study_while_a_phase_was_open_in_the_paths_domains_is_learned_along_the_way(root):
    grade(root, "stacks", days_ago=3)  # dsa concept no test or track names, studied in phase 2
    grade(root, "elections", days_ago=3)  # another domain: stays out of placement
    got = found(root)
    assert "stacks" in got["placement"].concepts
    assert "elections" not in got["placement"].concepts


def test_study_after_a_phase_ended_is_not_learned_along_the_way(root):
    make(
        root,
        "tracks/placement-phase-2-sprint.md",
        title="Placement phase 2 sprint",
        status="done",
        date="2026-11-20",
    )
    status_change(root, "placement-phase-2-sprint", days_ago=30)
    grade(root, "stacks", days_ago=3)
    assert "stacks" not in found(root)["placement"].concepts


def test_private_pages_and_hidden_concepts_never_enter_a_path(root):
    make(
        root,
        "tracks/secret-plan.md",
        "- [ ] [[secret-diary]] Diary\n",
        title="Secret plan",
        private="true",
        date="2026-12-01",
    )
    make(
        root,
        "assessments/private-oa.md",
        company="Hush",
        kind="oa",
        private="true",
        date="2026-12-24",
        tests='{"concept:joins": 1}',
    )
    make(root, "applications/hush.md", title="Hush", company="Hush", private="true")
    make(
        root,
        "tracks/diary.md",
        "- [ ] [[secret-diary]] Diary\n",
        title="Diary study",
        subject="hidden-d",
        date="2026-12-01",
    )
    got = found(root)
    assert "secret-plan" not in got and "Hush" not in {c.name for c in got["placement"].companies}
    assert all("secret-diary" not in p.concepts for p in got.values())
    assert "private-oa" not in got["placement"].tests


def test_a_path_is_active_while_any_phase_is_active_and_done_when_all_are_done(root):
    assert found(root)["placement"].status == "active"
    make(
        root,
        "tracks/placement-phase-2-sprint.md",
        title="Placement phase 2 sprint",
        status="done",
        date="2026-11-20",
    )
    (root / "applications/acme-sde.md").unlink()
    (root / "assessments/acme-oa.md").unlink()
    assert found(root)["placement"].status == "done"


def test_the_deadline_is_the_soonest_future_one_among_active_phases_and_pending_tests(root):
    placement = found(root)["placement"]
    assert placement.deadline == "2026-12-24"  # the OA, sooner than the sprint's 2027-01-01
    assert found(root)["political-syllabus"].deadline is None


def test_active_paths_come_first_then_the_most_recently_studied(root):
    make(
        root,
        "tracks/placement-phase-2-sprint.md",
        title="Placement phase 2 sprint",
        status="done",
        date="2026-11-20",
    )
    (root / "applications/acme-sde.md").unlink()
    (root / "assessments/acme-oa.md").unlink()
    grade(root, "elections", days_ago=1)
    order = list(found(root))
    assert order.index("political-syllabus") < order.index("placement")


def test_the_last_study_day_is_the_latest_grade_or_touch_on_a_path_concept_or_track(root):
    grade(root, "elections", days_ago=5)
    grade(root, "political-theory", days_ago=2)
    assert (
        found(root)["political-syllabus"].last_day == (NOW - timedelta(days=2)).date().isoformat()
    )


def test_building_paths_writes_nothing_to_the_vault(root):
    grade(root, "stacks", days_ago=3)
    before = snapshot(root)
    found(root)
    rows(root)
    assert snapshot(root) == before


def test_dashboard_rows_carry_the_contract(root):
    grade(root, "two-pointers", days_ago=1)
    status_change(root, "placement-sprint-2026", days_ago=10)
    p = rows(root)["placement"]
    assert (p["kind"], p["title"], p["status"]) == ("placement", "Placement prep", "active")
    assert (p["deadline"], p["days_left"]) == ("2026-12-24", 3)
    assert p["phases"][0]["ended"] and p["phases"][1]["ended"] is None
    assert p["current"] == {"phase": "placement-phase-2-sprint", "section": None, "step": None}
    assert sum(p["counts"].values()) == len(p["concepts"])
    assert p["counts"]["learning"] + p["counts"]["unverified"] >= 1
    assert [t["id"] for t in p["tests"]] == ["globex-interview", "acme-oa"]
    assert p["tests"][1]["readiness"].keys() >= {"solid", "total", "share"}
    acme = next(c for c in p["companies"] if c["company"] == "Acme")
    assert acme["applications"] == [
        {"id": "acme-sde", "title": "Acme SDE", "stage": "oa", "stage_word": "OA", "why": None}
    ]
    assert acme["tests"] == ["acme-oa"] and acme["closed"] is False
    assert len(p["week"]) == 7 and p["week"][-2] == {
        "day": (NOW - timedelta(days=1)).date().isoformat(),
        "answers": 1,
        "minutes": 2,  # one lone event
    }
    assert p["last_day"] == (NOW - timedelta(days=1)).date().isoformat()
    assert (p["streak"], p["minutes_week"]) == (1, 2)  # yesterday only: the streak runs through it


def test_company_rows_carry_rounds_asked_topics_and_the_last_note(root):
    acme, globex = (
        next(c for c in rows(root)["placement"]["companies"] if c["company"] == n)
        for n in ("Acme", "Globex")
    )
    (r,) = acme["rounds"]
    assert (r["id"], r["kind"], r["date"], r["status"], r["note"]) == (
        "acme-oa",
        "oa",
        "2026-12-24",
        "upcoming",
        None,
    )
    assert acme["asked"] == [] and acme["last_note"] is None  # nothing taken yet
    (r,) = globex["rounds"]
    assert (r["status"], r["outcome"]) == ("result", "fail")
    assert globex["asked"] == ["indexes", "joins"]
    assert globex["last_note"] == "Asked joins vs indexes"  # links and tags stripped


def test_dashboard_rows_strip_note_text(root):
    make(
        root,
        "tracks/political-syllabus.md",
        title="Political [mind](http://x.test) <b>master</b>",
        summary="Lessons [here](http://x.test) <i>now</i>.",
        subject="politics",
        date="2026-11-01",
    )
    p = rows(root)["political-syllabus"]
    assert p["title"] == "Political mind master"
    assert p["summary"] == "Lessons here now."


def test_no_tracks_applications_or_tests_means_no_paths(tmp_path):
    r = tmp_path / "empty"
    (r / "events").mkdir(parents=True)
    (r / "catalog.yaml").write_text(catalog_yaml(), encoding="utf-8")
    assert dashboard.build_data(Vault(r), now=NOW)["paths"] == []


def test_plans_leave_out_a_finished_plan_unless_asked_and_read_a_subject_list(root):
    make(
        root,
        "tracks/multi.md",
        title="Two subjects",
        subject='["nonsense", "sql", "web3"]',
        date="2026-12-01",
    )
    vault, catalog = Vault(root), Catalog.load(Vault(root))
    ids = lambda **kw: {p["id"] for p in planner.plans(vault, catalog, set(), {}, **kw)}  # noqa: E731
    assert "placement-sprint-2026" not in ids()
    assert "placement-sprint-2026" in ids(include_ended=True)
    by_id = {p["id"]: p for p in planner.plans(vault, catalog, set(), {})}
    assert by_id["multi"]["subject"] == "sql"  # the first name the catalog knows
    assert found(root)["multi"].concepts == ["consensus", "indexes", "joins"]


def test_a_path_with_no_phase_and_no_concept_is_not_finished(root):
    make(root, "assessments/end-sem.md", title="End semester", date="2026-12-30", outcome="pass")
    coursework = found(root)["coursework"]
    assert coursework.concepts == [] and coursework.status == "active"


def test_a_finished_phase_is_listed_before_a_going_one_even_when_the_going_one_began_first(root):
    make(
        root,
        "tracks/placement-phase-2-sprint.md",
        "## Steps\n",
        title="Placement phase 2 sprint",
        status="active",
        date="2026-09-01",
    )
    assert [p.id for p in found(root)["placement"].phases] == [
        "placement-sprint-2026",
        "placement-phase-2-sprint",
    ]


def touch(root, page_id, days_ago):
    EventLog(Vault(root)).append(
        session="cli",
        kind="log",
        source="tutor",
        now=NOW - timedelta(days=days_ago),
        fields={"payload": {"kind": "touch", "ids": [page_id]}},
    )


def test_a_company_written_four_ways_is_one_and_an_unrecorded_one_goes_last(root):
    make(root, "applications/yamaha.md", title="Yamaha Motor", company="Yamaha Motor", status="oa")
    make(root, "applications/yamaha-2.md", title="Y2", company="Yamaha Motor Co., Ltd.")
    make(root, "applications/zamp.md", title="Zamp", company="Zamp (zamp.ai)")
    make(root, "applications/denso.md", title="Denso", company="DENSO CORPORATION")
    make(root, "applications/who.md", title="Who", company="unknown")
    names = [c.name for c in found(root)["placement"].companies]
    assert names == ["Acme", "DENSO", "Yamaha Motor", "Zamp", "Globex", ""]  # open, closed, none
    yamaha = next(c for c in found(root)["placement"].companies if c.name == "Yamaha Motor")
    assert len(yamaha.applications) == 2
    assert rows(root)["placement"]["companies"][-1]["company"] == ""


def test_a_company_shows_one_stage_the_furthest_its_rounds_prove(root):
    make(root, "applications/db.md", title="Deutsche Bank", company="Deutsche Bank")
    make(root, "assessments/db-oa.md", company="Deutsche Bank", kind="oa", outcome="pass")
    make(root, "assessments/db-hr.md", company="Deutsche Bank", kind="mock", date="2026-12-30")
    stage = {c["company"]: c["stage"] for c in rows(root)["placement"]["companies"]}
    assert stage["Deutsche Bank"] == "oa"  # not "not applied"
    assert stage["Acme"] == "oa" and stage["Globex"] == "rejected"
    assert planner.placement.furthest_stage([None], []) is None
    assert planner.placement.furthest_stage(["applied"], ["interview"]) == "interview"
    assert planner.placement.furthest_stage(["offer", "rejected"], []) == "offer"
    assert planner.placement.furthest_stage(["rejected", "interview"], []) == "interview"
    assert planner.placement.furthest_stage([], [], has_rounds=True) == "applied"


def test_a_note_loses_its_list_marker_and_is_cut_at_a_word(root):
    long = "- " + "word " * 40
    make(root, "assessments/globex-interview.md", f"## Notes\n{long}\n", company="Globex")
    note_ = next(c for c in rows(root)["placement"]["companies"] if c["company"] == "Globex")[
        "last_note"
    ]
    assert not note_.startswith("-") and note_.endswith("word…") and len(note_) <= 112


def test_a_done_track_with_no_end_day_ends_on_its_last_touch(root):
    touch(root, "placement-sprint-2026", days_ago=10)
    first = found(root)["placement"].phases[0]
    assert first.ended == (NOW - timedelta(days=10)).date().isoformat()
