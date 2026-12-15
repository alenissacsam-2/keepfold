"""B5 T1: `keepfold correct` finds every place one wrong claim lives and proposes one fix per
place; it never writes a page. Only about-me lines can wait in the Review, so only those are
proposed; the other places are listed with their new line to type in by hand."""

import json
from collections import Counter

import pytest
from conftest import note
from typer.testing import CliRunner

from keepfold import correct, review
from keepfold.cli import app
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
WRONG, RIGHT = "Lives in Pune", "Lives in Mumbai"
TODAY = "2026-12-14"


@pytest.fixture
def vault(root):
    note(
        root,
        "notes/home-base.md",
        "title: Home base\nkind: note\n",
        "# Home base\n\nLives in Pune near the station.\n\n"
        "Doesn't live in Pune on weekdays.\n\nUsed to live in Pune before 2024.\n\n"
        "Likes Pune food and lives near the lake.\n\nMoved from Mumbai to Pune.\n",
    )
    note(
        root,
        "notes/private-diary.md",
        "title: Diary\nkind: note\nprivate: true\n",
        "# Diary\n\nLives in Pune, tell nobody.\n",
    )
    note(
        root,
        "me/profile.md",
        'id: "profile"\ntitle: "Profile"\n',
        "# Profile\n\n## Brief\n- Test learner, synthetic.\n\n## Where\n"
        "- Lives in Pune ^c-abcde\n- Lives in Punjab ^c-abcdf\n\n## Past\n"
        "- Lives in Pune (until 2020-01-01) ^c-abcdg\n",
    )
    note(
        root,
        "me/goals.md",
        'id: "goals"\ntitle: "Goals"\n',
        "# Goals\n\n## Now\n- Lives in Pune until the GATE exam ^c-abcdh\n",
    )
    note(
        root,
        "notes/commute-lesson.md",
        "title: Commute\nkind: note\ntags: [playbook]\n",
        "# Commute\n\n## Cue\nWhen planning a commute.\n\n## Steps\n"
        "- Plan by bus: the learner Lives in Pune.\n\n## Evidence\n"
        '- Said in chat: "Lives in Pune".\n\n## Confidence\n',
    )
    note(
        root,
        "notes/transit-lesson.md",
        "title: Transit\nkind: note\ntags: [playbook]\n",
        "# Transit\n\n## Cue\nWhen planning travel.\n\n## Steps\n- Prefer trains.\n\n"
        "## Evidence\n- [[home-base]]\n\n## Confidence\n",
    )
    note(
        root,
        "tracks/study-plan.md",
        "title: Study plan\nkind: track\n",
        "# Study plan\n\n## Day 1\n- [ ] Find a library, since he Lives in Pune\n",
    )
    return Vault(root)


def files(root):
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.relative_to(root).parts
    }


PAGE_DIRS = ("notes/", "me/", "tracks/")


def pages_of(root):
    return {k: v for k, v in files(root).items() if k.startswith(PAGE_DIRS)}


def test_each_place_is_found_once_with_its_kind(vault):
    hits = correct.find(vault, WRONG, RIGHT)
    assert Counter(h["kind"] for h in hits) == {
        "page": 2,
        "me": 1,
        "goal": 1,
        "lesson-rule": 1,
        "lesson-evidence": 1,
        "track": 1,
        "depends": 1,
    }
    assert len({(h["page"], h["line"]) for h in hits}) == len(hits)
    by = {h["kind"]: h for h in hits if h["kind"] != "page"}
    assert by["me"]["page"] == "me/profile" and by["goal"]["page"] == "me/goals"
    assert by["me"]["new"] == "- Lives in Mumbai ^c-abcde"
    assert by["track"]["new"] == "- [ ] Find a library, since he Lives in Mumbai"
    assert by["depends"]["page"] == "transit-lesson" and by["depends"]["new"] is None
    assert "home-base" in by["depends"]["why"]
    assert all(h["why"] for h in hits)


def test_negated_past_and_near_miss_lines_are_no_hit(vault):
    lines = {h["line"] for h in correct.find(vault, WRONG, RIGHT)}
    for bad in (
        "Doesn't live in Pune on weekdays.",
        "Used to live in Pune before 2024.",
        "Likes Pune food and lives near the lake.",
        "Moved from Mumbai to Pune.",
        "Lives in Punjab",
        "Lives in Pune (until 2020-01-01)",
    ):
        assert not any(bad in ln for ln in lines), bad


def test_words_in_another_order_are_listed_without_a_new_line(vault, root):
    note(root, "notes/order.md", "title: Order\nkind: note\n", "# Order\n\nPune is where I live.\n")
    got = [h for h in correct.find(vault, WRONG, RIGHT) if h["page"] == "order"]
    assert len(got) == 1 and got[0]["new"] is None and got[0]["how"] == "words"


def test_no_right_lists_every_hit_without_a_new_line(vault):
    hits = correct.find(vault, WRONG, None)
    assert len(hits) == 8 and all(h["new"] is None for h in hits)


def test_find_changes_no_file(vault, root):
    before = files(root)
    correct.find(vault, WRONG, RIGHT)
    assert files(root) == before


def test_private_page_is_marked(vault):
    private = {h["page"]: h["private"] for h in correct.find(vault, WRONG, RIGHT)}
    assert private["private-diary"] is True and private["home-base"] is False


def test_the_cap_and_the_left_out_count(vault):
    hits = correct.find(vault, WRONG, RIGHT, limit=3)
    assert len(hits) == 3 and hits.left_out == 5
    assert correct.find(vault, WRONG, RIGHT).left_out == 0
    # the places come before the pages that only rest on them
    assert "depends" not in {h["kind"] for h in hits}


def test_propose_writes_review_lines_and_no_page(vault, root):
    hits = correct.find(vault, WRONG, RIGHT)
    pages = pages_of(root)
    assert correct.propose(vault, hits) == 2
    assert pages_of(root) == pages
    waiting = {(p["page"], p["section"]): p["text"] for p in review.pending(vault, TODAY)}
    assert waiting == {
        ("profile", "Where"): "Lives in Mumbai",
        ("goals", "Now"): "Lives in Mumbai until the GATE exam",
    }
    assert correct.propose(vault, hits) == 0  # the same lines are not sent twice
    assert len(review.pending(vault, TODAY)) == 2


def test_cli_lists_by_default_and_names_the_counts(vault, root):
    before = files(root)
    out = CliRunner().invoke(app, ["correct", WRONG, "--to", RIGHT, "--vault", str(root)])
    assert out.exit_code == 0, out.output
    assert "2 proposals ready; run with --propose to send them to Review" in out.output
    assert "(private)" in out.output and "stale, ask" in out.output
    assert files(root) == before


def test_cli_propose_says_how_many_and_where(vault, root):
    pages = pages_of(root)
    out = CliRunner().invoke(
        app, ["correct", WRONG, "--to", RIGHT, "--propose", "--vault", str(root)]
    )
    assert out.exit_code == 0, out.output
    assert "2 proposals sent to Review" in out.output and "Approve" in out.output
    assert pages_of(root) == pages


def test_cli_json_and_limit(vault, root):
    out = CliRunner().invoke(
        app, ["correct", WRONG, "--to", RIGHT, "--json", "--limit", "3", "--vault", str(root)]
    )
    data = json.loads(out.output)
    assert len(data["hits"]) == 3 and data["left_out"] == 5 and data["ready"] == 2
    out = CliRunner().invoke(app, ["correct", WRONG, "--vault", str(root), "--limit", "3"])
    assert "5 left out" in out.output and "0 proposals ready" in out.output


def test_cli_without_a_match_says_so(vault, root):
    out = CliRunner().invoke(app, ["correct", "Plays the oboe", "--vault", str(root)])
    assert out.exit_code == 0 and "Nothing found" in out.output
