"""L27: a folder import of many pages shows at most a handful of prompts, never one per page.

The prompts counted are every `typer.prompt` and `typer.confirm` the import route calls, with
stdin and stdout treated as a terminal (the worst case). The fast test uses 200 synthetic
notes; the 2,000-page run is `slow` and writes the number recorded in docs/benchmarks/ideas-1.0.md.
"""

from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from keepfold.cli import app
from keepfold.cli import imports as cli_imports

pytestmark = pytest.mark.usefixtures("home")
runner = CliRunner()
BAR = 3  # prompts for a whole folder import (docs/benchmarks/prereg/L27.md)


def _notes(folder: Path, n: int) -> Path:
    """n synthetic Obsidian-style notes: each has a heading, a link and a TODO line."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".obsidian").mkdir(exist_ok=True)
    for i in range(n):
        (folder / f"note-{i:05d}.md").write_text(
            f"# Note {i}\n\nThe topic of page {i} is ordinary, see [[note-{(i + 1) % n:05d}]].\n\n"
            f"- [ ] revisit point {i}\n",
            encoding="utf-8",
        )
    return folder


def _count_prompts(monkeypatch) -> list[str]:
    asked: list[str] = []

    def prompt(text, *args, default=None, **kwargs):
        asked.append(f"prompt: {text}")
        return default if default is not None else ""

    def confirm(text, *args, default=False, **kwargs):
        asked.append(f"confirm: {text}")
        return default

    monkeypatch.setattr(typer, "prompt", prompt)
    monkeypatch.setattr(typer, "confirm", confirm)
    monkeypatch.setattr(cli_imports, "is_terminal", lambda: True)
    return asked


def _import(root: Path, folder: Path) -> str:
    res = runner.invoke(app, ["import", str(folder), "--vault", str(root)])
    assert res.exit_code == 0, res.output
    return res.output


def test_a_folder_import_asks_at_most_the_bar_and_never_per_page(
    root_committed, tmp_path, monkeypatch
):
    folder = _notes(tmp_path / "notes", 200)
    asked = _count_prompts(monkeypatch)
    out = _import(root_committed, folder)
    assert len(asked) <= BAR, asked
    assert "200 new notes" in out
    assert not any("note-" in q for q in asked)


@pytest.mark.slow
def test_2000_pages_ask_at_most_the_bar(root_committed, tmp_path, monkeypatch):
    folder = _notes(tmp_path / "notes", 2000)
    asked = _count_prompts(monkeypatch)
    out = _import(root_committed, folder)
    print(f"L27 prompts={len(asked)} bar={BAR}")
    assert len(asked) <= BAR, asked
    assert "2000 new notes" in out
