"""One temp-file-then-os.replace write, for every data file Keepfold keeps. Stdlib only: the
vault, the config, the AI apps' rule files and the app's state files all go through it."""

from __future__ import annotations

import logging
import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

REPLACE_TRIES = 8  # PermissionError (Windows: another program holds the file) is retried this often
POSIX = os.name == "posix"  # a folder cannot be opened for fsync on Windows
log = logging.getLogger(__name__)


def sync_dir(path: Path) -> None:
    """fsync the folder holding `path`, so a rename or new file in it survives a power cut.
    A failure only logs, since the write already happened."""
    if not POSIX:
        return
    try:
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError as e:
        log.warning("could not flush the folder of %s: %s", path, e)


def locked_text(path: Path) -> str:
    """What to tell a person when `path` stays locked after every retry."""
    return (
        f"Keepfold could not save {path.name} because another program has it open. On Windows "
        "that is usually an antivirus scan, OneDrive or another sync tool, or another Keepfold "
        "window. Your earlier copy is untouched. Close those or wait a minute, then try again."
    )


def replace(
    path: Path,
    data: str | bytes,
    *,
    fsync: bool = True,
    encoding: str = "utf-8",
    newline: str | None = "",
    guard: Callable[[], bool] | None = None,
    prepare: Callable[[Path], object] | None = None,
) -> bool:
    """Write `data` to a temp file beside `path` (`.<name>.*.tmp`), flush, fsync (unless
    `fsync=False`: for hot paths that never synced), then os.replace it over `path`, retrying
    a PermissionError (sleeps 0.05 s doubling; the last one is raised). The temp is removed on
    any failure. `encoding` and `newline` apply to str data (the open() meanings; "" writes
    \\n as is). `guard`, called after the temp is written and before the replace, returns
    False to leave `path` alone: the function then returns False (else True). `prepare`, called
    with the temp's path while it is still empty, is for a secret: owner-only permissions are
    in place before the first byte lands (`keepfold.ownerfile.secure`)."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        if prepare is not None:
            prepare(Path(tmp))
        with (
            os.fdopen(fd, "wb")
            if isinstance(data, bytes)
            else os.fdopen(fd, "w", encoding=encoding, newline=newline)
        ) as f:
            f.write(data)
            f.flush()
            if fsync:
                os.fsync(f.fileno())
        if guard is not None and not guard():
            return False
        for attempt in range(REPLACE_TRIES):
            try:
                os.replace(tmp, path)
                if fsync:
                    sync_dir(path)
                return True
            except PermissionError:
                if attempt == REPLACE_TRIES - 1:
                    raise PermissionError(locked_text(path)) from None  # same type, plain words
                time.sleep(0.05 * 2**attempt)
        return True  # unreachable
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_text(path: Path, encoding: str = "utf-8") -> str:
    """`path`'s text, or "" when it is missing. A PermissionError (Windows: a reader that opens
    the file while another process os.replace()s it) is retried as `replace` retries; one that
    lasts every try also gives "", so a ring's reader sees no rows instead of failing."""
    for attempt in range(REPLACE_TRIES):
        try:
            return path.read_text(encoding)
        except FileNotFoundError:
            return ""
        except PermissionError:
            if attempt == REPLACE_TRIES - 1:
                return ""
            time.sleep(0.05 * 2**attempt)
    return ""  # unreachable
