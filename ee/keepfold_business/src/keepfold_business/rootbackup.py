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
Restore stays by hand: stop the server, put the copy back as the team root, start it."""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing, nullcontext
from pathlib import Path

import typer

from keepfold import fde, seams, vault_format
from keepfold.vault import Vault, sqlite_ro_uri
from keepfold_business import audit
from keepfold_business import root as rootmod
from keepfold_business.tokens import ROOT, cli_store

DB_SUFFIXES = (".db", ".sqlite")
SIDECARS = ("-wal", "-shm", "-journal")  # SQLite's own files: the online backup replaces them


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
        skip = {root / "server" / "audit", *vaults}
        _copy_tree(root, work, skip, counts)
        audit.copy_to(root, work / "server" / "audit")
        for v in vaults:
            with (Vault(v).lock(timeout=30) if vault_format.writable(v) else nullcontext()):
                _copy_tree(v, work / v.relative_to(root), set(), counts)
            counts["vaults"] += 1
        chain = audit.verify(work)
        if not chain["ok"]:
            e = chain["error"]
            raise BackupError(f"The audit chain does not verify on the copy ({e['segment']} line "
                              f"{e['line']}: {e['why']}), so no backup was kept. Run `keepfold "
                              "business audit verify` on the team root.")
        (work / "server" / "audit" / "lock").unlink(missing_ok=True)  # verify made it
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
    typer.echo("To restore: stop the server, put the copy back as the team root, start it. "
               "The copy holds every space and every key: keep it as private as the server.")
    return 0
