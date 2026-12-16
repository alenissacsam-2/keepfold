"""Path helpers: the temp folder, a read-only SQLite URI and the vault folder a command uses."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path, PurePath

from .errors import VaultError

__all__ = [
    "in_temp_folder",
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


def sqlite_ro_uri(p: PurePath) -> str:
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
        raise VaultError(
            "invalid_argument",
            "No vault set; run `keepfold app` (or `keepfold "
            "setup` in a terminal) to set Keepfold up, or pass --vault PATH or set "
            "KEEPFOLD_VAULT.",
        )
    if not Path(path).is_dir():
        raise VaultError(
            "invalid_argument",
            f"The vault folder {path} does not exist; run `keepfold init <path>`.",
        )
    return Path(path)
