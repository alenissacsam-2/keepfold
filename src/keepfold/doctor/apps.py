"""Checks of the AI apps: which one runs Keepfold, leftover Cortex connections, each Claude
client's configuration and last call, duplicate servers, hidden process errors and the move
from Cortex."""

from __future__ import annotations

import json
import re
from pathlib import Path

from keepfold import ai_apps, crashlog
from keepfold.clients import claude_desktop_config_paths

from .system import app_place

__all__ = (
    "check_ai_apps",
    "check_old_connections",
    "check_mcp_tools",
    "check_forget_by_chat",
    "_base",
    "_is_keepfold_server",
    "_read_json",
    "_has_keepfold",
    "plugin_enabled",
    "last_calls",
    "_when",
    "check_clients",
    "check_hidden_errors",
    "check_duplicate_servers",
    "check_moved",
    "check_plugin_hooks",
)


def check_ai_apps() -> tuple[str, str, str, str]:
    """WARN when no AI app the app's Connect section lists has a `keepfold` entry."""
    name = "AI app connected"
    on = [t.label for t in ai_apps.targets() if t.connected()]
    if on:
        return "PASS", name, ", ".join(on), ""
    return (
        "WARN",
        name,
        "no AI app runs Keepfold yet, so nothing reads or records anything",
        f"Open Keepfold from {p} and tick an app under Connect AI apps."
        if (p := app_place())
        else "Run `keepfold app` and tick an app under Connect, or `keepfold setup`.",
    )


def check_old_connections() -> tuple[str, str, str, str]:
    """WARN while an AI app still holds an entry under the old name Cortex (an MCP entry,
    a hook, a rules block, the cortex@cortex plugin): targets.migrate_old_entries, dry run."""
    name = "Old Cortex connections"
    try:
        rows = [r for r in ai_apps.migrate_old_entries(dry_run=True) if r["action"] != "nothing"]
    except Exception as e:  # noqa: BLE001  (a check never stops doctor)
        return "WARN", name, f"could not check: {e}", ""
    if not rows:
        return "PASS", name, "none left", ""
    return (
        "WARN",
        name,
        "; ".join(f"{r['app']}: {r['file']}" for r in rows),
        " ".join(
            dict.fromkeys(
                (
                    f"{r['app']}: run `keepfold migrate` to move it ({r['note']})."
                    if r["action"] == "moved"
                    else f"{r['app']}: {r['note']}"
                )
                for r in rows
            )
        ),
    )


def _base(s) -> str:
    """File name of a Windows or POSIX path, whatever OS reads it."""
    return re.split(r"[\\/]", str(s))[-1].casefold()


def _is_keepfold_server(entry) -> bool:
    if not isinstance(entry, dict):
        return False
    base = _base
    args = entry.get("args") if isinstance(entry.get("args"), list) else []
    return base(entry.get("command", "")).startswith("keepfold") or (
        "mcp" in args and any(base(a).startswith("keepfold") for a in args)
    )


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError, ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _has_keepfold(path: Path) -> bool:
    """`path`'s mcpServers hold a Keepfold server."""
    servers = _read_json(path).get("mcpServers")
    return isinstance(servers, dict) and any(_is_keepfold_server(e) for e in servers.values())


def plugin_enabled(settings: Path | None = None) -> bool:
    """True when ~/.claude/settings.json enables a `keepfold@...` Claude Code plugin."""
    settings = settings or Path.home() / ".claude" / "settings.json"
    plugins = _read_json(settings).get("enabledPlugins")
    return isinstance(plugins, dict) and any(
        str(k).startswith("keepfold@") and v is True for k, v in plugins.items()
    )


def last_calls(root: Path) -> dict[str, float]:
    """Client name -> the time (epoch s) of its latest call, from the marks the server writes
    (tools.engine.SEEN: one file per client, its mtime the call, rewritten at most once a
    minute)."""
    out = {}
    for p in (Path(root) / ".keepfold" / "clients").glob("*.txt"):
        try:
            out[p.read_text(encoding="utf-8").strip() or p.stem] = p.stat().st_mtime
        except OSError:
            continue
    return out


def _when(t: float | None) -> str:
    from datetime import datetime

    return f"last call {datetime.fromtimestamp(t):%Y-%m-%d %H:%M}" if t else "no call recorded yet"


def _latest_call(seen: dict[str, float], chat: bool) -> float | None:
    """The newest call of a Claude client: the Chat tab names itself claude-ai, Code
    claude-code (`seen`: lower-cased client name -> time)."""
    times = [t for k, t in seen.items() if "claude" in k and ("claude-code" in k) != chat]
    return max(times, default=None)


def _desktop_row(paths: list[Path], have: list[str], t: float | None) -> tuple[str, str, str, str]:
    """The Claude Desktop (Chat) row: `paths` its config files, `have` those holding Keepfold,
    `t` the time of its last call."""
    name = "Claude Desktop (Chat)"
    if not paths:
        return "PASS", name, "not installed", ""
    if not have:
        return (
            "WARN",
            name,
            f"Keepfold is not in {paths[0]}, so its chats are not logged",
            "Tick Claude Desktop under Connect in the Keepfold app (or run "
            "`keepfold setup`), then quit Claude Desktop from the tray and open it "
            "again.",
        )
    return (
        "PASS" if t else "WARN",
        name,
        f"Keepfold in {'; '.join(have)}; {_when(t)}",
        ""
        if t
        else "Quit Claude Desktop from the tray, open it again and start "
        "a new chat; if no call shows up, see docs/INSTALL.md (Troubleshooting).",
    )


def _code_route(plugin: bool, entry: bool, in_desktop_config: bool) -> str:
    """How Keepfold reaches Claude Code ("" when it does not)."""
    if plugin:
        return "plugin"
    if entry:
        return "~/.claude.json"
    return "the desktop config only (its Code tab)" if in_desktop_config else ""


def _code_fix(plugin: bool, hook: bool) -> str:
    """What to do when Claude Code is not fully connected."""
    if plugin and hook:
        return (
            "Restart Claude Code and start a new chat; if no call shows up, see "
            "docs/INSTALL.md (Troubleshooting)."
        )
    return (
        "Tick Claude Code under Connect in the Keepfold app: it installs the Keepfold "
        "plugin, which brings the server and the prime hook. Its chats are saved "
        "from their transcripts either way."
    )


def _code_row(
    settings: Path, in_desktop_config: bool, t: float | None
) -> tuple[str, str, str, str]:
    """The Claude Code row: how Keepfold reaches it, the prime hook and the last call."""
    name = "Claude Code"
    if not ai_apps.ClaudeCode().detect():  # the app's test: `claude` on PATH counts too
        return "PASS", name, "not installed", ""
    plugin = plugin_enabled(settings)
    entry = _has_keepfold(Path.home() / ".claude.json")
    hook = plugin or "prime-hook" in json.dumps(_read_json(settings).get("hooks") or {})
    how = _code_route(plugin, entry, in_desktop_config)
    detail = (
        f"Keepfold from {how}" if how else "Keepfold not configured"
    ) + f"; prime hook {'installed' if hook else 'missing'}; {_when(t)}"
    if bool(how) and hook and t:
        return "PASS", name, detail, ""
    return "WARN", name, detail, _code_fix(plugin, hook)


def check_clients(
    root: Path, settings: Path | None = None, desktop_configs: list[Path] | None = None
) -> list[tuple[str, str, str, str]]:
    """Per Claude client: Keepfold configured, the Claude Code prime hook, and its last call."""
    seen = {k.casefold(): t for k, t in last_calls(root).items()}
    paths = claude_desktop_config_paths() if desktop_configs is None else desktop_configs
    have = [str(p) for p in paths if _has_keepfold(p)]
    settings = settings or Path.home() / ".claude" / "settings.json"
    return [
        _desktop_row(paths, have, _latest_call(seen, chat=True)),
        _code_row(settings, bool(have), _latest_call(seen, chat=False)),
    ]


def check_mcp_tools(root: Path) -> tuple[str, str, str, str]:
    """Which MCP tool set AI apps get: the default (`mcp.tools`, else by edition) and each
    profile that sets its own."""
    from keepfold import flags, profiles
    from keepfold.vault import Vault

    own = [
        f"{p['match']}={p['tools']}"
        for p in profiles.load(Vault(root))["profiles"]
        if p.get("tools")
    ]
    detail = f"{profiles.tool_set(flags.mcp_tools())} by default"
    return "PASS", "MCP tool set", detail + (f"; {', '.join(own)}" if own else ""), ""


def check_forget_by_chat(root: Path) -> tuple[str, str, str, str]:
    """Can a forget an AI app proposes be confirmed by a yes in Claude Code? It can when the MCP
    server saw Claude Code's session id at its last proposal, or the hook's one-session fallback
    found the chat; else only the app's Approve card removes it."""
    from keepfold import forget_ask
    from keepfold.vault import Vault

    name = "Forget by chat"
    got = forget_ask.link_state(Vault(root))
    if got is None:
        return "PASS", name, "no forget proposed from Claude Code yet", ""
    how = got[0]
    if how == "env":
        return "PASS", name, "a yes in Claude Code confirms a forget (session id seen)", ""
    if how == "fallback":
        return "PASS", name, "a yes confirms a forget (found by the only active chat)", ""
    return (
        "WARN",
        name,
        "the last proposal could not find its chat, so only Approve in the Keepfold app confirms",
        "Claude Code does not pass its session id to the MCP server; the app's Needs you card "
        "still works",
    )


def check_hidden_errors() -> tuple[str, str, str, str]:
    """WARN when a hook or the MCP server crashed in the last 7 days (crashlog: type and
    place only, never a message)."""
    name, rows = "Hidden process errors", crashlog.recent()
    if not rows:
        return "PASS", name, "none in the last 7 days", ""
    where, typ = rows[-1]
    return (
        "WARN",
        name,
        f"{len(rows)} in the last 7 days; newest: {where}, {typ}",
        f"A hook or the server failed without telling you. See {crashlog.path()} (it holds "
        "no note text) and report the line.",
    )


def check_duplicate_servers(
    settings: Path | None = None, desktop_configs: list[Path] | None = None
) -> tuple[str, str, str, str]:
    """WARN when the Claude Code plugin and a desktop-config entry both register Keepfold."""
    name = "One Keepfold server per client"
    plugin_on = plugin_enabled(settings)
    desktop = [
        str(p)
        for p in (claude_desktop_config_paths() if desktop_configs is None else desktop_configs)
        if _has_keepfold(p)
    ]
    if plugin_on and desktop:
        return (
            "WARN",
            name,
            "the Claude Code plugin and the desktop config "
            f"({'; '.join(desktop)}) both register Keepfold; the desktop app's Code tab loads "
            "both, so every tool and session is duplicated there",
            "Keep both if you use them: Claude Chat needs the desktop entry and the Claude "
            "Code CLI needs the plugin. In the desktop Code tab, expect two copies.",
        )
    return "PASS", name, "plugin" if plugin_on else ("desktop config" if desktop else "none"), ""


def check_moved(root: Path | None) -> list[tuple[str, str, str, str]]:
    """The "Moved from Cortex" row (keepfold.migrate.status: done, nothing to move, not moved yet,
    both folders), and a WARN while a CORTEX_* variable is set (Keepfold reads only KEEPFOLD_*)."""
    from keepfold import migrate

    state, value, fix = migrate.status(root)
    rows = (
        []
        if value == "nothing to move"
        else [  # only for people who had Cortex
            ("PASS" if state == "ok" else "WARN", "Moved from Cortex", value, fix)
        ]
    )
    if old := migrate.old_env():
        rows.append(
            (
                "WARN",
                "Old setting names",
                ", ".join(old) + " still set",
                "Rename "
                + ", ".join(f"{k} to KEEPFOLD_{k[len('CORTEX_') :]}" for k in old)
                + ": Keepfold no longer reads the CORTEX_ names.",
            )
        )
    return rows


def _hook_keys(hooks_json: Path) -> set[tuple[str, str, str]]:
    """Every (event, matcher, command) a hooks.json registers."""
    out = set()
    for event, groups in (_read_json(hooks_json).get("hooks") or {}).items():
        for g in groups if isinstance(groups, list) else []:
            for h in g.get("hooks") or []:
                out.add((event, g.get("matcher", ""), h.get("command", "")))
    return out


def _hook_label(key: tuple[str, str, str]) -> str:
    event, matcher, command = key
    if "skill-hook" in command:
        return "skill_use hook"
    return "file guard hook" if "file-guard" in command else f"{event} {matcher}".strip()


def check_plugin_hooks() -> list[tuple[str, str, str, str]]:
    """WARN when the installed Claude Code plugin lacks a hook this Keepfold ships (files only;
    `claude` never runs). Codex and Gemini get a PASS note: they have no Skill hook."""
    rows = []
    assets = Path(__file__).parent.parent / "assets"  # copies of plugin/hooks and its version
    entries = _read_json(Path.home() / ".claude" / "plugins" / "installed_plugins.json")
    found = (entries.get("plugins") or {}).get("keepfold@keepfold")
    if isinstance(found, list) and found:
        name, got = "Claude Code plugin hooks", found[0]
        old = str(got.get("version", "?"))
        new = (assets / "plugin_version.txt").read_text("utf-8").strip()
        have = _hook_keys(Path(str(got.get("installPath", ""))) / "hooks" / "hooks.json")
        missing = sorted(_hook_label(k) for k in _hook_keys(assets / "plugin_hooks.json") - have)
        fix = (
            "Run `claude plugin marketplace update keepfold`, then "
            "`claude plugin update keepfold@keepfold`, and restart Claude Code."
        )
        if missing:
            detail = f"plugin {old} (this Keepfold ships {new}) lacks: " + ", ".join(missing)
            rows.append(("WARN", name, detail, fix))
        elif old != new:
            detail = f"plugin {old}, this Keepfold ships {new}; update it"
            rows.append(("WARN", name, detail, fix))
        else:
            rows.append(("PASS", name, f"plugin {old}, hooks match", ""))
    if any(t.id in ("codex", "gemini") and t.connected() for t in ai_apps.targets()):
        rows.append(
            (
                "PASS",
                "Skill use in Codex and Gemini",
                "skill use is recorded only when the AI logs it (no Skill hook there)",
                "",
            )
        )
    return rows
