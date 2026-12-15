"""C2 (TEAM-SERVER-DESIGN §7.2 part 3, §7.4): `keepfold vault release <path>` turns a team vault
back into a plain one with no business package installed, after the path is typed again;
`keepfold.cli` entry points mount as sub-apps; doctor shows the business rows."""

import shutil
from importlib.metadata import EntryPoint, EntryPoints
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from keepfold import cli, fde, seams
from keepfold.catalog import Catalog
from keepfold.cli import app
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"

plugin = typer.Typer()


@plugin.command()
def hello() -> None:
    typer.echo("hello from the plugin")


@pytest.fixture(autouse=True)
def _installed(monkeypatch):
    """Only what each test registers is installed: no business package."""
    eps = EntryPoints([])
    monkeypatch.setattr(
        seams,
        "entry_points",
        lambda group, name=None: eps.select(group=group, **({"name": name} if name else {})),
    )
    seams.filter.cache_clear()
    yield
    seams.filter.cache_clear()


@pytest.fixture
def marked(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    seams.mark(r, {"team": "t-test", "kind": "space"})
    return r.resolve()


def release(root, typed):
    return CliRunner().invoke(app, ["vault", "release", str(root)], input=f"{typed}\n")


def test_release_with_no_business_package(marked):
    with pytest.raises(VaultError):  # marked and no filter: nothing can be read
        Catalog.load(Vault(marked))
    r = release(marked, f'"{marked}"')  # typed with the quotes a copied path often has
    assert r.exit_code == 0, r.output
    assert "Team permissions will stop applying" in r.output
    assert "permissions no longer apply to this folder" in r.output
    assert not (marked / seams.MARKER).exists() and not seams.business_mode(Vault(marked).root)
    assert Catalog.load(Vault(marked)).entries  # a plain vault again


def test_a_different_path_changes_nothing(marked):
    r = release(marked, marked.parent)
    assert r.exit_code == 1 and "nothing was changed" in r.output
    assert (marked / seams.MARKER).is_file()


def test_a_plain_vault_has_nothing_to_release(root):
    r = release(root, root)
    assert r.exit_code == 1 and "not a team vault" in r.output


def test_cli_entry_points_mount_as_sub_apps(monkeypatch):
    eps = EntryPoints(
        [
            EntryPoint("extra", "test_vault_release:plugin", "keepfold.cli"),
            EntryPoint("odd", "test_vault_release:FIXTURE", "keepfold.cli"),
        ]
    )
    monkeypatch.setattr(seams, "entry_points", lambda group, name=None: eps.select(group=group))
    target = typer.Typer()
    target.command()(lambda: None)
    cli.mount_plugins(target)
    assert [g.name for g in target.registered_groups] == ["extra"]  # not a Typer: left out
    r = CliRunner().invoke(target, ["extra", "hello"])
    assert r.exit_code == 0 and "hello from the plugin" in r.output
    # nothing installed: the real CLI has no sub-app but its own
    assert "extra" not in {g.name for g in app.registered_groups}


def test_doctor_shows_the_business_rows(marked, monkeypatch):
    monkeypatch.setattr(fde, "status", lambda path, **kw: fde.Status("on", "Test", "test disk"))
    monkeypatch.setattr("importlib.metadata.entry_points", lambda **kw: [])  # no business package
    r = CliRunner().invoke(app, ["doctor", "--vault", str(marked)])
    assert "PASS  Disk encryption (vault): Test: test disk" in r.output
    assert "FAIL  Business package:" in r.output and "keepfold vault release" in r.output
