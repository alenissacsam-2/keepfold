"""The alias table: shorthand keys to pages, classes by exact keys only, the trie pass."""

import shutil
from pathlib import Path

import pytest
from conftest import note

from keepfold import alias_table
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
BODY = "A long enough body about how overlapping subproblems are cached so they are solved once. "


@pytest.fixture
def table(tmp_path):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    note(root, "notes/dyn.md", 'title: Dynamic programming\naliases: ["DP table"]\n', BODY + "one")
    note(root, "notes/knap.md", 'title: 0/1 knapsack\naliases: ["subset sum"]\n', BODY + "two")
    note(root, "notes/dukaan.md", "title: दुकान\n", BODY + "three")
    note(root, "notes/hub.md", "title: Dynamic hub\ntags: [topic]\naliases: [dp]\n", BODY + "four")
    note(
        root, "notes/twin.md", "title: Memoisation and caching\n", BODY + "one"
    )  # same body as dyn
    note(root, "notes/dull.md", "title: dull\n", "tiny")
    idx = Index(Vault(root), Catalog.load(Vault(root)), save=False)
    yield alias_table.table_of(idx), idx
    idx.close()


def test_initials_of_a_title_name_the_page(table):
    t, _ = table
    assert t.titles_for("dp knapsack quiz")[0] == "Dynamic programming"


def test_expanded_appends_the_titles_and_leaves_other_queries_alone(table):
    _, idx = table
    assert alias_table.expanded(idx, "dp knapsack quiz").startswith("dp knapsack quiz Dynamic")
    assert alias_table.expanded(idx, "unrelated words here") == "unrelated words here"


def test_an_alias_and_the_exact_title_both_reach_the_page(table):
    t, _ = table
    assert "0/1 knapsack" in t.titles_for("a subset sum drill")
    assert t.titles_for("a dp table drill") == ["Dynamic programming"]
    assert t.titles_for("dynamic programming please") == []  # the title is in the query already


def test_a_hub_never_enters_the_table(table):
    t, _ = table
    assert "Dynamic hub" not in t.title.values()
    assert "dynamic hub" not in t.keys


def test_identical_bodies_share_a_class_and_the_cheapest_member_is_served(table):
    t, _ = table
    assert t.find("dyn") == t.find("twin")
    assert t.titles_for("memoisation and caching") == ["Dynamic programming"]  # the shorter title


def test_a_short_body_joins_no_class(table):
    t, _ = table
    assert [i for i in t.parent if t.find(i) == t.find("dull")] == ["dull"]


def test_a_script_title_is_found_by_its_latin_reading(table):
    t, _ = table
    assert t.titles_for("dukaan kholna") == ["दुकान"]


def test_a_class_over_the_limit_is_not_served():
    t = alias_table.AliasTable()
    for n in range(alias_table.MAX_CLASS + 1):
        t.parent[f"x{n}"], t.title[f"x{n}"] = "x0", f"Title {n}"
    t._add_phrase("shared", "x0", union=False)
    assert t.titles_for("shared") == []


def test_the_trie_finds_the_longest_phrase_once(table):
    t, _ = table
    assert t.phrases_in("my dynamic programming and dp") == ["dynamic programming", "dp"]


def test_a_key_of_stopwords_names_nothing(table):
    t, _ = table
    t._add_phrase("for in", "dyn", union=False)
    assert t.titles_for("a loop for in python") == []
