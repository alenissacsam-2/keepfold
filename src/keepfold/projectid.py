"""Which project a folder belongs to, the same from every git worktree and clone of its repo.

Read from the files git leaves (no subprocess): a worktree's `.git` is a file `gitdir: <path>`
whose folder names the repo's own `.git` in `commondir`; the repo's origin URL, when it has one,
names the project across clones. The folder name alone breaks as soon as a worktree is called
`zdev` and the repo `K-Graph`.
"""

from __future__ import annotations

import re
from pathlib import Path

__all__ = ("Repo", "find", "names")

_ORIGIN = re.compile(r'\[remote "origin"\][^\[]*?\burl\s*=\s*(\S+)')


class Repo:
    """The repo a folder is in: `root` (its working tree), `common` (the shared `.git` folder
    every worktree of it points at) and `remote` (origin URL, "" when none)."""

    def __init__(self, root: Path, common: Path, remote: str):
        self.root, self.common, self.remote = root, common, remote

    @property
    def key(self) -> str:
        """One id for every worktree and clone of the repo: the origin URL, else the shared
        `.git` folder (clones with no remote are two projects)."""
        return self.remote.removesuffix(".git").rstrip("/").casefold() or str(self.common)

    @property
    def main_root(self) -> Path:
        """The folder of the repo's main working tree (a bare repo's `.git` folder itself)."""
        return self.common.parent if self.common.name == ".git" else self.common


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _common(dot_git: Path) -> Path | None:
    """The shared git folder behind `dot_git` (a folder, or a worktree or submodule's pointer
    file); None when the pointer is broken."""
    if dot_git.is_dir():
        return dot_git
    line = _read(dot_git)
    if not line.startswith("gitdir:"):
        return None
    gd = Path(line[7:].strip())
    gd = gd if gd.is_absolute() else dot_git.parent / gd
    rel = _read(gd / "commondir")
    return (gd / rel).resolve() if rel else gd.resolve()


def find(cwd) -> Repo | None:
    """The repo `cwd` is in, or None (no repo above it, or a pointer that leads nowhere)."""
    if not (isinstance(cwd, str | Path) and str(cwd)):
        return None
    d = Path(cwd)
    for p in (d, *d.parents):
        if (p / ".git").exists():
            common = _common(p / ".git")
            if common is None:
                return None
            m = _ORIGIN.search(_read(common / "config"))
            return Repo(p, common, m.group(1) if m else "")
    return None


def names(cwd) -> list[str]:
    """Folder and repo names a project page may carry, best first: the main working tree's
    folder, the origin's repo name, then this worktree's folder. [] outside a repo."""
    repo = find(cwd)
    if repo is None:
        return []
    remote = re.split(r"[/:\\]", repo.remote.removesuffix(".git").rstrip("/"))[-1]
    return [n for n in dict.fromkeys((repo.main_root.name, remote, repo.root.name)) if n]
