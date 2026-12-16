"""G03: the bug-report bundle holds counts, reasons and masked log tails, nothing private."""

from __future__ import annotations

from test_report import USER, fake_home  # noqa: F401  (the fixture)
from typer.testing import CliRunner

from keepfold.app import diagnostics
from keepfold.cli import app as cli

KEY = "sk-ant-abcdefghijkl1234567890"
MAIL = "jane.q@private-mail.org"
TITLE = "Zebra Quarterly Heartbreak Diary"


def _plant(home, vault):
    logs = home / ".keepfold" / "logs"
    logs.mkdir(parents=True)
    (logs / "app.log").write_text(
        f"started {home}\\x.txt key {KEY}\nmail {MAIL}\nlast line ok\n", encoding="utf-8"
    )
    (vault / "notes").mkdir(exist_ok=True)
    (vault / "notes" / "secret.md").write_text(
        f"---\ntitle: {TITLE}\n---\nbody\n", encoding="utf-8"
    )


def test_nothing_private_but_counts_and_not_found_lines(fake_home):  # noqa: F811
    home, vault = fake_home
    _plant(home, vault)
    out = diagnostics.bundle(vault)
    for gone in (KEY, "abcdefghijkl", MAIL, "private-mail", str(home), USER, TITLE):
        assert gone not in out, (gone, out)
    assert "last line ok" in out
    assert "Pages: " in out and "Events: " in out and "Vault format: " in out
    assert "receiver.log: (not found)" in out and "crash.log: (not found)" in out
    assert "Time zone: " in out and "GB free" in out


def test_no_logs_leaves_out_every_log_line(fake_home):  # noqa: F811
    home, vault = fake_home
    _plant(home, vault)
    out = diagnostics.bundle(vault, logs=False)
    assert "last line ok" not in out and "app.log" not in out
    r = CliRunner().invoke(cli, ["doctor", "--report", "--no-logs", "--vault", str(vault)])
    assert r.exit_code == 0 and "last line ok" not in r.output and "Pages: " in r.output
    r = CliRunner().invoke(cli, ["doctor", "--report", "--vault", str(vault)])
    assert "last line ok" in r.output and KEY not in r.output


def test_no_vault_and_an_unreadable_log_still_give_text(fake_home, monkeypatch):  # noqa: F811
    home, vault = fake_home
    _plant(home, vault)
    out = diagnostics.bundle(None)
    assert "not set up" in out and "Free disk space" in out
    real = type(home / "x").read_text

    def boom(self, *a, **k):
        if self.name == "app.log":
            raise PermissionError("no")
        return real(self, *a, **k)

    monkeypatch.setattr(type(home / "x"), "read_text", boom)
    assert "app.log: (could not be read)" in diagnostics.bundle(vault)
