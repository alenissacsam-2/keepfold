"""Build dist/keepfold.mcpb, a Claude Desktop extension (MCPB manifest 0.3) that launches the
installed `keepfold mcp --vault <folder>`; Claude Desktop asks for the vault folder on install.
It bundles no Keepfold code and needs no network: install Keepfold first, then double-click it.

Run: uv run python scripts/build_mcpb.py [--out dist/keepfold.mcpb]
"""

import json
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENTRY = "server/README.txt"  # `binary` needs an entry_point file; the command is mcp_config's
README = (
    "This extension runs the Keepfold you already installed: `keepfold mcp --vault <folder>`.\n"
    "Install Keepfold first (docs/INSTALL.md), then open this file in Claude Desktop.\n"
    "`keepfold` must be on the PATH that Claude Desktop starts with.\n"
)


def manifest(project: dict) -> dict:
    """The manifest.json content for the pyproject `project` table."""
    return {
        "manifest_version": "0.3",
        "name": "keepfold",
        "display_name": "Keepfold",
        "version": project["version"],
        "description": project["description"],
        "author": {"name": "Keepfold", "url": project["urls"]["Homepage"]},
        "repository": {"type": "git", "url": project["urls"]["Repository"]},
        "homepage": project["urls"]["Homepage"],
        "license": project["license"],
        "keywords": project["keywords"],
        "server": {
            "type": "binary",
            "entry_point": ENTRY,
            "mcp_config": {
                # Bare on purpose: MCPB has no fallback chain, and an absolute path would break
                # other installs or embed a build-machine path (INSTALL.md: PATH need).
                "command": "keepfold",
                "args": ["mcp", "--vault", "${user_config.vault}"],
            },
        },
        "user_config": {
            "vault": {
                "type": "directory",
                "title": "Keepfold notes folder",
                "description": "The folder that holds your Keepfold notes (the vault).",
                "required": True,
            }
        },
        "compatibility": {"platforms": ["darwin", "win32", "linux"]},
    }


def build(out: Path, root: Path = ROOT) -> Path:
    """Write the bundle (a zip of manifest.json and the entry file) to `out`."""
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest(project), indent=2) + "\n")
        z.writestr(ENTRY, README)
    return out


if __name__ == "__main__":
    dest = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else "dist/keepfold.mcpb"
    print(build(ROOT / dest))
