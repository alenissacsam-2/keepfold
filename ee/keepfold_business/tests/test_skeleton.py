"""The package imports, its CLI mounts, and the three shared fixtures work."""

from pathlib import Path

import keepfold_business
from keepfold_business.cli import app
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from typer.testing import CliRunner


def test_package_imports_and_matches_the_core_version():
    from importlib.metadata import version

    assert keepfold_business.__version__ == version("keepfold")


def test_cli_lists_every_command_and_later_ones_exit_2(monkeypatch):
    r = CliRunner()
    monkeypatch.setattr("keepfold_business.cli._later", lambda module, func: None)  # nothing built
    names = {c.name or c.callback.__name__ for c in app.registered_commands} | {
        g.name for g in app.registered_groups
    }
    assert names >= {
        "init",
        "serve",
        "service",
        "doctor",
        "license",
        "bridge",
        "join",
        "hook",
        "users",
        "token",
        "kill",
        "audit",
        "forget",
        "export",
        "backup",
    }
    out = r.invoke(app, ["audit", "verify"])
    assert out.exit_code == 2 and "not built yet" in out.output


def test_fixtures(team_root, team_cfg, https_app):
    assert (team_root / "server").is_dir() and team_cfg.zero_egress
    seen = []

    async def ping(request):
        seen.append(1)
        return PlainTextResponse("pong")

    client = https_app([Route("/ping", ping)])
    assert client.get("/ping").text == "pong"
    assert client.get("/ping", headers={"host": "evil.test"}).status_code == 400
    assert seen == [1]  # the wrong Host never reached the route


def test_license_commands_pass_the_team_root(tmp_path, monkeypatch):
    from keepfold_business import cli

    calls = []
    monkeypatch.setattr(cli, "_later", lambda m, f: lambda *a, **kw: calls.append((f, a, kw)))
    r = CliRunner()
    assert r.invoke(app, ["license", "install", "KFB1.x.y", "--root", str(tmp_path)]).exit_code == 0
    assert r.invoke(app, ["license", "status", "--root", str(tmp_path)]).exit_code == 0
    monkeypatch.setenv("KEEPFOLD_TEAM_ROOT", str(tmp_path / "env"))
    assert r.invoke(app, ["license", "remove"]).exit_code == 0
    monkeypatch.delenv("KEEPFOLD_TEAM_ROOT")
    monkeypatch.chdir(tmp_path)
    assert r.invoke(app, ["license", "status"]).exit_code == 0
    assert calls == [
        ("cli_install", ("KFB1.x.y",), {"root": tmp_path}),
        ("cli_status", (), {"root": tmp_path}),
        ("cli_remove", (), {"root": tmp_path / "env"}),
        ("cli_status", (), {"root": Path.cwd()}),
    ]
