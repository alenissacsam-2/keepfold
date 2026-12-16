"""`keepfold uninstall --remove-app-data`: sizes, confirms, the backups second confirm, the vault
never removed, locked files reported. Everything in a tmp home; the uninstall steps are faked."""

import pytest
from typer.testing import CliRunner

from keepfold import appdata, cli
from keepfold.cli import install

run = CliRunner().invoke


@pytest.fixture
def kf(home, monkeypatch):
    monkeypatch.setattr(install, "uninstall_steps", lambda say: False)
    k = home / ".keepfold"
    for name, n in (("models", 3000), ("logs", 10), ("backups", 2048)):
        (k / name).mkdir(parents=True)
        (k / name / "f.bin").write_bytes(b"x" * n)
    (k / "config.yaml").write_text("version: 1\n", encoding="utf-8")
    return k


def test_sizes_listed_and_nothing_removed_without_confirm(kf):
    r = run(cli.app, ["uninstall", "--remove-app-data"], input="n\nn\n")
    assert "models" in r.output and "2.9 KB" in r.output and "10 B" in r.output
    assert (kf / "models" / "f.bin").exists() and (kf / "backups" / "f.bin").exists()


def test_yes_removes_data_but_asks_about_backups(kf):
    r = run(cli.app, ["uninstall", "--remove-app-data", "--yes"], input="n\n")
    assert r.exit_code == 0
    assert not (kf / "models").exists() and not (kf / "logs").exists()
    assert (kf / "backups" / "f.bin").exists()  # --yes alone keeps backups
    assert (kf / "config.yaml").exists()


def test_backups_second_confirm_yes_and_flag(kf):
    run(cli.app, ["uninstall", "--remove-app-data", "--yes"], input="y\n")
    assert not (kf / "backups").exists()


def test_yes_backups_flag(kf):
    run(cli.app, ["uninstall", "--remove-app-data", "--yes", "--yes-backups"])
    assert not (kf / "backups").exists() and not (kf / "models").exists()


def test_vault_inside_app_home_is_kept(kf, home):
    v = kf / "vault"
    (v / "notes").mkdir(parents=True)
    (v / "notes" / "a.md").write_text("mine", encoding="utf-8")
    (kf / "config.yaml").write_text(f"vault: '{v}'\n", encoding="utf-8")
    r = run(cli.app, ["uninstall", "--remove-app-data", "--yes", "--yes-backups"])
    assert (v / "notes" / "a.md").read_text(encoding="utf-8") == "mine"
    assert "your vault" in r.output and not (kf / "models").exists()


def test_without_the_flag_nothing_is_touched(kf):
    run(cli.app, ["uninstall", "--yes"])
    assert (kf / "models" / "f.bin").exists()


def test_locked_file_is_reported_and_fails(kf, monkeypatch):
    real = appdata.shutil.rmtree

    def locked(p, onexc=None):
        if p.name == "models":
            onexc(None, str(p / "f.bin"), PermissionError("in use"))
            return
        real(p, onexc=onexc)

    monkeypatch.setattr(appdata.shutil, "rmtree", locked)
    r = run(cli.app, ["uninstall", "--remove-app-data", "--yes"], input="n\n")
    assert r.exit_code == 1 and "could not remove" in r.output and "in use" in r.output
    assert not (kf / "logs").exists()  # the rest went on


def test_a_vault_folder_is_kept_when_the_config_cannot_be_read(tmp_path):
    home = tmp_path / ".keepfold"
    (home / "myvault" / ".keepfold").mkdir(parents=True)
    (home / "nested" / "v" / ".keepfold").mkdir(parents=True)
    (home / "cache").mkdir()
    said: list[str] = []
    appdata.remove(home, None, said.append, backups=True)  # no config.yaml: no vault from it
    assert (home / "myvault" / ".keepfold").is_dir()
    assert (home / "nested" / "v" / ".keepfold").is_dir()
    assert not (home / "cache").exists()
