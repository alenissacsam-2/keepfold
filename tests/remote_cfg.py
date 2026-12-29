"""A made-up `keepfold remote` config for the remote tests: no real ssh, no real server."""

from __future__ import annotations

import sys

from keepfold.remote.config import Remote

SALT = "ab" * 32
OTHER_SALT = "cd" * 32


def make_cfg(**changes) -> Remote:
    """A valid-looking Remote (not read from a file, so its ssh_path need not exist)."""
    base = {
        "host": "vps.example.com",
        "label_salt": SALT,
        "ssh_path": sys.executable,
        "joined_at": "2026-12-29T10:00:00Z",
        "server_version": "0.9.3",
    }
    return Remote(**{**base, **changes})
