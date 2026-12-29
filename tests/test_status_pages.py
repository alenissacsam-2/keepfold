"""The Status page's "Pages by kind": the pages on disk per kind, counted from the folders (never
read), private pages included as the Notes count includes them, the browse site pages and the
private browsing left out, and kinds with no pages not listed."""

import pytest
from _app_helpers import app as app
from _app_helpers import call as call
from _app_helpers import vault as vault

from keepfold.app import status
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def _page(root, rel, text="---\nkind: x\n---\nbody\n"):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


@pytest.fixture
def empty(tmp_path):
    """A vault folder with nothing in it (the shipped fixture vault has pages of many kinds)."""
    (tmp_path / "empty").mkdir()
    return tmp_path / "empty"


def _fixture_pages(root):
    _page(root, "notes/n1.md")
    _page(root, "notes/n2.md")
    _page(root, "notes/private1.md", "---\nkind: note\nprivate: true\n---\nsecret\n")
    _page(root, "decisions/d1.md")
    for i in range(3):
        _page(root, f"resources/r{i}.md")
    _page(root, "browse/2026-01-02.md")  # a generated day page: counted
    _page(root, "browse/sites/news/s1.md")  # a site page: left out
    _page(root, "browse/sites/news/deep/s2.md")  # left out however deep it sits
    _page(root, "browse/private/p1.md")  # private browsing: never entered
    (root / "areas").mkdir(exist_ok=True)  # a kind folder with no pages: left out


EXPECTED = {"note": 3, "decision": 1, "resource": 3, "browse": 1}


def test_counts_match_the_folders(empty):
    _fixture_pages(empty)
    assert status.pages_by_kind(Vault(empty)) == EXPECTED


def test_kinds_with_no_pages_are_left_out(empty):
    _fixture_pages(empty)
    got = status.pages_by_kind(Vault(empty))
    assert "area" not in got and all(n > 0 for n in got.values())


def test_an_empty_vault_has_no_kinds(empty):
    assert status.pages_by_kind(Vault(empty)) == {}


def test_status_route_returns_the_counts(app, vault):
    _fixture_pages(vault)
    js = call(app, "GET", "/api/status")[1]
    assert js["pages"] == status.pages_by_kind(Vault(vault))
    assert js["pages"]["resource"] >= 3
