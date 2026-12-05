"""The package imports, its CLI mounts, and the three shared fixtures work."""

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
        g.name for g in app.registered_groups}
    assert names >= {"init", "serve", "service", "doctor", "license", "bridge", "join", "hook",
                     "users", "token", "kill", "audit", "forget", "export", "backup"}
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
