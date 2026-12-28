"""docs/STABILITY.md names only things that exist: every command, option, config key, tool,
event field, file and link, read from the code (no list is kept here)."""

import inspect
import json
import re
from pathlib import Path

import anyio
import pytest
import typer.main

from keepfold import ai_apps, backup, entry, events, taint, vault_format
from keepfold.cli import app
from keepfold.mcp_server import build_server
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "STABILITY.md"
TEXT = PAGE.read_text(encoding="utf-8")
CODE = re.findall(r"`([^`\n]+)`", TEXT)


def _tools(root) -> set[str]:
    async def main():
        return {
            t.name
            for build in (
                lambda: build_server(Vault(root)),
                lambda: build_server(Vault(root), private=True),
            )
            for t in await build().list_tools()
        }

    return anyio.run(main)


def _options(cmd) -> set[str]:
    out = {o for p in cmd.params for o in getattr(p, "opts", [])}
    for sub in getattr(cmd, "commands", {}).values():
        out |= _options(sub)
    return out


def test_stability_names_only_real_surfaces(root):
    # commands: `keepfold <command>` is a visible command; `--option` belongs to some command
    cli = typer.main.get_command(app)
    main_src = inspect.getsource(entry.main)  # the hooks run before the CLI loads (entry.main)
    hooks = {"prime-hook", "taint", "skill-hook", "file-guard"}
    for name in re.findall(r"^keepfold ([a-z][a-z-]*)", "\n".join(CODE), re.MULTILINE):
        if name in hooks:
            assert f'["{name}"]' in main_src, f"entry.main does not run `keepfold {name}`"
            continue
        assert name in cli.commands, f"no command `keepfold {name}`"
        assert not cli.commands[name].hidden, f"`keepfold {name}` is hidden from --help"
    assert "sweep" in cli.commands["session"].commands  # `keepfold session sweep`
    options = _options(cli) | {"--help"}
    for opt in re.findall(r"(?<![\w-])--[a-z][a-z-]*", "\n".join(CODE)):
        assert opt in options or f'"{opt}"' in main_src, f"no option {opt}"
    # every command the plugin's hooks run, and the MCP entry's, is named on the page
    hooks_json = json.loads((ROOT / "plugin" / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    for groups in hooks_json["hooks"].values():
        for g in groups:
            for h in g["hooks"]:
                cmd = next(c for c in h["command"].split(";") if "keepfold " in c).strip()
                assert f"`{cmd}`" in TEXT, f"the plugin runs `{cmd}`; the page does not name it"
    assert "`keepfold mcp`" in TEXT and '"mcp"' in inspect.getsource(ai_apps)
    # backups: where, how many, and what the app's Update does first
    assert backup.KEEP == {"manual": 10, "update": 3, "migrate": 3}
    assert "newest 10" in TEXT and "newest 3 of these `update`" in TEXT
    assert "newest 3 of these `migrate`" in TEXT
    assert "newest 7 daily and 4 weekly `auto`" in TEXT
    assert "~/.keepfold/backups/<vault id>" in TEXT
    assert backup.folder(root) == (Path.home() / ".keepfold" / "backups").resolve()
    update_src = (ROOT / "src" / "keepfold" / "app" / "routes" / "system.py").read_text("utf-8")
    assert "def _backup_first" in update_src and 'reason="update"' in update_src
    # config keys, written as `key:`
    keys = [c[:-1] for c in CODE if re.fullmatch(r"[a-z_]+:", c)]
    assert len(keys) >= 7
    assert not set(keys) - taint._known_keys(), set(keys) - taint._known_keys()
    # tools: the page names none by name; if one is added, it must be served
    names = set(re.findall(r"keepfold_[a-z_]+", TEXT))
    assert names <= _tools(root), names - _tools(root)
    # event fields the page says Keepfold sets are in the server-stamped set (CLAUDE.md's list)
    stamped = {"id", "ts", "day", "source", "actor", "predicted_p", "grader"}
    assert stamped <= events.SERVER_FIELDS
    for field in (*stamped - {"grader"}, "grader.client", "grader.model"):
        assert f"`{field}`" in TEXT, f"event field `{field}` is not on the page"
    # rules-file markers, byte for byte
    assert ai_apps.START in TEXT and ai_apps.END in TEXT
    # the stamp, the config file and its last good copy
    assert f"`{vault_format.STAMP}`" in TEXT and f"`format: {vault_format.LEGACY_FORMAT}`" in TEXT
    assert "~/.keepfold/config.yaml" in TEXT
    assert taint._config_path().parts[-2:] == (".keepfold", "config.yaml")
    assert f"`{taint._backup_path().name}`" in TEXT
    assert ".keepfold/vectors.db" in backup.DBS and "`vectors.db`" in TEXT
    # the event file layout and `schema: 1`, from a real append
    ev = events.EventLog(Vault(root)).append(
        session="cli", kind="change", source="tutor", fields={"payload": {"note": "x"}}
    )
    assert ev["schema"] == 1 and "`schema: 1`" in TEXT
    (path,) = (root / "events").glob("*/*/cli.jsonl")
    assert "events/YYYY/MM/<session>.jsonl" in TEXT and path.suffix == ".jsonl"
    # repo files named in backticks, and every relative link, exist
    for c in CODE:
        if re.match(r"(tests|docs|src)/", c):
            assert (ROOT / c).exists(), c
    for target in re.findall(r"\]\(([^)]+)\)", TEXT):
        if not target.startswith("http") and not target.startswith("#"):
            assert (PAGE.parent / target.split("#")[0]).exists(), target
    # the contract snapshot is named by docs/tools.md's contract-sha line
    assert "`contract-sha`" in TEXT
    assert "contract-sha:" in (ROOT / "docs" / "tools.md").read_text(encoding="utf-8")


def test_stability_is_linked():
    for rel, link in (("README.md", "docs/STABILITY.md"), ("docs/INSTALL.md", "STABILITY.md")):
        assert f"]({link})" in (ROOT / rel).read_text(encoding="utf-8"), rel
    assert "docs/STABILITY.md" in (ROOT / "filemap.md").read_text(encoding="utf-8")


def test_stability_seams_section_names_real_seams():
    from keepfold import seams

    assert seams.API == 1 and "`seams.API`" in TEXT and "today 1" in TEXT
    assert f"`{seams.GROUP}`" in TEXT and f"`{seams.MARKER}`" in TEXT
    for name in re.findall(r"`seams\.([a-z_]+)`", TEXT):
        assert hasattr(seams, name), f"seams has no {name}"
    for name in (
        "check",
        "allowed",
        "acting_as",
        "caller",
        "business_mode",
        "mark",
        "release",
        "plugins",
    ):
        assert f"`seams.{name}`" in TEXT, f"the page does not name seams.{name}"
    assert "allows(root, mode, caller)" in TEXT and "keepfold.cli" in TEXT


def test_team_guide_is_linked():
    team = (ROOT / "docs" / "TEAM.md").read_text(encoding="utf-8")
    for rel, link in (("README.md", "docs/TEAM.md"), ("docs/PRIVACY.md", "TEAM.md")):
        assert f"]({link})" in (ROOT / rel).read_text(encoding="utf-8"), rel
    assert "docs/TEAM.md" in (ROOT / "filemap.md").read_text(encoding="utf-8")
    for target in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", team):
        if not target.startswith("http"):
            assert (ROOT / "docs" / target).exists(), target
