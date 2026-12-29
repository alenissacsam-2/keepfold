"""Path helpers: the temp folder, a read-only SQLite URI and the vault folder a command uses."""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TypeGuard

from .errors import invalid

__all__ = [
    "in_temp_folder",
    "inside",
    "plainly_inside",
    "relative_in",
    "sqlite_ro_uri",
    "vault_dir",
]


def in_temp_folder(p: Path | str) -> bool:
    """Whether `p` lies inside the system temp folder (path parts, not a string prefix;
    case-insensitive on Windows). Windows can empty that folder at any time."""
    try:
        t, q = Path(tempfile.gettempdir()).resolve().parts, Path(p).resolve().parts
    except OSError:
        return False
    if os.name == "nt":
        t, q = tuple(x.casefold() for x in t), tuple(x.casefold() for x in q)
    return q[: len(t)] == t


def plainly_inside(root: Path, path: Path) -> bool:
    """Whether `path` is known to resolve to itself under `root` (a resolved folder), by a
    few lstat calls instead of a resolve (0.5 ms a page on Windows, a cold index build asks it
    for every page): spelled under `root`, no `..`, and no link, junction or other reparse
    point on the way. A path that does not exist yet is plain as far as it exists. False
    means "ask resolve", never "outside"."""
    n = len(root.parts)
    rel = path.parts[n:]
    if path.parts[:n] != root.parts or ".." in rel:
        return False
    at = root
    for part in rel:
        at = at / part
        try:
            st = os.lstat(at)
        except FileNotFoundError:
            return True  # nothing below can be a link either
        except OSError:
            return False
        if (
            stat.S_ISLNK(st.st_mode)
            or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            return False
    return True


def inside(root: Path, path: Path) -> bool:
    """Whether `path` resolves to somewhere under `root` (a resolved folder): `..` and links
    that lead out are outside."""
    return plainly_inside(root, path) or path.resolve().is_relative_to(root)


def plain_relative(value: object) -> TypeGuard[str]:
    """Whether `value` is a plain relative path in either OS's reading (a str, no drive, root,
    UNC or `..`): a zip made on one OS must not write outside its folder on another."""
    if not isinstance(value, str) or not value or "\0" in value:
        return False
    for flavour in (PurePosixPath, PureWindowsPath):
        p = flavour(value)
        if p.anchor or getattr(p, "drive", "") or ".." in p.parts:
            return False
    return True


def relative_in(root: Path, value: object) -> Path | None:
    """`root / value` when `value` is a plain relative path in either flavour (see
    `plain_relative`) that resolves under `root` (a resolved folder), else None. For a path that
    comes out of a file a sync tool can bring in (a journal, a marker): it is data, not trusted."""
    if not plain_relative(value):
        return None
    path = root / value
    return path if inside(root, path) else None


def sqlite_ro_uri(p: Path) -> str:
    """A read-only SQLite URI for `p`. SQLite rejects a URI authority, so a UNC path (a share,
    or a mapped drive after resolve()) keeps an empty one: file:////server/share/..."""
    u = p.as_uri()
    return ("file:////" + u[len("file://") :] if not u.startswith("file:///") else u) + "?mode=ro"


def vault_dir(path: Path | None) -> Path:
    """A command's vault folder: `path` (--vault, KEEPFOLD_VAULT), else config.yaml's `vault:`.
    The CLI and `keepfold mcp` (which skips the CLI) share it."""
    from keepfold import taint  # stdlib only at import; it imports this module lazily

    if path is None and (v := taint.config().get("vault")):
        path = Path(v)
    if path is None:
        raise invalid(
            "No vault set; run `keepfold app` (or `keepfold "
            "setup` in a terminal) to set Keepfold up, or pass --vault PATH or set "
            "KEEPFOLD_VAULT.",
        )
    if not Path(path).is_dir():
        raise invalid(
            f"The vault folder {path} does not exist; run `keepfold init <path>`.",
        )
    return Path(path)
