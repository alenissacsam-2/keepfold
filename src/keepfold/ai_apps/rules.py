"""The two things a connector can add besides its MCP entry: a marked Keepfold block in a rules
file (`Rules`) and Keepfold's prompt and after-tool hooks in a JSON hooks config (`Hooks`).
Both are mixins that extend a target's `plan`, `apply` and `remove`."""

from __future__ import annotations

import copy
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from .files import NAME, START, _read, _row, backup, block_text, json_text, load_json, write

__all__ = (
    "_vault_of",
    "rule_block",
    "Rules",
    "_hook_re",
    "_OURS",
    "Override",
    "_prime",
    "hook_command",
    "_ours",
    "hook_change",
    "Hooks",
)


def _vault_of(base: dict | None) -> Path | None:
    """The vault folder an entry (`clients.server_entry`) points at."""
    args = list((base or {}).get("args") or [])
    i = args.index("--vault") + 1 if "--vault" in args else 0
    return Path(args[i]) if 0 < i < len(args) else None


def rule_block(base: dict | None, client: str = "") -> str:
    """packs.rule_block for the vault `base` points at, within the owner's profile for the MCP
    `client` name (keepfold.profiles, as over MCP); the prime line alone without a vault. Raises
    when the vault cannot be read (busy, a bad profiles.json): a block without the core would
    strip it from every rules file."""
    from keepfold import flags, packs, profiles
    from keepfold.vault import Vault

    root = _vault_of(base)
    v = Vault(root) if root and (root / ".keepfold").is_dir() else None
    return packs.rule_block(
        v,
        scopes=profiles.scopes_for(profiles.load(v), client) if v else None,
        lessons=flags.rules_lessons(),
    )


if TYPE_CHECKING:

    class _Applier:
        """What `Rules` and `Hooks` reach through `super()`: the target they are mixed into
        (a JsonTarget, CodexToml, ...) plans, applies and removes its own entry first."""

        def plan(self, add: bool, base: dict | None = None) -> list[dict]: ...
        def apply(self, base: dict) -> list[dict]: ...
        def remove(self) -> list[dict]: ...
else:
    _Applier = object


class Rules(_Applier):
    """A target that also keeps the Keepfold block (`rule_block`: the pinned core and the line
    asking for keepfold_prime) in a Markdown rules file its app reads in every chat. Apply adds
    or refreshes the block, remove takes out only the block (a file left empty goes, after its
    backup). RULE_HEAD: front matter a new file gets above the block. CLIENT: the name the
    app gives itself over MCP, whose profile (keepfold.profiles) scopes the block."""

    RULE_HEAD = ""
    CLIENT = ""

    def rule_path(self) -> Path:
        raise NotImplementedError

    def _rule_change(self, add: bool, block: str | None) -> tuple[str, str | None]:
        """(change, new text or None) for the rules file."""
        p = self.rule_path()
        new = block_text(p, block if add else None, self.RULE_HEAD)
        had = START in (_read(p) or "")
        return ("remove" if not add else "update" if had else "add"), new

    def plan(self, add: bool, base: dict | None = None) -> list[dict]:
        out = super().plan(add, base)
        try:
            change, new = self._rule_change(add, rule_block(base, self.CLIENT) if add else None)
            if new is not None:
                out.append(_row(self.rule_path(), change, "the Keepfold block"))
        except Exception as e:  # noqa: BLE001  (rule_block's VaultError too: shown, not written)
            out.append(_row(self.rule_path(), "error", str(e)))
        return out

    def _rule_write(self, add: bool, block: str | None) -> list[dict]:
        p = self.rule_path()
        change, new = self._rule_change(add, block)
        if new is None:
            return []
        if new:
            write(p, new)
        else:  # only Keepfold's block (and its own front matter) was in it
            backup(p)
            p.unlink()
        return [_row(p, change, "the Keepfold block")]

    def apply(self, base: dict) -> list[dict]:
        block = rule_block(base, self.CLIENT)  # an unreadable vault: stop before writing
        return super().apply(base) + self._rule_write(True, block)

    def remove(self) -> list[dict]:
        return super().remove() + self._rule_write(False, None)


def _hook_re(name: str) -> re.Pattern:
    """A hook command that runs the `name` executable (in any folder, quoted or not, `.exe` or
    not) with `prime-hook`, `taint` or (a joined team) `business hook`, and `--client <app>`, as
    hook_command writes it."""
    return re.compile(
        r"""(?:^|[\\/\s"'&])""" + name + r"""[\w.-]*['"]?\s(?:prime-hook|taint|"""
        r"business hook) --client (?:codex|gemini|claude-code)$",
        re.IGNORECASE,
    )


# Keepfold's hooks in an app's config: any hook whose command runs `keepfold prime-hook` or
# `keepfold taint` with `--client <app>` (hook_command writes it so). The new name only: the old
# one is migrate_old_entries' (OLD_HOOK).
_OURS = _hook_re(NAME)


class Override(dict):
    """A different entry for the apps (a joined team): `command` and `args` as `server_entry`
    makes them (a plain dict in every file it is written to), and `hook`, the subcommand the
    apps' prompt hooks run instead of `prime-hook` (`business hook`)."""

    def __init__(self, command: str, args: list[str], hook: str):
        super().__init__(command=command, args=list(args))
        self.hook = hook


def _prime(base: dict) -> str:
    """The subcommand of an app's prompt hook: `prime-hook`, or an Override's."""
    return getattr(base, "hook", None) or "prime-hook"


def hook_command(base: dict, args: str, powershell: bool = False) -> str:
    """The shell line that runs `base`'s keepfold executable with `args`. On Windows, Gemini CLI
    runs hook commands in PowerShell and Codex CLI in cmd.exe."""
    exe = str(base["command"])
    if sys.platform != "win32":
        import shlex

        return f"{shlex.quote(exe)} {args}"
    if powershell:
        return "& '" + exe.replace("'", "''") + f"' {args}"
    return f'"{exe}" {args}'


def _ours(group, pats=(_OURS,)) -> bool:
    hooks = group.get("hooks") if isinstance(group, dict) else None
    return isinstance(hooks, list) and any(
        isinstance(h, dict)
        and isinstance(h.get("command"), str)
        and any(p.search(h["command"]) for p in pats)
        for h in hooks
    )


def _drop_our_groups(hooks: dict, pats) -> bool:
    """Take Keepfold's groups out of every event list in `hooks` (an event left empty goes);
    whether there were any."""
    had = False
    for event, groups in list(hooks.items()):
        if isinstance(groups, list) and any(_ours(g, pats) for g in groups):
            had = True
            if keep := [g for g in groups if not _ours(g, pats)]:
                hooks[event] = keep
            else:
                del hooks[event]
    return had


def _add_groups(hooks: dict, groups: dict, path: Path) -> None:
    """Append Keepfold's `groups` ({event: [group]}) to the event lists of `hooks`."""
    for event, added in groups.items():
        current = hooks.setdefault(event, [])
        if not isinstance(current, list):
            raise ValueError(f'{path}: "hooks.{event}" is not a list; Keepfold left it untouched.')
        current.extend(added)


def hook_change(path: Path, groups: dict | None, pats=(_OURS,)) -> tuple[str, dict | None]:
    """(change, the file's data after it, or None when it would not change) for `path` with
    Keepfold's hook groups taken out of its `hooks` and `groups` ({event: [group]}; None: none)
    added. ValueError, the file untouched, when it is not a JSON object or `hooks` (or an
    event's list Keepfold adds to) is not the shape the app documents. `pats`: the hook
    commands that count as Keepfold's (migrate_old_entries adds OLD_HOOK)."""
    data = load_json(path)
    new = copy.deepcopy(data)
    hooks = new.get("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError(f'{path}: "hooks" is not an object; Keepfold left it untouched.')
    had = _drop_our_groups(hooks, pats)
    _add_groups(hooks, groups or {}, path)
    if hooks:
        new["hooks"] = hooks
    elif had:  # emptied by taking Keepfold's out (an empty `hooks` the owner wrote stays)
        new.pop("hooks", None)
    if new == data:
        return "none", None
    return ("remove" if groups is None else "update" if had else "add"), new


class Hooks(_Applier):
    """A target whose app runs `keepfold prime-hook --client <app>` on each prompt (and
    `keepfold taint` after a tool) from a JSON hooks config: Apply adds or refreshes Keepfold's
    hook groups, Remove takes out only those (a file left `{}` goes, after its backup)."""

    def hook_path(self) -> Path:
        raise NotImplementedError

    def hook_groups(self, base: dict) -> dict:
        raise NotImplementedError

    def plan(self, add: bool, base: dict | None = None) -> list[dict]:
        out, p = super().plan(add, base), self.hook_path()
        try:
            change, new = hook_change(p, self.hook_groups(base) if add else None)
            if new is not None:
                out.append(_row(p, change, "the Keepfold hooks"))
        except (OSError, ValueError) as e:
            if not any(r["file"] == str(p) and r["change"] == "error" for r in out):
                out.append(_row(p, "error", str(e)))
        return out

    def _hook_write(self, groups: dict | None) -> list[dict]:
        p = self.hook_path()
        change, new = hook_change(p, groups)
        if new is None:
            return []
        if new:
            write(p, json_text(new))
        else:  # only Keepfold's hooks were in it
            backup(p)
            p.unlink()
        return [_row(p, change, "the Keepfold hooks")]

    def apply(self, base: dict) -> list[dict]:
        hook_change(self.hook_path(), self.hook_groups(base))  # unreadable: stop before writing
        return super().apply(base) + self._hook_write(self.hook_groups(base))

    def remove(self) -> list[dict]:
        hook_change(self.hook_path(), None)
        return super().remove() + self._hook_write(None)
