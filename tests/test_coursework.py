"""Coursework bookkeeping (planner.coursework): SGPA from credits and grades, attendance against
the 75% rule, internal marks as assessments of a course; the boundary checks of keepfold_add and
keepfold_patch; the dashboard's coursework row."""

import json

import pytest
from conftest import note, run
from test_paths import catalog_yaml, found, make, rows

from keepfold import planner
from keepfold.planner import coursework
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")


def mark(root, id, title, **front):
    """An assessment of operating-systems, its `course` written the way the tools write it."""
    lines = "".join(f"{k}: {json.dumps(v)}\n" for k, v in front.items()).replace('"true"', "true")
    note(
        root,
        f"assessments/{id}.md",
        f'id: "{id}"\ntitle: "{title}"\ncourse: "[[operating-systems]]"\n{lines}',
        f"# {title}",
    )


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    (r / "events").mkdir(parents=True)
    (r / "catalog.yaml").write_text(catalog_yaml(), encoding="utf-8")
    make(
        r,
        "tracks/operating-systems.md",
        title="Operating systems",
        path="coursework",
        credits=4,
        grade="A+",
        classes_held=40,
        classes_attended=34,
        date="2026-08-01",
    )
    make(
        r,
        "tracks/maths.md",
        title="Maths III",
        path="coursework",
        credits=3,
        grade=7.5,
        date="2026-08-02",
    )
    make(r, "tracks/seminar.md", title="Seminar", path="coursework", date="2026-08-03")
    # a private course and a private mark: counted nowhere
    note(
        r,
        "tracks/secret-course.md",
        'id: "secret-course"\ntitle: "Secret course"\npath: "coursework"\ncredits: 10\n'
        'grade: "O"\nprivate: true\n',
        "# Secret course\n\n## Steps\n",
    )
    mark(r, "os-mid", "OS mid-term", score="18/20", outcome="pass", date="2026-09-20")
    mark(r, "os-quiz", "OS quiz", score=7)
    mark(r, "os-viva", "OS viva")
    mark(r, "os-secret", "Secret", score="1/2", private="true")
    return r


# ---- attendance ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("held", "attended", "share", "can_miss", "need"),
    [
        (0, 0, None, 0, 0),  # no class yet: nothing to miss, nothing to catch up
        (40, 30, 0.75, 0, 0),  # exactly 75%: no spare class
        (40, 34, 0.85, 5, 0),  # above: 34 / 0.75 = 45.3, so 5 more can go
        (40, 36, 0.9, 8, 0),
        (40, 29, 0.725, 0, 4),  # below: four in a row give 33 / 44, which is 75%
        (40, 20, 0.5, 0, 40),
    ],
)
def test_attendance_against_the_75_percent_rule(held, attended, share, can_miss, need):
    got = coursework.attendance(held, attended)
    assert got == {
        "held": held,
        "attended": attended,
        "share": share,
        "can_miss": can_miss,
        "need": need,
    }


def test_the_classes_a_student_needs_really_restore_the_rule():
    for held, attended in [(40, 29), (40, 20), (13, 5), (7, 0)]:
        need = coursework.attendance(held, attended)["need"]
        assert (attended + need) / (held + need) >= coursework.ATTENDANCE_RULE
        assert need == 0 or (attended + need - 1) / (held + need - 1) < coursework.ATTENDANCE_RULE


def test_the_classes_a_student_can_miss_really_keep_the_rule():
    for held, attended in [(40, 34), (40, 30), (9, 9), (100, 91)]:
        miss = coursework.attendance(held, attended)["can_miss"]
        assert attended / (held + miss) >= coursework.ATTENDANCE_RULE
        assert attended / (held + miss + 1) < coursework.ATTENDANCE_RULE


@pytest.mark.parametrize("held, attended", [(None, 3), (10, None), (5, 6), ("x", 1), (-1, 0)])
def test_attendance_is_none_without_two_readable_counts(held, attended):
    assert coursework.attendance(held, attended) is None


# ---- the boundary checks -------------------------------------------------------------------


def test_course_fields_are_normalized():
    out = coursework.check_course(
        {"credits": "4", "grade": " a+ ", "classes_held": "40", "classes_attended": 38, "x": 1}
    )
    assert out == {
        "credits": 4.0,
        "grade": "A+",
        "classes_held": 40,
        "classes_attended": 38,
        "x": 1,
    }
    assert coursework.check_course({"grade": "8.5"})["grade"] == 8.5
    assert coursework.check_course({"grade": 10})["grade"] == 10


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        ({"credits": 31}, "credits must be a number from 0 to 30"),
        ({"credits": -1}, "credits must be a number"),
        ({"credits": "many"}, "credits must be a number"),
        ({"credits": True}, "credits must be a number"),
        ({"grade": "Z"}, "grade must be a letter"),
        ({"grade": 11}, "grade must be a letter"),
        ({"grade": "A++"}, "grade must be a letter"),
        ({"classes_held": 2.5}, "classes_held must be a whole number"),
        ({"classes_attended": -3}, "classes_attended must be a whole number"),
        ({"classes_held": 10, "classes_attended": 11}, "cannot be more than classes_held"),
    ],
)
def test_bad_course_fields_are_refused_with_a_clear_message(bad, message):
    with pytest.raises(VaultError, match=message):
        coursework.check_course(bad)


def test_one_field_on_its_own_is_held_to_the_stored_count():
    stored = {"classes_held": 10}
    assert coursework.check_course({"classes_attended": 10}, stored)["classes_attended"] == 10
    with pytest.raises(VaultError, match="cannot be more"):
        coursework.check_course({"classes_attended": 11}, stored)
    with pytest.raises(VaultError, match="cannot be more"):
        coursework.check_course({"classes_held": 5}, {"classes_attended": 6})


def test_keepfold_add_and_patch_check_the_course_fields(root):
    async def body(call):
        out = await call(
            "keepfold_add",
            {
                "kind": "track",
                "title": "Compilers",
                "fields": {"path": "coursework", "credits": "3", "grade": "b+"},
            },
        )
        assert out["id"] == "compilers"
        out = await call(
            "keepfold_add",
            {"kind": "track", "title": "Bad one", "fields": {"credits": 99}},
        )
        assert out["error"] == "invalid_argument" and "credits must be a number" in out["message"]
        for target, text, message in [
            ("grade", "Q", "grade must be a letter"),
            ("classes_held", "ten", "classes_held must be a whole number"),
            ("credits", "31", "credits must be a number"),
        ]:
            out = await call(
                "keepfold_patch",
                {"id": "compilers", "op": "set_field", "target": target, "text": text},
            )
            assert message in out["message"], out
        for target, text in [
            ("classes_held", "10"),
            ("classes_attended", "7"),
            ("grade", "8.5"),
            ("credits", "4"),
        ]:
            await call(
                "keepfold_patch",
                {"id": "compilers", "op": "set_field", "target": target, "text": text},
            )
        out = await call(
            "keepfold_patch",
            {"id": "compilers", "op": "set_field", "target": "classes_attended", "text": "11"},
        )
        assert "cannot be more" in out["message"]

    run(root, body)
    fields = Vault(root).read("track", "compilers").fields
    assert fields["grade"] == 8.5 and fields["credits"] == 4.0
    assert (fields["classes_held"], fields["classes_attended"]) == (10, 7)
    assert not (root / "tracks" / "bad-one.md").exists()


def test_an_assessment_links_its_course_on_add_and_on_patch(root):
    async def body(call):
        out = await call(
            "keepfold_add",
            {
                "kind": "assessment",
                "title": "Maths mid",
                "fields": {"course": "maths", "score": "9/10"},
            },
        )
        assert out["id"] == "maths-mid"
        out = await call(
            "keepfold_add",
            {"kind": "assessment", "title": "Lost mid", "fields": {"course": "no-such-course"}},
        )
        assert "course must name one existing track" in out["message"]
        await call(
            "keepfold_patch",
            {"id": "os-viva", "op": "set_field", "target": "course", "text": "[[maths]]"},
        )
        out = await call(
            "keepfold_patch",
            {"id": "os-viva", "op": "set_field", "target": "course", "text": "[[nope]]"},
        )
        assert "course must name one existing track" in out["message"]

    run(root, body)
    assert Vault(root).read("assessment", "maths-mid").fields["course"] == "[[maths]]"
    assert Vault(root).read("assessment", "os-viva").fields["course"] == "[[maths]]"
    assert not (root / "assessments" / "lost-mid.md").exists()


# ---- the fold ------------------------------------------------------------------------------


def test_the_path_folds_each_course_with_attendance_grade_and_marks(root):
    path = found(root)["coursework"]
    assert path.kind == "coursework"
    by_id = {c["id"]: c for c in path.courses}
    assert set(by_id) == {"operating-systems", "maths", "seminar"}  # the private one is not here
    os_ = by_id["operating-systems"]
    assert (os_["title"], os_["credits"], os_["grade"], os_["points"]) == (
        "Operating systems",
        4.0,
        "A+",
        9,
    )
    assert os_["attendance"] == {
        "held": 40,
        "attended": 34,
        "share": 0.85,
        "can_miss": 5,
        "need": 0,
    }
    # the viva has no score and the private mark is left out; a bare number has no maximum
    assert os_["marks"] == [
        {"id": "os-mid", "title": "OS mid-term", "score": 18.0, "max": 20.0, "share": 0.9},
        {"id": "os-quiz", "title": "OS quiz", "score": 7.0, "max": None, "share": None},
    ]
    assert by_id["maths"]["points"] == 7.5 and by_id["maths"]["attendance"] is None
    assert by_id["seminar"]["credits"] is None and by_id["seminar"]["marks"] == []


def test_sgpa_is_the_credit_weighted_mean_of_graded_courses_only(root):
    # (4 * 9 + 3 * 7.5) / 7: the seminar has no credits or grade, the private course is out
    assert found(root)["coursework"].sgpa == round((36 + 22.5) / 7, 2)


def test_sgpa_is_none_without_a_graded_course_and_the_scale_is_the_ten_point_one():
    assert coursework.sgpa([]) is None
    assert coursework.sgpa([{"credits": 3, "points": None}, {"credits": None, "points": 8}]) is None
    assert coursework.sgpa([{"credits": 0, "points": 8}]) is None
    assert coursework.GRADE_POINTS == {
        "O": 10,
        "A+": 9,
        "A": 8,
        "B+": 7,
        "B": 6,
        "C": 5,
        "P": 4,
        "F": 0,
    }
    assert coursework.sgpa([{"credits": 2, "points": 10}, {"credits": 2, "points": 0}]) == 5


def test_a_numeric_grade_is_used_as_is_and_a_hand_typed_bad_one_is_ignored(root):
    make(
        root,
        "tracks/odd.md",
        title="Odd",
        path="coursework",
        credits=2,
        grade="Z",
        date="2026-08-04",
    )
    odd = next(c for c in found(root)["coursework"].courses if c["id"] == "odd")
    assert odd["grade"] is None and odd["points"] is None


def test_a_private_course_counts_nowhere(root):
    path = found(root)["coursework"]
    assert "secret-course" not in {c["id"] for c in path.courses}
    assert [p.id for p in path.phases] == ["operating-systems", "maths", "seminar"]
    assert "os-secret" not in path.tests


def test_other_paths_have_no_courses(root):
    make(root, "tracks/chain.md", title="Learn blockchain", path="blockchain", date="2026-12-01")
    path = found(root)["blockchain"]
    assert path.courses == [] and path.sgpa is None


def test_the_fold_is_pure(root):
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    found(root)
    assert before == {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert planner.COURSE_FIELDS == coursework.COURSE_FIELDS


# ---- the dashboard row ---------------------------------------------------------------------


def test_the_dashboard_row_carries_courses_and_sgpa_with_plain_titles(root):
    make(
        root,
        "tracks/hostile.md",
        title="<img src=x onerror=alert(1)> Ethics",
        path="coursework",
        date="2026-08-05",
    )
    got = rows(root)["coursework"]
    assert got["sgpa"] == round((36 + 22.5) / 7, 2)
    course = next(c for c in got["courses"] if c["id"] == "operating-systems")
    assert set(course) == {"id", "title", "credits", "grade", "points", "attendance", "marks"}
    assert course["marks"][0] == {
        "id": "os-mid",
        "title": "OS mid-term",
        "score": 18.0,
        "max": 20.0,
        "share": 0.9,
    }
    hostile = next(c for c in got["courses"] if c["id"] == "hostile")
    assert "<" not in hostile["title"] and "Ethics" in hostile["title"]


def test_only_the_coursework_row_has_the_new_keys(root):
    make(root, "tracks/chain.md", title="Learn blockchain", path="blockchain", date="2026-12-01")
    by_id = rows(root)
    assert "courses" in by_id["coursework"] and "sgpa" in by_id["coursework"]
    assert not {"courses", "sgpa"} & set(by_id["blockchain"])
