"""Where a vault's backups live and what they are called: the backup folder and its settings in
config.yaml, the file-name pattern, the age and due checks, the private temp folder for SQLite
snapshots, and the names of the folders and members inside a zip. Every other backup module builds
on these; nothing here reads or writes a zip."""

from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path

from keepfold import taint, vault_format
from keepfold.vault import VaultError

__all__ = (
    "SEALED_DIR",
    "KEYS_MEMBER",
    "SNAP_PREFIX",
    "SNAP_MAX_AGE",
    "CHAT_STATE",
    "EXTRA_DIR",
    "SETTINGS_MEMBER",
    "CHATS_PREFIX",
    "CHAT_DIR",
    "CHAT_FILE",
    "ZIP_RE",
    "ID_RE",
    "_refuse",
    "_backup_cfg",
    "_vault_id",
    "base",
    "folder",
    "restored_folder",
    "zips",
    "auto_keep",
    "folder_size",
    "last",
    "encrypted",
    "age_days",
    "unsaved",
    "due",
    "stale",
    "tmp_dir",
    "sweep_snapshots",
    "same_drive",
)


SEALED_DIR = ".keepfold-sealed"  # a sealed zip's own folder: never unpacked into a vault
KEYS_MEMBER = f"{SEALED_DIR}/redaction-keys"

SNAP_PREFIX, SNAP_MAX_AGE = "backup-snap-", 86400  # a crash's leftover is swept after a day
CHAT_STATE = ".keepfold/chat-import.sqlite"  # chat_import.STATE

EXTRA_DIR = ".keepfold-extra"  # a backup's own extras; restore never unpacks them as files
SETTINGS_MEMBER = f"{EXTRA_DIR}/keepfold-settings.yaml"
CHATS_PREFIX = f"{EXTRA_DIR}/chats/"
CHAT_DIR = ".keepfold/browse/chat"  # chat.DIR (not imported: chat loads the search stack)
CHAT_FILE = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}\.jsonl")  # chat.ID_RE

# group 3 is ".age": a sealed backup. No reason: a 0.x manual zip
ZIP_RE = re.compile(r"keepfold-(\d{8}-\d{6})(?:-([a-z]+))?\.zip(\.age)?")
ID_RE = re.compile(r"[0-9A-Za-z]{10,40}")  # a vault_id fit to name a folder


def _refuse(msg: str) -> VaultError:
    return VaultError("invalid_argument", msg)


def _backup_cfg() -> dict:
    """The `backup:` section of config.yaml; {} when it is missing or not a mapping."""
    cfg = taint.config().get("backup")
    return cfg if isinstance(cfg, dict) else {}


def _vault_id(root: Path) -> object:
    """The vault_id in the format stamp of `root` (None while the vault has no stamp)."""
    return vault_format.state(root).stamp.get("vault_id")


def base(root: Path | None = None) -> Path:
    """The folder that holds every vault's backup folder: `backup.folder` in config.yaml, else
    ~/.keepfold/backups. It also holds `recovery-identity.age` (the passphrase-sealed recovery
    key, made by `keepfold backup setup`). VaultError when it is inside the vault `root`."""
    f = _backup_cfg().get("folder")
    where = (
        Path(f).expanduser()
        if isinstance(f, str) and f.strip()
        else Path.home() / ".keepfold" / "backups"
    ).resolve()
    if root is not None and where.is_relative_to(Path(root).resolve()):
        raise _refuse(
            f"The backup folder {where} (backup.folder in config.yaml) is inside the "
            "vault; pick a folder outside it, ideally on another drive."
        )
    return where


def folder(root: Path) -> Path:
    """Where `backup` puts `root`'s zips: <backup.folder or ~/.keepfold/backups>/<vault_id>, or
    that folder alone while the vault has no stamp yet. VaultError when backup.folder is inside
    the vault."""
    root = Path(root).resolve()
    where = base(root)
    vid = _vault_id(root)
    return where / vid if isinstance(vid, str) and ID_RE.fullmatch(vid) else where


def restored_folder(root: Path) -> Path | None:
    """After a restore, the backup folder of the vault `root` was restored from (its new vault_id
    names a new folder, the old one still holds the same history); None for any other vault."""
    old = (vault_format.state(Path(root).resolve()).stamp.get("restored_from") or {}).get(
        "vault_id"
    )
    return folder(root).parent / old if isinstance(old, str) and ID_RE.fullmatch(old) else None


def zips(d: Path, reason: str | None = None) -> list[Path]:
    """The backup files in `d` (plain `.zip` and sealed `.zip.age`; of `reason`, if given),
    oldest first."""
    out = [
        (m[1], p)
        for p in Path(d).glob("keepfold-*.zip*")
        if (m := ZIP_RE.fullmatch(p.name)) and reason in (None, m[2] or "manual")
    ]
    return [p for _, p in sorted(out)]


def auto_keep(files: list[Path], daily: int = 7, weekly: int = 4) -> set[Path]:
    """Which automatic backups to keep (grandfather-father-son): the newest zip of each of the
    `daily` most recent days that have one, plus the newest zip of each of the `weekly` most
    recent ISO weeks that no kept daily zip falls in. Pure: it reads names, never files."""
    by_day: dict[str, Path] = {}  # sorted by time, so the last zip of a day wins
    for p in sorted(files, key=lambda p: p.name):
        if m := ZIP_RE.fullmatch(p.name):
            by_day[m[1][:8]] = p
    days = sorted(by_day, reverse=True)
    keep = {by_day[d] for d in days[:daily]}
    covered = {datetime.strptime(d, "%Y%m%d").isocalendar()[:2] for d in days[:daily]}
    seen: set[tuple[int, int]] = set()
    for d in days[daily:]:
        week = datetime.strptime(d, "%Y%m%d").isocalendar()[:2]
        if week not in covered and week not in seen and len(seen) < weekly:
            seen.add(week)
            keep.add(by_day[d])  # days run newest first: the first of a week is its newest
    return keep


def folder_size(d: Path) -> int:
    """Total bytes of the backup files in `d` (doctor's size row)."""
    return sum(p.stat().st_size for p in zips(d))


def last(root: Path) -> Path | None:
    """The newest backup zip of `root` in `folder(root)`, any reason."""
    return (zips(folder(root)) or [None])[-1]


def encrypted() -> bool:
    """`keepfold backup setup` has run (`backup.recovery` in config.yaml)."""
    return bool(_backup_cfg().get("recovery"))


def age_days(root: Path, now: float | None = None) -> int | None:
    """Whole days since the newest backup zip of `root` (any reason) was written; None when there
    is none or the backup folder is unusable. `now` (epoch seconds) is for tests."""
    try:
        p = last(root)
        return None if p is None else int(((now or time.time()) - p.stat().st_mtime) // 86400)
    except OSError, VaultError:
        return None


def unsaved(root: Path, now: float | None = None, grace_days: int = 3) -> bool:
    """No backup exists and the vault was made `grace_days` or more ago (the stamp's age). Home's
    one quiet line; false when the stamp is missing or the backup folder is unusable."""
    try:
        made = (Path(root) / vault_format.STAMP).stat().st_mtime
        return last(root) is None and ((now or time.time()) - made) >= grace_days * 86400
    except OSError, VaultError:
        return False


def due(root: Path, now: float | None = None) -> bool:
    """Backups are encrypted and the newest zip of any reason is 7+ days old, or none exists.
    Never true for plain backups: an automatic plain zip would hold private browsing unasked."""
    if not encrypted():
        return False
    age = age_days(root, now)
    return age is None or age >= 7


def stale(root: Path, now: float | None = None) -> tuple[str, str]:
    """(what, next step) for an old or missing backup: the doctor row and the Status nudge."""
    age = age_days(root, now)
    return (
        "never backed up" if age is None else f"last backup {age} days ago",
        "Run `keepfold backup`."
        if encrypted()
        else "Run `keepfold backup setup` first, then `keepfold backup`.",
    )


def tmp_dir() -> Path:
    """~/.keepfold/tmp, a private folder on the profile disk (never synced, never beside a backup)
    where SQLite snapshots wait while they are zipped."""
    d = Path.home() / ".keepfold" / "tmp"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def sweep_snapshots(max_age: float = SNAP_MAX_AGE) -> int:
    """Delete backup-snap-* files older than `max_age` seconds in ~/.keepfold/tmp (a crash left
    them: they hold plain database copies); how many. Never raises."""
    n = 0
    try:
        for p in (Path.home() / ".keepfold" / "tmp").glob(f"{SNAP_PREFIX}*"):
            try:
                if time.time() - p.stat().st_mtime > max_age:
                    p.unlink()
                    n += 1
            except OSError:
                continue
    except OSError:
        pass
    return n


def same_drive(a: Path, b: Path) -> bool:
    """Whether the two paths are on one drive (device id)."""
    return Path(a).stat().st_dev == Path(b).stat().st_dev
