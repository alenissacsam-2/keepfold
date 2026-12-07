"""Shared fixtures for the business tests (design §9): `team_root`, `team_cfg`, `https_app`.
The kits other tasks add sit beside this file: `kit.py` (B2), `idp.py` (B4)."""

from __future__ import annotations

import os
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

import pytest

HOST = "team.test"


@pytest.fixture(autouse=True)
def _no_real_home(tmp_path_factory, monkeypatch):
    """Tests never read or write the real ~/.keepfold or the Claude configs (the core's tests/
    conftest does the same for the core)."""
    h = tmp_path_factory.mktemp("home")
    for var in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(var, str(h))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: h))
    for var in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(var, str(h / var))
    monkeypatch.delenv("KEEPFOLD_VAULT", raising=False)
    return h


@pytest.fixture(autouse=True)
def _no_acl_changes(monkeypatch):
    """`init` locks server/ down with icacls on Windows; tests leave temp folders' ACLs alone."""
    monkeypatch.setattr("keepfold.doctor.lock_down", lambda root: None)


@pytest.fixture(autouse=True)
def _windows_probe_sees_a_drive(monkeypatch):
    """The tests fake the BitLocker probe with `system="Windows"` and a fake runner. The real
    Windows probe first asks for the path's drive letter, which a Linux or mac temp path has not,
    so there it answers "unknown" before the fake runner is asked. Give every path drive C: there
    (the probe uses `os` for nothing else on the Windows branch; the real macOS branch, which a
    route that probes the real system reaches on a mac, keeps the real os.path.ismount)."""
    if os.name == "nt":
        return
    from keepfold import fde
    monkeypatch.setattr(fde, "os", SimpleNamespace(path=SimpleNamespace(
        splitdrive=lambda p: ("C:", str(p)), ismount=os.path.ismount)))


@pytest.fixture
def team_root(tmp_path) -> Path:
    """A team root as `keepfold business init` leaves its folders: server/, users/, spaces/."""
    root = tmp_path / "team"
    for d in ("server", "users", "spaces"):
        (root / d).mkdir(parents=True)
    return root


@pytest.fixture
def team_cfg():
    """A TeamConfig answering to team.test (and localhost), with the production defaults."""
    from keepfold_business.config import TeamConfig
    return TeamConfig(hosts=(HOST, "localhost"))


@pytest.fixture
def https_app(team_root, team_cfg):
    """`https_app(routers=(), jobs=())`: the app from `build_app` behind a Starlette TestClient
    at https://team.test with its lifespan running (jobs started); closed after the test.
    No sockets. The real TLS handshake is tested in test_server.py."""
    from keepfold_business.server import build_app
    from starlette.testclient import TestClient
    stack = ExitStack()

    def make(routers=(), jobs=()):
        app = build_app(team_root, team_cfg, routers, jobs)
        return stack.enter_context(TestClient(app, base_url=f"https://{HOST}"))

    with stack:
        yield make
