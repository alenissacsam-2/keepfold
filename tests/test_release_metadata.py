"""Release metadata agrees across pyproject, plugin.json and marketplace.json, and the plugin
launches only the `keepfold` command."""

import json
import re
import subprocess
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def load(rel):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def test_versions_and_names_agree():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]
    plugin = load("plugin/.claude-plugin/plugin.json")
    market = load(".claude-plugin/marketplace.json")
    (entry,) = market["plugins"]
    assert plugin["version"] == entry["version"] == version
    assert plugin["name"] == entry["name"] == "keepfold"
    assert entry["source"] == "./plugin"
    for meta in (plugin, entry):
        assert meta["license"] == "MIT" and meta["description"] and meta["keywords"]
        assert meta["author"]["name"]


def test_mcp_registry_entry_matches_the_package():
    """server.json (mcp-publisher) names the PyPI release and runs `keepfold mcp`; the registry
    checks PyPI ownership by the README's mcp-name line, and caps the description at 100."""
    server = load("server.json")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]
    (pkg,) = server["packages"]
    assert server["version"] == pkg["version"] == version
    assert (pkg["registryType"], pkg["identifier"], pkg["transport"]) == (
        "pypi",
        "keepfold",
        {"type": "stdio"},
    )
    assert [a["value"] for a in pkg["packageArguments"]] == ["mcp"]
    # a registry install (VS Code's one-click, `uvx keepfold mcp`) has no config: without a
    # vault the server exits at start, so the client must ask for the folder
    (env,) = pkg["environmentVariables"]
    assert (env["name"], env["isRequired"], env["format"]) == ("KEEPFOLD_VAULT", True, "filepath")
    assert len(server["description"]) <= 100
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"<!-- mcp-name: {server['name']} -->" in readme


def test_plugin_runs_only_keepfold():
    servers = load("plugin/.mcp.json")["mcpServers"]
    assert {s["command"] for s in servers.values()} == {"keepfold"}
    hooks = load("plugin/hooks/hooks.json")["hooks"]
    commands = [h["command"] for groups in hooks.values() for g in groups for h in g["hooks"]]
    # the one allowed prefix: a bash gate that skips the Python start while the file guard is off
    gate = '[ -f "${KEEPFOLD_HOME:-$HOME/.keepfold}/file-guard.on" ] || exit 0; '
    commands = [c.removeprefix(gate) for c in commands]
    assert commands and all(c.split()[0] == "keepfold" for c in commands)
    # Claude Code runs hooks in Git Bash, or in Windows PowerShell 5.1 when Git is missing (a
    # new laptop): `||` does not parse there, `; exit 0` works in both and never blocks a prompt
    assert all(c.endswith("; exit 0") and "|" not in c and "&" not in c for c in commands)
    for groups in hooks.values():
        for g in groups:  # the taint matcher excludes only Keepfold and no-outside-text servers
            names = re.findall(r"mcp__\(([^)]*)\)__", g.get("matcher", ""))
            assert all(
                set(n.split("|"))
                == {
                    "keepfold",
                    "plugin_keepfold_keepfold",
                    "ccd_[^_]*",
                    "visualize",
                    "scheduled-tasks",
                    "savvy-progress",
                }
                for n in names
            )


def test_core_wheel_and_sdist_hold_nothing_from_ee():
    """The Keepfold Business package (ee/, its own license) is a separate wheel: the core's
    allow-list names no ee path and both targets exclude it. `uv build` was checked by hand."""
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    targets = pyproject["tool"]["hatch"]["build"]["targets"]
    assert not [p for p in targets["sdist"]["only-include"] if p.startswith("ee")]
    assert "ee" in targets["sdist"]["exclude"] and "ee" in targets["wheel"]["exclude"]
    assert pyproject["tool"]["uv"]["workspace"]["members"] == ["ee/keepfold_business"]


def test_numpy_is_declared_because_the_core_imports_it():
    """Audit board-1 A4: six modules import numpy at top level, so pyproject must list it."""
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    imports = any(
        re.search(r"^\s*(import|from) numpy\b", p.read_text(encoding="utf-8"), re.MULTILINE)
        for p in (ROOT / "src" / "keepfold").rglob("*.py")
    )
    assert imports and any(re.match(r"numpy\b", d) for d in pyproject["project"]["dependencies"])


@pytest.mark.slow
def test_built_wheel_carries_license_and_third_party_notices(tmp_path):
    """The wheel is what PyPI serves: its dist-info must hold LICENSE and THIRD_PARTY_NOTICES.md."""
    subprocess.run(
        ["uv", "build", "--wheel", "-o", str(tmp_path), str(ROOT)],
        check=True,
        capture_output=True,
    )
    (wheel,) = tmp_path.glob("keepfold-*.whl")
    names = zipfile.ZipFile(wheel).namelist()
    for needed in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        assert any(n.endswith(f".dist-info/licenses/{needed}") for n in names), needed
