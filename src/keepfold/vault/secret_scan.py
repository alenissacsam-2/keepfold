"""The secret scan every write of note text runs."""

from __future__ import annotations

from keepfold.secret_rules import SECRET_RES

from .errors import VaultError

__all__ = [
    "secret_pattern",
    "scan_secrets",
]


def secret_pattern(text: str) -> str | None:
    """The first SECRET_RES pattern `text` matches (the regex, never the match), or None."""
    return next((rx.pattern for rx in SECRET_RES if rx.search(text)), None)


def scan_secrets(text: str) -> None:
    """Raise VaultError("secret_detected") when `text` looks like it holds a key or token."""
    if secret_pattern(text):
        raise VaultError(
            "secret_detected",
            "The text looks like it holds a key or token; remove it and try again.",
        )
