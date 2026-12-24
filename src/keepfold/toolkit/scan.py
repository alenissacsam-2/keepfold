"""The inventory: which skills and MCP servers the owner's AI apps hold, read from disk.

`scan(home)` reads the skill folders of the known AI clients (`~/.claude/skills`, the Claude Code
plugins' skills, `~/.codex/skills`, `~/.agents/skills`) and the MCP server names of their
configs, and returns a snapshot dict (see `keepfold.toolkit.store`).

What it never keeps: a SKILL.md body. The front matter's `name` and `description` are stored; the
body (up to BODY_BYTES) is read once, for `clean.body_flags` alone, and dropped. It never reads
any value of an MCP config. A config is parsed only to
take the keys of its `mcpServers` object; `command`, `args`, `env`, `headers` and `url` are
dropped at once, as they hold keys. Names and sources are checked (`_name`, `_repo`) and the
description is cut to plain text (links, URLs and tags stripped): it is third-party text, which
serving wraps as untrusted and escapes again.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from configparser import ConfigParser
from pathlib import Path
from urllib.parse import urlsplit

from keepfold.skill_use import is_plumbing
from keepfold.toolkit import clean, kinds
from keepfold.vault import frontmatter

FRONT_BYTES = 16384  # the part of a SKILL.md read: its front matter ends well inside it
BODY_BYTES = 262144  # of a SKILL.md the body flags read
DESC_CHARS = 300  # of a description stored
TAG_CHARS = 1500  # of it the tag rules read: a long description names its uses late
SKILL_CLIENTS = {"claude": ".claude/skills", "codex": ".codex/skills", "agents": ".agents/skills"}
_NAME = re.compile(r"[A-Za-z0-9_.:/-]{1,60}")
_REPO = re.compile(r"[A-Za-z0-9_.-]{1,100}(?:/[A-Za-z0-9_.-]{1,100}){1,3}")
_MCP_NAME = re.compile(r"[\w.:/ -]{1,60}")
_CODEX_MCP = re.compile(r"^\[mcp_servers\.([\w-]{1,60})\]", re.MULTILINE)
LOCAL = "local"
# Keepfold's own skill runs the study sessions, whatever its description says about the second brain
OWN_KINDS = {"keepfold:keepfold": {"study": 9}}


def _name(text) -> str | None:
    """`text` when it is a valid skill name (letters, digits and _.:/- up to 60), else None."""
    return text if isinstance(text, str) and _NAME.fullmatch(text) else None


def _repo(url: str) -> str | None:
    """`owner/repo` from a git URL, credentials and a `.git` tail dropped; `host/owner/repo`
    off GitHub; None when it is not a remote (a path) or has an odd shape."""
    url = url.strip()
    if m := re.fullmatch(r"[\w.-]+@([\w.-]+):(.+)", url):  # scp style: git@host:o/r.git
        host, path = m[1], m[2]
    else:
        parts = urlsplit(url)
        host, path = (parts.hostname or ""), parts.path
    path = path.strip("/").removesuffix(".git")
    if not host or not _REPO.fullmatch(path):
        return None
    return path if host.lower() in ("github.com", "www.github.com") else f"{host.lower()}/{path}"


def _git_remote(folder: Path) -> str | None:
    """The `owner/repo` of the `origin` remote (else the first) in `folder/.git/config`."""
    cfg = folder / ".git" / "config"
    if not cfg.is_file():
        return None
    parser = ConfigParser(strict=False, interpolation=None)
    try:
        parser.read_string(cfg.read_text("utf-8", errors="replace"))
    except Exception:  # a damaged file reads as no remote  # noqa: BLE001
        return None
    remotes = [s for s in parser.sections() if s.startswith("remote ")]
    remotes.sort(key=lambda s: s != 'remote "origin"')
    return next(
        (r for s in remotes if (u := parser.get(s, "url", fallback="")) and (r := _repo(u))), None
    )


def _repo_of_folder(folder: Path) -> str | None:
    """The git remote of a skill folder: its own `.git`, and for a link into a checkout, the
    two folders above the real one (repo/skills/<name>)."""
    real = folder.resolve()
    spots = [folder] if real == folder else [folder, real, real.parent, real.parent.parent]
    return next((r for s in spots if (r := _git_remote(s))), None)


_LOOSE = re.compile(r"^(name|description):[ \t]*(.*)$", re.MULTILINE)


def _loose(front: str) -> dict:
    """`name` and `description` of a front matter that is not strict YAML (an unquoted `a: b` in
    the description, which Claude Code accepts): each one's first line, no more."""
    found: dict = {}
    for key, value in _LOOSE.findall(front):
        found.setdefault(key, value.strip().strip("\"'"))
    return found


def _front(path: Path) -> dict | None:
    """The front matter of the SKILL.md at `path` as a dict; the body is never read."""
    try:
        with path.open("rb") as fh:
            head = fh.read(FRONT_BYTES).decode("utf-8", errors="replace")
        parts = frontmatter._split(head.replace("\r\n", "\n"))
    except Exception:  # an unreadable or odd file is no skill  # noqa: BLE001
        return None
    if not parts:
        return None
    try:
        return dict(frontmatter._load_fm(parts[1]))
    except Exception:  # not strict YAML  # noqa: BLE001
        return _loose(parts[1]) or None


def _body_flags(path: Path) -> list[str]:
    """The steering habits of the SKILL.md body at `path`; none when it cannot be read."""
    try:
        with path.open("rb") as fh:
            return clean.body_flags(fh.read(BODY_BYTES).decode("utf-8", errors="replace"))
    except OSError:
        return []


def skill_row(folder: Path, *, prefix: str = "", client: str, fallback: str | None) -> dict | None:
    """One skill of `folder` (holding a SKILL.md): {name, desc, client, source, kinds}, or None
    when it has no valid name. `prefix` is the plugin name a plugin's skills are called by."""
    front = _front(folder / "SKILL.md")
    if front is None:
        return None
    given = front.get("name")
    name = _name(clean.unhide(given) if isinstance(given, str) else None) or _name(folder.name)
    if name is None:
        return None
    raw = front.get("description")
    full = clean.clean(raw, TAG_CHARS) if isinstance(raw, str) else ""
    desc = clean.clean(raw, DESC_CHARS) if isinstance(raw, str) else ""
    call = f"{prefix}:{name}" if prefix else name
    risky = clean.flags(raw) if isinstance(raw, str) else []
    if call not in OWN_KINDS:  # Keepfold's own skill names its tools by design
        risky += [f for f in _body_flags(folder / "SKILL.md") if f not in risky]
    return {
        "name": call,
        "desc": desc,
        "clients": [client],
        "source": _repo_of_folder(folder) or fallback or LOCAL,
        "kinds": OWN_KINDS.get(call) or kinds.tag(name, full),
        **({"flags": risky} if risky else {}),
    }


def _skill_folders(root: Path) -> Iterator[Path]:
    """The folders of `root` holding a SKILL.md, sorted; a dot folder (a client's own) is none."""
    if not root.is_dir():
        return
    for p in sorted(root.iterdir()):
        if not p.name.startswith(".") and p.is_dir() and (p / "SKILL.md").is_file():
            yield p


def _lock_sources(home: Path) -> dict[str, str]:
    """{skill name: owner/repo} from `~/.agents/.skill-lock.json` (the `skills` CLI's record of
    where each skill came from); only each entry's `source` is read."""
    try:
        data = json.loads((home / ".agents" / ".skill-lock.json").read_text("utf-8"))
        rows = data.get("skills", {})
        return {k: s for k, v in rows.items() if (s := v.get("source")) and _REPO.fullmatch(s)}
    except OSError, ValueError, AttributeError:
        return {}


def _json(path: Path):
    try:
        return json.loads(path.read_text("utf-8"))
    except OSError, ValueError:
        return None


def _market_repo(row) -> str | None:
    """`owner/repo` of one known_marketplaces.json row: its `source.repo`, else `source.url`."""
    src = row.get("source") if isinstance(row, dict) else None
    if not isinstance(src, dict):
        return None
    repo = src.get("repo")
    if isinstance(repo, str) and _REPO.fullmatch(repo):
        return repo
    return _repo(str(src.get("url") or ""))


def _market_repos(plugins: Path) -> dict[str, str]:
    """{marketplace name: owner/repo} from known_marketplaces.json."""
    rows = _json(plugins / "known_marketplaces.json") or {}
    found = {market: _market_repo(row) for market, row in rows.items()}
    return {market: repo for market, repo in found.items() if repo}


def _install_folder(plugins: Path, plugin: str, market: str, entry) -> Path | None:
    """Where one install of a plugin lives: the recorded `installPath`, else (a path from another
    machine or OS) the cache folder for its version; None when neither exists."""
    entry = entry if isinstance(entry, dict) else {}
    path = entry.get("installPath")
    folder = Path(path) if isinstance(path, str) else None
    if folder is None or not folder.is_dir():
        folder = plugins / "cache" / market / plugin / str(entry.get("version"))
    return folder if folder.is_dir() else None


def _plugin_dirs(plugins: Path) -> Iterator[tuple[str, str, Path]]:
    """(plugin, marketplace, install folder) of each installed Claude Code plugin."""
    rows = (_json(plugins / "installed_plugins.json") or {}).get("plugins", {})
    for key, entries in sorted(rows.items() if isinstance(rows, dict) else ()):
        plugin, _, market = key.partition("@")
        folders = (_install_folder(plugins, plugin, market, e) for e in _as_list(entries))
        if folder := next((f for f in folders if f), None):
            yield plugin, market, folder


def _as_list(value) -> list:
    return value if isinstance(value, list) else []


def _plugin_skills(home: Path) -> Iterator[dict]:
    plugins = home / ".claude" / "plugins"
    repos = _market_repos(plugins)
    for plugin, market, folder in _plugin_dirs(plugins):
        if _name(plugin) is None:
            continue
        for skill in _skill_folders(folder / "skills"):
            if row := skill_row(skill, prefix=plugin, client="claude", fallback=repos.get(market)):
                yield row


def _mcp_keys(path: Path, *, nested: bool = False) -> set[str]:
    """The server names of one JSON config: the keys of `mcpServers` (and, `nested`, of each
    project's in `~/.claude.json`). Every value is dropped as soon as the keys are taken."""
    data = _json(path)
    if not isinstance(data, dict):
        return set()
    maps = [data.get("mcpServers")]
    if nested and isinstance(data.get("projects"), dict):
        maps += [p.get("mcpServers") for p in data["projects"].values() if isinstance(p, dict)]
    names = {k for m in maps if isinstance(m, dict) for k in m}
    del data, maps
    return {n for n in names if isinstance(n, str) and _MCP_NAME.fullmatch(n)}


def _desktop_configs(home: Path, env: dict) -> Iterator[Path]:
    """Claude Desktop's config: the Store app's profile folders, then the classic place."""
    for var in ("LOCALAPPDATA", "APPDATA"):
        base = Path(env[var]) if env.get(var) else None
        if base and base.is_dir():
            yield from sorted(base.glob("Claude-Data/*/claude_desktop_config.json"))
            yield base / "Claude" / "claude_desktop_config.json"
    yield home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
    yield home / ".config" / "Claude" / "claude_desktop_config.json"


def mcp_servers(home: Path, env: dict) -> list[dict]:
    """[{name, clients}] of the MCP servers named in the known configs, by name only, sorted."""
    found: dict[str, set[str]] = {}

    def add(names: set[str], client: str) -> None:
        for n in names:
            found.setdefault(n, set()).add(client)

    add(_mcp_keys(home / ".claude.json", nested=True), "claude")
    add(_mcp_keys(home / ".mcp.json"), "claude")
    for cfg in _desktop_configs(home, env):
        add(_mcp_keys(cfg), "claude-desktop")
    add(_mcp_keys(home / ".cursor" / "mcp.json"), "cursor")
    try:  # Codex's TOML: only the table headers are read, never a value
        text = (home / ".codex" / "config.toml").read_text("utf-8", errors="replace")
        add(set(_CODEX_MCP.findall(text)), "codex")
    except OSError:
        pass
    plugins = home / ".claude" / "plugins"
    for _, _, folder in _plugin_dirs(plugins):
        add(_mcp_keys(folder / ".mcp.json"), "claude")
    return [
        {"name": n, "clients": sorted(c)}
        for n, c in sorted(found.items())
        if not is_plumbing(f"mcp:{n}")  # Keepfold's own server and the apps' housekeeping
    ]


def scan(home: Path, env: dict | None = None) -> dict:
    """The snapshot of `home`'s skills and MCP servers: {"skills": [...], "mcp": [...]}.
    A skill called by one name in several clients is one row listing them; the first source
    that names a repo wins. A folder or file that cannot be read is skipped, never an error."""
    env = dict(env or {})
    locks, skills = _lock_sources(home), {}
    roots = [(c, home / rel) for c, rel in SKILL_CLIENTS.items()]
    rows = [
        r
        for c, root in roots
        for f in _skill_folders(root)
        if (r := skill_row(f, client=c, fallback=locks.get(f.name)))
    ]
    for row in [*rows, *_plugin_skills(home)]:
        have = skills.setdefault(row["name"], row)
        if have is not row:
            have["clients"] = sorted({*have["clients"], *row["clients"]})
            if have["source"] == LOCAL:
                have["source"] = row["source"]
    return {
        "skills": sorted(skills.values(), key=lambda r: r["name"]),
        "mcp": mcp_servers(home, env),
    }
