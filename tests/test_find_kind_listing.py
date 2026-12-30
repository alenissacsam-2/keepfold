"""keepfold_find with a kind and no words lists that kind's pages (\"what tests do I have\")."""

import pytest
from conftest import note

from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def test_find_assessment_with_no_query_lists_them(root):
    note(
        root,
        "assessments/midterm.md",
        "title: DSA midterm\nkind: test\ndate: 2027-01-20\n",
        "# DSA midterm\n",
    )
    out = Keepfold(Vault(root)).keepfold_find(kind="assessment")
    assert "midterm" in [h["id"] for h in out["hits"]]
