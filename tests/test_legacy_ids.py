"""A page made before readable names has a t-<hex> id. Every find-or-create that derives an id from
a title (`catalog.existing_id`) finds it again: the same Hindi title never makes a second page
beside it. The old build is simulated by switching off the reading (`catalog._read_aloud`)."""

import pytest
from conftest import run

from keepfold.catalog import existing_id, inbox_key, legacy_slug, page_slug

pytestmark = pytest.mark.usefixtures("home")

TITLE = "गणित"
KINDS = {
    "note": {"kind": "note", "title": TITLE},
    "concept": {"kind": "concept", "title": TITLE, "parent": "dsa.arrays"},
    "mistake": {"kind": "mistake", "title": TITLE, "parent": "two-pointers"},
    "person": {"kind": "person", "title": TITLE, "fields": {"relation": "friend"}},
    "problem": {"kind": "problem", "title": TITLE},
}


def stems(root) -> set[str]:
    return {p.stem for p in root.rglob("*.md")}


def made_by_the_old_build(root, monkeypatch, args: dict) -> dict:
    out: dict = {}

    async def body(call):
        out.update(await call("keepfold_add", args))

    with monkeypatch.context() as old:
        old.setattr("keepfold.catalog._read_aloud", lambda title: "")
        run(root, body)
    return out


@pytest.mark.parametrize("kind", KINDS)
def test_the_same_hindi_title_finds_the_old_page_for_every_kind(root, monkeypatch, kind):
    first = made_by_the_old_build(root, monkeypatch, KINDS[kind])
    assert "error" not in first, first
    old = first["id"].rpartition("/")[2]
    assert old.endswith(legacy_slug(TITLE)) and old in stems(root)
    before = stems(root)

    again: dict = {}

    async def body(call):
        again.update(await call("keepfold_add", KINDS[kind]))

    run(root, body)
    assert stems(root) == before, f"a second page was made: {stems(root) - before}"
    assert again.get("error") in ("duplicate_suggested", "invalid_argument", "already_exists") or (
        again.get("id") == first["id"]
    ), again


def test_a_repeat_syllabus_call_appends_to_the_old_track(root, monkeypatch):
    track = {
        "kind": "track",
        "title": TITLE,
        "fields": {"subject": "Maths"},
        "syllabus": [{"unit": "Basics", "lessons": ["जोड़"]}],
    }
    first = made_by_the_old_build(root, monkeypatch, track)
    assert first["id"] == legacy_slug(TITLE), first
    again: dict = {}

    async def body(call):
        again.update(await call("keepfold_add", track))

    run(root, body)
    assert again["id"] == first["id"] and again["syllabus"]["appended"] is True, again
    assert page_slug(TITLE) not in stems(root)


def test_existing_id_prefers_the_old_id_only_when_it_is_the_one_that_exists():
    new, old = page_slug(TITLE), legacy_slug(TITLE)
    assert new != old
    assert existing_id(TITLE, {old}.__contains__) == old  # an old page, no new one
    assert existing_id(TITLE, {new}.__contains__) == new
    assert existing_id(TITLE, {new, old}.__contains__) == new  # both: the new one is the page
    assert existing_id(TITLE, set().__contains__) == new  # none: a new page, the readable id
    assert existing_id("Binary search", {"t-1"}.__contains__) == "binary-search"
    assert existing_id("线性代数", set().__contains__) == legacy_slug("线性代数")  # no reading


def test_an_inbox_line_keeps_its_id():
    assert inbox_key(TITLE) == legacy_slug(TITLE)  # an answer stored under it still finds it
    assert inbox_key("Binary search") == "binary-search"
