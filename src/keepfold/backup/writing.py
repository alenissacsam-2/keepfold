"""Writing a backup: fill the zip (files, SQLite snapshots, `.git` under the vault lock, settings,
chats), write it plain or sealed, and delete the backups beyond the newest few of its reason."""

from __future__ import annotations

import logging
import os
import sqlite3
import tempfile
import zipfile
from collections.abc import Callable
from contextlib import ExitStack, closing, suppress
from datetime import datetime
from functools import partial
from pathlib import Path

from keepfold import localstate, seams, taint, vault_format
from keepfold.seal import SealedWriter, X25519Recipient
from keepfold.vault import Vault, VaultError, sqlite_ro_uri

from . import ledger, paths, planning, sealed_files, settings_carry

__all__ = (
    "KEEP",
    "_add",
    "_add_db_snapshot",
    "_add_chats",
    "_fill",
    "_write_plain",
    "backup",
    "backup_for_device",
    "_prune",
    "sqlite_ro_uri",
)


log = logging.getLogger("keepfold.backup")  # one name for the whole package, as before the split

# the newest zips kept per reason; manual's 10 is the owner's choice
KEEP = {
    "manual": 10,
    "update": 3,
    "migrate": 3,  # migrate: keepfold.migrations, before a run
}  # auto (the app's backups, only once encrypted) keeps by `paths.auto_keep`, not a count


def _hidden(root: Path) -> set[str]:
    """The ids of the private subjects of the vault at `root`, for a backup without private data."""
    from keepfold import planner
    from keepfold.catalog import Catalog

    v = Vault(root)
    return planner.hidden(v, Catalog.load(v))


def _add(
    z: zipfile.ZipFile,
    p: Path,
    root: Path,
    hide: set[str] | frozenset[str] = frozenset(),
    words: tuple[str, ...] = (),
) -> bool:
    """Zip `p`; False when it vanished since the walk (a lock, a -journal, a sync tool's temp
    file). Any other error, a file that exists but cannot be read, still fails the backup. An
    event log (`hide` non-empty) goes in without the words about the hidden subjects, and one of
    Keepfold's own text files (`words` non-empty) without the lines that name one."""
    rel = p.relative_to(root)
    try:
        if hide and rel.parts[0] == "events" and p.suffix == ".jsonl":
            z.writestr(rel.as_posix(), planning.public_events(p.read_bytes(), hide))
        elif words and _own_text(rel):
            z.writestr(rel.as_posix(), planning.without_words(p.read_bytes(), words))
        else:
            z.write(p, rel.as_posix())  # stat and open come before any zip entry
    except FileNotFoundError:
        return False
    return True


def _add_extra(z: zipfile.ZipFile, p: Path, name: str, words: tuple[str, ...]) -> None:
    """Zip a file from outside the vault as `name`, minus the lines naming one of `words`."""
    if words and name in planning.OWN_TEXT:
        z.writestr(name, planning.without_words(p.read_bytes(), words))
    else:
        z.write(p, name)


def _own_text(rel: Path) -> bool:
    return rel.as_posix() in planning.OWN_TEXT or rel.parts[0] in planning.OWN_DIRS


def _add_db_snapshot(z: zipfile.ZipFile, db: Path, name: str) -> None:
    """Zip a consistent SQLite snapshot of `db` as the member `name` (SQLite's own backup,
    through a temp file in ~/.keepfold/tmp), never the live file and its WAL."""
    fd, tmp = tempfile.mkstemp(dir=paths.tmp_dir(), prefix=paths.SNAP_PREFIX, suffix=".db")
    os.close(fd)
    snap = Path(tmp)
    try:
        with (
            closing(sqlite3.connect(sqlite_ro_uri(db), uri=True)) as src,
            closing(sqlite3.connect(snap)) as dst,
        ):
            src.backup(dst)
        z.write(snap, name)
    finally:
        snap.unlink(missing_ok=True)


def _add_chats(z: zipfile.ZipFile, root: Path) -> None:
    """Zip the local chat history under `.keepfold-extra/chats/`: this device's state folder
    first (keepfold.localstate), then the vault's own `.keepfold/browse/chat`, a name once."""
    folders = [localstate.at(root, paths.CHAT_DIR), root / paths.CHAT_DIR]
    seen: set[str] = set()
    for p in (p for f in dict.fromkeys(folders) for p in sorted(f.glob("*.jsonl"))):
        if not paths.CHAT_FILE.fullmatch(p.name) or p.name in seen:
            continue
        seen.add(p.name)
        # deleted since the listing
        with suppress(FileNotFoundError):
            z.write(p, paths.CHATS_PREFIX + p.name)


def _fill(z: zipfile.ZipFile, *, plan: planning._Plan, lock) -> None:
    """Put everything of `plan` into the open zip `z`; `.git` and `.gitignore` go in under `lock`,
    which commits take too, so a ref never precedes its objects."""
    root = plan.root
    hide = set() if plan.private else _hidden(root)
    words = () if plan.private else planning.private_words(root, hide)
    gone = sum(not _add(z, p, root, hide, words) for p in plan.files)
    for db in plan.dbs:
        if (src := planning.db_source(root, db)).is_file():
            _add_db_snapshot(z, src, db.relative_to(root).as_posix())
    with lock:
        later = [*plan.git_files()] if plan.private else []
        gitignore = [plan.gitignore] if plan.gitignore.is_file() else []
        gone += sum(not _add(z, p, root) for p in gitignore + later)
    # a --no-private zip is the one meant to be shared: browse.private_domains and
    # deny_domains name sites the user keeps private, so it carries no settings
    if plan.private and (text := settings_carry._settings_text(taint.config())):
        z.writestr(paths.SETTINGS_MEMBER, text)
    for p, name in plan.extra:
        with suppress(FileNotFoundError):  # deleted since the plan
            _add_extra(z, p, name, words)
    if plan.with_chats:
        _add_chats(z, root)
    if gone:
        log.debug("backup %s: skipped %d file(s) that vanished while zipping", plan.dest.name, gone)


def _write_plain(tmp: Path, dest: Path, fill: Callable[[zipfile.ZipFile], None]) -> None:
    """Write the zip to `tmp` and move it to `dest`."""
    with open(tmp, "wb") as f:
        with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
            fill(z)
        f.flush()
        os.fsync(f.fileno())  # the old backups go next: the new one must be on disk first
    os.replace(tmp, dest)


def backup(
    root: Path,
    dest_dir: Path | None = None,
    private: bool = True,
    reason: str = "manual",
    *,
    with_chats: bool = False,
) -> Path:
    """Zip `root` into dest_dir (default `folder(root)`); returns the backup's path: a zip, or,
    once `keepfold backup setup` has run, a sealed `.zip.age` (see `keepfold.backup`). An unstamped
    vault is stamped first (its vault_id names the folder). Refused when dest_dir is inside the
    vault or has less free space than twice the vault's size. `private` False leaves out the
    private pages and stores (see `keepfold.backup`). `with_chats` adds the local chat history
    (refused with `private=False`: it is private browsing's neighbour and a shared copy must not
    carry it)."""
    from keepfold import tombstone

    root = Path(root).resolve()
    seams.check(root, "read")
    if with_chats and not private:
        raise paths._refuse(
            "--with-chats cannot go with --no-private: chat history is private data."
        )
    v = Vault(root)
    if not (root / vault_format.STAMP).exists() and vault_format.writable(root):  # not in safe mode
        vault_format.write_stamp(v)
    ledger._mirror(v)  # this device's record of the forgets, for a restore after the vault is lost
    dest_dir = Path(dest_dir).resolve() if dest_dir else paths.folder(root)
    if dest_dir.is_relative_to(root):
        raise paths._refuse(f"{dest_dir} is inside the vault; back up to a folder outside it.")
    dest_dir.mkdir(parents=True, exist_ok=True)
    sealing = sealed_files._sealing(root, dest_dir)
    ext = ".zip.age" if sealing else ".zip"
    dest = dest_dir / f"keepfold-{datetime.now():%Y%m%d-%H%M%S}-{reason}{ext}"
    tmp = dest.with_name(dest.name + ".tmp")  # a sealed file's own temp has this name too
    plan = planning._plan(root, private, with_chats, dest, tmp)
    planning._check_space(dest_dir, plan)
    fill = partial(_fill, plan=plan, lock=sealed_files._lock(v, root))
    try:
        if sealing is None:
            _write_plain(tmp, dest, fill)
        else:
            # a --no-private backup leaves the redaction keys out too: a copy shared as "public"
            # must not carry what unlocks the forget ledger
            keys = tombstone.export_keys() if private else b""
            sealed_files._write_sealed(v, root, dest, dest_dir, sealing, fill=fill, keys=keys)
    finally:
        tmp.unlink(missing_ok=True)
    _check_new(dest)
    _prune(v, root, dest_dir, reason, sealing=sealing)
    return dest


def _check_new(dest: Path) -> None:
    """Open the new backup `dest` and read every member before any old one is pruned (and its key
    shredded). A bad one is deleted and raises, and the old backups stay."""
    from .opening import _open_zip

    try:
        with ExitStack() as stack:
            bad = _open_zip(dest, None, None, stack)[0].testzip()
        if bad is not None:
            raise paths._refuse(f"{bad!r} in the new backup fails its checksum")
    except (OSError, zipfile.BadZipFile, VaultError) as e:
        dest.unlink(missing_ok=True)
        raise paths._refuse(
            f"The new backup {dest.name} did not check out ({e}); it was deleted and the older "
            "backups were kept. Try again."
        ) from None


def backup_for_device(root: Path, dest: Path, recipient: X25519Recipient) -> Path:
    """The whole vault `root` as one sealed zip at `dest`, readable only by `recipient` (a
    device's seal key): a new device's first copy. Everything a full backup takes, private pages
    and this device's redaction keys included, and the zip streams into the encrypted file, so no
    plain zip touches the disk (`dest` may be a sync folder). `dest` outside the vault only."""
    from keepfold import tombstone

    root, dest = Path(root).resolve(), Path(dest).resolve()
    seams.check(root, "read")
    if dest.is_relative_to(root):
        raise paths._refuse(f"{dest} is inside the vault; write the copy to a folder outside it.")
    v = Vault(root)
    ledger._mirror(v)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")  # the sealed writer's own temp has this name
    plan = planning._plan(root, True, False, dest, tmp)
    planning._check_space(dest.parent, plan)
    fill = partial(_fill, plan=plan, lock=sealed_files._lock(v, root))
    try:
        with (
            SealedWriter(dest, [recipient]) as w,
            zipfile.ZipFile(w, "w", zipfile.ZIP_DEFLATED) as z,
        ):
            fill(z)
            if keys := tombstone.export_keys():
                z.writestr(paths.KEYS_MEMBER, keys)
    finally:
        tmp.unlink(missing_ok=True)
    return dest


def _prune(v: Vault, root: Path, dest_dir: Path, reason: str, *, sealing) -> None:
    """Delete all but the newest KEEP[reason] backups of `reason` (`auto`: all but what
    `paths.auto_keep` keeps; other reasons are never touched); the key of a deleted shreddable one
    is shredded too (only a key that opens the file under the keyring: `_authentic`), so a copy of
    it that left the folder dies with it. A failed shred is logged, never fails the backup. A
    backup into the vault's own folder prunes the folder it was restored from the same way."""
    own = dest_dir == paths.folder(root)
    for d in (dest_dir, *([old] if own and (old := paths.restored_folder(root)) else [])):
        _prune_folder(v, root, d, reason, sealing)


def _prune_folder(v: Vault, root: Path, dest_dir: Path, reason: str, sealing) -> None:
    same = paths.zips(dest_dir, reason)
    keep = paths.auto_keep(same) if reason == "auto" else set(same[-KEEP[reason] :])
    old = [p for p in same if p not in keep]
    if sealing is not None and any(p.name.endswith(".age") and sealed_files._kid(p) for p in old):
        try:
            with sealed_files._lock(v, root):
                ring = sealed_files._ring(sealing[0], dest_dir)
                kids = sealed_files._authentic(old, ring)[0]
                if kids:
                    sealed_files._shred(ring, kids)
        except (OSError, VaultError) as e:
            log.warning("old backups were deleted but their keys were not shredded (%s)", e)
    for p in old:
        p.unlink(missing_ok=True)
