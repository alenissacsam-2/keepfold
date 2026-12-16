"""Reading a me/ page for prime: the note, its `## ` sections, and the words served when it is
missing or held back. Part of `keepfold.prime`.
"""

from __future__ import annotations

from keepfold.vault import Vault, VaultError

__all__ = [
    "NOT_RECORDED",
    "WITHHELD",
    "_sections",
    "me",
]

NOT_RECORDED = "not recorded yet; ask the user and save it with keepfold_patch."
# a non-owner server leaves out me/ pages not shared with work (tools.keepfold.Keepfold._withheld)
WITHHELD = "withheld: {n} me/ page(s) not shared with this server's role."


def _sections(body: str) -> list[str]:
    """Each `## ` section of a note body, heading line included."""
    return [f"## {c}".strip() for c in ("\n" + body).split("\n## ")[1:]]


def me(vault: Vault, id: str):
    """A me/ note, or None if the file does not exist or cannot be parsed."""
    try:
        return vault.read("me", id)
    except VaultError as e:
        if e.code in ("unknown_id", "invalid_argument"):  # unparsable: absent, not a failed prime
            return None
        raise
