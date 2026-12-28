"""The remaining connectors (Zed, OpenClaw, OpenCode, LM Studio, Antigravity) and the per-OS
folders of VS Code and Zed, with the one rule for LM Studio's `--private` opt-in."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from .files import NAME, _servers, load_json
from .json_targets import JsonTarget

__all__ = (
    "CLINE_ID",
    "ROO_ID",
    "_vscode_user",
    "_zed_dir",
    "ZED_NOTE",
    "CommentedJson",
    "Zed",
    "OpenClaw",
    "OpenCode",
    "PRIVATE",
    "private_mcp",
    "LMStudio",
    "Antigravity",
    "_base",
)


CLINE_ID = "saoudrizwan.claude-dev"  # Cline's VS Code extension id (publisher.name)
ROO_ID = "rooveterinaryinc.roo-cline"  # Roo Code's VS Code extension id


def _vscode_user(app: str = "Code") -> Path:
    """The user-data folder of VS Code, or of a fork with the same layout (Trae: app="Trae")."""
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming", app, "User")
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / app / "User"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config", app, "User")


def _zed_dir() -> Path:
    """Zed's config folder, as zed-industries/zed crates/paths/src/paths.rs `config_dir` builds
    it: %APPDATA%\\Zed on Windows, ~/.config/zed on macOS, $XDG_CONFIG_HOME/zed on Linux."""
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming", "Zed")
    if sys.platform == "darwin":
        return Path.home() / ".config" / "zed"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config", "zed")


ZED_NOTE = (
    "Zed's settings have comments, so Keepfold will not edit them. Paste this into context_servers."
)


class CommentedJson(JsonTarget):
    """A target whose config file may be JSONC or JSON5 (comments, trailing commas), which
    Keepfold cannot round-trip: a file `load_json` refuses is left alone and the row shows the
    snippet to paste, with `paste_note` as the wording."""

    paste_note = ""

    def _note(self, e: ValueError) -> ValueError:
        return ValueError(self.paste_note) if "not plain JSON" in str(e) else e

    def plan(self, add: bool, base: dict | None = None) -> list[dict]:
        return [
            {**r, "detail": self._note(ValueError(r["detail"])).args[0]}
            if r["change"] == "error"
            else r
            for r in super().plan(add, base)
        ]

    def apply(self, base: dict) -> list[dict]:
        try:
            return super().apply(base)
        except ValueError as e:
            raise self._note(e) from None

    def remove(self) -> list[dict]:
        try:
            return super().remove()
        except ValueError as e:
            raise self._note(e) from None


class Zed(CommentedJson):
    """Zed: `context_servers.keepfold` in settings.json. That file is JSONC (comments, trailing
    commas), so the row shows the snippet to paste when it has any (as for VS Code's mcp.json,
    with Zed's wording).
    Docs: https://zed.dev/docs/ai/mcp"""

    paste_note = ZED_NOTE

    def __init__(self):
        super().__init__(
            "zed", "Zed", lambda: _zed_dir() / "settings.json", key="context_servers", home=_zed_dir
        )


class OpenClaw(CommentedJson):
    """OpenClaw: `mcp.servers.keepfold` in ~/.openclaw/openclaw.json, a stdio server as
    {command, args}. The file is JSON5 (comments and trailing commas allowed), so one with
    either is left alone and the snippet shown.
    Docs: https://github.com/openclaw/openclaw/blob/main/docs/gateway/configuration.md (config
    file) and docs/cli/mcp/transports.md (`mcp.servers.<name>`, stdio fields command, args).
    OPENCLAW_CONFIG_PATH, which moves the file, is not followed."""

    paste_note = (
        "OpenClaw's config may hold comments, so Keepfold will not edit it. "
        "Paste this into mcp.servers."
    )

    def __init__(self):
        super().__init__(
            "openclaw",
            "OpenClaw",
            lambda: Path.home() / ".openclaw" / "openclaw.json",
            key="mcp.servers",
            home=lambda: Path.home() / ".openclaw",
        )


class OpenCode(CommentedJson):
    """OpenCode (v2 config schema, release 2.x): `mcp.servers.keepfold` in the global
    ~/.config/opencode/opencode.json, a local server as {type: "local", command: [exe, args...]}
    (one array, not command plus args). `opencode.jsonc` (comments) is edited by hand only.
    Docs: https://opencode.ai/docs/mcp-servers and /docs/config (global file), source
    github.com/anomalyco/opencode services/site/src/docs/content/mcp-servers.mdx and config.mdx."""

    paste_note = (
        "OpenCode's config has comments, so Keepfold will not edit it. Paste this into mcp.servers."
    )

    def __init__(self):
        super().__init__(
            "opencode",
            "OpenCode",
            lambda: self._config(),
            key="mcp.servers",
            home=lambda: Path.home() / ".config" / "opencode",
        )

    @staticmethod
    def _config() -> Path:
        folder = Path.home() / ".config" / "opencode"
        jsonc = folder / "opencode.jsonc"
        return (
            jsonc
            if jsonc.is_file() and not (folder / "opencode.json").exists()
            else (folder / "opencode.json")
        )

    def entry(self, base: dict) -> dict:
        return {"type": "local", "command": [base["command"], *base["args"]]}


PRIVATE = "--private"


def private_mcp() -> bool:
    """browse.private_mcp: the owner allowed `keepfold mcp --private` (local models only)."""
    try:
        from keepfold.browse.privacy import load_settings

        return load_settings().private_mcp
    except Exception:  # noqa: BLE001  (unreadable config: off)
        return False


class LMStudio(JsonTarget):
    """LM Studio: the only target that may get `keepfold mcp --private` (search over private
    browsing), and only through its explicit opt-in while browse.private_mcp is on."""

    def __init__(self):
        super().__init__("lmstudio", "LM Studio", lambda: Path.home() / ".lmstudio" / "mcp.json")

    def private(self) -> bool:
        """Its keepfold entry runs with --private now."""
        try:
            e = _servers(load_json(self._path()), self.key, self._path()).get(NAME)
        except OSError, ValueError:
            return False
        return isinstance(e, dict) and PRIVATE in (e.get("args") or [])


class Antigravity(JsonTarget):
    """Antigravity (the editor, the app and its `agy` CLI) reads ~/.gemini/config/
    mcp_config.json (antigravity.google/docs/mcp). Before 2.0 the editor read
    ~/.gemini/antigravity/mcp_config.json: an entry there still counts as connected, so Connect
    shows it out of date until Apply writes the new file, and remove cleans both."""

    def __init__(self):
        super().__init__(
            "antigravity",
            "Antigravity",
            lambda: Path.home() / ".gemini" / "config" / "mcp_config.json",
        )

    def all_paths(self) -> list[Path]:
        return [*self.paths(), Path.home() / ".gemini" / "antigravity" / "mcp_config.json"]

    def detect(self) -> bool:
        return any(p.parent.is_dir() for p in self.all_paths())


def _base(t, value, base: dict | None) -> dict | None:
    """The entry for target `t` given its `want` value: `base`, plus --private only for LM
    Studio's "private" while browse.private_mcp is on (plan_all refuses it otherwise)."""
    if base is None or value != "private" or not isinstance(t, LMStudio) or not private_mcp():
        return base
    return {**base, "args": [*base["args"], PRIVATE]}
