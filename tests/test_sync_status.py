"""Status's "Sync" and "Unreadable files" rows: faked service, placeholder count and
unreadable files; none on a clean vault; counts only, never a file name."""

import pytest
from test_app import app as app
from test_app import fakes as fakes
from test_app import vault as vault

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
    assert r["detail"] == (
        "Your notes folder is in OneDrive. Keepfold works best outside synced folders. "
        "Sync can break Keepfold's lock and safe writes, leave a second copy of a page two "
        "computers changed, and copy private pages to the cloud."
    )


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


def test_placeholder_is_not_unreadable_and_never_opened(vault, monkeypatch):
    f = vault / "concepts" / f"{CANARY}.md"
    f.parent.mkdir(exist_ok=True)
    f.write_text("fine", encoding="utf-8")
    monkeypatch.setattr(sync_copies, "can_check_attributes", lambda: True)
    monkeypatch.setattr(sync_copies, "attributes", lambda e: sync_copies.OFFLINE_ATTRS)
    monkeypatch.setattr("builtins.open", lambda *a, **k: pytest.fail("a placeholder was opened"))
    assert sync_copies.unreadable(vault) == 0


def test_second_probe_opens_nothing_and_a_change_is_reread(tmp_path, monkeypatch):
    d = tmp_path / "v"
    d.mkdir()
    for i in range(20):
        (d / f"p{i}.md").write_text("ok", encoding="utf-8")
    (d / "bad.md").write_bytes(b"\xff\xfe")
    opens = []
    real = open
    monkeypatch.setattr("builtins.open", lambda p, *a, **k: (opens.append(p), real(p, *a, **k))[1])
    assert sync_copies.unreadable(d) == 1 and len(opens) == 21
    opens.clear()
    assert sync_copies.unreadable(d) == 1 and opens == []
    (d / "bad.md").write_text("fixed now", encoding="utf-8")
    assert sync_copies.unreadable(d) == 0 and len(opens) == 1


@pytest.mark.perf  # timing: a busy CI runner can make the second probe slower; behaviour is above
def test_perf_note_two_probes_on_3000_files(tmp_path, capsys):
    import time

    for i in range(3000):
        (tmp_path / f"p{i}.md").write_text("x" * 200, encoding="utf-8")
    t = time.perf_counter()
    sync_copies.unreadable(tmp_path)
    t1 = time.perf_counter() - t
    t = time.perf_counter()
    sync_copies.unreadable(tmp_path)
    t2 = time.perf_counter() - t
    with capsys.disabled():
        print(f"\nunreadable(): first probe {t1:.3f} s, second {t2:.3f} s (3000 files)")
    assert t2 <= t1
