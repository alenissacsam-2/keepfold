"""Plain, read-only facts the Status board and Setup show: the config, the notes folder,
the last index, the search model and the guided-import counts. Only
numbers, booleans and date strings leave here (`safe`)."""

from __future__ import annotations

import contextlib
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from keepfold import cachedir, i18n
from keepfold.vault import CHAT_ARCHIVE, Vault, in_temp_folder

__all__ = [
    "_DATE",
    "config",
    "safe",
    "when",
    "notes",
    "vault",
    "pages_by_kind",
    "indexed",
    "embedding",
    "imports",
]


_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ][0-9:.]+(?:Z|[+-]\d{2}:?\d{2})?)?")


def config() -> dict:
    """The app's config.yaml as a dict (through `keepfold.taint`)."""
    from keepfold import taint

    return taint.config()


def safe(d) -> dict:
    """Only numbers, booleans and date strings: what a browse answer may show the page."""
    if not isinstance(d, dict):
        return {}
    return {
        str(k): v
        for k, v in d.items()
        if isinstance(v, (bool, int, float)) or (isinstance(v, str) and _DATE.fullmatch(v))
    }


def when(p: Path) -> str | None:
    """`path`'s modified time as "YYYY-MM-DD HH:MM", or None when it cannot be read."""
    try:
        return datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    except OSError:
        return None


# ---- vault ----------------------------------------------------------------------------------


def notes(root: Path) -> int:
    """Markdown pages in the vault, outside dot folders and browse/ (counted, never read)."""
    n = 0
    for dirpath, dirnames, filenames in os.walk(root):
        top = Path(dirpath) == root
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and not (top and d == "browse")]
        n += sum(f.endswith(".md") for f in filenames)
    return n


def coverage(root: Path, n_notes: int | None = None) -> dict | None:
    """{notes, indexed, failed}: the pages on disk against the pages the search store holds. A
    page the store lacks is one it could not read yet (a broken file, a build still running).
    None without a readable store (a first run)."""
    from keepfold import index_ro

    held = index_ro.stored(root)
    if held is None:
        return None
    n = notes(root) if n_notes is None else n_notes
    return {"notes": n, "indexed": min(held, n), "failed": max(0, n - held)}


def pages_by_kind(v: Vault) -> dict[str, int]:
    """Pages on disk per kind, the kinds with none left out. Counted, never read, through
    `Vault.note_entries` (the folder rule the index scans). Private pages count, as in `notes`;
    the site pages under browse/sites are left out, and browse/private is never entered."""
    sites = v.root / Vault.KIND_DIRS["browse"] / "sites"
    out = {}
    for kind in Vault.KIND_DIRS:
        n = sum(
            1
            for e in v.note_entries(kind)
            if not (kind == "browse" and sites in Path(e.path).parents)
        )
        if n:
            out[kind] = n
    return out


def vault(root: Path | None) -> dict:
    """The notes folder's facts: a Keepfold folder or not, pages, index, backups, restore test."""
    if root is None:
        return {"path": None, "ok": False}
    from keepfold import backup, doctor, taint
    from keepfold.vault import VaultError

    ok = (root / ".keepfold").is_dir()
    try:  # the zips live outside the vault, in ~/.keepfold/backups/<vault id>
        where = backup.folder(root) if ok else None
    except VaultError:  # backup.folder is inside the vault: no backup can be made there
        where = None
    zips = backup.zips(where) if where else []
    n_notes = notes(root) if ok else 0
    return {
        "path": str(root),
        "ok": ok,
        "exists": root.is_dir(),
        "temp": in_temp_folder(root),
        "notes": n_notes,
        "last_index": indexed(root),
        "indexing": indexing(root),
        "coverage": coverage(root, n_notes) if ok else None,
        "backups": len(zips),
        "last_backup": when(zips[-1]) if zips else None,
        "backup_folder": str(where) if where else None,
        # the doctor's restore-test row, [PASS|WARN, text], for the Backups row
        "restore_test": (lambda r: [r[0], i18n.same(r[2])])(
            doctor.restore_test(taint.config().get("backup"), root)
        ),
    }


def indexing(root: Path | None) -> dict | None:
    """{"done", "total"} while a big first embedding of the notes runs (counts only), else None.
    Read from the embedder's module only if it is already loaded: asking never imports it."""
    fill = sys.modules.get("keepfold.semantic.vector_fill")
    return fill.indexing(root) if fill else None


def indexed(root: Path) -> str | None:
    """When the notes were last indexed: the vector cache "Index my notes" writes. The one
    answer Setup, Status and Dashboard and vault all show."""
    from keepfold import semantic

    # the store search uses; a save lands in its -wal first
    p = cachedir.at(root, semantic.store_rel(semantic.CACHE, semantic.active_model(root)))
    return max(
        filter(None, (when(p), when(Path(f"{p}-wal")) if p.is_file() else None)), default=None
    )


def embedding(root: Path | None = None) -> dict:
    """`active`: the preset search uses; `pending`: the chosen one when it is downloaded but its
    index not built yet (semantic.active waits for it)."""
    from keepfold import doctor, semantic

    d = semantic.models_dir()
    now, chosen = semantic.active(root), semantic.chosen()
    out = {
        "downloaded": doctor.search_model_ready(root=root),
        "dir": str(d),
        "active": now,
        "pending": chosen if chosen != now and semantic.downloaded(chosen) else None,
    }
    if root is not None:
        out["indexed"] = indexed(root)
    return out


def imports(root: Path | None = None) -> dict:
    """Per guided-import source: what is imported so far, and when. Chats: conversations in
    their folder (its time); notes: the resource pages the notes import names; calendar: the
    event lines on its month pages (the newest page's time); docs, repos and highlights:
    their pages."""
    from keepfold import chats

    out = {}
    for source, (folder, _) in chats.EXPORT_DIRS.items():
        d = chats.export_root() / folder
        n = sum(1 for _ in d.glob("*.jsonl")) if d.is_dir() else 0
        out[source] = {"count": n, "when": when(d) if n else None}
    if root is not None:
        from keepfold import importers

        # the resource folders of either layout, not the saved chats' (their own folder)
        res = [
            root / d for d in Vault.dirs("resource") if d not in (CHAT_ARCHIVE, Vault.ROOM_CHATS)
        ]
        notes = [p for k in importers.LABELS for d in res for p in d.glob(f"{k}-*.md")]
        cal = [p for d in res for p in d.glob("calendar-*.md")]
        events = 0
        for p in cal:
            with contextlib.suppress(OSError):
                events += sum(x.startswith("- ") for x in p.read_text("utf-8").splitlines())
        more = {
            k: [p for g in globs for d in res for p in d.glob(g)]
            for k, globs in (
                ("docs", ("docs-*.md",)),
                ("repos", ("repo-*.md",)),
                ("highlights", ("highlights-*.md", "pocket-*.md")),
                ("mail", ("mail-*.md",)),
                ("selfchat", ("selfchat-*.md",)),
                ("location", ("location-*.md",)),
                ("photos", ("photos-*.md",)),
                ("spotify", ("listening-*.md",)),
                ("voice-memos", ("voice-*.md",)),
            )
        }
        for source, pages, n in (
            ("notes", notes, len(notes)),
            ("calendar", cal, events),
            *((k, ps, len(ps)) for k, ps in more.items()),
        ):
            out[source] = {"count": n, "when": max(when(p) or "" for p in pages) if n else None}
    return out
