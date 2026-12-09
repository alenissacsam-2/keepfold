"""`keepfold business backup <folder>`: a consistent copy of the whole team root while the server
may be running (design §8 B8). Nothing here is a second backup engine for a vault's pages: the
copy is a plain folder tree, the team root as it was, that a restore puts back by hand.

How it stays consistent with the server writing:
- SQLite files (server/team.db, a vault's .keepfold/*.sqlite and *.db) go through SQLite's own
  online backup (`Connection.backup`), a snapshot, never the live file and its WAL.
- The audit chain is copied under its own lock (`audit.copy_to`), then `audit.verify` runs on the
  copy; a copy whose chain does not verify is thrown away and the command fails.
- Each vault (spaces/*, users/*) is copied while holding that vault's lock, the lock every write
  takes, so its events and pages are one moment. Different vaults are different moments.
- Everything else (team.yaml, server/tls, exports, logs) is copied as it is.
The copy is made beside its destination and renamed into place at the end, so a folder that is
there is a whole backup. It is refused inside the team root, into a folder that is not empty,
and onto a disk that is not encrypted (`--accept-unencrypted-disk`, audited, as `serve` has it).
A manifest (backup-manifest.json: every file's size and SHA-256) is written last.
`restore_root` checks it, then copies the backup into an empty root, verifies the audit chain
there and applies the forget ledger again (R17b), so text forgotten after the backup does not come
back. The search caches (index.db, vectors) are not restored: they rebuild on first use."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing, nullcontext
from pathlib import Path

import typer

from keepfold import backup as core_backup
from keepfold import fde, forget, seams, tombstone, vault_format
from keepfold.vault import Vault, VaultError, sqlite_ro_uri
from keepfold_business import access, audit
from keepfold_business import root as rootmod
from keepfold_business.tokens import ROOT, cli_store

DB_SUFFIXES = (".db", ".sqlite")
SIDECARS = ("-wal", "-shm", "-journal")  # SQLite's own files: the online backup replaces them
MANIFEST = "backup-manifest.json"
# in a vault's .keepfold; folds/: the core's fold checkpoints (question text, never copied)
CACHES = ("index.db", "index-snapshot.json", "vectors.db", "vectors/", "folds/")


class BackupError(Exception):
    """A backup that was refused or did not verify; the text says why."""


class DiskRefused(BackupError):
    """The destination is not on a disk known to be encrypted."""


def _skip(path: Path) -> bool:
    n = path.name
    return (n.endswith(SIDECARS) or path.suffix == ".tmp" or path.is_symlink()
            or (n == "lock" and path.parent.name in (".keepfold", "audit")))


def _copy_tree(src: Path, dst: Path, skip_dirs: set[Path], counts: dict[str, int]) -> None:
    """`src` into `dst`: SQLite files by the online backup, the rest copied; a file that vanished
    since the walk (a temp file, a sync tool's) is skipped."""
    for dirpath, dirnames, filenames in os.walk(src):
        d = Path(dirpath)
        dirnames[:] = [n for n in dirnames if d / n not in skip_dirs and not (d / n).is_symlink()]
        out = dst / d.relative_to(src)
        out.mkdir(parents=True, exist_ok=True)
        for name in filenames:
            p = d / name
            if _skip(p):
                continue
            try:
                if p.suffix in DB_SUFFIXES:
                    with closing(sqlite3.connect(sqlite_ro_uri(p), uri=True)) as a, \
                            closing(sqlite3.connect(out / name)) as b:
                        a.backup(b)
                    counts["databases"] += 1
                else:
                    shutil.copy2(p, out / name)
                    counts["files"] += 1
            except FileNotFoundError:
                continue


def _vaults(root: Path) -> list[Path]:
    return [p for kind in ("spaces", "users") if (root / kind).is_dir()
            for p in sorted((root / kind).iterdir())
            if p.is_dir() and (p / seams.MARKER).is_file()]


def backup_root(root: Path, dest: Path, *, accept_unencrypted_disk: bool = False,
                runner=None, system: str | None = None, by: str = "cli") -> dict:
    """Copy the team root `root` to the new or empty folder `dest`. Returns the counts
    {"files", "databases", "vaults", "records"} and writes one `backup.create` record (counts,
    never a path or a page). BackupError when `dest` is inside the root or not empty, the audit
    chain does not verify on the copy, or a vault stays locked; DiskRefused when its disk is not
    known to be encrypted and `accept_unencrypted_disk` is off."""
    root, dest = Path(root).resolve(), Path(dest).resolve()
    if dest.is_relative_to(root):
        raise BackupError("The backup folder is inside the team root. Pick a folder outside it, "
                          "on an encrypted disk, ideally another machine's.")
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise BackupError(f"{dest} exists and is not an empty folder. Pick a new or empty one.")
    problem = rootmod.disk_problem("backup folder", dest, runner or fde.run, system)
    if problem and not accept_unencrypted_disk:
        raise DiskRefused(problem + " Or pass --accept-unencrypted-disk (audited).")
    dest.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f"{dest.name}.partial-", dir=dest.parent))
    counts = {"files": 0, "databases": 0, "vaults": 0}
    try:
        vaults = _vaults(root)
        # connectors/ is a cache of upstream systems: a backup would widen what forget must
        # reach, and a restore re-syncs anyway (R45)
        skip = {root / "server" / "audit", root / "connectors", *vaults}
        _copy_tree(root, work, skip, counts)
        audit.copy_to(root, work / "server" / "audit")
        for v in vaults:
            with (Vault(v).lock(timeout=30) if vault_format.writable(v) else nullcontext()):
                _copy_tree(v, work / v.relative_to(root), {v / ".keepfold" / "folds"}, counts)
            counts["vaults"] += 1
        chain = audit.verify(work)
        if not chain["ok"]:
            e = chain["error"]
            raise BackupError(f"The audit chain does not verify on the copy ({e['segment']} line "
                              f"{e['line']}: {e['why']}), so no backup was kept. Run `keepfold "
                              "business audit verify` on the team root.")
        (work / "server" / "audit" / "lock").unlink(missing_ok=True)  # verify made it
        _write_manifest(work)
        if dest.exists():
            dest.rmdir()
        os.replace(work, dest)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    counts["records"] = chain["records"]
    audit.record(root, "backup.create", actor=by, via="cli",
                 meta={**counts, "unencrypted_disk": bool(problem)})
    return counts


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _files(root: Path) -> dict[str, Path]:
    """Every file under `root` but the manifest, by posix path. A link or special file is a
    BackupError: a backup never holds one."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for n in [*dirnames, *filenames]:
            p = Path(dirpath) / n
            if p.is_symlink() or not (p.is_dir() or p.is_file()):
                raise BackupError(f"{n!r} in the backup is a link or a special file, which a "
                                  "backup never holds. The backup was changed; it is not restored.")
        out.update({(Path(dirpath) / n).relative_to(root).as_posix(): Path(dirpath) / n
                    for n in filenames})
    out.pop(MANIFEST, None)
    return out


def _write_manifest(work: Path) -> None:
    files = {rel: [p.stat().st_size, _sha(p)] for rel, p in sorted(_files(work).items())}
    (work / MANIFEST).write_text(json.dumps({
        "format": 1, "made": audit._stamp(), "bytes": sum(v[0] for v in files.values()),
        "files": files}), "utf-8")


def read_manifest(backup: Path) -> dict | None:
    """The manifest of `backup` as written, or None. Not verified (see `verify_backup`)."""
    try:
        m = json.loads((Path(backup) / MANIFEST).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    return m if isinstance(m, dict) and m.get("format") == 1 and isinstance(
        m.get("files"), dict) else None


def verify_backup(backup: Path) -> dict:
    """The manifest, after every file of `backup` matched its size and hash and none is missing
    or extra. BackupError says which and why. shortcut: the manifest is not signed, so someone who
    changes a file and its manifest entry together passes here (the audit chain check on the
    restored root still catches a changed audit trail); sign it with the audit key to upgrade."""
    m = read_manifest(backup)
    if m is None:
        raise BackupError(f"{backup} has no readable {MANIFEST}: it is not a backup made by this "
                          "version (or it was damaged), so it is not restored.")
    listed = m["files"]
    for rel, v in listed.items():
        parts = Path(rel).parts
        if (not parts or Path(rel).is_absolute() or ".." in parts
                or not (isinstance(v, list) and len(v) == 2)):
            raise BackupError("The backup manifest names a path outside the backup. The backup "
                              "was changed; it is not restored.")
    found = _files(Path(backup))
    if missing := sorted(set(listed) - set(found)):
        raise BackupError(f"The backup lacks {len(missing)} file(s) its manifest lists (first: "
                          f"{missing[0]}). It was changed or is incomplete; it is not restored.")
    if extra := sorted(set(found) - set(listed)):
        raise BackupError(f"The backup holds {len(extra)} file(s) its manifest does not list "
                          f"(first: {extra[0]}). It was changed; it is not restored.")
    for rel, p in found.items():
        if [p.stat().st_size, _sha(p)] != listed[rel]:
            raise BackupError(f"{rel} in the backup does not match its manifest hash. The backup "
                              "was changed or damaged; it is not restored.")
    return m


def _cache(rel: str) -> bool:
    _, sep, tail = ("/" + rel).partition("/.keepfold/")
    return bool(sep) and tail.startswith(CACHES)


def _ledger(vault: Path, live: Path | None) -> list[str]:
    """The forget ledger applied again to the restored vault `vault`: its own events, those of the
    same vault in the live root `live` (forgets made after the backup) and this device's record of
    them. The ids applied. BackupError when a forget newer than the backup cannot be applied (its
    key is missing here)."""
    vid = tombstone._vault_id(Vault(vault))  # noqa: SLF001 - the core's own stamp reader
    try:
        with seams.acting_as(access.SYSTEM):
            return core_backup._relay(vault, live, None, vid)  # noqa: SLF001
    except VaultError as e:
        raise BackupError(f"The forget list of {vault.name} cannot be applied, so nothing was "
                          f"restored: {e}") from None


def restore_root(backup: Path, target: Path, *, ledger_from: Path | None = None,
                 dry_run: bool = False, accept_unencrypted_disk: bool = False,
                 runner=None, system: str | None = None, by: str = "system") -> dict:
    """Put `backup` (made by `backup_root`) into the new or empty folder `target`. Checks the
    manifest first; copies into a folder beside `target` (no link followed, no path outside it),
    verifies the audit chain there, applies the forget ledger again to every vault (R17b) and
    renames it into place. `ledger_from`: the live team root, when there is one, whose forgets
    are newer than the backup; this device's own record covers a root that is gone. The search
    caches are left out. Returns {"files", "vaults", "records", "ledger"}; with `dry_run` the
    backup is verified and nothing is written. BackupError when the target is not empty or the
    two are inside each other, the backup does not verify, the chain breaks or the ledger cannot
    be applied; DiskRefused for a disk not known to be encrypted."""
    backup, target = Path(backup).resolve(), Path(target).resolve()
    if not backup.is_dir():
        raise BackupError(f"{backup} is not a folder.")
    if target.is_relative_to(backup) or backup.is_relative_to(target):
        raise BackupError("The target and the backup are inside each other. Pick another folder.")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise BackupError(f"{target} exists and is not an empty folder. A restore never writes "
                          "over a team root: move the old one aside and pick a new folder.")
    m = verify_backup(backup)
    keep = [rel for rel in m["files"] if not _cache(rel)]
    problem = rootmod.disk_problem("restore folder", target, runner or fde.run, system)
    if problem and not accept_unencrypted_disk:
        raise DiskRefused(problem + " Or pass --accept-unencrypted-disk.")
    if dry_run:
        return {"files": len(keep), "vaults": len(_vaults(backup)), "records": None, "ledger": 0}
    target.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f"{target.name}.partial-", dir=target.parent))
    try:
        for rel in keep:
            out = work.joinpath(*Path(rel).parts)
            if not out.resolve().is_relative_to(work.resolve()):
                raise BackupError("The backup names a path outside the target; not restored.")
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup.joinpath(*Path(rel).parts), out)
        for dirpath, _dirs, _ in os.walk(backup):  # empty folders too (server/logs)
            d = Path(dirpath).relative_to(backup)
            if not _cache(d.as_posix() + "/"):
                (work / d).mkdir(parents=True, exist_ok=True)
        chain = audit.verify(work)  # read only; makes a lock file, removed below
        (work / "server" / "audit" / "lock").unlink(missing_ok=True)
        if not chain["ok"]:
            e = chain["error"]
            raise BackupError(f"The audit chain does not verify on the restored copy "
                              f"({e['segment']} line {e['line']}: {e['why']}), so nothing was "
                              "restored.")
        live = Path(ledger_from).resolve() if ledger_from else None
        vaults = [v.relative_to(work) for v in _vaults(work)]
        applied = {v: _ledger(work / v, live / v if live else None) for v in vaults}
        if target.exists():
            target.rmdir()
        os.replace(work, target)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    for v, ids in applied.items():
        if ids:
            forget.mark_applied(Vault(target / v), ids)
    counts = {"files": len(keep), "vaults": len(vaults), "records": chain["records"],
              "ledger": sum(map(len, applied.values()))}
    # after the restored chain is in place, so this record chains onto it; the restore is done
    # either way, so a failed record is reported, never turned into "Not restored"
    try:
        audit.record(target, "restore.create", actor=by, via="cli", meta=counts)
    except Exception as e:  # noqa: BLE001
        counts["audit_error"] = type(e).__name__
    return counts


def cli_backup(args: list[str]) -> int:
    ap = argparse.ArgumentParser(parents=[ROOT], prog="keepfold business backup",
                                 description="A consistent copy of the whole team root, made "
                                 "while the server runs, with its audit chain checked.")
    ap.add_argument("dest", type=Path, help="A new or empty folder outside the team root, on an "
                    "encrypted disk.")
    ap.add_argument("--accept-unencrypted-disk", action="store_true",
                    help="Back up although the disk is not encrypted (audited).")
    a = ap.parse_args(args)
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    try:
        n = backup_root(store.root, a.dest, accept_unencrypted_disk=a.accept_unencrypted_disk)
    except DiskRefused as e:
        typer.echo(f"Not backed up: {e}", err=True)
        return 3
    except (BackupError, OSError) as e:
        typer.echo(f"Not backed up: {e}", err=True)
        return 1
    typer.echo(f"Backed up to {a.dest.resolve()}: {n['files']} files, {n['databases']} databases, "
               f"{n['vaults']} vaults; the audit chain verifies ({n['records']} records).")
    typer.echo("To restore: stop the server, run `keepfold business restore <backup> <new root>`, "
               "start the server on it. "
               "The copy holds every space and every key: keep it as private as the server.")
    return 0


def cli_restore(args: list[str]) -> int:
    ap = argparse.ArgumentParser(parents=[ROOT], prog="keepfold business restore",
                                 description="Put a backup into a new or empty folder as a team "
                                 "root. The backup is checked first; forgets made since are "
                                 "applied again. --root names the live team root, if there is "
                                 "one, whose newer forgets are applied too.")
    ap.add_argument("backup", type=Path, help="A folder made by `keepfold business backup`.")
    ap.add_argument("target", type=Path, help="A new or empty folder for the restored team root.")
    ap.add_argument("--dry-run", action="store_true",
                    help="Check the backup and the target; write nothing.")
    ap.add_argument("--accept-unencrypted-disk", action="store_true",
                    help="Restore although the disk is not encrypted.")
    a = ap.parse_args(args)
    live = getattr(a, "root", None)
    try:
        n = restore_root(a.backup, a.target, ledger_from=Path(live) if live and Path(
            live).is_dir() else None, dry_run=a.dry_run,
            accept_unencrypted_disk=a.accept_unencrypted_disk)
    except DiskRefused as e:
        typer.echo(f"Not restored: {e}", err=True)
        return 3
    except (BackupError, OSError) as e:
        typer.echo(f"Not restored: {e}", err=True)
        return 1
    if a.dry_run:
        typer.echo(f"The backup verifies: {n['files']} files, {n['vaults']} vaults would be "
                   f"restored to {a.target.resolve()}. Nothing was written.")
        return 0
    typer.echo(f"Restored to {a.target.resolve()}: {n['files']} files, {n['vaults']} vaults; the "
               f"audit chain verifies ({n['records']} records); {n['ledger']} forgets applied "
               "again. The search caches rebuild on first use.")
    typer.echo("Start the server on it with `keepfold business serve`. Keep the old root aside "
               "until you have checked the restore.")
    if n.get("audit_error"):
        typer.echo(f"Warning: the restore is in place, but its restore.create audit record was not "
                   f"written ({n['audit_error']}). Run `keepfold business audit verify "
                   f"{a.target.resolve()}`.",
                   err=True)
    return 0
