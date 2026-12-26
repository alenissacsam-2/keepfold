"""B2-053: the Review card for a sync tool's conflict copies: one card with the count and the
first names (never a private page's), escaped; Settle merges what needs no choice and leaves
the rest; the view makes no card while no copy waits."""

import shutil

import pytest
from test_app import call

from keepfold import review, sync_copies
from keepfold.app import server
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def vault(root_committed):
    (root_committed / ".keepfold").mkdir(exist_ok=True)
    return root_committed


@pytest.fixture
def app(vault):
    return server.App(vault)


def _copy(root, rel, name):
    src = root / rel
    shutil.copy(src, src.with_name(name))
    return src.with_name(name)


def test_no_copy_no_card(app):
    view = app.review()
    assert view["sync_copies"] == []


def test_the_card_counts_and_names_the_first_copies_and_hides_private_ones(vault, app):
    for i in range(7):
        _copy(vault, "concepts/two-pointers.md", f"two-pointers ({i + 1}).md")
    _copy(vault, "concepts/secret-diary.md", "secret-diary (1).md")  # a private page's copy
    before = app.review()["more"]
    (card,) = app.review()["sync_copies"]
    assert card["n"] == 8 and card["private"] == 1 and card["more"] == 2
    assert len(card["rows"]) == review.sync_card.COPIES_SHOWN == 5
    assert all(r["original"] == "concepts/two-pointers.md" for r in card["rows"])
    assert "secret-diary" not in str(card)  # counted, never named
    assert app.review()["more"] == before  # a stable count: the card is one of `more`
    assert card["rows"][0]["copy"].startswith("concepts/two-pointers (")


def test_a_hostile_file_name_is_cleaned(vault):
    _copy(vault, "concepts/two-pointers.md", "two-pointers (1).md")
    odd = vault / "concepts" / "two-pointers.sync-conflict-20261124-101010-ABCDEF7.md"
    shutil.copy(vault / "concepts" / "two-pointers.md", odd)
    names = [r["copy"] for r in review.sync_cards(Vault(vault))[0]["rows"]]
    assert len(names) == 2 and not any("<" in n or "http" in n for n in names)


def test_settle_merges_an_equal_copy_and_the_card_goes(vault, app):
    cp = _copy(vault, "concepts/two-pointers.md", "two-pointers (1).md")
    assert app.review()["sync_copies"][0]["n"] == 1
    out = app.review_sync_copies({"answer": "settle"})
    assert out["ok"] is True and out["applied"] == 1 and out["left"] == 0
    assert not cp.exists() and sync_copies.find(vault) == []
    assert app.review()["sync_copies"] == []


def test_settle_leaves_a_copy_that_needs_a_choice(vault, app):
    cp = _copy(vault, "concepts/two-pointers.md", "two-pointers (1).md")
    cp.write_text(cp.read_text("utf-8").replace("two", "TWO", 1), encoding="utf-8")
    out = app.review_sync_copies({"answer": "settle"})
    assert out["applied"] == 0 and out["left"] == 1 and cp.exists()
    assert len(app.review()["sync_copies"]) == 1


def test_settle_refuses_any_other_answer(app):
    for body in ({}, {"answer": "delete"}, {"answer": ["settle"]}):
        with pytest.raises(ValueError):
            app.review_sync_copies(body)


def test_the_route_needs_the_key_and_answers_ok(vault):
    from _app_helpers import _serve

    srv, a = _serve(vault)
    try:
        _copy(vault, "concepts/two-pointers.md", "two-pointers (1).md")
        assert (
            call(a, "POST", "/api/review/sync-copies", {"answer": "settle"}, token=False)[0] == 401
        )
        status, js, _, _ = call(a, "POST", "/api/review/sync-copies", {"answer": "settle"})
        assert status == 200 and js["ok"] is True and js["applied"] == 1
    finally:
        srv.shutdown()
        srv.server_close()
