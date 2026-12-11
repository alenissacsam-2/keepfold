"""G08: `keepfold app --safe`: no background thread, no brain, a vault that refuses every write
(`read_only`), a Status row, and backup and export that still work."""

import os
import threading
import zipfile

import pytest
from test_app import call, vault  # noqa: F401, F811  (the fixture, and the HTTP helper)

from keepfold import backup, vault_format
from keepfold.app import server, status
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def safe_app(vault, monkeypatch):  # noqa: F811
    # setenv records "unset" for teardown (delenv of an absent var records nothing), so the
    # "1" start() writes does not leak into the worker's later tests
    monkeypatch.setenv("KEEPFOLD_NO_BRAIN", "0")
    monkeypatch.setattr(vault_format, "SAFE", False)  # restored after the test
    srv, app, _ = server.start(vault, echo=lambda *x: None, safe=True)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    yield app
    server.finish(srv, app)
    srv.shutdown()


def _threads():
    return [t.name for t in threading.enumerate() if t.name.startswith("keepfold-app-")]


def test_safe_starts_no_background_thread(safe_app):
    assert _threads() == ["keepfold-app-watch"]  # only the idle watch, which never writes
    assert not hasattr(safe_app, "brain")
    assert os.environ["KEEPFOLD_NO_BRAIN"] == "1"


def test_normal_start_has_the_threads(vault, monkeypatch):  # noqa: F811
    monkeypatch.setattr(vault_format, "SAFE", False)
    srv, app, _ = server.start(vault, echo=lambda *x: None)
    try:
        assert {"keepfold-app-auto-import", "keepfold-app-updates"} <= set(_threads())
    finally:
        server.finish(srv, app)


def test_finish_ends_the_watch_of_an_app_never_served(vault, monkeypatch):  # noqa: F811
    """CI flake: after `start` with no serve_forever, `finish` left the watch thread waiting in
    srv.shutdown() for good, so a later safe-mode test on that worker saw two watch threads."""
    monkeypatch.setenv("KEEPFOLD_NO_BRAIN", "0")
    monkeypatch.setattr(vault_format, "SAFE", False)
    before = set(threading.enumerate())
    srv, app, _ = server.start(vault, echo=lambda *x: None, safe=True)
    [watch] = [t for t in threading.enumerate() if t not in before and t.name.endswith("-watch")]
    server.finish(srv, app)
    watch.join(5)
    assert not watch.is_alive()


def test_writes_refuse_read_only(safe_app, vault):  # noqa: F811
    with pytest.raises(VaultError) as e, Vault(vault).lock():
        pass
    assert e.value.code == "read_only" and str(e.value) == vault_format.SAFE_TEXT
    assert vault_format.writable(vault) is False
    assert safe_app.read_only() == vault_format.SAFE_TEXT


def test_write_route_refuses(safe_app):
    code, js, raw, _ = call(safe_app, "POST", "/api/capture", {"text": "//fact: I like tea"})
    assert code == 423 and b"Safe mode" in raw


def test_backup_still_runs(safe_app, vault):  # noqa: F811
    zp = backup.backup(vault)
    assert zp.is_file() and (zp.suffix == ".age" or zipfile.is_zipfile(zp))


def test_status_row_only_in_safe_mode(safe_app, vault, monkeypatch):  # noqa: F811
    assert [r for r in status.rows(vault) if r["id"] == "safe"][0]["value"] == "Safe mode is on"
    monkeypatch.setattr(vault_format, "SAFE", False)
    assert not [r for r in status.rows(vault) if r["id"] == "safe"]
