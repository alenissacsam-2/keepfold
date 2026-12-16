"""Migration of what Keepfold wrote into other apps while it was called Cortex (0.6.1 and
older). This is the only place the old names are recognised: `migrate_old_entries` rewrites
them to what a fresh connect writes now, and `keepfold doctor` lists what is left."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from . import other_apps, rules
from .claude_code import ClaudeCode
from .codex_hermes import CodexToml, codex_text
from .files import END, NAME, START, _read, _servers, backup, load_json, write
from .json_targets import Gemini, JsonTarget
from .other_apps import PRIVATE
from .registry import VSCODE_HEAD, targets
from .rules import _OURS, Hooks, Rules, _hook_re, _ours, hook_change

__all__ = (
    "OLD_KEY",
    "OLD_START",
    "OLD_END",
    "OLD_HOOK",
    "OLD_PLUGIN",
    "OLD_MARKET",
    "OLD_RULES",
    "_OLD_BLOCK",
    "_OLD_CMD",
    "_OLD_WORD",
    "_old_ours",
    "_mcp_files",
    "_old_args",
    "_old_base",
    "_mrow",
    "_guarded",
    "_mig_json",
    "_mig_codex",
    "_swap_old_block",
    "_mig_block",
    "_mig_old_rule",
    "_mig_hooks",
    "_mig_plugin",
    "migrate_old_entries",
    "_migrate_app",
)


# ---- 0.6.1 migration ----------------------------------------------------------------------
# What Keepfold wrote into other apps while it was called Cortex (0.6.1 and older). This block
# is the only place the old names are recognised: migrate_old_entries rewrites them to what a
# fresh connect writes now, and `keepfold doctor` lists what is left (docs/design/v11/
# RENAME-PLAN.md, "AI apps"). Everything else (_OURS, keepfold.taint.EXCLUDED, the hook
# matchers) accepts only the new names.
OLD_KEY = "cortex"  # the MCP server key, and the name of the executable it ran
OLD_START = "<!-- cortex:start"  # " (added by the Cortex app; it removes this block) -->"
OLD_END = "<!-- cortex:end -->"
OLD_HOOK = _hook_re(OLD_KEY)  # `cortex prime-hook|taint --client codex|gemini`
OLD_PLUGIN, OLD_MARKET = "cortex@cortex", "cortex"  # the Claude Code plugin and its marketplace
# the rules files named after Cortex, with the front matter Keepfold gave them
OLD_RULES = {
    "cursor": (
        lambda: Path.home().joinpath(".cursor", "rules", "cortex.mdc"),
        "---\ndescription: About me, from Cortex\nalwaysApply: true\n---\n",
    ),
    "vscode": (
        lambda: other_apps._vscode_user().joinpath("prompts", "cortex.instructions.md"),
        VSCODE_HEAD,
    ),
}
_OLD_BLOCK = re.compile(
    re.escape(OLD_START) + r"[^\n]*-->.*?" + re.escape(OLD_END) + r"(\r?\n)?", re.DOTALL
)
_OLD_CMD = re.compile(r"""\bcortex(?:\.exe)?['"]?\s+(?:prime-hook|taint)\b""", re.IGNORECASE)
_OLD_WORD = re.compile(r"\bcortex\b", re.IGNORECASE)


def _old_ours(e) -> bool:
    """An MCP entry Keepfold wrote under the old name: it runs the `cortex` executable (by name
    or full path) as `mcp [--vault <folder>] [--private]` and sets no environment."""
    if not isinstance(e, dict) or e.get("env"):
        return False
    cmd, args = e.get("command"), e.get("args")
    if not isinstance(cmd, str) or not isinstance(args, list) or args[:1] != ["mcp"]:
        return False
    rest = [a for a in args[1:] if a != PRIVATE]
    exe = re.split(r"[\\/]", cmd.strip("\"' "))[-1].lower()
    return exe in (OLD_KEY, OLD_KEY + ".exe") and (
        rest == [] or (len(rest) == 2 and rest[0] == "--vault" and isinstance(rest[1], str))
    )


def _mcp_files(t) -> list[tuple[Path, str]]:
    j = t.json if isinstance(t, ClaudeCode) else t
    return [(p, j.key) for p in j.all_paths()] if isinstance(j, JsonTarget) else []


def _old_args(t) -> list | None:
    """The args (they name the vault) of the app's old Keepfold MCP entry, else None."""
    found = []
    for p, key in _mcp_files(t):
        try:
            found.append(_servers(load_json(p), key, p).get(OLD_KEY))
        except OSError, ValueError:
            pass
    if isinstance(t, CodexToml):
        try:
            found.append(
                (tomllib.loads(_read(t.path()) or "").get("mcp_servers") or {}).get(OLD_KEY)
            )
        except OSError, ValueError, AttributeError:
            pass
    return next((e["args"] for e in found if _old_ours(e)), None)


def _old_base(args: list | None) -> dict:
    """The entry a fresh connect writes (clients.server_entry): the installed Keepfold, with
    the old entry's args (its vault, LM Studio's --private), else the configured vault."""
    from keepfold import clients, taint

    cmd = clients.mcp_command()
    if args:
        return {"command": cmd, "args": list(args)}
    v = taint._vault_root()
    return clients.server_entry(cmd, v) if v else {"command": cmd, "args": ["mcp"]}


def _mrow(t, path, action: str, bak=None, note: str = "") -> dict:
    return {
        "app": t.label,
        "file": str(path) if path else "",
        "action": action,
        "backup": str(bak) if bak else "",
        "note": note,
    }


def _guarded(t, path: Path, fn) -> list[dict]:
    """fn()'s rows; on any error an "error" row when `path` mentions Cortex (a broken file with
    nothing old in it, a Zed settings.json with comments say, is none of this migration's)."""
    try:
        return fn()
    except Exception as e:  # noqa: BLE001  (one broken file never stops the others)
        try:
            old = _OLD_WORD.search(path.read_bytes().decode("utf-8", "replace"))
        except OSError:
            old = path.exists()
        return (
            [_mrow(t, path, "error", note=f"{e} Its old Cortex entries were not moved.")]
            if old
            else []
        )


def _mig_json(t, path: Path, key: str, dry_run: bool) -> list[dict]:
    data = load_json(path)
    servers = _servers(data, key, path)
    old = servers.get(OLD_KEY)
    if old is None:
        return []
    if not _old_ours(old):
        cmd = old.get("command") if isinstance(old, dict) else None
        return [
            _mrow(
                t,
                path,
                "left",
                note=f'"{key}" holds a "{OLD_KEY}" entry Keepfold did not '
                f"write (it runs {cmd!r}). Remove it, or point it at Keepfold, by hand.",
            )
        ]
    if NAME in servers:
        servers = {k: v for k, v in servers.items() if k != OLD_KEY}
        note = f'removed the old "{OLD_KEY}" entry; "{NAME}" was there already'
    else:
        j = t.json if isinstance(t, ClaudeCode) else t
        new = {
            **{k: v for k, v in old.items() if k not in ("command", "args")},
            **j.entry(_old_base(old["args"])),
        }
        servers = {
            (NAME if k == OLD_KEY else k): (new if k == OLD_KEY else v) for k, v in servers.items()
        }
        note = f'"{key}.{OLD_KEY}" is now "{key}.{NAME}"'
    if dry_run:
        return [_mrow(t, path, "moved", note=note)]
    data[key] = servers
    return [
        _mrow(
            t,
            path,
            "moved",
            write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n"),
            note,
        )
    ]


def _mig_codex(t, base, dry_run: bool) -> list[dict]:
    p = t.path()
    old = _read(p) or ""
    servers = tomllib.loads(old).get("mcp_servers")
    e = servers.get(OLD_KEY) if isinstance(servers, dict) else None
    if e is None:
        return []
    if not _old_ours(e):
        return [
            _mrow(
                t,
                p,
                "left",
                note=f"[mcp_servers.{OLD_KEY}] was not written by Keepfold "
                f"(it runs {e.get('command') if isinstance(e, dict) else e!r}). Remove it, "
                "or point it at Keepfold, by hand.",
            )
        ]
    text = codex_text(old, None, OLD_KEY)
    note = f"[mcp_servers.{OLD_KEY}] is now [mcp_servers.{NAME}]"
    if NAME in servers:
        note = f"removed the old [mcp_servers.{OLD_KEY}]; [mcp_servers.{NAME}] was there already"
    elif not dry_run:
        text = codex_text(
            text, {**{k: v for k, v in e.items() if k not in ("command", "args")}, **base()}
        )
    return [_mrow(t, p, "moved", None if dry_run else write(p, text), note)]


def _swap_old_block(raw: str, block: str | None) -> str:
    """`raw` with its first old Cortex block made the Keepfold block (`block`) in place, and any
    other old block (every one when `block` is None) taken out with its line end. The text
    around stays byte for byte, line ends included."""
    if raw.count(OLD_START) != raw.count(OLD_END):
        raise ValueError(
            "the old Cortex block's markers do not pair up; Keepfold left it "
            "untouched. Fix or remove the block by hand."
        )
    nl, first = "\r\n" if "\r\n" in raw else "\n", [block is not None]

    def sub(m: re.Match) -> str:
        if not first[0]:
            return ""
        first[0] = False
        return f"{START}\n{block}{END}".replace("\n", nl) + (m.group(1) or "")

    return _OLD_BLOCK.sub(sub, raw)


def _mig_block(t, path: Path, make_block, dry_run: bool) -> list[dict]:
    """The old block in a rules file (or GEMINI.md) becomes the Keepfold block where it stands;
    when the file holds a Keepfold block already, the old one only goes."""
    if not path.is_file():
        return []
    raw = path.read_bytes().decode("utf-8")
    if OLD_START not in raw and OLD_END not in raw:
        return []
    keep = START in raw
    note = (
        "removed the old Cortex block; the Keepfold block was there already"
        if keep
        else "the Cortex block is now the Keepfold block"
    )
    if dry_run:
        _swap_old_block(raw, None)  # markers that do not pair up: an error row
        return [_mrow(t, path, "moved", note=note)]
    new = _swap_old_block(raw, None if keep else make_block())
    return [_mrow(t, path, "moved", write(path, new), note)]


def _mig_old_rule(t, base, dry_run: bool) -> list[dict]:
    """A rules file named after Cortex: its block goes to the Keepfold rules file (as connect
    writes it); the old file goes too when nothing but Keepfold's front matter is left, else
    the owner's own text stays in it."""
    path, head = OLD_RULES[t.id][0](), OLD_RULES[t.id][1]
    if not path.is_file():
        return []
    raw = path.read_bytes().decode("utf-8")
    if OLD_START not in raw and OLD_END not in raw:
        return []  # the owner's own file under that name
    rest = _swap_old_block(raw, None)
    only_ours = rest.replace("\r\n", "\n").strip("\n") in ("", head.strip("\n"))
    note = f"the Cortex block is now in {t.rule_path()}" + (
        "" if only_ours else "; your own text stays in this file"
    )
    if dry_run:
        return [_mrow(t, path, "moved", note=note)]
    t._rule_write(
        True, rules.rule_block(base(), t.CLIENT)
    )  # an unreadable vault: stop before writing
    if only_ours:
        bak = backup(path)
        path.unlink()
    else:
        bak = write(path, rest)
    return [_mrow(t, path, "moved", bak, note)]


def _mig_hooks(t, base, dry_run: bool) -> list[dict]:
    """Keepfold's hooks under the old executable become the ones connect writes now; a hook
    that runs `cortex` in another form is the owner's and is left."""
    p = t.hook_path()
    hooks = load_json(p).get("hooks")
    if not isinstance(hooks, dict):
        return []
    groups = [g for lst in hooks.values() if isinstance(lst, list) for g in lst]
    rows = []
    if any(_ours(g, (OLD_HOOK,)) for g in groups):
        note = "the Cortex hooks now run Keepfold"
        if dry_run:
            rows.append(_mrow(t, p, "moved", note=note))
        else:
            new = hook_change(p, t.hook_groups(base()), (OLD_HOOK, _OURS))[1]
            rows.append(
                _mrow(
                    t,
                    p,
                    "moved",
                    write(p, json.dumps(new, indent=2, ensure_ascii=False) + "\n"),
                    note,
                )
            )
    hand = [
        h["command"]
        for g in groups
        if isinstance(g, dict) and not _ours(g, (OLD_HOOK,))
        for h in (g.get("hooks") if isinstance(g.get("hooks"), list) else [])
        if isinstance(h, dict)
        and isinstance(h.get("command"), str)
        and _OLD_CMD.search(h["command"])
    ]
    rows += [
        _mrow(
            t,
            p,
            "left",
            note=f"a hook Keepfold did not write runs {c!r}. Change "
            f"`{OLD_KEY}` to `{NAME}` in it by hand.",
        )
        for c in hand
    ]
    return rows


def _mig_plugin(t: ClaudeCode, base, dry_run: bool) -> list[dict]:
    """The Claude Code plugin cortex@cortex, which Keepfold installed with `claude plugin
    install`: through the same `claude` commands, keepfold@keepfold is installed first, then the
    old plugin and its marketplace are removed. Without `claude` it is only reported."""
    settings = Path.home() / ".claude" / "settings.json"
    plugins = load_json(settings).get("enabledPlugins")
    if not isinstance(plugins, dict):
        return []
    rows = [
        _mrow(
            t,
            settings,
            "left",
            note=f"the plugin {k} is not Keepfold's own "
            f"{OLD_PLUGIN}; if it is an old Keepfold, uninstall it and install "
            f"{t.PLUGIN} in Claude Code.",
        )
        for k in plugins
        if str(k).lower().startswith(OLD_KEY + "@") and k != OLD_PLUGIN
    ]
    if OLD_PLUGIN not in plugins:
        return rows
    how = (
        f"In Claude Code, type /plugin uninstall {OLD_PLUGIN} and /plugin marketplace remove "
        f"{OLD_MARKET}, then reinstall the plugin as {t.PLUGIN}: /plugin marketplace add "
        f"{t._source() or '<the Keepfold repo>'} and /plugin install {t.PLUGIN}, and restart "
        "Claude Code."
    )
    if plugins[OLD_PLUGIN] is not True:
        return rows + [
            _mrow(t, settings, "left", note=f"the old plugin {OLD_PLUGIN} is turned off. {how}")
        ]
    if not t._plugin_route():
        return rows + [_mrow(t, settings, "left", note=f"Keepfold cannot run `claude` here. {how}")]
    if t._no_git():
        raise ValueError(t.NO_GIT)
    note = f"the plugin {OLD_PLUGIN} is now {t.PLUGIN}"
    if dry_run:
        return rows + [_mrow(t, settings, "moved", note=note)]
    bak = backup(settings)
    t.apply(base())  # keepfold@keepfold first: a failed install leaves the old plugin working
    t._claude(["plugin", "uninstall", OLD_PLUGIN])
    try:
        t._claude(["plugin", "marketplace", "remove", OLD_MARKET])
    except ValueError:
        pass  # a marketplace that is gone already, or held by another plugin
    return rows + [_mrow(t, settings, "moved", bak, note)]


def migrate_old_entries(dry_run: bool = False) -> list[dict]:
    """Point every connection Keepfold made under its old name Cortex (0.6.1 and older) at the
    new names, the way a fresh connect writes them, through the connect writers above (a
    timestamped `*.keepfold-*.bak` of each changed file first, then an atomic replace):
    - MCP entries `cortex` (JSON configs, Claude Desktop, ~/.claude.json, Codex's TOML) become
      `keepfold`, running the installed Keepfold with the same vault; when a `keepfold` entry is
      there already, the old one only goes;
    - Codex's and Gemini CLI's hooks that ran `cortex prime-hook|taint` become Keepfold's;
    - an old `cortex:start/end` block in a rules file or GEMINI.md becomes the Keepfold block in
      place, the text around it byte for byte (no second block when a Keepfold one is there);
      the rules files named after Cortex (cortex.mdc, cortex.instructions.md) move to the new
      names;
    - the Claude Code plugin cortex@cortex becomes keepfold@keepfold through `claude`.
    An entry Keepfold did not write is left ("left"), a file it cannot read is never rewritten
    ("error"), and both say what to do; a second run finds nothing. Run it after the settings
    and vault moves (keepfold.migrate), so the rules blocks are built from the moved vault.
    `dry_run`: only report (keepfold doctor). Rows: {app, file, action (moved, nothing, left
    or error), backup ("" when none), note}; an app with nothing old gets one "nothing" row."""
    return [r for t in targets() for r in _migrate_app(t, dry_run)]


def _migrate_app(t, dry_run: bool) -> list[dict]:
    args = _old_args(t)

    def base() -> dict:
        return _old_base(args)

    rows = []
    for p, key in _mcp_files(t):
        rows += _guarded(t, p, lambda p=p, key=key: _mig_json(t, p, key, dry_run))
    if isinstance(t, CodexToml):
        rows += _guarded(t, t.path(), lambda: _mig_codex(t, base, dry_run))
    if isinstance(t, Hooks):
        rows += _guarded(t, t.hook_path(), lambda: _mig_hooks(t, base, dry_run))
    if isinstance(t, Rules):
        rows += _guarded(
            t,
            t.rule_path(),
            lambda: _mig_block(
                t, t.rule_path(), lambda: rules.rule_block(base(), t.CLIENT), dry_run
            ),
        )
    if isinstance(t, Gemini):
        rows += _guarded(t, t.md(), lambda: _mig_block(t, t.md(), lambda: t.BLOCK, dry_run))
    if t.id in OLD_RULES:
        rows += _guarded(t, OLD_RULES[t.id][0](), lambda: _mig_old_rule(t, base, dry_run))
    if isinstance(t, ClaudeCode):
        rows += _guarded(
            t, Path.home() / ".claude" / "settings.json", lambda: _mig_plugin(t, base, dry_run)
        )
    return rows or [_mrow(t, None, "nothing")]
