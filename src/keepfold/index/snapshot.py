"""The legacy snapshot's note reader and the cold walk's store lookup."""

from __future__ import annotations

from keepfold import seams
from keepfold.vault import Note, Vault


def _snap_note(e, path, kind: str, stat) -> Note | None:
    """The note as snapshot entry `e` holds it while its (mtime_ns, size) still equal `stat`;
    else None. A private entry has no fields or body: it only marks the id private."""
    if not (
        isinstance(e, list)
        and len(e) in (5, 6)
        and e[:2] == list(stat)
        and e[2] == kind
        and e[3] == path.stem
        and isinstance(e[4], dict)
    ):
        return None
    if len(e) == 5:
        return (
            Note(path, kind, path.stem, {"private": True}, "")
            if e[4].get("private") is True
            else None
        )
    return Note(path, kind, path.stem, e[4], e[5]) if isinstance(e[5], str) else None


def snapshot_lookup(vault: Vault, kinds):
    """A vault.iter_notes `snap` for a read-only walk of `kinds` in a cold process (tools/list's
    hidden words): a note the parse cache lacks comes from the index store (a read-only open,
    `index_ro`) while its stat still matches, its values JSON; a private one is a marker with
    no fields, but for a mistake, which the walk reads itself. None when every note is cached
    or the store gives no rows. shortcut: no size guard against the YAML parses it saves; the
    rows of `kinds` are few (domains, areas, concepts, mistakes), add one if a caller asks for
    many."""
    from keepfold import index_ro
    from keepfold import vault as vault_mod

    kinds = tuple(kinds)
    if not seams.allowed(vault.root, "read"):
        return None
    if not sum(p not in vault_mod._PARSED for k in kinds for p in vault.note_paths(k)):
        return None
    rows = {
        r.rel: r
        for r in index_ro.pages(vault.root, kinds, markers=True)
        if not (r.marker and r.kind == "mistake")
    }
    if not rows:
        return None

    def look(path, kind: str, stat) -> Note | None:
        r = rows.get(path.relative_to(vault.root).as_posix())
        if r is None or r.kind != kind or r.id != path.stem or (r.mtime_ns, r.size) != tuple(stat):
            return None
        return Note(path, kind, path.stem, r.fields, r.body)

    return look


__all__ = (
    "_snap_note",
    "snapshot_lookup",
)
