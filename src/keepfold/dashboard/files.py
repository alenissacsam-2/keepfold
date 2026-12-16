"""Files the `keepfold dashboard` command writes into the vault.

`write_index` regenerates `index.md`, the text map of every non-private page; `retire_old` moves
the `dashboard.html` that old versions wrote into `.keepfold/backups/`. Both go through
`vault.write_text`, so every write is atomic and under the vault lock.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from keepfold import planner
from keepfold.catalog import Catalog
from keepfold.dashboard.data import _snapshot_parses
from keepfold.events import local_day
from keepfold.render import index_md
from keepfold.vault import Vault, is_private


def retire_old(vault: Vault) -> Path | None:
    """`.keepfold/dashboard.html`, which Keepfold no longer writes, moves to `.keepfold/backups/`
    once (copied, then removed; never deleted outright). The new path, or None."""
    old = vault.root / ".keepfold" / "dashboard.html"
    if not old.is_file():
        return None
    day = datetime.fromtimestamp(old.stat().st_mtime).strftime("%Y-%m-%d")
    backup = vault.write_text(
        vault.root / ".keepfold" / "backups" / f"dashboard-{day}.html",
        old.read_bytes().decode("utf-8", "replace"),
    )
    vault.remove(old)
    return backup


def write_index(vault: Vault, *, now: datetime) -> Path:
    """Regenerate `<vault>/index.md`, the one-file text map of every non-private page. Built
    on demand (`keepfold dashboard`), never at session close."""
    catalog = Catalog.load(vault)
    with _snapshot_parses(vault):
        after, _ = planner.current_states(vault, local_day(now), catalog)
        private = planner.hidden(vault, catalog)
        notes = [n for n in vault.iter_notes() if not is_private(n) and n.id not in private]
        text = index_md(notes, catalog.entries, {c: s.state for c, s in after.items()})
    return vault.write_text(vault.root / "index.md", text)
