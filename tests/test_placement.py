"""W1, the placement pipeline (PLAN-1.0 §9): eligibility rules on an application, checked
against me/profile; an `error_type` on each assessment result; offer stages on an application,
shown in Today.md, the start card and the dashboard with an ask for a missing next stage."""

from datetime import UTC, datetime

import pytest
from conftest import events, note, run

from keepfold import dashboard, planner, render
from keepfold.mcp_server import build_server
from keepfold.vault import Vault, VaultError

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
ME = {"cgpa": 8.2, "branch": "B.Tech CSE", "backlogs": 0}


def profile(root, *lines, past=()):
    note(
        root,
        "me/profile.md",
        'id: "profile"\ntitle: "Profile"\n',
        "# Profile\n\n## Brief\n"
        + "".join(f"- {x}\n" for x in lines)
        + "\n## Past\n"
        + "".join(f"- {x}\n" for x in past),
    )


def app(root, id, front=""):
    note(
        root,
        f"applications/{id}.md",
        f'id: "{id}"\ncompany: "Beta"\n{front}',
        f"# {id}\n\n## Notes",
    )


def test_rules_are_checked_and_normalized():
    out = planner.check_rules(
        {"min_cgpa": "7.5", "max_backlogs": "0", "branches": "CSE, IT ", "role": "SDE"}
    )
    assert out == {"min_cgpa": 7.5, "max_backlogs": 0, "branches": ["CSE", "IT"], "role": "SDE"}
    assert planner.check_rules({"branches": ["ECE"]})["branches"] == ["ECE"]
    for bad in (
        {"min_cgpa": "high"},
        {"min_cgpa": 101},
        {"min_cgpa": True},
        {"max_backlogs": 1.5},
        {"max_backlogs": -1},
        {"branches": []},
        {"branches": ["CSE", 3]},
        {"branches": "x" * 61},
    ):
        with pytest.raises(VaultError) as e:
            planner.check_rules(bad)
        assert e.value.code == "invalid_argument"


def test_the_students_figures_come_from_live_profile_lines(root):
    profile(
        root,
        "Final-year student.",
        "My CGPA after semester 6 is 8.1/10.",
        "Branch: Computer Science and Engineering",
        "No active backlogs.",
        past=["CGPA: 6.0", "Branch: ME"],
    )
    assert planner.student(Vault(root)) == {
        "cgpa": 8.1,
        "branch": "Computer Science and Engineering",
        "backlogs": 0,
    }
    profile(root, "GPA 9", "Backlogs: 2")
    assert planner.student(Vault(root)) == {"cgpa": 9.0, "branch": None, "backlogs": 2}
    profile(root, "Likes graphs.")
    assert planner.student(Vault(root)) == {"cgpa": None, "branch": None, "backlogs": None}


@pytest.mark.parametrize(
    ("rules", "verdict", "why"),
    [
        ({}, None, None),
        ({"min_cgpa": 7.5, "branches": ["CSE", "IT"], "max_backlogs": 0}, "eligible", ""),
        ({"branches": "Computer Science and Engineering"}, "eligible", ""),  # initials and inside
        ({"min_cgpa": 8.5}, "not eligible", "CGPA 8.2 is below 8.5"),
        ({"branches": ["ME", "ECE"]}, "not eligible", "branch B.Tech CSE is not one of ME, ECE"),
        ({"max_backlogs": 0, "min_cgpa": 9}, "not eligible", "CGPA 8.2 is below 9"),
    ],
)
def test_eligibility(rules, verdict, why):
    e = planner.eligibility(rules, ME)
    assert (e["verdict"], e["why"]) == (verdict, why) if verdict else e is None


def test_a_missing_figure_is_unknown_and_a_failed_rule_still_wins():
    me = {"cgpa": 7.0, "branch": None, "backlogs": None}
    assert planner.eligibility({"branches": ["CSE"], "max_backlogs": 0}, me) == {
        "verdict": "unknown",
        "why": "your profile does not give your branch and backlog count",
    }
    assert (
        planner.eligibility({"min_cgpa": 7.5, "branches": ["CSE"]}, me)["verdict"] == "not eligible"
    )
    assert (
        planner.eligibility({"max_backlogs": 1}, {**me, "backlogs": 2})["why"]
        == "2 backlogs, 1 allowed"
    )


def test_branch_names_match_by_words_initials_or_inside():
    assert planner._same_branch("CSE", "Computer Science and Engineering")
    assert planner._same_branch("IT", "Information Technology")
    assert planner._same_branch("ECE", "B.Tech ECE")
    assert planner._same_branch("B.Tech CSE", "Computer Science and Engineering")
    assert not planner._same_branch("Mechanical Engineering", "Electrical Engineering")
    assert not planner._same_branch("CSE", "Computer Science")  # CS is not CSE
    assert not planner._same_branch("ECE", "EEE")


def test_an_ai_app_saves_rules_and_hears_the_verdict(root):
    profile(root, "CGPA: 8.2", "Branch: CSE")

    async def body(call):
        out = await call(
            "keepfold_add",
            {
                "kind": "application",
                "title": "Beta SDE",
                "fields": {
                    "company": "Beta",
                    "role": "SDE",
                    "min_cgpa": 7.5,
                    "branches": ["CSE", "IT"],
                    "summary": "SDE role",
                },
            },
        )
        assert "Eligible: the profile meets every rule." in out["next"]
        out = await call(
            "keepfold_add",
            {
                "kind": "application",
                "title": "Gamma analyst",
                "fields": {"company": "Gamma", "max_backlogs": 0},
            },
        )
        assert (
            "Eligibility unknown: your profile does not give your backlog count." in out["next"]
            and "'Backlogs: 0'" in out["next"]
        )
        out = await call(
            "keepfold_add",
            {
                "kind": "application",
                "title": "Delta intern",
                "fields": {"company": "Delta", "min_cgpa": 9},
            },
        )
        assert "Not eligible: CGPA 8.2 is below 9. Tell the user." in out["next"]
        out = await call(
            "keepfold_add",
            {"kind": "application", "title": "Plain job", "fields": {"company": "Epsilon"}},
        )
        assert "ligib" not in out["next"]
        await call(
            "keepfold_patch",
            {"id": "gamma-analyst", "op": "set_field", "target": "branches", "text": "CSE , ECE"},
        )
        await call(
            "keepfold_patch",
            {"id": "gamma-analyst", "op": "set_field", "target": "max_backlogs", "text": "1"},
        )
        for stage in ("offer", "accepted", "joining_letter"):
            await call(
                "keepfold_patch",
                {"id": "beta-sde", "op": "set_field", "target": "status", "text": stage},
            )

    run(root, body)
    v = Vault(root)
    beta, gamma = v.read("application", "beta-sde"), v.read("application", "gamma-analyst")
    assert beta.fields["min_cgpa"] == 7.5 and list(beta.fields["branches"]) == ["CSE", "IT"]
    assert beta.fields["status"] == "joining_letter"
    assert gamma.fields["branches"] == "CSE, ECE" and gamma.fields["max_backlogs"] == 1


def test_bad_rules_and_a_bad_error_type_write_nothing(root):
    async def body(call):
        out = await call(
            "keepfold_add",
            {
                "kind": "application",
                "title": "Beta SDE",
                "fields": {"company": "Beta", "min_cgpa": "high"},
            },
        )
        assert out["error"] == "invalid_argument" and "min_cgpa must be a number" in out["message"]
        out = await call(
            "keepfold_patch",
            {"id": "acme-2026", "op": "set_field", "target": "max_backlogs", "text": "a few"},
        )
        assert "max_backlogs must be a whole number" in out["message"]
        for bad in ("bad luck", ["time"]):
            out = await call(
                "keepfold_log",
                {
                    "kind": "assessment_result",
                    "payload": {"assessment": "acme-oa-2026", "outcome": "fail", "error_type": bad},
                },
            )
            assert "error_type must be approach, time, edge_case or careless" in out["message"]

    run(root, body)
    assert not (root / "applications" / "beta-sde.md").exists()
    assert "max_backlogs" not in Vault(root).read("application", "acme-2026").fields
    assert not [e for e in events(root) if e["kind"] == "log"]


def test_an_oa_result_keeps_its_error_type_and_a_void_drops_it(root):
    async def body(call):
        await call(
            "keepfold_log",
            {
                "kind": "assessment_result",
                "payload": {"assessment": "acme-oa-2026", "outcome": "fail", "error_type": "time"},
            },
        )
        out = await call(
            "keepfold_log",
            {
                "kind": "assessment_result",
                "payload": {
                    "company": "Beta",
                    "assessment_kind": "oa",
                    "date": "2026-11-30",
                    "outcome": "pass",
                    "error_type": "edge_case",
                },
            },
        )
        assert out["display_line"].endswith(": pass (missed an edge case)")
        await call(
            "keepfold_log",
            {
                "kind": "assessment_result",
                "payload": {
                    "company": "Gamma",
                    "assessment_kind": "oa",
                    "date": "2026-12-01",
                    "outcome": "fail",
                    "error_type": "time",
                },
            },
        )

    run(root, body)
    evs = events(root)
    logged = [e for e in evs if e["kind"] == "log"]
    assert [e["payload"]["error_type"] for e in logged] == ["time", "edge_case", "time"]
    assert planner.oa_errors(evs) == [
        {"type": "time", "label": "ran out of time", "n": 2},
        {"type": "edge_case", "label": "missed an edge case", "n": 1},
    ]

    async def void(call):
        await call(
            "keepfold_log",
            {"kind": "void", "payload": {"event_id": logged[0]["id"], "reason": "wrong test"}},
        )

    run(root, void)
    assert [x["n"] for x in planner.oa_errors(events(root))] == [1, 1]


def test_the_pipeline_asks_for_a_missing_next_stage(root):
    """vault_mini's acme-2026 is applied with a pending OA: no ask until the OA has a result."""
    profile(root, "CGPA: 8.2", "Branch: CSE", "No backlogs")
    app(root, "beta-offer", 'status: "offer"\nmin_cgpa: 9\n')
    app(root, "gamma-yes", 'status: "accepted"\nbranches: ["CSE"]\n')
    app(root, "delta-rounds", 'status: "interview"\n')
    app(root, "done-job", 'status: "joining_letter"\n')
    app(root, "no-thanks", 'status: "rejected"\n')
    app(root, "secret-job", 'status: "offer"\nprivate: true\n')
    note(
        root,
        "assessments/delta-r1.md",
        'id: "delta-r1"\ncompany: "Delta"\nkind: "interview"\n'
        'date: "2026-11-01"\noutcome: "pass"\napplication: "[[delta-rounds]]"\n',
        "# r1",
    )
    note(
        root,
        "assessments/delta-r2.md",
        'id: "delta-r2"\ncompany: "Delta"\nkind: "interview"\n'
        'date: "2026-11-08"\noutcome: "pending"\napplication: "[[delta-rounds]]"\n',
        "# r2",
    )
    v = Vault(root)
    rows = planner.applications(v, "2026-12-05")
    assert [(r["id"], r["stage_word"], r["why"]) for r in rows] == [
        ("gamma-yes", "accepted", "no joining letter yet"),
        ("beta-offer", "offer", "no answer to the offer yet"),
        ("delta-rounds", "2 rounds", None),
        ("acme-2026", "applied", None),
    ]
    assert rows[1]["eligibility"] == {"verdict": "not eligible", "why": "CGPA 8.2 is below 9"}
    assert rows[0]["eligibility"]["verdict"] == "eligible" and rows[3]["eligibility"] is None

    v.set_field("assessment", "acme-oa-2026", "outcome", "pass")
    v.set_field("assessment", "delta-r2", "outcome", "fail")
    rows = {r["id"]: r for r in planner.applications(v)}
    assert rows["acme-2026"]["why"] == "Acme OA passed, stage not updated"
    assert rows["delta-rounds"]["why"] == "Delta interview failed, stage not updated"
    v.set_field("application", "acme-2026", "status", "interview")  # moved past the OA
    assert planner.applications(v)[-1]["why"] is None


def test_today_md_the_cards_and_the_dashboard_show_the_pipeline(root):
    profile(root, "CGPA: 8.2", "Branch: <b>CSE</b> x")
    note(
        root,
        "assessments/acme-oa-2026.md",
        'id: "acme-oa-2026"\nkind: "oa"\n'
        'company: "[Acme](http://evil.example) <i>"\noutcome: "fail"\ndate: "2026-11-20"\n'
        'application: "[[acme-2026]]"\n',
        "# Acme OA",
    )
    app(root, "beta-offer", 'status: "offer"\nbranches: ["IT"]\n')
    v = Vault(root)
    apps = planner.applications(v)
    md = render.today_md(today=[], assessments=[], as_of="2026-12-05", applications=apps)
    assert (
        "## Applications\n- [[beta-offer]] · offer · not eligible: branch CSE x is not one "
        "of IT\n- [[acme-2026]] · applied\n" in md
    )
    assert (
        "## Needs a next stage\n- [[beta-offer]] (no answer to the offer yet)\n"
        "- [[acme-2026]] (Acme OA failed, stage not updated)\n" in md
    )
    assert "evil" not in md and "<b>" not in md and "<i>" not in md
    card = render.start_card(
        mode="learn",
        today=[],
        assessments=[],
        open_mistakes=[],
        date="2026-12-05",
        applications=apps,
    )
    assert "**Applications:** [[beta-offer]] · offer · not eligible" in card
    assert "**Needs a next stage:** [[beta-offer]] (no answer to the offer yet)" in card
    home = render.home_card(domains=[], due=[], open_mistakes=0, next_stage=["beta-offer"])
    assert "1 application needs a next stage: [[beta-offer]]" in home
    assert "Applications" not in render.today_md(today=[], assessments=[], as_of="2026-12-05")

    d = dashboard.build_data(v, now=NOW)
    assert [a["id"] for a in d["applications"]] == ["beta-offer", "acme-2026"]
    assert d["applications"][0]["why"] == "no answer to the offer yet"
    assert d["applications"][1]["why"] == "Acme OA failed, stage not updated"
    assert "evil" not in str(d["applications"]) and "<" not in str(d["applications"])
    assert d["oa_errors"] == []


def test_the_start_card_follows_the_clients_scopes(root):
    profile(root, "CGPA: 8.2")
    app(root, "beta-offer", 'status: "offer"\nmin_cgpa: 7\n')
    core = build_server(Vault(root)).keepfold
    for scopes, want in (
        (None, "eligible"),
        (frozenset({"career"}), None),
        (frozenset({"learning", "coding"}), "none"),
    ):
        core._scopes = lambda s=scopes: s
        rows = core._applications("2026-12-05")
        if want == "none":
            assert rows == []
        else:
            r = next(r for r in rows if r["id"] == "beta-offer")
            assert (r["eligibility"] and r["eligibility"]["verdict"]) == want

    async def body(call):
        out = await call("keepfold_start", {"mode": "learn"})
        assert (
            "**Needs a next stage:** [[beta-offer]] (no answer to the offer yet)" in out["display"]
        )
        await call(
            "keepfold_patch",
            {"id": "beta-offer", "op": "set_field", "target": "status", "text": "accepted"},
        )
        await call("keepfold_end", {})
        home = await call("keepfold_start", {"mode": "home"})
        assert "1 application needs a next stage: [[beta-offer]]" in home["display"]

    run(root, body)
    assert "- [[beta-offer]] (no joining letter yet)" in (root / "Today.md").read_text(
        encoding="utf-8"
    )
