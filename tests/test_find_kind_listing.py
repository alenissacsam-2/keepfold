"""keepfold_find with a kind and no words lists that kind's pages ("what tests do I have"), with
the same `searched` block an empty find carries."""

import pytest
from conftest import note

from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def _tests(root):
    for slug, title in (("midterm", "DSA midterm"), ("final", "DSA final")):
        note(root, f"assessments/{slug}.md", f"title: {title}\nkind: test\n", f"# {title}\n")
    note(root, "assessments/secret.md", "title: Hidden test\nkind: test\nprivate: true\n", "# H\n")


def test_find_assessment_with_no_query_lists_them_and_says_what_it_searched(root):
    _tests(root)
    out = Keepfold(Vault(root)).keepfold_find(kind="assessment")
    ids = {h["id"] for h in out["hits"]}
    assert {"final", "midterm"} <= ids and "secret" not in ids  # never the private one
    s = out["searched"]
    assert s["pages"] == len(ids) and s["kinds"] == ["assessment"] and s["by"]
    assert "private pages" in s["excluded"]
    assert "Not found" not in out["next"]


def test_kind_listing_that_finds_none_still_says_not_found_in_n_pages(root):
    out = Keepfold(Vault(root)).keepfold_find(kind="project")
    assert out["hits"] == [] and out["searched"]["pages"] == 0
    assert "Not found in the 0 pages" in out["next"]
