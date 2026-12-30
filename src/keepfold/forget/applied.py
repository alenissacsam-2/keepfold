"""The per-device record of which ledger events this device has applied to a vault
(`~/.keepfold/redact-applied.json`), kept outside the vault on purpose."""

from __future__ import annotations

import json
from pathlib import Path

from keepfold import kfhome
from keepfold.vault import Vault

__all__ = (
    "APPLIED",
    "_applied",
    "mark_applied",
)


APPLIED = "redact-applied.json"  # ~/.keepfold: {vault folder: ledger event ids applied here}


def _applied() -> tuple[Path, dict]:
    p = kfhome.home() / APPLIED
    try:
        data = json.loads(p.read_text("utf-8"))
    except OSError, ValueError:
        data = {}
    return p, data if isinstance(data, dict) else {}


def mark_applied(vault: Vault, ids) -> None:
    """Ledger events this device has applied to `vault` (written by its own forget, or
    re-applied), so `reapply_due` passes them by. Per device, so outside the vault."""
    from keepfold import atomic

    p, data = _applied()
    have = set(data.get(str(vault.root)) or [])
    if set(ids) - have:
        data[str(vault.root)] = sorted(have | set(ids))
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic.replace(p, json.dumps(data))
