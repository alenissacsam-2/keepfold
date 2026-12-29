# ruff: noqa: F811
"""The start-up thread `warm_routes` (app/routes/system.py) only reads: it writes nothing into the
notes folder and opens no connection that is not on this computer (loopback), whatever it probes."""

import hashlib
import socket
from pathlib import Path

import pytest
from _app_helpers import app, fakes, vault  # noqa: F401  (fixtures)

pytestmark = pytest.mark.usefixtures("home")


def _tree(root: Path) -> dict[str, str]:
    """Each file of the folder (the git store left out) and its hash."""
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(root).parts
    }


def test_warm_routes_reads_only(app, vault, monkeypatch):
    before, seen = _tree(vault), []
    real = socket.socket.connect

    def spy(self, address, *a):
        seen.append(address)
        return real(self, address, *a)

    monkeypatch.setattr(socket.socket, "connect", spy)
    done = []
    for name in ("connect", "review_view", "llm", "status_report"):  # each step must finish
        step = getattr(app, name)
        monkeypatch.setattr(app, name, lambda step=step, name=name: (step(), done.append(name)))
    app.warm_routes()
    assert sorted(done) == ["connect", "llm", "review_view", "status_report"]
    assert _tree(vault) == before
    here = ("127.0.0.1", "::1", "localhost")
    assert [a for a in seen if isinstance(a, tuple) and a[0] not in here] == []
