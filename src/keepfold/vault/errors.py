"""The vault's error type and the size caps it enforces."""

from __future__ import annotations

import errno

__all__ = [
    "VaultError",
    "invalid",
    "MAX_EVENT_BYTES",
    "MAX_PAGE_BYTES",
    "disk_full",
    "check_page_size",
]


class VaultError(Exception):
    """A vault failure with a tool error code from docs/tools.md."""

    def __init__(self, code: str, message: str, did_you_mean: list[str] | None = None):
        super().__init__(message)
        self.code = code
        self.did_you_mean = did_you_mean


def invalid(msg: str) -> VaultError:
    """The VaultError for input a caller got wrong: code `invalid_argument`."""
    return VaultError("invalid_argument", msg)


# Size caps. One event line is at most 256 KiB of UTF-8 JSON; one page at most 1 MiB.
# The page cap guards tool and agent writes; importers of the owner's own exports pass cap=False.
MAX_EVENT_BYTES = 256 * 1024
MAX_PAGE_BYTES = 1024 * 1024


def disk_full(e: OSError) -> VaultError | None:
    """A VaultError("disk_full") when `e` is a full-disk failure (ENOSPC; Windows 39 and 112),
    else None."""
    if e.errno == errno.ENOSPC or getattr(e, "winerror", None) in (39, 112):
        return VaultError(
            "disk_full",
            "The disk holding the notes folder is full. Free some "
            "space and try again. Nothing was changed.",
        )
    return None


def check_page_size(text: str, old: str | None = None) -> None:
    """Refuse a page over MAX_PAGE_BYTES. A page already over the cap may still shrink or stay
    the same size, so an old big page is never locked out of a small edit."""
    n = len(text.encode("utf-8"))
    if n > MAX_PAGE_BYTES and (old is None or n > len(old.encode("utf-8"))):
        raise invalid(
            f"The page is {n // 1024} KB; the limit is {MAX_PAGE_BYTES // 1024} KB; "
            "split it into several pages."
        )
