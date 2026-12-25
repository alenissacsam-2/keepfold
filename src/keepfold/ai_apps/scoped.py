"""Path-scoped rule files for one project: the same marked Keepfold block (`rules.rule_block`),
in the file each app reads only for files matching a glob. Cursor `.cursor/rules/keepfold.mdc`
(`globs`), VS Code Copilot `.github/instructions/keepfold.instructions.md` (`applyTo`) and
Claude Code `.claude/rules/keepfold.md` (`paths`). Opt-in: nothing is written unless the owner
runs `keepfold rules scoped on --project <folder> --apply`. Only the marked block is Keepfold's;
a line the owner wrote in the same file stays, and `off` removes just the block (a file left
with nothing but Keepfold's own front matter goes, after its backup).

shortcut: a file that already holds a Keepfold block keeps its old front matter, so a new glob
needs `off` then `on`; build a rewrite of the head if that proves annoying."""

from __future__ import annotations

import re
from pathlib import Path

from .files import _read
from .rules import Rules, rule_block

__all__ = ["CLIENTS", "check_glob", "change"]

# id -> (path under the project, front matter given a glob, the app's MCP client name)
CLIENTS: dict[str, tuple[tuple[str, ...], str, str]] = {
    "cursor": (
        (".cursor", "rules", "keepfold.mdc"),
        "---\ndescription: About me, from Keepfold\nglobs: {glob}\nalwaysApply: false\n---\n",
        "cursor-vscode",
    ),
    "vscode": (
        (".github", "instructions", "keepfold.instructions.md"),
        '---\napplyTo: "{glob}"\n---\n',
        "Visual Studio Code",
    ),
    "claude-code": (
        (".claude", "rules", "keepfold.md"),
        '---\npaths:\n  - "{glob}"\n---\n',
        "claude-code",
    ),
}
# letters, digits and the characters a glob uses; no quote, colon, hash, space or line break, so
# the glob cannot break the front matter. It may not start with a YAML indicator.
_GLOB = re.compile(r"[\w./*?\[\]{},!+@-]+")
_GLOB_START = re.compile(r"[\w./*]")


def check_glob(glob: str) -> str:
    """`glob` when it is safe to put in front matter; ValueError otherwise."""
    if not _GLOB.fullmatch(glob) or not _GLOB_START.match(glob) or ".." in glob.split("/"):
        raise ValueError(
            f"The glob {glob!r} is not allowed: use letters, digits and . / * ? [ ] , ! + @ - "
            "only, with no spaces, quotes or `..` folder."
        )
    return glob


def _front(path: Path) -> str:
    """The front matter a file starts with ("" when none): what `off` treats as Keepfold's own."""
    m = re.match(r"---\n.*?\n---\n", _read(path) or "", re.DOTALL)
    return m.group(0) if m else ""


class _Scoped(Rules):
    """One project rule file, driven by Rules' own block edit (`_rule_change`, `_rule_write`)."""

    def __init__(self, path: Path, head: str, client: str):
        self._path, self.RULE_HEAD, self.CLIENT = path, head, client

    def rule_path(self) -> Path:
        return self._path


def change(
    project: Path,
    clients: list[str],
    glob: str,
    add: bool,
    base: dict | None = None,
    *,
    dry_run: bool = True,
) -> list[dict]:
    """Rows {id, file, change} of adding (or, with `add` False, removing) the block in `clients`'
    scoped rule files under `project`; written unless `dry_run`. `base`: the MCP entry
    (`clients.server_entry`) naming the vault, needed to add. ValueError for an unknown client, a
    missing folder or a glob that is not allowed; a file Keepfold cannot read whole is refused
    whole (block_text) before anything is written."""
    if not project.is_dir():
        raise ValueError(f"{project} is not a folder.")
    if unknown := [c for c in clients if c not in CLIENTS]:
        raise ValueError(f"No scoped rule file for {', '.join(unknown)}; use {', '.join(CLIENTS)}.")
    glob = check_glob(glob) if add else ""
    files = []
    for cid in clients:
        parts, head, client = CLIENTS[cid]
        path = project.joinpath(*parts)
        files.append((cid, _Scoped(path, head.format(glob=glob) if add else _front(path), client)))
    blocks = {cid: rule_block(base, f.CLIENT) if add else None for cid, f in files}
    plans = [(cid, f, f._rule_change(add, blocks[cid])) for cid, f in files]  # all read first
    rows = []
    for cid, f, (what, new) in plans:
        if new is None:
            continue
        if not dry_run:
            f._rule_write(add, blocks[cid])
        rows.append({"id": cid, "file": str(f.rule_path()), "change": what})
    return rows
