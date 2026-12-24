"""Import cursors: what each source's last import saw, so a rerun skips the unchanged without
parsing it and a cancelled run goes on where it stopped.

A source that wants one builds a `Cursor` and sets it on its `sources.Source`; `sources.run`
binds it to the vault, saves it when the run ends (a cancelled or failed run too) and marks each
item written or found already in. `.keepfold/import-cursors.json` maps source id -> key ->
[signature, page id]. A hit needs its page still in the vault, so a page the owner deleted
comes back. The file is a cache: lose it and the next run parses again; dedupe still stops
duplicates.
"""

from __future__ import annotations

import json

from keepfold import sources
from keepfold.vault import Vault

__all__ = ["CURSORS_FILE", "UNCHANGED", "Cursor"]

CURSORS_FILE = ".keepfold/import-cursors.json"
UNCHANGED = "unchanged since the last import"  # a source yields this for an entry it skipped


class Cursor:
    """One source's cursor. Unbound until `bind`; then `same`, `mark` and `after_run` work."""

    UNCHANGED = UNCHANGED  # sources.run reads it off the cursor, so it never imports this module

    def __init__(self) -> None:
        self._vault: Vault | None = None
        self._id = ""
        self._save = False
        self._seen: dict[str, list] = {}
        self._alive: set[str] = set()
        self._after: dict[str, str] = {}

    def bind(self, vault: Vault, source_id: str, save: bool = True) -> None:
        """Load this source's entries; `save` False (a dry run) keeps the file as it is."""
        self._vault, self._id, self._save = vault, source_id, save
        try:
            data = json.loads((vault.root / CURSORS_FILE).read_text("utf-8"))
        except OSError, ValueError:
            data = {}
        mine = data.get(source_id) if isinstance(data, dict) else None
        self._seen = mine if isinstance(mine, dict) else {}
        self._alive = {p.stem for p in sources._resource_pages(vault)}

    def same(self, key: str, sig: str) -> bool:
        """Whether `key` was imported with this signature and its page is still there."""
        got = self._seen.get(key)
        return bool(got) and got[0] == sig and (not got[1] or got[1] in self._alive)

    def mark(self, key: str, sig: str, page: str) -> None:
        self._seen[key] = [sig, page]

    def after_run(self, key: str, sig: str) -> None:
        """Mark `key` (a whole input, with no page of its own) once the run ends cleanly."""
        self._after[key] = sig

    def finish(self, ok: bool) -> None:
        """End of a run: save the marks (`after_run`'s only when it `ok`)."""
        if ok:
            self._seen.update({k: [s, ""] for k, s in self._after.items()})
        self._after.clear()
        if self._vault is None or not self._save:
            return
        try:
            data = json.loads((self._vault.root / CURSORS_FILE).read_text("utf-8"))
        except OSError, ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        data[self._id] = self._seen
        self._vault.write_text(self._vault.root / CURSORS_FILE, json.dumps(data, sort_keys=True))
