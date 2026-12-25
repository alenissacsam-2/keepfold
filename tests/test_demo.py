"""`keepfold demo`: the app on a made-up vault in a temp folder, which leaves nothing behind and
never reads or writes the learner's home."""

import os
from pathlib import Path

from typer.testing import CliRunner

from keepfold.app import server
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.vault import Vault


def test_the_demo_serves_a_made_up_vault_and_leaves_nothing_behind(tmp_path, monkeypatch):
    real = tmp_path / "real-home"  # the learner's home: it must stay empty
    real.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: real))
    env = dict(os.environ)
    seen = {}

    def fake_run(root, **kw):
        seen.update(root=root, kw=kw, home=Path.home(), env=dict(os.environ))
        seen["events"] = len(list(EventLog(Vault(root)).iter_events()))
        seen["concepts"] = sorted(p.stem for p in Vault(root).note_paths("concept"))

    monkeypatch.setattr(server, "run", fake_run)
    out = CliRunner().invoke(app, ["demo", "--no-open", "--port", "0"])
    assert out.exit_code == 0, out.output
    assert seen["events"] > 50 and "variables" in seen["concepts"]
    assert seen["kw"]["open_browser"] is False
    assert seen["home"] != real and not any(real.iterdir())  # the app wrote only its own home
    assert seen["env"] == env  # a browser started from here sees the real environment
    assert not seen["root"].exists()  # deleted on exit
    assert Path.home() == real  # put back


def test_the_demo_is_deleted_even_when_the_server_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    roots = []

    def boom(root, **kw):
        roots.append(root)
        raise OSError("port in use")

    monkeypatch.setattr(server, "run", boom)
    out = CliRunner().invoke(app, ["demo", "--no-open"])
    assert isinstance(out.exception, OSError)
    assert roots and not roots[0].exists()
