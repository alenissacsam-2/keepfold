"""The remaining connectors (Zed, LM Studio, Antigravity) and the per-OS folders of VS Code
and Zed, with the one rule for LM Studio's `--private` opt-in."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from .files import NAME, _servers, load_json
from .json_targets import JsonTarget

__all__ = (
    "CLINE_ID",
    "_vscode_user",
    "_zed_dir",
    "ZED_NOTE",
    "Zed",
    "PRIVATE",
    "private_mcp",
    "LMStudio",
    "Antigravity",
    "_base",
)


CLINE_ID = "saoudrizwan.claude-dev"  # Cline's VS Code extension id (publisher.name)


def _vscode_user() -> Path:
    if sys.platform == "win32":
        return Path(
            os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming", "Code", "User"
        )
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Code" / "User"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config", "Code", "User")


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


class Zed(JsonTarget):
    """Zed: `context_servers.keepfold` in settings.json. That file is JSONC (comments, trailing
    commas), which Keepfold cannot round-trip, so a file `load_json` refuses is left alone and the
    row shows the snippet to paste (as for VS Code's mcp.json, with Zed's wording).
    Docs: https://zed.dev/docs/ai/mcp"""

    def __init__(self):
        super().__init__(
            "zed", "Zed", lambda: _zed_dir() / "settings.json", key="context_servers", home=_zed_dir
        )

    @staticmethod
    def _note(e: ValueError) -> ValueError:
        return ValueError(ZED_NOTE) if "not plain JSON" in str(e) else e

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
