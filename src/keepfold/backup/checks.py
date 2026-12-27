"""What restore checks before it unpacks anything: every member name, size and compression ratio
(against path tricks, symlinks and zip bombs), the member list as a whole, the sealed folder, the
redaction-key member, the format stamp, the free space and that the destination is empty. A failed
check raises a VaultError and nothing is written."""

from __future__ import annotations

import json
import posixpath
import re
import shutil
import stat
import zipfile
from pathlib import Path

from keepfold import vault_format

from . import paths

__all__ = (
    "MAX_KEYS",
    "MAX_MEMBER",
    "MAX_TOTAL",
    "RATIO",
    "RATIO_FROM",
    "_check",
    "_zip_stamp",
    "_require_empty",
    "_check_members",
    "_check_room",
)


MAX_KEYS = 1 << 20  # a restore reads at most this many bytes of redaction keys (32 bytes each)

# restore's limits against zip bombs: one member, all of them, and the compression ratio of a
# member over RATIO_FROM bytes
MAX_MEMBER, MAX_TOTAL, RATIO, RATIO_FROM = 8 << 30, 64 << 30, 100, 1 << 20


# Windows drops a trailing dot or space from a path part, and NTFS may serve `.git` as `GIT~1`:
# either spelling would reach git's real config or hooks past the name filter in restoring.py.
_GIT_ALIAS = re.compile(r"git~\d+", re.IGNORECASE)


def _check(i: zipfile.ZipInfo) -> None:
    n = i.filename
    if (
        n.startswith("/")
        or "\\" in n
        or ":" in n
        or "\0" in n
        or ".." in n.split("/")
        or {"", "."} & set(n.rstrip("/").split("/"))
        or any(p != p.rstrip(". ") or _GIT_ALIAS.fullmatch(p) for p in n.split("/"))
        or stat.S_ISLNK(i.external_attr >> 16)
    ):
        raise paths._refuse(
            f"This zip holds {n[:200]!r}: an absolute path, a drive letter, a '..', a "
            "'.' or empty part, a part ending in a dot or space, a short-name alias of "
            ".git, or a symlink, which restore never unpacks."
        )
    if i.file_size > MAX_MEMBER:
        raise paths._refuse(
            f"{n[:200]!r} in this zip is {i.file_size >> 20:,} MB, over the "
            f"{MAX_MEMBER >> 20:,} MB restore unpacks for one file."
        )
    if i.file_size > RATIO_FROM and i.file_size > RATIO * max(i.compress_size, 1):
        raise paths._refuse(
            f"{n[:200]!r} in this zip unpacks to over {RATIO} times its packed size, "
            "as a zip bomb does; restore never unpacks it."
        )


def _zip_stamp(z: zipfile.ZipFile) -> dict | None:
    """The zip's format stamp; None when it has none (a 0.x backup). Refused when it cannot be
    read or is newer than this Keepfold's format."""
    if vault_format.STAMP not in z.namelist():
        return None
    try:
        stamp = json.loads(z.read(vault_format.STAMP).decode("utf-8"))
    except ValueError:
        stamp = None
    f = stamp.get("format") if isinstance(stamp, dict) else None
    if not isinstance(f, int) or isinstance(f, bool) or f < 1:
        raise paths._refuse(
            f"This zip's format stamp ({vault_format.STAMP}) cannot be read, so "
            "restore will not unpack it."
        )
    if f > vault_format.CODE_FORMAT:
        raise paths._refuse(
            f"This backup was made by a newer Keepfold (vault format {f}). Update "
            "Keepfold, then restore it."
        )
    return stamp


def _require_empty(dest: Path) -> None:
    """Refuse a `dest` that is not a new or empty folder, so nothing is restored over a vault."""
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise paths._refuse(
            f"{dest} is not an empty folder. Restore only into a new or empty folder, "
            "so nothing is ever restored over a vault."
        )


def _check_members(z: zipfile.ZipFile, infos: list[zipfile.ZipInfo], sealed: bool) -> list[str]:
    """Check every member of the zip before anything is unpacked; the member names, folded. A name
    must be a plain relative one, appear once, and not sit in `.keepfold-sealed/` (a sealed
    backup's redaction keys, which are read and never unpacked, excepted); those keys must be
    the size Keepfold writes them."""
    for i in infos:
        _check(i)
    names = [i.filename.rstrip("/").casefold() for i in infos]
    if len(set(names)) != len(names):
        raise paths._refuse("This zip names one file twice, which restore never unpacks.")
    # names are normalised again here (`_check` already refuses '.', '..' and empty parts)
    held = [
        i.filename
        for i in infos
        if posixpath.normpath(i.filename).casefold().startswith(paths.SEALED_DIR)
        and not (sealed and posixpath.normpath(i.filename) == paths.KEYS_MEMBER)
    ]
    if held:
        raise paths._refuse(
            f"This backup holds {held[0][:200]!r}, which only Keepfold's own sealed "
            "backups carry (and restore never unpacks): it looks crafted, so "
            "nothing was restored."
        )
    if sealed and paths.KEYS_MEMBER in names:  # a forged file cannot bloat the key file
        from keepfold.tombstone import KEY_BYTES

        size = z.getinfo(paths.KEYS_MEMBER).file_size
        if not 0 < size <= MAX_KEYS or size % KEY_BYTES:
            raise paths._refuse(
                "The redaction keys in this backup are not the size Keepfold "
                "writes them, so it looks crafted and nothing was restored."
            )
    return names


def _check_room(infos: list[zipfile.ZipInfo], dest: Path) -> None:
    """Refuse a zip that unpacks to more than MAX_TOTAL or than the disk under `dest` has free."""
    total = sum(i.file_size for i in infos)
    parent = next(p for p in dest.parents if p.exists())
    if total > MAX_TOTAL or total >= shutil.disk_usage(parent).free:
        raise paths._refuse(
            f"This zip unpacks to {total >> 20:,} MB: more than {parent} has free "
            f"or than restore unpacks ({MAX_TOTAL >> 30} GB)."
        )
