"""Connectors that write a text format of their own: Codex CLI (TOML) and Hermes Agent (YAML).
Both edit the one `keepfold` entry and leave every other line of the file as it was."""

from __future__ import annotations

import copy
import json
import os
import re
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from . import files
from .files import NAME, _read, _row, write
from .rules import Hooks, Rules, _prime, hook_command

__all__ = (
    "_TABLE",
    "_server_table",
    "_toml_value",
    "_TextFileTarget",
    "codex_text",
    "CodexToml",
    "Codex",
    "hermes_home",
    "_yaml",
    "hermes_text",
    "HermesYaml",
    "Hermes",
)


_TABLE = re.compile(r"^\s*\[")


def _server_table(name: str) -> re.Pattern:
    """The header line of `[mcp_servers.<name>]` or of one of its sub-tables."""
    return re.compile(
        r"""^\s*\[\s*mcp_servers\s*\.\s*(?:""" + f"""{name}|"{name}"|'{name}'"""
        r""")\s*(?:\.[^\]]*)?\]\s*(?:#.*)?$"""
    )


def _toml_value(v) -> str:
    # a JSON string or array of strings is valid TOML (basic strings, \\ \" \uXXXX escapes)
    return json.dumps(v, ensure_ascii=False)


def _entry_line(name: str, prefix: str) -> re.Pattern:
    """A line that starts the entry inline: `<prefix>keepfold = {...}` or `<prefix>keepfold.k =`."""
    quoted = f"""(?:{name}|"{name}"|'{name}')"""
    return re.compile(rf"^\s*{prefix}{quoted}\s*[.=]")


def _without_server_table(old: str, name: str) -> str:
    """`old` with the `[mcp_servers.<name>]` table and its sub-tables dropped, line by line, so
    every other byte stays as it was. The entry written inline is dropped too: `keepfold = {...}`
    or `keepfold.k = v` lines under `[mcp_servers]`, and `mcp_servers.keepfold... = ` lines before
    the first table. (An inline `mcp_servers = {...}` holding it stays: `codex_text` refuses.)"""
    keep, skipping, section = [], False, ""
    table, servers = _server_table(name), re.compile(r"^\s*\[\s*mcp_servers\s*\]\s*(?:#.*)?$")
    inline = {
        "mcp_servers": _entry_line(name, ""),
        "": _entry_line(name, r"mcp_servers\s*\.\s*"),
    }
    for line in old.splitlines(keepends=True):
        if _TABLE.match(line):
            skipping = bool(table.match(line))
            section = "mcp_servers" if servers.match(line) else "other"
        elif section in inline and inline[section].match(line):
            continue
        if not skipping:
            keep.append(line)
    return "".join(keep).rstrip("\n")


def _with_server_table(text: str, name: str, entry: dict | None) -> str:
    """`text` (already without the table) with `entry` appended as `[mcp_servers.<name>]`."""
    if entry is None:
        return text + "\n" if text.strip() else text
    block = f"[mcp_servers.{name}]\n" + "".join(
        f"{k} = {_toml_value(v)}\n" for k, v in entry.items()
    )
    return (text + "\n\n" if text.strip() else "") + block


def _wanted_toml(before: dict, name: str, entry: dict | None) -> dict:
    """The data `before` should parse to once `name` is set to `entry` (None: dropped)."""
    want = copy.deepcopy(before)
    servers = want.setdefault("mcp_servers", {})
    if entry is None:
        servers.pop(name, None)
    else:
        servers[name] = entry
    return want


def _parsed_or_none(text: str) -> dict | None:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None


def codex_text(old: str, entry: dict | None, name: str = NAME) -> str:
    """`old` with the `[mcp_servers.<name>]` table (and its sub-tables) dropped, then `entry`
    appended as that table. Raises ValueError unless the result parses to exactly the old
    data with only `mcp_servers.<name>` changed (shortcut: such an entry written as an inline
    table elsewhere is refused, not edited; upgrade to a TOML writer if that turns up)."""
    try:
        before = tomllib.loads(old)
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"not valid TOML ({e}); Keepfold left it untouched.") from None
    text = _with_server_table(_without_server_table(old, name), name, entry)
    want, after = _wanted_toml(before, name, entry), _parsed_or_none(text)
    for data in (want, after or {}):
        if data.get("mcp_servers") == {}:
            del data["mcp_servers"]  # an emptied table is the same as none
    if after != want:
        raise ValueError(
            f"Keepfold could not change it safely (the {name} entry is written in a "
            "form it does not edit); left untouched. Change it by hand."
        )
    return text


class _TextFileTarget:
    """A target whose one config file is rewritten as text by `_change(entry)` (its subclass
    gives `path()` and `_change`): Codex's TOML and Hermes's YAML plan, apply and remove the same
    way around it."""

    if TYPE_CHECKING:  # what the subclass gives

        def path(self) -> Path: ...
        def _change(self, entry: dict | None) -> tuple[str, str | None]: ...

    def plan(self, add: bool, base: dict | None = None) -> list[dict]:
        try:
            change = self._change(base if add else None)[0]
        except (OSError, ValueError) as e:
            return [_row(self.path(), "error", str(e))]
        return [] if change == "none" else [_row(self.path(), change)]

    def _do(self, entry: dict | None) -> list[dict]:
        change, new = self._change(entry)
        if new is not None:
            write(self.path(), new)
        return [_row(self.path(), change)]

    def apply(self, base: dict) -> list[dict]:
        return self._do(base)

    def remove(self) -> list[dict]:
        return self._do(None)


class CodexToml(_TextFileTarget):
    """Codex CLI: `[mcp_servers.keepfold]` in `~/.codex/config.toml`, by an exact text writer."""

    id, label, note = "codex", "Codex CLI", ""

    def path(self) -> Path:
        return Path.home() / ".codex" / "config.toml"

    def paths(self) -> list[Path]:
        return [self.path()]

    def detect(self) -> bool:
        return self.path().parent.is_dir() or files._which("codex") is not None

    def connected(self) -> bool:
        try:
            data = tomllib.loads(_read(self.path()) or "")
        except OSError, ValueError:
            return False
        servers = data.get("mcp_servers")
        return isinstance(servers, dict) and NAME in servers

    def snippet(self, base: dict) -> str:
        return codex_text("", base).strip()

    def _change(self, entry: dict | None) -> tuple[str, str | None]:
        old = _read(self.path()) or ""
        try:
            new = codex_text(old, entry)
        except ValueError as e:
            raise ValueError(f"{self.path()} {e}") from None
        if new == old or (entry is None and not self.connected()):
            return "none", None
        return ("remove" if entry is None else "update" if self.connected() else "add"), new


class Codex(Hooks, Rules, CodexToml):
    """Codex CLI, plus the Keepfold block in its global `~/.codex/AGENTS.md`, and Keepfold's
    hooks in `~/.codex/hooks.json` (learn.chatgpt.com/docs/hooks): UserPromptSubmit primes the
    prompt, SessionStart serves the prime again after a compaction, resume or clear, and
    PostToolUse marks outside text after another server's MCP tool (timeouts in seconds).
    Codex runs a new or changed hook only once the owner trusts it under /hooks."""

    CLIENT = "codex-mcp-client"
    note = "After a change, open /hooks in Codex once and trust Keepfold's hooks."

    def rule_path(self) -> Path:
        return Path.home() / ".codex" / "AGENTS.md"

    def hook_path(self) -> Path:
        return Path.home() / ".codex" / "hooks.json"

    def hook_groups(self, base: dict) -> dict:
        def hook(args: str, s: int) -> dict:
            return {
                "type": "command",
                "command": hook_command(base, f"{args} --client codex"),
                "timeout": s,
            }

        return {
            "UserPromptSubmit": [{"hooks": [hook(_prime(base), 30)]}],
            "SessionStart": [
                {"matcher": "compact|resume|clear", "hooks": [hook(_prime(base), 30)]}
            ],
            # its hosted web search fires no hook; Keepfold's own tools: taint.EXCLUDED
            "PostToolUse": [{"matcher": "^mcp__", "hooks": [hook("taint", 10)]}],
        }


def hermes_home() -> Path:
    """Hermes's home folder, as Hermes picks it. Facts, read in the MIT hermes-agent source:
    hermes_constants.py `get_hermes_home` (the HERMES_HOME env var first, expanded
    with expandvars and expanduser as `_expand_hermes_home` does) and
    `_platform_default_hermes_home`
    (win32: %LOCALAPPDATA%\\hermes; elsewhere ~/.hermes). The docs name ~/.hermes on every OS
    (website/docs/user-guide/features/mcp.md), so on Windows an existing ~/.hermes is the
    fallback when %LOCALAPPDATA%\\hermes is missing."""
    env = os.environ.get("HERMES_HOME", "").strip()
    if env:
        return Path(os.path.expanduser(os.path.expandvars(env)))
    dot = Path.home() / ".hermes"
    if sys.platform != "win32":
        return dot
    base = os.environ.get("LOCALAPPDATA", "").strip()
    win = (Path(base) if base else Path.home() / "AppData" / "Local") / "hermes"
    return win if win.is_dir() or not dot.is_dir() else dot


def _yaml():
    from ruamel.yaml import YAML

    y = YAML()  # round trip: keeps comments, order and quotes
    y.preserve_quotes = True
    y.width = 4096  # never fold a long path onto two lines
    return y


def _load_yaml_map(yaml, old: str):
    """`old` parsed by `yaml` (round trip) as a YAML map (an empty file is an empty map).
    ValueError, the file untouched, when it is not YAML or not a map."""
    from ruamel.yaml import YAMLError
    from ruamel.yaml.comments import CommentedMap

    try:
        data = yaml.load(old) if old.strip() else CommentedMap()
    except YAMLError:
        raise ValueError(
            "is not valid YAML; Keepfold left it untouched. Fix it, or add the entry by hand."
        ) from None
    if data is None:
        data = CommentedMap()
    if not isinstance(data, dict):
        raise ValueError("is not a YAML map; Keepfold left it untouched.")
    return data


def _flow_args_entry(entry: dict):
    """`entry` as a YAML map whose `args` list prints on one line, as `hermes mcp add` writes it."""
    from ruamel.yaml.comments import CommentedMap, CommentedSeq

    want = CommentedMap(entry)
    if isinstance(want.get("args"), list):
        args = CommentedSeq(want["args"])
        args.fa.set_flow_style()
        want["args"] = args
    return want


def hermes_text(old: str, entry: dict | None) -> str:
    """`config.yaml` text with `mcp_servers.keepfold` set to `entry` (None: dropped), every other
    key, server and comment kept. Unchanged text comes back byte for byte (the caller compares).
    ValueError when the file is not a YAML map."""
    from io import StringIO

    from ruamel.yaml.comments import CommentedMap

    yaml = _yaml()  # one instance for load and dump, so quoting and comments round-trip
    data = _load_yaml_map(yaml, old)
    servers = data.get("mcp_servers")
    if servers is None:
        servers = CommentedMap()
    if not isinstance(servers, dict):
        raise ValueError("has an mcp_servers that is not a map; Keepfold left it untouched.")
    if entry is None:
        if NAME not in servers:
            return old
        del servers[NAME]
    else:
        if dict(servers.get(NAME) or {}) == entry:
            return old
        servers[NAME] = _flow_args_entry(entry)
    if servers:
        data["mcp_servers"] = servers
    elif "mcp_servers" in data:
        del data["mcp_servers"]
    out = StringIO()
    yaml.dump(data, out)
    return out.getvalue() if data else ""  # an empty map would dump as "{}"


class HermesYaml(_TextFileTarget):
    """Hermes Agent: `mcp_servers.keepfold` in `<hermes home>/config.yaml` (clone:
    website/docs/user-guide/features/mcp.md, "mcp_servers" with command and args; the
    `hermes mcp add` command writes the same shape)."""

    id, label = "hermes", "Hermes Agent"
    note = "Start a new Hermes chat, or run /reload mcp inside Hermes."

    def path(self) -> Path:
        return hermes_home() / "config.yaml"

    def paths(self) -> list[Path]:
        return [self.path()]

    def detect(self) -> bool:
        return hermes_home().is_dir() or files._which("hermes") is not None

    def _data(self) -> dict:
        try:
            data = _yaml().load(_read(self.path()) or "")
        except Exception:  # noqa: BLE001  (unreadable or bad YAML: not connected)
            return {}
        return data if isinstance(data, dict) else {}

    def connected(self) -> bool:
        s = self._data().get("mcp_servers")
        return isinstance(s, dict) and NAME in s

    def snippet(self, base: dict) -> str:
        from io import StringIO

        out = StringIO()
        _yaml().dump({"mcp_servers": {NAME: {**base}}}, out)
        return out.getvalue().strip()

    def _change(self, entry: dict | None) -> tuple[str, str | None]:
        old = _read(self.path()) or ""
        try:
            new = hermes_text(old, entry)
        except ValueError as e:
            raise ValueError(f"{self.path()} {e}") from None
        if new == old:
            return "none", None
        if self.path().is_file() and b"\r\n" in self.path().read_bytes():
            new = new.replace("\n", "\r\n")  # a Windows file keeps its line ends
        return ("remove" if entry is None else "update" if self.connected() else "add"), new


class Hermes(Rules, HermesYaml):
    """Hermes Agent, plus the Keepfold block in SOUL.md. Hermes loads `<hermes home>/SOUL.md` into
    the system prompt of every chat, in every folder (clone: agent/prompt_builder.py, the SOUL.md
    loader near line 1547). It is the user's own file, so a hit in Hermes's injection scan warns
    but still loads (same file, lines 88 to 100). AGENTS.md is not used: Hermes reads it only
    from the git root down to the current folder (same file, `AGENTS.md` chain near line 1637),
    so no AGENTS.md covers every chat. CLIENT is empty: no known MCP client name, so the default
    profile applies."""

    def rule_path(self) -> Path:
        return hermes_home() / "SOUL.md"
