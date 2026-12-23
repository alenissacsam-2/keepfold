"""`keepfold --version` prints without building the CLI (520 ms; typer made the whole 124-command
tree for one flag): `entry.main` answers it itself, with the text `cli/root.py _version` prints."""

import subprocess
import sys
from importlib.metadata import version

from typer.testing import CliRunner

from keepfold import entry


def test_the_text_equals_the_clis(monkeypatch, capsys):
    from keepfold.cli import app

    monkeypatch.setattr(sys, "argv", ["keepfold", "--version"])
    entry.main()
    fast = capsys.readouterr().out
    slow = CliRunner().invoke(app, ["--version"]).output
    assert fast == slow == f"keepfold {version('keepfold')}\n"


def test_it_loads_no_cli():
    code = (
        "import sys; sys.argv = ['keepfold', '--version']\n"
        "from keepfold import entry; entry.main()\n"
        "print('cli loaded:', 'keepfold.cli' in sys.modules or 'typer' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.splitlines() == [f"keepfold {version('keepfold')}", "cli loaded: False"]


def test_other_flags_still_go_to_the_cli(monkeypatch):
    ran = []
    monkeypatch.setattr(sys, "argv", ["keepfold", "--version", "extra"])
    monkeypatch.setattr("keepfold.cli.app", lambda: ran.append(1))
    entry.main()
    assert ran == [1]
