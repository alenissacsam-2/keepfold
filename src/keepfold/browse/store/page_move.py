"""The once-only move of the site Markdown pages out of the vault into the store
(`migrate`): the rows are made from the counts, the pages are zipped into
`.keepfold/backups/browse-pages-<date>.zip` (checked) and only then removed from the vault."""

from __future__ import annotations

import os
import re
import sqlite3
import time
import zipfile
from contextlib import closing
from datetime import date

from keepfold.browse import sites
from keepfold.browse.privacy import Settings
from keepfold.vault import Vault, VaultError

from . import database
from .database import BACKUPS, exists, get_meta, set_meta
from .site_pages import put_pages

__all__ = [
    "MIGRATE_STEPS",
    "_HOST_LINE",
    "_PRIVATE_LINE",
    "_page_site",
    "_prune_dirs",
    "_site_page_files",
    "_zip",
    "migrate",
    "migrated",
]


def migrated(vault: Vault) -> bool:
    """True once `migrate` moved the site pages out of the vault: from then on the site pages
    live in the store only (`sites.write`)."""
    if not exists(vault):
        return False
    try:
        with closing(database.connect(vault)) as con:
            return bool(get_meta(con, "pages_migrated"))
    except sqlite3.Error:
        return False


def _site_page_files(vault: Vault) -> list:
    """The site Markdown pages `sites.write` made (and the site indexes beside them)."""
    out = []
    for d in (sites.SITES_DIR, sites.HIDDEN_SITES_DIR):
        out += [p for p in sorted((vault.root / d).rglob("*.md")) if sites._ours(p)]
    return out


_HOST_LINE = re.compile(r'^host: "?([^"\n]+)"?$', re.MULTILINE)  # a site page's frontmatter
_PRIVATE_LINE = re.compile(r"^private: true$", re.MULTILINE)


def _page_site(path) -> tuple[str, bool] | None:
    """(host, private) from a site page's frontmatter; None for an index page."""
    head = path.read_bytes()[:2000].decode("utf-8", "replace")
    m = _HOST_LINE.search(head)
    if not m:
        return None
    return m.group(1), bool(_PRIVATE_LINE.search(head))


MIGRATE_STEPS = (
    "saving the site rows",
    "zipping the site pages",
    "removing the site pages",
    "making the profiles",
)


def _new_report(files: list, pages: list) -> dict:
    """The counts `migrate` starts from: the pages and files on disk, nothing moved yet."""
    return {
        "pages": sum(1 for _, s in pages if s),
        "files": len(files),
        "missing": 0,
        "zip": None,
        "removed": 0,
        "already": False,
    }


def _save_site_rows(
    vault: Vault, settings: Settings, files: list, dry_run: bool, report: dict
) -> set[tuple[str, bool]] | None:
    """Make the site rows from the counts (`sites.pages` into the store; in memory for a dry
    run) and return the (site, hidden) pairs the store holds. None when the run ends here: the
    pages are moved already and nothing is left on disk, or it is a dry run."""
    with closing(database.connect(vault, memory=dry_run)) as con:
        if get_meta(con, "pages_migrated"):
            report["already"] = True
            if not files or dry_run:
                return None
        days, _ = sites.load_days(vault)
        llm = sites.load_cache(vault)["llm"]
        put_pages(con, sites.pages(vault, settings, days, llm), llm)
        return {(s, bool(h)) for s, h in con.execute("SELECT site, hidden FROM site_pages")}


def _remove_pages(vault: Vault, files: list, report: dict, step, today: str | None) -> None:
    """Zip the site pages (checked), then remove them from the vault, saying the progress."""
    report["zip"] = _zip(vault, files, today or date.today().isoformat())
    last = time.monotonic()
    for n, p in enumerate(files):
        report["removed"] += vault.remove(p)
        if time.monotonic() - last >= 0.5 or n + 1 == len(files):
            step(3, n + 1, len(files))
            last = time.monotonic()
    for d in (sites.SITES_DIR, sites.HIDDEN_SITES_DIR):
        _prune_dirs(vault.root / d)


@sites.held
def migrate(
    vault: Vault, *, settings: Settings, dry_run: bool = False, step=None, today: str | None = None
) -> dict:
    """The once-only move of the site Markdown pages into the store (the explicit step the app
    runs first): the site rows are made from the counts (`sites.write` into the store), every
    page on disk must then be in the store (else nothing moves, `missing` says how many),
    the pages go into `.keepfold/backups/browse-pages-<date>.zip` (checked: as many entries as
    pages), and only then are they removed from the vault. Safe to run again; `dry_run`
    reports what it would do and changes nothing. `step(n, done, total)` as each of
    MIGRATE_STEPS goes (n from 1). Under the browse-wide lock. Counts only."""
    from keepfold import taint

    taint.check_config("the browsing import")  # `settings` may be the defaults read in its place
    step = step or (lambda n, done, total: None)
    step(1, 0, 1)
    files = _site_page_files(vault)
    pages = [(p, _page_site(p)) for p in files]
    report = _new_report(files, pages)
    from keepfold.browse import legacy  # the counts from before the store come first

    moved = {} if dry_run else legacy.migrate(vault)
    if moved.get(sites.DAYS, "migrated") != "migrated":  # torn or not read in: pages stay
        report["error"] = "site counts unreadable"
        return report
    held = _save_site_rows(vault, settings, files, dry_run, report)
    if held is None:
        return report
    report["sites"] = len(held)
    report["missing"] = sum(1 for _, s in pages if s and s not in held)
    if dry_run or report["missing"]:
        return report
    step(2, 0, 1)
    if files:
        _remove_pages(vault, files, report, step, today)
    with closing(database.connect(vault)) as con, con:
        set_meta(con, "pages_migrated", today or date.today().isoformat())
    # the site rows, the profile and CSVs as the store keeps them; the pages' vectors go
    step(4, 0, 1)
    sites.write(vault, settings)
    from keepfold.browse import forget

    forget.prune_vectors(vault)
    step(4, 1, 1)
    return report


def _zip(vault: Vault, files: list, today: str) -> str:
    """Zip `files` (paths kept relative to the vault) into a new browse-pages zip; raise
    VaultError when the zip does not hold every one."""
    dest_dir = vault.root / BACKUPS
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"browse-pages-{today}.zip"
    n = 2
    while dest.exists():
        dest = dest_dir / f"browse-pages-{today}-{n}.zip"
        n += 1
    tmp = dest.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for p in files:
                z.write(p, p.relative_to(vault.root).as_posix())
        with zipfile.ZipFile(tmp) as z:
            if len(z.namelist()) != len(files) or z.testzip() is not None:
                raise VaultError(
                    "backup_failed", "The site pages' zip is incomplete; nothing was removed."
                )
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dest.relative_to(vault.root).as_posix()


def _prune_dirs(root) -> None:
    """Remove empty folders under `root` (and `root` when it ends up empty)."""
    if not root.is_dir():
        return
    for d in sorted((p for p in root.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)):
        try:
            d.rmdir()
        except OSError:
            pass
    try:
        root.rmdir()
    except OSError:
        pass
