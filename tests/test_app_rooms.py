"""The app's Room folders row: the vault facts say which layout, a dry run counts the move
(counts only), a job moves it, and Undo moves it back. Fixture vault only."""

import pytest
from test_app import app as app
from test_app import call, wait_job
from test_app import vault as vault

from keepfold import layout, vault_format
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture(autouse=True)
def _stamping(monkeypatch):
    monkeypatch.setattr(vault_format, "AUTO_STAMP", True)
    monkeypatch.setattr(vault_format, "READ_GAP_S", 0)
    monkeypatch.setattr(layout, "BACKOFF", 0)


def test_the_row_asks_first_then_moves_then_offers_undo(app, vault):
    assert call(app, "GET", "/api/vault")[1]["rooms"] == {"on": False}
    assert call(app, "POST", "/api/vault/rooms/plan", {}, token=False)[0] == 401
    call(app, "POST", "/api/vault/rooms/plan", {})
    plan = wait_job(app)["result"]
    assert plan["ok"] and plan["pages"] > 0 and plan["folders"] > 0
    assert set(plan) == {"ok", "folders", "pages", "links", "clashes", "mb", "free_mb"}
    assert (vault / "concepts").is_dir() and not (
        vault / "4-knowledge"
    ).exists()  # nothing moved yet
    assert call(app, "POST", "/api/vault/rooms/move", {})[0] == 400  # undo must be said

    assert call(app, "POST", "/api/vault/rooms/move", {"undo": False})[0] == 200
    out = wait_job(app)
    assert out["result"]["ok"] and not out["error"]
    assert (vault / "4-knowledge" / "concepts").is_dir() and not (vault / "concepts").exists()
    assert call(app, "GET", "/api/vault")[1]["rooms"] == {"on": True, "left": 0, "undo": True}

    call(app, "POST", "/api/vault/rooms/move", {"undo": True})
    assert not wait_job(app)["error"]
    assert (vault / "concepts").is_dir() and not list(vault.glob("4-knowledge/**/*.md"))
    assert call(app, "GET", "/api/vault")[1]["rooms"] == {"on": False}


def test_pages_left_in_old_folders_show_in_the_row(app, vault):
    layout.run(Vault(vault), apply=True)
    (vault / "concepts").mkdir()
    (vault / "concepts" / "late.md").write_bytes(b'---\ntitle: "Late"\nkind: "concept"\n---\nx\n')
    assert call(app, "GET", "/api/vault")[1]["rooms"]["left"] == 1
