"""The Claude Code connector: the Keepfold plugin through the `claude` CLI when it can run,
else an entry in `~/.claude.json`."""

from __future__ import annotations

from pathlib import Path

from keepfold.update import CHECKOUT, REPO

from . import files
from .files import _row
from .json_targets import PASTE_CODE, JsonTarget
from .rules import Hooks, _prime, hook_change, hook_command

__all__ = (
    "marketplace",
    "ClaudeCode",
    "CHECKOUT",
    "REPO",
)


def marketplace() -> str | None:
    """Where `claude plugin marketplace add` points: this source checkout, else the published
    repo; None while neither exists."""
    if (CHECKOUT / ".claude-plugin" / "marketplace.json").is_file():
        return str(CHECKOUT)
    return None if "<" in REPO else REPO


class ClaudeCode:
    """Claude Code: the Keepfold plugin (MCP server, /keepfold skill and hooks) through the `claude`
    CLI when it is on PATH and the marketplace source is known; else an `mcpServers` entry in
    `~/.claude.json` (no skills or hooks then: `paste` asks for packs.USE_TEXT in CLAUDE.md).
    A marketplace on GitHub is cloned with git, so that route needs git first."""

    id, label = "claude-code", "Claude Code"
    note = (
        "Restart Claude Code after a change: open a new terminal, or quit the Claude desktop "
        "app from the tray and open it again for its Code tab. The plugin brings the "
        "/keepfold skill and the hooks too."
    )
    PLUGIN = "keepfold@keepfold"
    NO_GIT = (
        "Claude Code needs Git to download the Keepfold plugin from GitHub. Install Git "
        "(Install Git under Setup or Status, or git-scm.com), then Apply again."
    )

    def __init__(self):
        self.json = JsonTarget(
            "claude-code-json", "Claude Code", lambda: Path.home() / ".claude.json", home=Path.home
        )

    def paths(self) -> list[Path]:
        return (
            [Path.home() / ".claude" / "settings.json"]
            if self._plugin_route()
            else self.json.paths()
        )

    def _source(self) -> str | None:
        return marketplace()

    def _plugin_route(self) -> bool:
        return files._which("claude") is not None and self._source() is not None

    def commands(self) -> list[list[str]]:
        return [
            ["plugin", "marketplace", "add", str(self._source())],
            ["plugin", "install", self.PLUGIN],
        ]

    def _plugin_on(self) -> bool:
        from keepfold import doctor

        return doctor.plugin_enabled()

    def _no_git(self) -> bool:
        """The marketplace is the GitHub repo (no source checkout here), which `claude plugin
        marketplace add` clones with git, and git is not on the PATH `claude` runs with (a new
        Windows laptop): a Program Files git that PATH misses does not help the clone."""
        src = self._source()
        return src is not None and not Path(src).is_dir() and files._which("git") is None

    @property
    def paste(self) -> str:
        """Where USE_TEXT goes: only on the ~/.claude.json route, which brings no hooks."""
        return "" if self._plugin_on() or self._plugin_route() else PASTE_CODE

    def detect(self) -> bool:
        return (
            files._which("claude") is not None
            or (Path.home() / ".claude").is_dir()
            or (Path.home() / ".claude.json").is_file()
        )

    def connected(self) -> bool:
        return self._plugin_on() or self.json.connected()

    def snippet(self, base: dict) -> str:
        if self._plugin_route():
            return "\n".join("claude " + " ".join(c) for c in self.commands())
        return self.json.snippet(base)

    def hook_path(self) -> Path:
        return Path.home() / ".claude" / "settings.json"

    def hook_groups(self, base: dict) -> dict:
        """A joined team's prompt hooks, written into settings.json only without the plugin
        (with it, the plugin's own `keepfold prime-hook` runs the team's hook)."""

        def hook(s: int) -> dict:
            return {
                "type": "command",
                "timeout": s,
                "command": hook_command(base, f"{_prime(base)} --client claude-code"),
            }

        return {
            "UserPromptSubmit": [{"hooks": [hook(30)]}],
            "SessionStart": [{"matcher": "compact|resume|clear", "hooks": [hook(30)]}],
            "PreCompact": [{"hooks": [hook(10)]}],
        }

    def _team_hooks(self, groups: dict | None, dry_run: bool = False) -> list[dict]:
        """The settings.json rows for a team's hooks (`groups`; None: taken out again). A file that
        is not plain JSON is left, and says so: no team hook then, which the join reports."""
        if not dry_run:
            return Hooks._hook_write(self, groups)
        change, new = hook_change(self.hook_path(), groups)
        return [_row(self.hook_path(), change, "the Keepfold hooks")] if new is not None else []

    def plan(self, add: bool, base: dict | None = None) -> list[dict]:
        if not add:
            return self._plan_remove()
        if hasattr(base, "hook"):  # a joined team: the entry and hooks, never the plugin
            return self._plan_team(base)
        return self._plan_add(base)

    def _plan_team(self, base: dict) -> list[dict]:
        if self._plugin_on():  # its `keepfold mcp` and `prime-hook` hand over to the team
            return []
        return self.json.plan(True, base) + self._team_hooks(self.hook_groups(base), True)

    def _plan_add(self, base: dict | None) -> list[dict]:
        settings = Path.home() / ".claude" / "settings.json"
        if self._plugin_on():
            return []
        if not self._plugin_route():
            return self.json.plan(True, base)
        if self._no_git():
            return [_row(settings, "error", self.NO_GIT)]
        runs = "; ".join("claude " + " ".join(c) for c in self.commands())
        return [_row(settings, "add", "runs: " + runs)]

    def _plan_remove(self) -> list[dict]:
        settings = Path.home() / ".claude" / "settings.json"
        out = []
        if self._plugin_on() and files._which("claude"):
            out.append(_row(settings, "remove", f"runs: claude plugin uninstall {self.PLUGIN}"))
        out += self.json.plan(False)
        if self._has_team_hooks():
            out += self._team_hooks(None, True)
        return out

    def _claude(self, args: list[str]) -> dict:
        ok, out = files._run([str(files._which("claude")), *args])
        if not ok:
            raise ValueError(f"claude {' '.join(args)} failed: {out[-300:]}")
        return _row(Path.home() / ".claude" / "settings.json", "ran", "claude " + " ".join(args))

    def apply(self, base: dict) -> list[dict]:
        if hasattr(base, "hook"):  # a joined team: ~/.claude.json and settings.json
            if self._plugin_on():  # the plugin carries the team (taint.to_team): one server
                return []
            hook_change(self.hook_path(), self.hook_groups(base))  # unreadable: stop before writing
            return self.json.apply(base) + self._team_hooks(self.hook_groups(base))
        if self._plugin_on():
            return []
        if self._plugin_route():
            if self._no_git():
                raise ValueError(self.NO_GIT)
            return [self._claude(c) for c in self.commands()]
        return self.json.apply(base)

    def remove(self) -> list[dict]:
        out = (
            [self._claude(["plugin", "uninstall", self.PLUGIN])]
            if self._plugin_on() and files._which("claude")
            else []
        )
        return out + self.remove_team()

    def remove_team(self) -> list[dict]:
        """Keepfold's `~/.claude.json` entry and settings.json hooks out; the plugin stays."""
        return [r for r in self.json.remove() if r["change"] != "none"] + (
            self._team_hooks(None) if self._has_team_hooks() else []
        )

    def _has_team_hooks(self) -> bool:
        try:
            return hook_change(self.hook_path(), None)[1] is not None
        except OSError, ValueError:
            return False
