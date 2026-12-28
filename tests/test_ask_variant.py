"""keepfold_ask `variant_of`: a probe is an ask that names the item it transforms (L30)."""

import pytest
from conftest import events, run

from keepfold.levels.items import _with_ask_fields

pytestmark = pytest.mark.usefixtures("home")

Q = {"item_type": "application", "question": "q"}


def asks(root, body):
    run(root, body)
    return [e for e in events(root) if e["kind"] == "ask"]


def test_a_valid_variant_of_reaches_the_event_and_the_fold(root):
    async def body(call):
        first = await call("keepfold_ask", {"concept": "two-pointers", **Q})
        await call(
            "keepfold_grade",
            {"item_id": first["item_id"], "learner_answer": "x", "verdict": "correct"},
        )
        probe = await call(
            "keepfold_ask", {"concept": "two-pointers", **Q, "variant_of": first["item_id"]}
        )
        await call(
            "keepfold_grade",
            {"item_id": probe["item_id"], "learner_answer": "x", "verdict": "wrong"},
        )

    evs = asks(root, body)
    assert evs[1]["variant_of"] == evs[0]["id"] and "variant_of" not in evs[0]
    grade = [e for e in events(root) if e["kind"] == "grade"][1]
    # the fold merges the ask's fields into its grade, so the grade reads as a probe
    assert _with_ask_fields(grade, evs[1])["variant_of"] == evs[0]["id"]


@pytest.mark.parametrize("which", ["nope", "other-concept"])
def test_a_bad_variant_of_is_refused(root, which):
    out = {}

    async def body(call):
        other = await call("keepfold_ask", {"concept": "arrays-basics", **Q})
        bad = other["item_id"] if which == "other-concept" else "01NOSUCHITEM"
        out["r"] = await call("keepfold_ask", {"concept": "two-pointers", **Q, "variant_of": bad})

    evs = asks(root, body)
    assert out["r"]["error"] == "invalid_argument" and "variant_of" in out["r"]["message"]
    assert [e["object"] for e in evs] == ["concept:arrays-basics"]  # nothing written
