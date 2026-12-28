"""The list of supported AI apps, in the order the Connect page shows them, and the periodic
refresh of the Keepfold block in the rules files that already hold one."""

from __future__ import annotations

import contextlib
from pathlib import Path

from . import other_apps, rules
from .claude_code import ClaudeCode
from .codex_hermes import Codex, Hermes
from .files import START, _read
from .json_targets import (
    PASTE_COPILOT,
    PASTE_CURSOR,
    ClaudeDesktop,
    Gemini,
    JsonTarget,
    RuleJson,
    Windsurf,
)
from .other_apps import CLINE_ID, ROO_ID, Antigravity, LMStudio, OpenClaw, OpenCode, Zed
from .rules import Rules

__all__ = (
    "refresh_rules",
    "CURSOR_RULE",
    "CURSOR_HEAD",
    "VSCODE_RULE",
    "VSCODE_HEAD",
    "targets",
    "by_id",
    "SKILL_HOLDERS",
    "skill_clients",
)


def refresh_rules(base: dict | None) -> list[dict]:
    """The app's periodic check (each automatic chat-import pass, every 5 minutes): rewrite
    the Keepfold block where a rules file holds one and the pinned core changed since. Never
    adds a block; a file it cannot read, or a block it cannot build (a busy or unreadable
    vault), is skipped, so a passing error never strips the core. Rows of what it rewrote."""
    have = []
    for t in targets():
        try:
            if isinstance(t, Rules) and START in (_read(t.rule_path()) or ""):
                have.append(t)
        except OSError, ValueError:
            pass
    if base is None or not have:
        return []
    out = []
    for t in have:
        # the next pass tries again
        with contextlib.suppress(Exception):
            out += [
                {"id": t.id, "label": t.label, **r}
                for r in t._rule_write(True, rules.rule_block(base, t.CLIENT))
            ]
    return out


# The rules files that carry the Keepfold block. Cursor documents no global
# rules file (its User Rules live in its settings database; `.cursor/rules` is per project),
# so Keepfold keeps an always-applied rule at ~/.cursor/rules/keepfold.mdc: Cursor applies it in
# the home folder as a project; for every project the owner pastes packs.USE_TEXT into its
# User Rules (PASTE_CURSOR, docs/CONNECT.md). VS Code applies every `*.instructions.md` in the
# user profile's prompts folder to Copilot chats in any workspace
# (`.github/copilot-instructions.md` is per repository). Codex reads ~/.codex/AGENTS.md in
# every project.
CURSOR_RULE = (".cursor", "rules", "keepfold.mdc")
CURSOR_HEAD = "---\ndescription: About me, from Keepfold\nalwaysApply: true\n---\n"
VSCODE_RULE = ("prompts", "keepfold.instructions.md")
VSCODE_HEAD = '---\napplyTo: "**"\n---\n'


def _vscode_apps() -> list:
    """Cline, Roo Code and Trae: the VS Code family (Cherry Studio has no config file)."""
    return [
        # Cline in VS Code: globalStorage/<extension id>/settings/cline_mcp_settings.json, key
        # mcpServers: https://docs.cline.bot/mcp/configuring-mcp-servers and github.com/cline/cline
        # apps/vscode/src/core/storage/disk.ts (getMcpSettingsFilePath)
        JsonTarget(
            "cline",
            "Cline (VS Code)",
            lambda: (
                other_apps._vscode_user()
                / "globalStorage"
                / CLINE_ID
                / "settings"
                / "cline_mcp_settings.json"
            ),
            home=lambda: other_apps._vscode_user() / "globalStorage" / CLINE_ID,
        ),
        # Roo Code in VS Code: globalStorage/<extension id>/settings/mcp_settings.json, key
        # mcpServers (docs.roocode.com using-mcp-in-roo; RooCodeInc/Roo-Code McpHub.ts). Read
        # from docs, not run on a device
        JsonTarget(
            "roo-code",
            "Roo Code (VS Code)",
            lambda: (
                other_apps._vscode_user()
                / "globalStorage"
                / ROO_ID
                / "settings"
                / "mcp_settings.json"
            ),
            home=lambda: other_apps._vscode_user() / "globalStorage" / ROO_ID,
        ),
        # Trae (ByteDance), a VS Code fork: user data in <AppData>/Trae/User. UNCONFIRMED: the
        # global MCP file name mcp.json there is from memory, not from a doc available offline
        # (project scope .trae/mcp.json is the documented one). Check on a device
        JsonTarget(
            "trae",
            "Trae",
            lambda: other_apps._vscode_user("Trae") / "mcp.json",
            home=lambda: other_apps._vscode_user("Trae"),
        ),
        # Cherry Studio keeps its MCP servers in its own app database, not a config file, so it
        # has no target here: only a profile (profiles.py); the user imports the snippet in
        # Settings > MCP Servers > Add > Import from JSON
    ]


def targets() -> list:
    """Every supported AI app, in the order the page lists them."""
    h = Path.home
    return [
        ClaudeDesktop(),
        ClaudeCode(),
        Gemini(),
        Antigravity(),
        RuleJson(
            "cursor",
            "Cursor",
            lambda: h() / ".cursor" / "mcp.json",
            rule=lambda: h().joinpath(*CURSOR_RULE),
            head=CURSOR_HEAD,
            client="cursor-vscode",
            paste=PASTE_CURSOR,
        ),
        RuleJson(
            "vscode",
            "VS Code (Copilot)",
            lambda: other_apps._vscode_user() / "mcp.json",
            key="servers",
            extra={"type": "stdio"},
            rule=lambda: other_apps._vscode_user().joinpath(*VSCODE_RULE),
            head=VSCODE_HEAD,
            client="Visual Studio Code",
        ),
        Windsurf(),
        LMStudio(),
        Codex(),
        Hermes(),
        Zed(),
        *_vscode_apps(),
        # Copilot CLI: ~/.copilot/mcp-config.json; a stdio server is type "local" with tools:
        # https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-mcp-servers
        JsonTarget(
            "copilot-cli",
            "GitHub Copilot CLI",
            lambda: h() / ".copilot" / "mcp-config.json",
            home=lambda: h() / ".copilot",
            extra={"type": "local", "tools": ["*"]},
            paste=PASTE_COPILOT,
        ),
        # Junie, user scope ~/.junie/mcp/mcp.json, key mcpServers:
        # https://junie.jetbrains.com/docs/junie-cli-mcp-configuration.html
        JsonTarget(
            "junie",
            "JetBrains Junie",
            lambda: h() / ".junie" / "mcp" / "mcp.json",
            home=lambda: h() / ".junie",
        ),
        # OpenClaw and OpenCode: mcp.servers in their own config files (see other_apps.py)
        OpenClaw(),
        OpenCode(),
    ]


# MCP client name (lower case, a substring) -> the skill folders the app runs, by the names of
# toolkit.scan.SKILL_CLIENTS. An app named here is served only skills it holds; any other app
# (Claude Desktop, a local model) is not filtered, since nothing says what it can run.
SKILL_HOLDERS = (
    ("claude-code", {"claude"}),
    ("codex", {"codex", "agents"}),
    ("gemini", {"agents"}),
    ("claude-ai", set()),  # Claude Desktop runs none of the skill folders
)


def skill_clients(client: str) -> set[str] | None:
    """The skill folders the MCP `client` runs, or None when it is not one of SKILL_HOLDERS."""
    low = client.lower()
    return next((held for key, held in SKILL_HOLDERS if key in low), None)


def by_id() -> dict:
    """The supported apps by their `id` ("cursor", "codex", ...)."""
    return {t.id: t for t in targets()}
