"""Where a new concept is filed (safety_net.Linker.area, keepfold.filing): the area its chat's
concepts share counts only when the new name is close to it, older matches weigh less, and a
name that clearly belongs to a domain goes to that domain's fullest area, not From chats.
vault_mini, a fake embedder, no model."""

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from test_safety_net import Embed, Runner, chat, go

from keepfold import filing, planner
from keepfold import safety_net as sn
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def apis(root):
    """An APIs domain (alias REST) with an HTTP area that holds one concept; returns its id."""
    cat = Catalog.load(Vault(root))
    cat.add("domain", "APIs", aliases=["REST"])
    area = cat.add("area", "HTTP and REST", "apis")
    cat.add("concept", "Status codes", area)
    return area


def parent_of(root, id):
    return Catalog.load(Vault(root)).entries[id].parent


def test_rest_api_design_lands_under_the_apis_area_not_from_chats(root, apis):
    chat(root, "c1", "How do I design a REST API?")
    out = go(root, Runner({"concepts": ["REST API design"]}), Embed())
    assert out["new_ids"] == ["rest-api-design"]
    assert parent_of(root, "rest-api-design") == apis


def test_a_matched_area_the_name_is_not_close_to_is_not_taken(root, apis):
    chat(root, "c1", "Two pointers first, then how to design a REST API")
    go(root, Runner({"concepts": ["REST API design"]}), Embed())
    assert parent_of(root, "rest-api-design") == apis  # not dsa.arrays, where two-pointers is


def test_a_name_with_no_close_area_and_no_domain_goes_to_from_chats_last(root):
    chat(root, "c1", "Two pointers first, then how a lighthouse lens works")
    go(root, Runner({"concepts": ["Lighthouse lens"]}), Embed())
    assert parent_of(root, "lighthouse-lens") == "from-chats.unsorted"


def linker(root, embed=None):
    v = Vault(root)
    cat = Catalog.load(v)
    return sn.Linker(v, cat, Index(v, cat, save=False), planner.hidden(v, cat), embed)


def test_close_by_words_or_by_the_centroid_of_the_areas_concept_pages(root):
    lk = linker(root, Embed())
    assert lk._close("Array rotation", "dsa.arrays")  # the word "array"
    assert not lk._close("Sliding window", "dsa.arrays")
    lk._vecs = ({}, (["two-pointers"], [np.array([1.0, 0, 0, 0], dtype=np.float32)]))
    assert lk._close("Sliding window", "dsa.arrays")  # same direction as the area's concepts
    assert not lk._close("Pasta kitchen", "dsa.arrays")


def test_an_older_match_weighs_less_by_half_per_three_hours(root):
    cat = Catalog.load(Vault(root))
    cat.add("area", "Trees", "dsa")
    cat.add("concept", "Binary tree", "dsa.trees")
    ids = ["two-pointers", "arrays-basics", "binary-tree"]
    assert filing.weighted_area(cat, set(), ids, {}) == "dsa.arrays"  # two against one
    far = {"two-pointers": 9.0, "arrays-basics": 9.0}  # 0.125 each: 0.25 against 1.0
    assert filing.weighted_area(cat, set(), ids, far) == "dsa.trees"
    assert filing.weighted_area(cat, {"dsa.trees"}, ["binary-tree"], {}) is None  # hidden area


def test_turn_hours_measures_from_the_turn_that_names_the_concept():
    t0 = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
    turns = ["two pointers please", "next, something else", "now the sliding window"]
    at = [t0, t0 + timedelta(hours=1), t0 + timedelta(hours=5)]
    names = {"two-pointers": ["Two pointers"], "unseen": ["Never said"]}
    assert filing.turn_hours(turns, at, "Sliding window", names) == {"two-pointers": 5.0}
    assert filing.turn_hours(turns, [], "Sliding window", names) == {}  # no turn times
    assert filing.turn_hours(turns, at, "Quantum", names) == {}  # the name is in no turn


def test_chat_pages_carry_each_turns_time(root):
    chat(root, "c1", "one", "two")
    page = sn.chat_of(Vault(root).read("resource", "c1"))
    assert len(page.at) == 2 and page.at[0] == page.start


@pytest.mark.parametrize(
    "raw,want",
    [
        ("tree-dp-height-from-children", "Tree Dp Height From Children"),
        ("binary_search", "Binary Search"),
        ("two-pointer", "two-pointer"),
        ("Binary search", "Binary search"),
        ("Tree-DP-height", "Tree-DP-height"),
    ],
)
def test_a_slug_shaped_name_becomes_title_case_words(raw, want):
    assert sn.clean_name(raw, None) == want


def test_a_slug_shaped_concept_is_created_with_a_words_title(root):
    chat(root, "c1", "grouped knapsack reachable sums, the tree-dp-height-from-children way")
    go(root, Runner({"concepts": ["tree-dp-height-from-children"]}), Embed())
    assert Catalog.load(Vault(root)).entries["tree-dp-height-from-children"].title == (
        "Tree Dp Height From Children"
    )
