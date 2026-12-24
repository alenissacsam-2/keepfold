"""One page file to `index_cols.Derived`, in a worker process (parallel first build, brief I).

Workers only read and parse: the same `vault._split` / `_load_fm` (ruamel) and `index_cols.derive`
as the serial path, so no parsed value can differ. They never touch a database. The note comes
back with plain-JSON fields (what `_put_page` stores anyway; `plain` is idempotent), since a
ruamel tree is slow to pickle.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from ruamel.yaml.comments import CommentedMap

from keepfold import index_cols
from keepfold import vault as vault_mod
from keepfold.vault import Note, paths


def parse_one(job: tuple[str, str, str, bool, str]) -> tuple[Any, ...]:
    """job = (rel, kind, path, hash_it, root). Returns ("ok", Note, Derived, hash|None) or
    ("err", error class name, vault.parse_error text); never the page's text."""
    rel, kind, p, hash_it, root = job
    try:
        path = Path(p)
        if not paths.inside(Path(root), path):  # vault._contained, here so workers pay for it
            raise ValueError("The path must stay inside the vault.")
        data = path.read_bytes()
        text = data.decode("utf-8")
        parts = vault_mod._split(text)
        note = Note(
            path,
            kind,
            path.stem,
            CommentedMap() if parts is None else vault_mod._load_fm(parts[1]),
            text if parts is None else parts[3],
        )
        derived = index_cols.derive(note)  # on the ruamel values, as the serial path does
        note = Note(path, kind, note.id, index_cols.plain(note.fields), note.body)
        return (
            "ok",
            note,
            derived,
            hashlib.blake2b(data, digest_size=16).digest() if hash_it else None,
        )
    except Exception as e:  # noqa: BLE001  (YAML, encoding: the main process skips the page)
        return ("err", type(e).__name__, vault_mod.parse_error(e))
