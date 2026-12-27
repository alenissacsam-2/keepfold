"""The soft gate: a concept unlocked off a model-graded-only prerequisite is offered after one
checked answer on that prerequisite; the unlock itself never waits."""

import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from keepfold.catalog import Catalog
from keepfold.levels import ConceptState
from keepfold.planner import is_ready, today
from keepfold.vault import Vault

NOW = datetime(2026, 11, 15, 12, tzinfo=UTC)
CHECK = "Needs one checked answer"


@pytest.fixture
def v(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(Path(__file__).parent / "fixtures" / "vault_mini", root)
    (root / "assessments/acme-oa-2026.md").unlink()  # no exam clock
    return Vault(root)


def catalog(v, *concepts):
    c = Catalog.load(v)
    for title, requires in concepts:
        c.add("concept", title, parent="dsa.arrays", requires=requires)
    return Catalog.load(v)


def solid(cid, *, ai_only):
    return ConceptState(cid, "solid", pass_days=2, ai_only=ai_only)


def offer(v, cat, states):
    return [(i["kind"], i["id"], i["why"]) for i in today(v, cat, states, now=NOW, events=[])]


def test_an_ai_only_prerequisite_leads_the_unlocked_concepts_offer(v):
    cat = catalog(v, ("Succ", ["arrays-basics"]))
    states = {"arrays-basics": solid("arrays-basics", ai_only=True)}
    assert is_ready("not_started", cat.entries["succ"], states)  # unlocked as before
    items = offer(v, cat, states)
    new = items.index(("new", "succ", "Ready to learn"))
    assert items[new - 1] == ("refresh", "arrays-basics", CHECK)


def test_a_checked_prerequisite_gets_no_lead_line(v):
    cat = catalog(v, ("Succ", ["arrays-basics"]))
    items = offer(v, cat, {"arrays-basics": solid("arrays-basics", ai_only=False)})
    assert ("new", "succ", "Ready to learn") in items
    assert not [i for i in items if i[2] == CHECK]


def test_the_lead_line_goes_once_the_prerequisite_has_a_checked_pass(v):
    cat = catalog(v, ("Succ", ["arrays-basics"]))
    unchecked = {"arrays-basics": solid("arrays-basics", ai_only=True)}
    assert [i for i in offer(v, cat, unchecked) if i[2] == CHECK]
    checked = {"arrays-basics": solid("arrays-basics", ai_only=False)}
    assert not [i for i in offer(v, cat, checked) if i[2] == CHECK]


def test_two_ai_only_prerequisites_give_one_lead_line(v):
    cat = catalog(v, ("Succ", ["arrays-basics", "two-pointers"]), ("Other", ["two-pointers"]))
    states = {c: solid(c, ai_only=True) for c in ("arrays-basics", "two-pointers")}
    items = offer(v, cat, states)
    assert [i for i in items if i[2] == CHECK] == [("refresh", "arrays-basics", CHECK)]
    assert {("new", "succ", "Ready to learn"), ("new", "other", "Ready to learn")} <= set(items)


def test_a_key_checked_prerequisite_still_gets_the_lead_line(v):
    """Solid (key-checked): the AI app wrote the key, so one checked answer is still asked."""
    cat = catalog(v, ("Succ", ["arrays-basics"]))
    key_only = ConceptState("arrays-basics", "solid", pass_days=2, key_only=True)
    assert ("refresh", "arrays-basics", CHECK) in offer(v, cat, {"arrays-basics": key_only})
