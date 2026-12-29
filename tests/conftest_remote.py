"""The `fake_remote` fixture for the `keepfold remote` tests (REMOTE-DESIGN section 7.1).

It builds a server home with a config and a demo vault, and sets the fake ssh's env. Tests
patch `remote.transport.ssh_cmd` to return `fake.ssh_cmd` once that module exists (RM-1)."""

import json
import shutil
import sys
from pathlib import Path

import pytest

FAKE = Path(__file__).with_name("remote_fake_ssh.py")
FIXTURES = Path(__file__).with_name("fixtures")


class FakeRemote:
    def __init__(self, root: Path, monkeypatch):
        self._mp = monkeypatch
        self.server_home = root / "server-home"
        self.server_vault = root / "server-vault"
        self.log_path = root / "fake-ssh.jsonl"
        shutil.copytree(FIXTURES / "vault_mini", self.server_vault)
        (self.server_home / ".keepfold").mkdir(parents=True)
        # the guard refuses unencrypted disks unless the server config allows it
        (self.server_home / ".keepfold" / "config.yaml").write_text(
            f"vault: {self.server_vault.as_posix()}\nremote:\n  allow_unencrypted_disk: true\n",
            encoding="utf-8",
        )
        self.ssh_cmd = [sys.executable, str(FAKE)]
        monkeypatch.setenv("FAKE_SSH_SERVER_HOME", str(self.server_home))
        monkeypatch.setenv("FAKE_SSH_LOG", str(self.log_path))
        self.mode("run")

    def mode(self, m: str) -> None:
        self._mp.setenv("FAKE_SSH_MODE", m)

    def log(self) -> list[dict]:
        """The recorded calls: {"argv": [...], "stdin_sha256": str | None}."""
        if not self.log_path.exists():
            return []
        return [json.loads(x) for x in self.log_path.read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def fake_remote(tmp_path, monkeypatch):
    return FakeRemote(tmp_path, monkeypatch)
