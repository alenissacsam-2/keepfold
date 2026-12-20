# ruff: noqa: E501
"""The shared headless-browser helpers of the tests: the Chromium found at import (`BROWSER`,
`BROWSER_ENV`), `ROOT`, and the demo vault and its snapshot page. Moved out of test_dashboard_js.py, which retired with the old
dashboard (C3)."""

import importlib.util
import os
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from keepfold import dashboard, taint
from keepfold.cli import _init
from keepfold.vault import Vault

ROOT = Path(__file__).resolve().parents[1]


def _browser() -> str | None:
    """A Chromium browser (read at import, before conftest points the app-data folders at a
    temp home): KEEPFOLD_TEST_BROWSER, one on PATH, or the usual install places."""
    if os.environ.get("KEEPFOLD_TEST_BROWSER"):
        return os.environ["KEEPFOLD_TEST_BROWSER"]
    for name in ("chrome", "msedge", "google-chrome", "chromium", "chromium-browser"):
        if found := shutil.which(name):
            return found
    places = [
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    ]
    for var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        if os.environ.get(var):
            base = Path(os.environ[var])
            places += [
                base / "Google/Chrome/Application/chrome.exe",
                base / "Microsoft/Edge/Application/msedge.exe",
            ]
    return next((str(p) for p in places if p.is_file()), None)


BROWSER = _browser()
# the browser runs with the real environment: conftest's temp app-data folders confuse it (its
# profile is a fresh folder under tmp_path all the same)
BROWSER_ENV = dict(os.environ)


@pytest.fixture
def demo_vault(tmp_path, monkeypatch) -> Path:
    """A throwaway demo vault (scripts/make_demo_vault.py: the packaged sample plus made-up study
    history), so every board, list and brain view has rows."""
    spec = importlib.util.spec_from_file_location(
        "make_demo_vault", ROOT / "scripts" / "make_demo_vault.py"
    )
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    root = tmp_path / "vault"
    # no git: nothing here reads the history, and a `git init` per test timed out (60 s, a hung
    # git on a loaded Windows runner) in CI
    monkeypatch.setattr(taint, "config", lambda: {"git": {"enabled": False}})
    _init(root)
    monkeypatch.setattr(taint, "config", dict)
    demo.main([str(root)])
    return root


@pytest.fixture
def demo_page(tmp_path, demo_vault) -> Path:
    """The dashboard snapshot of the demo vault."""
    page = tmp_path / "snapshot.html"
    page.write_text(dashboard.snapshot(Vault(demo_vault), now=datetime.now(UTC)), encoding="utf-8")
    return page
