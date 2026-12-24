"""A model's revise that flips a line's polarity counts as a full rewrite (the half-words guard)."""

import pytest
from test_write_guards import page, patch, put, serve

from keepfold.tools.patch import inferred

pytestmark = pytest.mark.usefixtures("home")


@pytest.mark.parametrize(
    ("old", "new", "share"),
    [
        ("I do not want glass panels", "I want glass panels", 1.0),  # drops a negation
        ("I want glass panels", "I do not want glass panels", 1.0),  # adds one
        ("I use Windows", "I use Windows 11", 0.0),  # same polarity, nothing dropped
    ],
)
def test_a_flipped_polarity_is_a_full_rewrite(old, new, share):
    assert inferred.dropped_share(old, new) == share


def test_both_negated_keeps_the_plain_share():
    share = inferred.dropped_share("I don't like dark mode", "I do not like dark mode")
    assert 0.0 < share < 1.0  # words dropped as before, no polarity jump


def test_the_patch_tool_refuses_an_unconfirmed_negation_drop_and_allows_a_small_edit(root):
    put(root, "goals", "# Goals\n\n## Now\n")

    async def body(call):
        first = await call("keepfold_patch", patch(target="Now", text="I do not want glass panels"))
        cid = first["claim"]
        await call("keepfold_context")  # serves the line: this chat may revise it in place
        flip = await call("keepfold_patch", patch("revise", target=cid, text="I want glass panels"))
        assert flip["error"] == "invalid_argument" and "drops half" in flip["message"], flip
        assert "I do not want glass panels" in page(root, "goals")
        ok = await call(
            "keepfold_patch", patch("revise", target=cid, text="I do not want glass panels now")
        )
        assert "error" not in ok, ok

    serve(root, body)
