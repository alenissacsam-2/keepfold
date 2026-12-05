"""W6: the night on the owner's real vault, read-only. Skipped unless KEEPFOLD_REAL_VAULT points
at it; the owner runs it. It works on a copy of the vault's event log and chat pages in a temp
folder, so the real vault is never written, and a pass that calls the local model fails it."""

import os
import shutil
from pathlib import Path

import pytest

from keepfold import flags, localllm, semantic
from keepfold.app import server
from keepfold.night import passes
from keepfold.vault import Vault

REAL = os.environ.get("KEEPFOLD_REAL_VAULT")
pytestmark = [pytest.mark.slow, pytest.mark.usefixtures("home"),
              pytest.mark.skipif(not REAL, reason="KEEPFOLD_REAL_VAULT is not set")]


def test_the_night_runs_on_a_copy_of_the_real_vault(tmp_path, monkeypatch):
    work = tmp_path / "copy"
    shutil.copytree(REAL, work, ignore=shutil.ignore_patterns(".git", ".keepfold", "browse"))
    (work / ".keepfold").mkdir()
    monkeypatch.setattr(flags, "night", lambda: True)
    monkeypatch.setattr(server.App, "read_only", lambda self: "")
    monkeypatch.setattr(semantic, "loaded_embedder", lambda: None)  # no model is loaded here
    monkeypatch.setattr(localllm, "_request",
                        lambda *a, **k: pytest.fail("the night called the local model"))
    app = server.App(work)
    lines = []
    app.echo = lines.append
    before = {p: p.stat().st_mtime_ns for p in Path(REAL).rglob("*") if p.is_file()}
    try:
        for _ in range(3):
            passes.run_new(app)
        assert not lines, lines  # no pass failed
        Vault(work).note_paths("resource")  # still opens
    finally:  # private notes: never left in the test temp folder after the run
        shutil.rmtree(work, ignore_errors=True)
    assert {p: p.stat().st_mtime_ns for p in Path(REAL).rglob("*") if p.is_file()} == before
