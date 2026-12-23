"""An editable install updated under a running server: every tool refuses with
restart_needed and records nothing (old in-memory modules + new lazy imports crash)."""

import os
import time

import pytest
from conftest import events, run

from keepfold.catalog import Catalog
from keepfold.tools import restart

pytestmark = pytest.mark.usefixtures("home")
JOURNAL = {"kind": "journal", "payload": {"text": "late night"}}


def test_changed_code_refuses_writes_and_end(root, monkeypatch):
    async def body(call):
        assert "error" not in await call("keepfold_log", JOURNAL)  # opens an ambient session
        before = events(root)
        monkeypatch.setattr(restart, "CODE_MTIME", 0.0)  # as if loaded before an update
        monkeypatch.setattr(restart, "_scan", [float("-inf"), 0.0])
        for name, args in (
            ("keepfold_log", JOURNAL),
            ("keepfold_end", {}),
            ("keepfold_context", {}),
            ("keepfold_start", {}),
        ):
            out = await call(name, args)
            assert out["error"] == "restart_needed", name
            assert "restart Claude" in out["message"] and "nothing was recorded" in out["next"]
        assert events(root) == before

    run(root, body)


def test_unchanged_code_runs_tools(root):
    async def body(call):
        before = len(events(root))
        assert "error" not in await call("keepfold_log", JOURNAL)
        assert "error" not in await call("keepfold_end", {})
        assert len(events(root)) > before

    run(root, body)


def test_import_error_after_a_change_is_restart_needed(root, monkeypatch):
    def broken(vault):
        raise ImportError("cannot import name 'PRIVATE_BROWSE_DIR' from 'keepfold.vault'")

    async def body(call):
        monkeypatch.setattr(Catalog, "load", broken)
        monkeypatch.setattr(restart, "CODE_MTIME", 10.0)
        # the cached scan still says unchanged; the error path rescans and sees the update
        monkeypatch.setattr(restart, "_scan", [time.monotonic(), 0.0])
        monkeypatch.setattr(restart, "_code_mtime", lambda: 100.0)
        assert (await call("keepfold_log", JOURNAL))["error"] == "restart_needed"

    run(root, body)


def test_mtime_scan_is_cached(monkeypatch):
    calls = []
    monkeypatch.setattr(restart, "_code_mtime", lambda: calls.append(1) or 0.0)
    monkeypatch.setattr(restart, "_scan", [float("-inf"), 0.0])
    for _ in range(5):
        assert restart._code_changed() is False
    assert len(calls) == 1
    restart._scan[0] -= restart.CODE_SCAN_EVERY  # the window passed
    restart._code_changed()
    assert len(calls) == 2


def test_newest_py_sees_an_edited_file_in_a_subpackage(tmp_path):
    from keepfold.codemtime import newest_py

    (tmp_path / "sub").mkdir()
    (tmp_path / "__pycache__").mkdir()
    old, edited = tmp_path / "a.py", tmp_path / "sub" / "b.py"
    old.write_text("x = 1\n")
    edited.write_text("y = 1\n")
    (tmp_path / "__pycache__" / "c.py").write_text("")  # never counted
    os.utime(old, (1000, 1000))
    os.utime(edited, (2000, 2000))
    os.utime(tmp_path / "__pycache__" / "c.py", (9000, 9000))
    assert newest_py(tmp_path) == 2000
    os.utime(edited, (3000, 3000))  # edited in place: no directory entry changed
    assert newest_py(tmp_path) == 3000
    assert newest_py(tmp_path / "sub") == 3000
    assert newest_py(tmp_path / "__pycache__") == 9000  # only the top is the caller's choice


def test_newest_py_matches_the_rglob_it_replaced():
    from pathlib import Path

    import keepfold
    from keepfold.codemtime import newest_py

    package = Path(keepfold.__file__).parent
    assert newest_py(package) == max(p.stat().st_mtime for p in package.rglob("*.py"))
