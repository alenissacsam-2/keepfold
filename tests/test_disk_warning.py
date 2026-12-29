"""The disk-encryption row on Status and the warning on Setup: the doctor's own probe
(`fde.status`), kept once per ten minutes (`fde.cached`), never a block. Unknown counts as off."""

import pytest
from _app_helpers import app as app
from _app_helpers import call as call
from _app_helpers import vault as vault

from keepfold import fde
from keepfold.app.status import board

pytestmark = pytest.mark.usefixtures("home")

REAL_CACHED = fde.cached  # before conftest fakes it (the real one runs an OS command)
OFF = fde.Status("off", "", "drive C: is not encrypted by BitLocker")
UNKNOWN = fde.Status("unknown", "", "the OS gave an answer that could not be read")
ON = fde.Status("on", "BitLocker XTS-AES 256", "drive C: is protected by BitLocker")


def _answer(monkeypatch, state):
    monkeypatch.setattr(fde, "cached", lambda path, **kw: state)


def _disk_row(app):
    return {r["id"]: r for r in call(app, "GET", "/api/status")[1]["rows"]}["disk"]


def test_an_encrypted_disk_is_an_ok_row_naming_the_method():
    row = board.disk_row(None, ON)
    assert (row["id"], row["state"], row["value"], row["detail"]) == (
        "disk",
        "ok",
        "on",
        "BitLocker XTS-AES 256",
    )


@pytest.mark.parametrize(("state", "word"), [(OFF, "off"), (UNKNOWN, "not known")])
def test_off_and_unknown_warn_with_the_why_and_the_fix(state, word):
    row = board.disk_row(None, state)
    assert row["state"] == "warn" and row["value"] == word
    assert "lost or stolen" in row["detail"] and fde.how_to() in row["detail"]


def test_status_has_the_row_and_setup_warns_only_when_the_disk_is_not_known_on(app, monkeypatch):
    _answer(monkeypatch, ON)
    assert _disk_row(app)["state"] == "ok"
    assert call(app, "GET", "/api/setup")[1]["disk"] is None  # nothing to warn about
    for state in (OFF, UNKNOWN):
        _answer(monkeypatch, state)
        assert _disk_row(app)["state"] == "warn"
        warn = call(app, "GET", "/api/setup")[1]["disk"]
        assert warn["state"] == "warn" and "lost or stolen" in warn["detail"]


def test_cached_asks_the_os_once_per_volume_until_forgotten(tmp_path):
    fde.forget()
    seen = []

    def runner(args):
        seen.append(args[0])
        return 127, ""

    for _ in range(3):
        assert REAL_CACHED(tmp_path, runner=runner, system="Linux").state == "unknown"
    assert seen == ["findmnt"]
    fde.forget()
    REAL_CACHED(tmp_path, runner=runner, system="Linux")
    assert seen == ["findmnt", "findmnt"]
    fde.forget()


@pytest.mark.parametrize(("state", "word"), [(OFF, "off"), (UNKNOWN, "not known"), (ON, None)])
def test_keepfold_setup_warns_before_its_checks_and_never_stops(
    monkeypatch, tmp_path, capsys, state, word
):
    from keepfold.cli import connect

    _answer(monkeypatch, state)
    monkeypatch.setattr(connect, "doctor", lambda vault=None: None)
    connect._verify_and_finish(tmp_path, yes=True)
    out = capsys.readouterr().out
    if word is None:
        assert "Disk encryption" not in out
    else:
        assert f"Disk encryption is {word}" in out and fde.how_to() in out
        assert out.index("Disk encryption") < out.index("Checks:")
