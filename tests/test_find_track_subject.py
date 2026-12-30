"""keepfold_find(kind="track") finds a track by its `subject` field, not only its title."""

import pytest
from conftest import note

from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def test_a_track_is_found_by_its_subject(root):
    note(
        root,
        "tracks/dsa-exam-prep.md",
        "title: DSA exam prep\nkind: track\nsubject: Data structures\n",
        "# DSA exam prep\n",
    )
    out = Keepfold(Vault(root)).keepfold_find("data structures", kind="track")
    assert [h["id"] for h in out["hits"]] == ["dsa-exam-prep"]
