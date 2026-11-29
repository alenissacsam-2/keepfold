"""Status's "Sync" and "Unreadable files" rows (D15 §3.3): faked service, placeholder count and
unreadable files; none on a clean vault; counts only, never a file name."""

import pytest
from test_app import app as app  # noqa: F401 (fixture)
from test_app import fakes as fakes  # noqa: F401 (fixture)
from test_app import vault as vault  # noqa: F401 (fixture)

from keepfold import sync_copies
from keepfold.app import status

pytestmark = pytest.mark.usefixtures("home")
CANARY = "canary-zq81-secret"


def _rows(vault):
    status.forget()
    return {r["id"]: r for r in status.rows(vault) if r["id"] in ("sync", "unreadable")}


def test_clean_vault_has_neither_row(vault, monkeypatch):
    monkeypatch.setattr(sync_copies, "sync_service", lambda root: None)
    assert _rows(vault) == {}


def test_service_named(vault, monkeypatch):
    monkeypatch.setattr(sync_copies, "sync_service", lambda root: "OneDrive")
    monkeypatch.setattr(sync_copies, "offline", lambda root: None)
    r = _rows(vault)["sync"]
    assert (r["label"], r["state"], r["value"]) == ("Sync", "warn", "OneDrive")
    assert r["detail"] == ("Your notes folder is in OneDrive. Keepfold works best outside "
                           "synced folders.")


def test_placeholders_give_the_keep_on_device_step(vault, monkeypatch):
    monkeypatch.setattr(sync_copies, "sync_service", lambda root: "OneDrive")
    monkeypatch.setattr(sync_copies, "offline", lambda root: 3)
    r = _rows(vault)["sync"]
    assert r["value"] == "OneDrive, 3 online-only files"
    assert "Always keep on this device" in r["detail"]
    monkeypatch.setattr(sync_copies, "offline", lambda root: 1)
    assert _rows(vault)["sync"]["value"] == "OneDrive, 1 online-only file"


def test_unreadable_files_counted_without_names(vault, monkeypatch):
    monkeypatch.setattr(sync_copies, "sync_service", lambda root: None)
    (vault / "concepts").mkdir(exist_ok=True)
    (vault / "concepts" / f"{CANARY}.md").write_bytes(b"\xff\xfe\x00bad \xc3(")
    (vault / "concepts" / "fine.md").write_text("ok", encoding="utf-8")
    (vault / "events").mkdir(exist_ok=True)
    (vault / "events" / f"{CANARY}.jsonl").write_bytes(b"\x80\x81")
    r = _rows(vault)["unreadable"]
    assert (r["label"], r["value"], r["count"]) == ("Unreadable files", "2", 2)
    assert CANARY not in repr(r) and CANARY not in repr(_rows(vault))


def test_placeholder_counts_as_unreadable_without_opening(vault, monkeypatch):
    f = vault / "concepts" / f"{CANARY}.md"
    f.parent.mkdir(exist_ok=True)
    f.write_text("fine", encoding="utf-8")
    monkeypatch.setattr(sync_copies, "can_check_attributes", lambda: True)
    monkeypatch.setattr(sync_copies, "attributes", lambda e: sync_copies.OFFLINE_ATTRS)
    monkeypatch.setattr("builtins.open", lambda *a, **k: pytest.fail("a placeholder was opened"))
    assert sync_copies.unreadable(vault) >= 1
