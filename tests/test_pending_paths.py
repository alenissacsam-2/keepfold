"""A pending concept (keepfold.pending) is on no learning path and in no dashboard state count
until it is taught; the fixtures are test_paths'."""

import pytest
from conftest import note
from test_paths import NOW, found, grade
from test_paths import root as root

from keepfold import dashboard
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def bare_page(root, concept):
    note(
        root,
        f"concepts/{concept}.md",
        f'id: "{concept}"\ntitle: "{concept}"\n',
        f"# {concept}\n\n## Notes\n",
    )


def test_a_pending_concept_is_on_no_path_until_it_is_taught(root):
    assert set(found(root)["political-syllabus"].concepts) == {"political-theory", "elections"}
    bare_page(root, "political-theory")
    assert found(root)["political-syllabus"].concepts == ["elections"]
    grade(root, "political-theory", days_ago=1)
    assert set(found(root)["political-syllabus"].concepts) == {"political-theory", "elections"}


def test_a_pending_concept_is_not_counted_as_not_started(root):
    def not_started():
        return dashboard.build_data(Vault(root), now=NOW)["counts"]["not_started"]

    before = not_started()
    bare_page(root, "galvanic-cell")
    assert not_started() == before - 1
