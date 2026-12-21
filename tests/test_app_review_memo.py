"""The Review, Tonight and Connect GETs are kept in memory while the vault is unchanged (a big
vault folds for seconds), and are fresh again after any write."""

import pytest
from conftest import note

from keepfold import review as review_mod
from keepfold.app import server

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def app(root):
    (root / ".keepfold").mkdir(exist_ok=True)
    (root / "me" / "preferences.md").write_bytes(b"# Preferences\n\n## Coding\n")
    return server.App(root)


def test_a_second_visit_reads_the_kept_view(app, monkeypatch):
    first = app.get["/api/review"]()
    monkeypatch.setattr(review_mod, "view", lambda *a, **k: pytest.fail("folded again"))
    assert app.get["/api/review"]() is first


def test_a_write_to_a_page_shows_at_the_next_visit(app, root):
    before = app.get["/api/review"]()
    assert before["pending"] == []
    note(root, "notes/new-page.md", "title: New\n", "# New\n\nx")
    assert app.get["/api/review"]() is not before  # the notes folder's listing moved


def test_a_post_clears_the_kept_view(app):
    first = app.get["/api/review"]()
    app.memo.clear()  # what the handler does before any POST
    assert app.get["/api/review"]() is not first


def test_tonight_carries_the_kept_review_and_still_hides_a_private_page(app, root):
    note(root, "notes/secret.md", "title: Secret garage\nprivate: true\n", "# Secret garage\n\nx")
    out = app.get["/api/tonight"]()
    assert out["review"] is app.get["/api/review"]()
    assert "Secret garage" not in repr(out)


def test_connect_keeps_its_packs_until_the_vault_changes(app, root):
    first = app.get["/api/connect"]()["packs"]
    assert app.get["/api/connect"]()["packs"] is first
    note(root, "notes/another.md", "title: Another\n", "# Another\n\nx")
    assert app.get["/api/connect"]()["packs"] is not first
