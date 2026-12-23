"""`keepfold doctor`: the installed Claude Code plugin carries every hook this Keepfold ships
(read from files in a fixture home, `claude` never runs)."""

import json

import pytest

from keepfold import ai_apps, doctor
from keepfold.update import CHECKOUT

PLUGIN = CHECKOUT / "plugin"
ASSETS = CHECKOUT / "src" / "keepfold" / "assets"
pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture(autouse=True)
def _no_apps(monkeypatch):
    monkeypatch.setattr(ai_apps, "targets", list)


def install(home, hooks: dict, version="0.9.0"):
    cache = home / ".claude" / "plugins" / "cache" / "keepfold"
    (cache / "hooks").mkdir(parents=True)
    (cache / "hooks" / "hooks.json").write_text(json.dumps({"hooks": hooks}), encoding="utf-8")
    reg = {"plugins": {"keepfold@keepfold": [{"installPath": str(cache), "version": version}]}}
    (home / ".claude" / "plugins" / "installed_plugins.json").write_text(
        json.dumps(reg), encoding="utf-8"
    )


def shipped() -> dict:
    return json.loads((ASSETS / "plugin_hooks.json").read_text(encoding="utf-8"))["hooks"]


def test_a_090_plugin_without_the_skill_hook_warns(home):
    old = shipped()
    old["PostToolUse"] = [g for g in old["PostToolUse"] if g.get("matcher") != "^(Skill|Agent)$"]
    install(home, old)
    [(status, _, detail, fix)] = doctor.check_plugin_hooks()
    assert status == "WARN"
    assert "skill_use hook" in detail and "0.9.0" in detail
    assert "claude plugin update keepfold@keepfold" in fix


def test_the_current_hooks_pass(home):
    install(home, shipped(), version=(ASSETS / "plugin_version.txt").read_text().strip())
    [(status, *_)] = doctor.check_plugin_hooks()
    assert status == "PASS"


def test_no_plugin_gives_no_row(home):
    assert doctor.check_plugin_hooks() == []


def test_codex_or_gemini_connected_adds_the_info_row(home, monkeypatch):
    class T:
        id = "gemini"

        def connected(self):
            return True

    monkeypatch.setattr(ai_apps, "targets", lambda: [T()])
    [(status, name, detail, _)] = doctor.check_plugin_hooks()
    assert status == "PASS" and "Codex and Gemini" in name and "no Skill hook" in detail


def test_a_current_hooks_file_with_an_old_version_warns(home):
    install(home, shipped(), version="0.17.0")
    [(status, _, detail, _)] = doctor.check_plugin_hooks()
    assert status == "WARN" and detail.startswith("plugin 0.17.0, this Keepfold ships ")


def test_the_packaged_copies_equal_the_plugin_source():
    """Refresh with: cp plugin/hooks/hooks.json src/keepfold/assets/plugin_hooks.json, and put the
    version from plugin/.claude-plugin/plugin.json in assets/plugin_version.txt."""
    assert (ASSETS / "plugin_hooks.json").read_bytes() == (
        PLUGIN / "hooks" / "hooks.json"
    ).read_bytes()
    want = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text("utf-8"))["version"]
    assert (ASSETS / "plugin_version.txt").read_text("utf-8").strip() == want
