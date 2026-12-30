"""The backup checks: whether backups are encrypted, when the newest one was made, free disk
space, and when a restore was last tested."""

from __future__ import annotations

import shutil
from pathlib import Path

__all__ = (
    "check_backups",
    "_age_rows",
    "_encryption_rows",
    "restore_test",
)


def check_backups(root: Path) -> list[tuple[str, str, str, str]]:
    """Whether backups are encrypted (`keepfold backup setup` has run) and how many days ago
    the passphrase last opened the recovery key (`keepfold backup check`). Also deletes stale
    backup-snap-* files a crash left in ~/.keepfold/tmp."""
    from keepfold import backup, taint

    backup.sweep_snapshots()
    rows = _encryption_rows(taint.config().get("backup"), root)
    return [rows[0], *_age_rows(root), *rows[1:]]


def _age_rows(root: Path) -> list[tuple[str, str, str, str]]:
    """When the newest backup was made, and the free space on the vault's drive."""

    from keepfold import backup
    from keepfold.backup import paths
    from keepfold.vault import VaultError

    age = backup.age_days(root)
    if age is not None and age < 8:
        rows = [("PASS", "Last backup", f"{age} days ago", "")]
    else:
        rows = [("WARN", "Last backup", *backup.stale(root))]
    try:
        mb = paths.folder_size(backup.folder(root)) / 1e6
        if mb:
            rows.append(("PASS", "Backup size", f"{mb:.0f} MB in all", ""))
    except OSError, VaultError:
        pass
    try:
        free = shutil.disk_usage(root).free
    except OSError:
        return rows
    if free < 1e9:
        return [
            *rows,
            (
                "WARN",
                "Free space",
                f"only {free / 1e6:.0f} MB free on the vault's "
                "drive: a backup needs twice the vault's size",
                "Free some space, or "
                "move the backups to another drive (`backup.folder` in config.yaml).",
            ),
        ]
    return [*rows, ("PASS", "Free space", f"{free / 1e9:.0f} GB free on the vault's drive", "")]


def _encryption_rows(cfg, root: Path | None = None) -> list[tuple[str, str, str, str]]:
    from datetime import date

    cfg = cfg if isinstance(cfg, dict) else {}
    name = "Backup encryption"
    if not cfg.get("recovery"):
        return [
            (
                "WARN",
                name,
                "backups are not encrypted: a backup zip holds everything in the "
                "notes folder, private browsing included",
                "Run `keepfold backup setup`.",
            )
        ]
    rows = [("PASS", name, "backups are encrypted to your recovery key", "")]
    name = "Backup passphrase"
    try:
        days = (date.today() - date.fromisoformat(str(cfg.get("checked")))).days
    except ValueError:
        return [
            *rows,
            (
                "WARN",
                name,
                "never checked: nothing has shown the passphrase still opens your backups",
                "Run `keepfold backup check`.",
            ),
            restore_test(cfg, root),
        ]
    rows.append(("PASS", name, f"last checked {days} days ago", ""))
    return [*rows, restore_test(cfg, root)]


def restore_test(cfg: dict, root: Path | None = None) -> tuple[str, str, str, str]:
    """When `keepfold backup verify` last restored a backup of the vault `root` and compared it
    with that vault (`root` None: the old global stamp)."""
    from datetime import date

    from keepfold import backup

    name, fix = "Last restore test", "Run `keepfold backup verify`."
    v = backup.stamp_for(cfg, root)
    try:
        days = (date.today() - date.fromisoformat(str(v["at"]))).days
    except TypeError, KeyError, ValueError:
        return ("WARN", name, "never run: nothing has shown a backup restores", fix)
    if not v.get("ok"):
        return ("WARN", name, f"{days} days ago: the backup did not match the vault", fix)
    if days > 30:
        return ("WARN", name, f"last passed {days} days ago", fix)
    return ("PASS", name, f"passed {days} days ago", "")
