"""Backing up and restoring the whole team root: `keepfold business backup` and `restore`.
The CLI and the admin pages call `backup_root` and `restore_root`; the layout, the keys and the
recovery steps are in docs/TEAM.md. Rules this module keeps: a copy is made beside its destination
and renamed into place, so a folder that is there is a whole backup; its audit chain is verified
before anything is kept; SQLite files go through the online backup, never the live file; once
team.yaml holds `backup_recovery` every file is sealed and the folder never holds plaintext; and
every refusal is a `BackupError` whose `code` is a reason word, never a key or a passphrase."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import posixpath
import re
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from contextlib import ExitStack, closing, nullcontext
from dataclasses import dataclass, field, replace
from pathlib import Path

import typer

from keepfold import atomic, credstore, fde, forget, seams, tombstone, vault_format
from keepfold import backup as core_backup
from keepfold import backupkeys as bk
from keepfold import seal as sealmod
from keepfold.seal import SealedReader, SealedWriter, Stanza, X25519Identity, X25519Recipient
from keepfold.vault import Vault, VaultError, sqlite_ro_uri
from keepfold_business import access, audit
from keepfold_business import config as cfgmod
from keepfold_business import root as rootmod
from keepfold_business.tokens import ROOT, cli_store

DB_SUFFIXES = (".db", ".sqlite")
SIDECARS = ("-wal", "-shm", "-journal")  # SQLite's own files: the online backup replaces them
MANIFEST = "backup-manifest.json"
# in a vault's .keepfold; folds/: the core's fold checkpoints (question text, never copied)
CACHES = ("index.db", "index-snapshot.json", "vectors.db", "vectors/", "folds/")
SEALED_FORMAT = 2
# the team's recovery private half. Not core's `backup-recovery`: core's backup() treats that name
# as "this person set up backups" and would seal every vault backup made on the server (exports
# stage through it) to the team key and demand its own recovery-identity.age
TEAM_CRED = "backup-recovery-team"
KMS_STANZA = "keepfold-kms"
KMS_CONTEXT = b"keepfold-backup-keyring"  # bound into a KMS wrap where the service supports it
SEALED_NAME = re.compile(r"(root|(?:spaces|users)/[A-Za-z0-9][A-Za-z0-9._-]{0,90})\.zip\.age")


class BackupError(Exception):
    """A backup that was refused or did not verify; the text says why and `code` is the reason
    word (a `sealed_*` or `kms_*` word from the layers below keeps its own)."""

    def __init__(self, message: str, code: str = "backup_refused"):
        super().__init__(message)
        self.code = code


class DiskRefused(BackupError):
    """The destination is not on a disk known to be encrypted."""

    def __init__(self, message: str):
        super().__init__(message, "disk_not_encrypted")


def _vault_error(e: VaultError) -> BackupError:
    return BackupError(str(e), e.code)


def _skip(path: Path) -> bool:
    n = path.name
    return (
        n.endswith(SIDECARS)
        or path.suffix == ".tmp"
        or path.is_symlink()
        or (n == "lock" and path.parent.name in (".keepfold", "audit"))
    )


def _snapshot(src: Path, dst: Path | str) -> None:
    """SQLite's online backup of `src` into `dst`: a snapshot, never the live file and its WAL."""
    with (
        closing(sqlite3.connect(sqlite_ro_uri(src), uri=True)) as a,
        closing(sqlite3.connect(dst)) as b,
    ):
        a.backup(b)


def _copy_file(p: Path, dst: Path, counts: dict[str, int]) -> None:
    """One file into `dst`; a file that vanished since the walk (a temp file's) is skipped."""
    with contextlib.suppress(FileNotFoundError):
        if p.suffix in DB_SUFFIXES:
            _snapshot(p, dst)
            counts["databases"] += 1
        else:
            shutil.copy2(p, dst)
            counts["files"] += 1


def _copy_tree(src: Path, dst: Path, skip_dirs: set[Path], counts: dict[str, int]) -> None:
    """`src` into `dst`: SQLite files by the online backup, the rest copied; links, sidecars and
    the folders in `skip_dirs` are left out."""
    for dirpath, dirnames, filenames in os.walk(src):
        d = Path(dirpath)
        dirnames[:] = [n for n in dirnames if d / n not in skip_dirs and not (d / n).is_symlink()]
        out = dst / d.relative_to(src)
        out.mkdir(parents=True, exist_ok=True)
        for name in filenames:
            if not _skip(d / name):
                _copy_file(d / name, out / name, counts)


@contextlib.contextmanager
def _partial_folder(dest: Path):
    """A new folder beside `dest` to build the copy in; what is left of it is removed after."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f"{dest.name}.partial-", dir=dest.parent))
    try:
        yield work
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _put_in_place(work: Path, dest: Path) -> None:
    """Rename the finished copy `work` to `dest`, replacing an empty folder."""
    if dest.exists():
        dest.rmdir()
    os.replace(work, dest)


def _vaults(root: Path) -> list[Path]:
    return [
        p
        for kind in ("spaces", "users")
        if (root / kind).is_dir()
        for p in sorted((root / kind).iterdir())
        if p.is_dir() and (p / seams.MARKER).is_file()
    ]


def _chain_broken(chain: dict, what: str, outcome: str, code: str = "backup_refused"):
    """The BackupError for an audit chain that did not verify on `what`."""
    e = chain["error"]
    return BackupError(
        f"The audit chain does not verify on {what} ({e['segment']} line {e['line']}: {e['why']}), "
        f"so {outcome}",
        code,
    )


def _verified_chain(folder: Path, code: str = "backup_refused") -> dict:
    """`audit.verify` on the copy in `folder`; a chain that does not verify is a BackupError."""
    chain = audit.verify(folder)
    if not chain["ok"]:
        outcome = "no backup was kept. Run `keepfold business audit verify` on the team root."
        raise _chain_broken(chain, "the copy", outcome, code)
    return chain


def backup_root(
    root: Path,
    dest: Path,
    *,
    accept_unencrypted_disk: bool = False,
    runner=None,
    system: str | None = None,
    by: str = "cli",
    seal: bool | None = None,
) -> dict:
    """Copy the team root `root` to the new or empty folder `dest`. Returns the counts {"files",
    "databases", "vaults", "records"} and writes one `backup.create` record (counts, never a path
    or a page). BackupError when `dest` is inside the root or not empty, the audit chain does not
    verify or a vault stays locked; DiskRefused for a disk not known to be encrypted unless
    `accept_unencrypted_disk`. `seal` None: sealed when team.yaml has a `backup_recovery` key, else
    plain; True: sealed or refused (`backup_no_recovery`); False: plain. A sealed backup adds
    "sealed" and "skipped_personal" (ids) to the counts and needs no encrypted disk."""
    root, dest = Path(root).resolve(), Path(dest).resolve()
    if dest.is_relative_to(root):
        raise BackupError(
            "The backup folder is inside the team root. Pick a folder outside it, "
            "on an encrypted disk, ideally another machine's."
        )
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise BackupError(f"{dest} exists and is not an empty folder. Pick a new or empty one.")
    if (s := sealing(root, seal)) is not None:
        return _backup_sealed(root, dest, s, by)
    problem = rootmod.disk_problem("backup folder", dest, runner or fde.run, system)
    if problem and not accept_unencrypted_disk:
        raise DiskRefused(problem + " Or pass --accept-unencrypted-disk (audited).")
    counts = {"files": 0, "databases": 0, "vaults": 0}
    with _partial_folder(dest) as work:
        vaults = _vaults(root)
        # connectors/ is a cache of upstream systems: a backup would widen what forget must
        # reach, and a restore re-syncs anyway
        skip = {root / "server" / "audit", root / "connectors", *vaults}
        _copy_tree(root, work, skip, counts)
        audit.copy_to(root, work / "server" / "audit")
        for v in vaults:
            with Vault(v).lock(timeout=30) if vault_format.writable(v) else nullcontext():
                _copy_tree(v, work / v.relative_to(root), {v / ".keepfold" / "folds"}, counts)
            counts["vaults"] += 1
        chain = _verified_chain(work)
        (work / "server" / "audit" / "lock").unlink(missing_ok=True)  # verify made it
        _write_manifest(work)
        _put_in_place(work, dest)
    counts["records"] = chain["records"]
    audit.record(
        root,
        "backup.create",
        actor=by,
        via="cli",
        meta={**counts, "unencrypted_disk": bool(problem)},
    )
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
                raise BackupError(
                    f"{n!r} in the backup is a link or a special file, which a "
                    "backup never holds. The backup was changed; it is not restored."
                )
        out.update(
            {(Path(dirpath) / n).relative_to(root).as_posix(): Path(dirpath) / n for n in filenames}
        )
    out.pop(MANIFEST, None)
    return out


def _write_manifest(work: Path, sealed: bool = False) -> None:
    files = {rel: [p.stat().st_size, _sha(p)] for rel, p in sorted(_files(work).items())}
    (work / MANIFEST).write_text(
        json.dumps(
            {
                "format": SEALED_FORMAT if sealed else 1,
                "made": audit._stamp(),
                "bytes": sum(v[0] for v in files.values()),
                "files": files,
            }
        ),
        "utf-8",
    )


def read_manifest(backup: Path) -> dict | None:
    """The manifest of `backup` as written, or None. Not verified (see `verify_backup`)."""
    try:
        m = json.loads((Path(backup) / MANIFEST).read_text("utf-8"))
    except OSError, ValueError:
        return None
    return (
        m
        if isinstance(m, dict)
        and m.get("format") in (1, SEALED_FORMAT)
        and isinstance(m.get("files"), dict)
        else None
    )


def verify_backup(backup: Path) -> dict:
    """The manifest, after every file of `backup` matched its size and hash and none is missing
    or extra. BackupError says which and why. shortcut: the manifest is not signed, so someone who
    changes a file and its manifest entry together passes here (the audit chain check on the
    restored root still catches a changed audit trail); sign it with the audit key to upgrade."""
    m = read_manifest(backup)
    if m is None:
        raise BackupError(
            f"{backup} has no readable {MANIFEST}: it is not a backup made by this "
            "version (or it was damaged), so it is not restored."
        )
    listed = m["files"]
    for rel, v in listed.items():
        parts = Path(rel).parts
        if (
            not parts
            or Path(rel).is_absolute()
            or ".." in parts
            or not (isinstance(v, list) and len(v) == 2)
        ):
            raise BackupError(
                "The backup manifest names a path outside the backup. The backup "
                "was changed; it is not restored."
            )
    found = _files(Path(backup))
    if missing := sorted(set(listed) - set(found)):
        raise BackupError(
            f"The backup lacks {len(missing)} file(s) its manifest lists (first: "
            f"{missing[0]}). It was changed or is incomplete; it is not restored."
        )
    if extra := sorted(set(found) - set(listed)):
        raise BackupError(
            f"The backup holds {len(extra)} file(s) its manifest does not list "
            f"(first: {extra[0]}). It was changed; it is not restored."
        )
    for rel, p in found.items():
        if [p.stat().st_size, _sha(p)] != listed[rel]:
            raise BackupError(
                f"{rel} in the backup does not match its manifest hash. The backup "
                "was changed or damaged; it is not restored."
            )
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
        raise BackupError(
            f"The forget list of {vault.name} cannot be applied, so nothing was restored: {e}"
        ) from None


def _restore_preflight(backup: Path, target: Path, accept: bool, runner, system) -> dict:
    """The manifest of a backup that may be restored into `target`: the folders are apart, the
    target is new or empty, the manifest verifies and the disk is encrypted (or `accept`ed)."""
    if not backup.is_dir():
        raise BackupError(f"{backup} is not a folder.")
    if target.is_relative_to(backup) or backup.is_relative_to(target):
        raise BackupError("The target and the backup are inside each other. Pick another folder.")
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise BackupError(
            f"{target} exists and is not an empty folder. A restore never writes "
            "over a team root: move the old one aside and pick a new folder."
        )
    m = verify_backup(backup)
    problem = rootmod.disk_problem("restore folder", target, runner or fde.run, system)
    if problem and not accept:
        raise DiskRefused(problem + " Or pass --accept-unencrypted-disk.")
    return m


def _restore_wrapper(live: Path | None):
    """The live root's key-service adapter, or None (the passphrase may still open the backup)."""
    try:
        return _wrapper(live, cfgmod.load(live)) if live else None
    except cfgmod.ConfigError, VaultError:
        return None


def _copy_plain_backup(backup: Path, work: Path, keep: list[str]) -> None:
    """The files of a plain backup (`keep`) and its empty folders into `work`, and nowhere else."""
    for rel in keep:
        out = work.joinpath(*Path(rel).parts)
        if not out.resolve().is_relative_to(work.resolve()):
            raise BackupError("The backup names a path outside the target; not restored.")
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(backup.joinpath(*Path(rel).parts), out)
    for dirpath, _dirs, _ in os.walk(backup):  # empty folders too
        d = Path(dirpath).relative_to(backup)
        if not _cache(d.as_posix() + "/"):
            (work / d).mkdir(parents=True, exist_ok=True)


def _verify_restored(work: Path) -> dict:
    """`audit.verify` on the restored copy in `work`; a chain that does not verify is an error."""
    chain = audit.verify(work)  # read only; makes a lock file, removed below
    (work / "server" / "audit" / "lock").unlink(missing_ok=True)
    if not chain["ok"]:
        raise _chain_broken(chain, "the restored copy", "nothing was restored.")
    return chain


def _record_restore(target: Path, counts: dict, by: str, shredded: list[str] | None) -> None:
    """The `restore.create` record, chained onto the restored chain. The restore is done either
    way, so a failed record is reported in `counts`, never turned into "Not restored"."""
    try:
        audit.record(
            target,
            "restore.create",
            actor=by,
            via="cli",
            meta={**counts, **({"shredded": len(shredded)} if shredded is not None else {})},
        )
    except Exception as e:  # noqa: BLE001
        counts["audit_error"] = type(e).__name__


def _apply_ledgers(work: Path, live: Path | None) -> dict[Path, list[str]]:
    """The forget ledger applied again to each vault of the restored root: {vault: ids}."""
    vaults = [v.relative_to(work) for v in _vaults(work)]
    return {v: _ledger(work / v, live / v if live else None) for v in vaults}


def _mark_applied(target: Path, applied: dict[Path, list[str]]) -> None:
    """Note in each restored vault which forgets were applied to it again."""
    for v, ids in applied.items():
        if ids:
            forget.mark_applied(Vault(target / v), ids)


def restore_root(
    backup: Path,
    target: Path,
    *,
    ledger_from: Path | None = None,
    dry_run: bool = False,
    accept_unencrypted_disk: bool = False,
    runner=None,
    system: str | None = None,
    by: str = "system",
    passphrase: str | None = None,
    recovery_key: str | None = None,
) -> dict:
    """Put `backup` (made by `backup_root`) into the new or empty folder `target`: the manifest is
    checked, the copy is made beside `target` (no link followed), its audit chain is verified, the
    forget ledger is applied again and the folder is renamed into place. `ledger_from` is the live
    team root, if any, whose forgets are newer than the backup. Returns {"files", "vaults",
    "records", "ledger"}; `dry_run` writes nothing. BackupError when the backup, its chain or the
    folders are wrong or the ledger cannot be applied; DiskRefused for a disk not known to be
    encrypted. A sealed backup opens with this server's recovery key, else `passphrase` or
    `recovery_key`; personal spaces whose key was shredded are skipped and returned ("shredded")."""
    backup, target = Path(backup).resolve(), Path(target).resolve()
    m = _restore_preflight(backup, target, accept_unencrypted_disk, runner, system)
    sealed = m["format"] == SEALED_FORMAT
    keep = [rel for rel in m["files"] if not _cache(rel)]
    live = Path(ledger_from).resolve() if ledger_from else None
    opener = {
        "passphrase": passphrase,
        "recovery_key": recovery_key,
        "wrapper": _restore_wrapper(live) if sealed else None,
    }
    shredded = None  # personal spaces left out, for a sealed backup
    if dry_run:
        if sealed:
            shredded = _unpack_sealed(backup, None, m, live or target, **opener)
        return {
            "files": len(keep),
            "vaults": len(keep) - 1 - len(shredded) if sealed else len(_vaults(backup)),
            "records": None,
            "ledger": 0,
            **({"shredded": shredded} if sealed else {}),
        }
    with _partial_folder(target) as work:
        if sealed:
            shredded = _unpack_sealed(backup, work, m, live or target, **opener)
        else:
            _copy_plain_backup(backup, work, keep)
        chain = _verify_restored(work)
        applied = _apply_ledgers(work, live)
        _put_in_place(work, target)
    _mark_applied(target, applied)
    counts = {
        "files": len(keep),
        "vaults": len(applied),
        "records": chain["records"],
        "ledger": sum(map(len, applied.values())),
        **({"shredded": shredded} if sealed else {}),
    }
    _record_restore(target, counts, by, shredded)
    return counts


# ---- sealed backups -----------------------------------------------------------------

KEYRING_FILE = bk.KEYRING_FILE
EXPORT_KEYRING_FILE = "export-keyring.age"


def keys_dir(root) -> Path:
    """The folder of the team's keys: the keyrings, the recovery identity and their locks."""
    return Path(root) / "server" / "keys"


def subject_kid(uid: str) -> str:
    """The keyring key id of user `uid`'s subject key, derived so a backup and a later
    `remove_user` find the same key without a lookup table."""
    return hashlib.sha256(b"keepfold-subject:" + uid.encode("utf-8")).hexdigest()[:16]


@contextlib.contextmanager
def keylock(root, name: str):
    """An OS lock on `server/keys/.<name>.lock` around every keyring read-modify-write: `backup`
    for the backup keyring (a whole backup, and a shred), `export` for the export keyring (`Keyring`
    is not safe for two processes). BackupError `backup_busy` when Windows gives up waiting."""
    d = keys_dir(root)
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(d / f".{name}.lock", "a+b") as f:
        if f.seek(0, os.SEEK_END) == 0:  # msvcrt locks a byte range, so the file needs a byte
            f.write(b"0")
            f.flush()
        f.seek(0)
        if sys.platform == "win32":
            import msvcrt

            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
            except OSError:
                raise BackupError(
                    "Another backup or key change is running on this team root. "
                    "Try again when it has finished.",
                    "backup_busy",
                ) from None
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)


class KmsRecipient:
    """`-> keepfold-kms <provider> <b64 ref>`, body = the service's wrap of the file key; only the
    keyring file carries one."""

    def __init__(self, wrapper):
        self.w = wrapper

    def wrap(self, file_key: bytes) -> Stanza:
        ref = sealmod._b64e(self.w.ref().encode("utf-8")).decode("ascii")
        return Stanza((KMS_STANZA, self.w.provider, ref), self.w.wrap(file_key, KMS_CONTEXT))


class KmsIdentity:
    """Opens a `keepfold-kms` stanza through the adapter. Another provider or key is None (the
    passphrase path still works); a service that does not answer is `sealed_kms`, never its text."""

    stanza_type = KMS_STANZA

    def __init__(self, wrapper):
        self.w = wrapper

    def unwrap(self, st: Stanza) -> bytes | None:
        if len(st.args) != 3:
            raise sealmod.damaged()
        ref = sealmod._b64d(st.args[2]).decode("utf-8", "replace")
        if st.args[1] != self.w.provider or ref != self.w.ref():
            return None
        try:
            return self.w.unwrap(st.body, KMS_CONTEXT)
        except VaultError as e:
            raise VaultError(
                "sealed_kms",
                f"This backup's key is held by {self.w.provider} key "
                f"{ref}, which did not answer ({e.code}).",
            ) from None


class _LazyRing:
    """The keyring and subject identities: the keyring is opened only when a file needs it."""

    def __init__(self, stanza_type: str, ring):
        self.stanza_type, self._ring = stanza_type, ring

    def unwrap(self, st: Stanza) -> bytes | None:
        ids = bk.keyring_identities(self._ring())
        return next(i for i in ids if i.stanza_type == st.type).unwrap(st)


def _wrapper(root, team):
    """The key-service adapter team.yaml's `backup_kms` names, or None. Tests replace this."""
    if not team.backup_kms:
        return None
    from keepfold_business import kms

    cls = {"vault": kms.Vault, "aws": kms.Aws, "azure": kms.Azure, "gcp": kms.Gcp}[
        team.backup_kms["provider"]
    ]
    return cls(cfg=team.backup_kms, zero_egress=team.zero_egress)


def _team_identities() -> list:
    """The team recovery key in the credential store, as an identity (none when it is not there)."""
    raw = credstore.get(TEAM_CRED)
    try:
        return [X25519Identity.parse(raw.decode("ascii"))] if raw else []
    except VaultError, UnicodeDecodeError:
        raise VaultError(
            "credstore_error",
            "The stored team recovery key is damaged; Keepfold leaves it as it is.",
        ) from None


@dataclass(frozen=True)
class Sealing:
    rec: X25519Recipient  # the recovery public key
    wrapper: object | None  # a KeyWrapper when team.yaml names backup_kms

    def recipients(self) -> list:
        return [self.rec, *([KmsRecipient(self.wrapper)] if self.wrapper else [])]

    def identities(self) -> list:
        """What opens the keyring on this server: the recovery key in the credential store, and
        the key service. Never a prompt."""
        return [*_team_identities(), *([KmsIdentity(self.wrapper)] if self.wrapper else [])]


def sealing(root, seal: bool | None = None) -> Sealing | None:
    """None for a plain copy: `seal` False, or None with no `backup_recovery` in team.yaml. Once
    the key is there it never falls back to plain: an unreadable team.yaml stops the backup
    (`backup_config_unreadable`), `seal` True without a key is `backup_no_recovery`."""
    if seal is False:
        return None
    try:
        team = cfgmod.load(root)
    except cfgmod.ConfigError:
        raise BackupError(
            "team.yaml cannot be read, so Keepfold cannot tell whether backups are "
            "meant to be sealed, and nothing was made (a plain copy would be "
            "unprotected). Fix the file, or pass --plain.",
            "backup_config_unreadable",
        ) from None
    pub = team.extra.get("backup_recovery")
    if not (isinstance(pub, str) and pub.strip()):
        if seal:
            raise BackupError(
                "Backups are not set up to be sealed: team.yaml has no backup_recovery key.",
                "backup_no_recovery",
            )
        return None
    try:
        rec = X25519Recipient.parse(pub.strip())
    except VaultError:
        raise BackupError(
            "team.yaml's backup_recovery is not a recovery public key (age1...).",
            "backup_recovery_invalid",
        ) from None
    try:
        return Sealing(rec, _wrapper(root, team))
    except VaultError as e:
        raise _vault_error(e) from None


def setup_recovery(root, passphrase: str) -> tuple[str, str]:
    """Make the team's recovery identity: the private half to the credential store and, under the
    passphrase, to `server/keys/recovery-identity.age`; the public half to team.yaml. Returns
    (public key, recovery key `AGE-SECRET-KEY-1...`): the caller shows the second once. Refused
    when a recovery key exists (replacing it orphans every backup sealed to it). Limit: a lost
    passphrase with no written recovery key and no credential store cannot be recovered."""
    pw = bk.validate_passphrase(passphrase)
    folder = keys_dir(root)
    if credstore.get(TEAM_CRED) is not None or (folder / bk.IDENTITY_FILE).exists():
        raise BackupError("A recovery key already exists here.", "backup_key_exists")
    ident = X25519Identity.generate()
    secret, public = ident.secret_string(), str(ident.recipient())
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic.replace(
        folder / bk.IDENTITY_FILE,
        sealmod.seal_bytes(
            secret.encode("ascii"), [sealmod.ScryptRecipient(pw, log2n=sealmod.SCRYPT_LOG2N)]
        ),
    )
    credstore.put(TEAM_CRED, secret.encode("ascii"))
    cfg = cfgmod.load(root)
    cfgmod.save(root, replace(cfg, extra={**cfg.extra, "backup_recovery": public}))
    return public, secret


def open_ring(root, s: Sealing, live: Path, escrow: Path | None = None) -> bk.Keyring:
    """The keyring at `live` (with its `escrow` copy), sealed to `s`. `backup_key_missing` when a
    copy exists and this server holds no key that opens it; `backup_escrow_differs` when the
    escrow file is not this team's."""
    ids = s.identities()
    if escrow is not None and escrow.exists():
        try:
            sealmod.open_bytes(escrow.read_bytes(), ids)
        except VaultError:
            raise BackupError(
                "This folder already holds a keyring.age that is not this team's "
                "(another server's, or from before its recovery key changed), so "
                "nothing was written. Move that file away or back up elsewhere.",
                "backup_escrow_differs",
            ) from None
    if not ids and (live.exists() or (escrow is not None and escrow.exists())):
        raise BackupError(
            "The recovery key is not in this computer's credential store, so the "
            "keyring cannot be opened.",
            "backup_key_missing",
        )
    return bk.Keyring.load(live, escrow, identities=ids, recipients=s.recipients())


def _identity_copy(root: Path, parent: Path) -> None:
    """Put `recovery-identity.age` beside the escrow keyring; refuses (never plain) without one."""
    blob = None
    for d in (keys_dir(root), parent):
        try:
            blob = (d / bk.IDENTITY_FILE).read_bytes()
            break
        except OSError:
            continue
    if blob is None or not blob.startswith(sealmod.INTRO):
        raise BackupError(
            f"Backups are set up to be sealed, but {bk.IDENTITY_FILE} is missing "
            "from the keys folder, so no backup was made (a plain one would be "
            "unprotected). Put the file back.",
            "backup_key_missing",
        )
    there = parent / bk.IDENTITY_FILE
    if not there.exists():
        atomic.replace(there, blob)
    elif there.read_bytes() != blob:
        raise BackupError(
            f"This folder already holds a {bk.IDENTITY_FILE} that is not this "
            "team's, so nothing was written. Move it away or back up elsewhere.",
            "backup_escrow_differs",
        )


def _zip_file(z: zipfile.ZipFile, p: Path, arc: str, stage: Path, counts: dict) -> None:
    """One file into `z` as `arc` (SQLite as a snapshot in `stage`); a vanished file is skipped."""
    with contextlib.suppress(FileNotFoundError):
        if p.suffix in DB_SUFFIXES:
            fd, tmp = tempfile.mkstemp(dir=stage, prefix="snap-", suffix=".db")
            os.close(fd)
            try:
                _snapshot(p, tmp)
                z.write(tmp, arc)
            finally:
                Path(tmp).unlink(missing_ok=True)
            counts["databases"] += 1
        else:
            z.write(p, arc)
            counts["files"] += 1


def _zip_dirs(d: Path, names: list[str], skip: set[Path], here: str) -> list[str]:
    """The subfolders of `d` to walk into: not in `skip`, not a link, not a search cache."""
    walk = (n for n in names if d / n not in skip and not (d / n).is_symlink())
    return sorted(n for n in walk if not _cache(posixpath.join(here, n) + "/"))


def _zip_tree(
    z: zipfile.ZipFile, src: Path, *, prefix: str, skip: set[Path], stage: Path, counts: dict
) -> None:
    """`src` into `z` under `prefix`: SQLite files as snapshots made in `stage`, the rest as they
    are, folders as entries; the search caches, links and `skip` are left out."""
    for dirpath, dirnames, filenames in os.walk(src):
        d = Path(dirpath)
        rel = d.relative_to(src).as_posix()
        here = prefix if rel == "." else posixpath.join(prefix, rel)
        dirnames[:] = _zip_dirs(d, dirnames, skip, here)
        if here:
            z.writestr(here + "/", b"")
        for name in sorted(filenames):
            p, arc = d / name, posixpath.join(here, name)
            if not (_skip(p) or _cache(arc)):
                _zip_file(z, p, arc, stage, counts)


@dataclass
class _SealedBackup:
    """One sealed backup in progress: files sealed into `work`, then `work` renamed to `dest`.
    `minted` are the keyring keys it made, shredded again if it fails."""

    root: Path
    dest: Path
    work: Path
    stage: Path
    sealing: Sealing
    counts: dict
    skipped: list[str]
    ring: bk.Keyring | None = None
    minted: list[str] = field(default_factory=list)

    def run(self) -> dict:
        """Seal everything, write the manifest and rename `work` into place; the audit chain."""
        try:
            _identity_copy(self.root, self.dest.parent)
            vaults = _vaults(self.root)
            audit.copy_to(self.root, self.stage / "server" / "audit")
            chain = _verified_chain(self.stage, "audit_chain_broken")
            (self.stage / "server" / "audit" / "lock").unlink(missing_ok=True)
            live = keys_dir(self.root) / KEYRING_FILE
            self.ring = open_ring(self.root, self.sealing, live, self.dest.parent / "keyring.age")
            self._seal_root(vaults)
            for v in vaults:
                if v.parent.name == "users" and subject_kid(v.name) in self.ring.shredded:
                    self.skipped.append(v.name)  # its key was shredded: a new key would undo that
                    continue
                self._seal_vault(v)
            _write_manifest(self.work, sealed=True)
            _put_in_place(self.work, self.dest)
        except BaseException:
            if self.ring is not None and self.minted:  # no file uses these keys now
                with contextlib.suppress(Exception):
                    self.ring.shred(self.minted, lambda covers: False, "")
            raise
        return chain

    def _seal_into(self, rel: str, covers: list[str], fill, subject: str | None = None) -> None:
        """File `rel`: what `fill(zip)` writes, under a new key for `covers` or the subject's."""
        ring = self.ring
        if subject is None:
            kid, key = ring.add(covers)
            self.minted.append(kid)
            rcp = bk.recipients_for(bk.Mode.SHREDDABLE, keyring_key=(kid, key))
        else:
            kid = subject_kid(subject)
            if kid not in ring.kids():
                ring.add(covers, kid=kid)
                self.minted.append(kid)
            rcp = bk.recipients_for(bk.Mode.SHREDDABLE, subject_key=(kid, ring.get(kid)))
        out = self.work / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        with SealedWriter(out, rcp) as w, zipfile.ZipFile(w, "w", zipfile.ZIP_DEFLATED) as z:
            fill(z)
        self.counts["sealed"] += 1

    def _zip(self, z: zipfile.ZipFile, src: Path, prefix: str, skip: set[Path]) -> None:
        _zip_tree(z, src, prefix=prefix, skip=skip, stage=self.stage, counts=self.counts)

    def _seal_root(self, vaults: list[Path]) -> None:
        """`root.zip.age`: the team root without vaults, keys and caches, and the audit chain."""
        root = self.root
        # connectors/ is a cache (a restore re-syncs); exports are copies that carry their own
        # keys, and keys/ is the keyring itself
        skip = {root / "server" / n for n in ("audit", "keys", "tmp", "exports")}
        skip |= {root / "connectors", *vaults}

        def fill(z: zipfile.ZipFile) -> None:
            self._zip(z, root, "", skip)
            self._zip(z, self.stage / "server" / "audit", "server/audit", set())

        self._seal_into("root.zip.age", [], fill)

    def _seal_vault(self, v: Path) -> None:
        """One vault, copied under its own lock."""
        kind, name = v.parent.name, v.name
        lock = Vault(v).lock(timeout=30) if vault_format.writable(v) else nullcontext()

        def fill(z: zipfile.ZipFile) -> None:
            with lock:
                self._zip(z, v, "", {v / ".keepfold" / "folds"})

        self._seal_into(
            f"{kind}/{name}.zip.age", [name], fill, subject=name if kind == "users" else None
        )
        self.counts["vaults"] += 1


def _backup_sealed(root: Path, dest: Path, s: Sealing, by: str) -> dict:
    """The sealed layout (module doc) into `dest`; see `backup_root`."""
    tmp = root / "server" / "tmp"
    tmp.mkdir(mode=0o700, parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix="backup-", dir=tmp))
    dest.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f"{dest.name}.partial-", dir=dest.parent))
    counts = {"files": 0, "databases": 0, "vaults": 0, "sealed": 0}
    skipped: list[str] = []
    try:
        with keylock(root, "backup"):
            chain = _SealedBackup(root, dest, work, stage, s, counts, skipped).run()
    except VaultError as e:
        raise _vault_error(e) from None
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)
    counts["records"] = chain["records"]
    audit.record(
        root,
        "backup.create",
        actor=by,
        via="cli",
        meta={
            **counts,
            "unencrypted_disk": False,
            "sealed_backup": True,
            "kms": s.wrapper is not None,
            "skipped_personal": len(skipped),
        },
    )
    return {**counts, "skipped_personal": skipped}


def _extract(z: zipfile.ZipFile, out: Path) -> None:
    """Every member of `z` into `out`, after the core's member checks (no path out of `out`, no
    link, no zip bomb) and a name clash check."""
    infos = z.infolist()
    for i in infos:
        core_backup._check(i)  # noqa: SLF001 - the core's own member check
    names = [i.filename.rstrip("/").casefold() for i in infos]
    if len(set(names)) != len(names) or sum(i.file_size for i in infos) > core_backup.MAX_TOTAL:
        raise sealmod.damaged()
    base = out.resolve()
    for i in infos:
        dst = out.joinpath(*i.filename.rstrip("/").split("/"))
        if not dst.resolve().is_relative_to(base):
            raise sealmod.damaged()
        if i.is_dir():
            dst.mkdir(parents=True, exist_ok=True)
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        with z.open(i) as src, open(dst, "wb") as f:
            shutil.copyfileobj(src, f)


def _unpack_file(backup: Path, rel: str, opener: list, work: Path | None) -> bool:
    """Open sealed file `rel` (every chunk checked first) and unpack it into `work` (None: only
    check). False for a personal space whose subject key was shredded."""
    with ExitStack() as stack:
        try:
            r = stack.enter_context(SealedReader(backup.joinpath(*rel.split("/")), opener))
        except VaultError as e:
            if e.code == "sealed_shredded" and rel.startswith("users/"):
                return False
            raise
        while r.read(1 << 22):
            pass
        r.seek(0)
        z = stack.enter_context(zipfile.ZipFile(r))
        if work is not None:
            _extract(z, work / (rel.removesuffix(".zip.age") if rel != "root.zip.age" else "."))
    return True


def _install_keyring(work: Path, backup: Path, ring: bk.Keyring, live_ring: Path) -> None:
    """Put the keyring (and the recovery identity beside the backup) into the restored root."""
    keys = work / "server" / "keys"
    keys.mkdir(mode=0o700, parents=True, exist_ok=True)
    from_ring = live_ring if ring.source == "live" else backup.parent / "keyring.age"
    shutil.copyfile(from_ring, keys / KEYRING_FILE)
    if (backup.parent / bk.IDENTITY_FILE).is_file():
        shutil.copyfile(backup.parent / bk.IDENTITY_FILE, keys / bk.IDENTITY_FILE)


def _unpack_sealed(
    backup: Path,
    work: Path | None,
    m: dict,
    keys_root: Path,
    *,
    passphrase: str | None,
    recovery_key: str | None,
    wrapper,
) -> list[str]:
    """Open every sealed file of `backup` (every chunk is checked first) and unpack it into `work`
    (None: check only). `keys_root`, the live root or else the target, holds the keyring that opens
    the backup's own keys. Returns the ids of the personal spaces whose key was shredded, which
    are skipped; anything else that cannot be opened is a `sealed_*` BackupError."""
    names = sorted(m["files"], key=lambda n: (n != "root.zip.age", n))
    if not names or names[0] != "root.zip.age" or not all(SEALED_NAME.fullmatch(n) for n in names):
        raise BackupError(
            "This backup's file list is not one Keepfold's sealed backup makes, so "
            "nothing was restored.",
            "sealed_damaged",
        )
    ids = [*_team_identities(), *bk.identities(passphrase, recovery_key, folder=backup.parent)]
    if wrapper is not None:
        ids.append(KmsIdentity(wrapper))
    box: list[bk.Keyring] = []
    live_ring = Path(keys_root) / "server" / "keys" / KEYRING_FILE

    def ring() -> bk.Keyring:
        if not box:
            box.append(
                bk.Keyring.load(
                    live_ring, backup.parent / "keyring.age", identities=ids, recipients=[]
                )
            )
        return box[0]

    opener = [*ids, *(_LazyRing(t, ring) for t in (bk.KEYRING, bk.SUBJECT))]
    shredded: list[str] = []
    try:
        for rel in names:
            if not _unpack_file(backup, rel, opener, work):
                shredded.append(rel[len("users/") : -len(".zip.age")])
        if work is not None and box and box[0].source != "new":
            _install_keyring(work, backup, box[0], live_ring)
    except VaultError as e:
        raise _vault_error(e) from None
    except zipfile.BadZipFile:
        raise BackupError(str(sealmod.damaged()), "sealed_damaged") from None
    return shredded


def _fail(prefix: str, e: Exception) -> str:
    code = getattr(e, "code", None)
    return f"{prefix} ({code}): {e}" if code and code != "backup_refused" else f"{prefix}: {e}"


def _add_flags(ap: argparse.ArgumentParser, flags: dict[str, str]) -> None:
    """Add the on/off flags `flags` (name: help text) to the parser."""
    for name, text in flags.items():
        ap.add_argument(name, action="store_true", help=text)


def cli_backup_setup(args: list[str]) -> int:
    """`keepfold business backup-setup`: make the recovery key once and show it once."""
    ap = argparse.ArgumentParser(
        parents=[ROOT],
        prog="keepfold business backup-setup",
        description="Make the team's backup recovery key. Once it exists, "
        "backups and exports are sealed (encrypted).",
    )
    _add_flags(ap, {"--passphrase-stdin": "Read the passphrase as one line from standard input."})
    a = ap.parse_args(args)
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    if a.passphrase_stdin:
        pw = sys.stdin.readline().rstrip("\r\n")
    else:
        import getpass

        pw = getpass.getpass("Passphrase: ")
        if getpass.getpass("Again: ") != pw:
            typer.echo("Not set up: the two passphrases differ.", err=True)
            return 1
    try:
        public, secret = setup_recovery(store.root, pw)
    except (BackupError, VaultError, OSError) as e:
        typer.echo(_fail("Not set up", e), err=True)
        return 1
    typer.echo(f"Recovery public key: {public}")
    typer.echo(f"Recovery key: {secret}")
    typer.echo(
        "Write the recovery key down now and keep it offline. It is shown only this once. "
        "Backups and exports are sealed from now on."
    )
    return 0


def cli_backup(args: list[str]) -> int:
    """`keepfold business backup <folder>`: exit 0 done, 1 refused, 2 bad arguments, 3 disk."""
    ap = argparse.ArgumentParser(
        parents=[ROOT],
        prog="keepfold business backup",
        description="A consistent copy of the whole team root, made "
        "while the server runs, with its audit chain checked. Sealed "
        "(encrypted) once the team has a recovery key.",
    )
    ap.add_argument(
        "dest",
        type=Path,
        help="A new or empty folder outside the team root. A plain "
        "copy needs an encrypted disk; a sealed one does not.",
    )
    _add_flags(
        ap,
        {
            "--accept-unencrypted-disk": "Back up although the disk is not encrypted (audited).",
            "--seal": "Seal the backup; refused when the team has no recovery key (the "
            "default once it has one).",
            "--plain": "Make a plain copy although the team has a recovery key (audited).",
        },
    )
    a = ap.parse_args(args)
    if a.seal and a.plain:
        typer.echo("Not backed up: pick --seal or --plain, not both.", err=True)
        return 2
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    try:
        n = backup_root(
            store.root,
            a.dest,
            accept_unencrypted_disk=a.accept_unencrypted_disk,
            seal=True if a.seal else False if a.plain else None,
        )
    except DiskRefused as e:
        typer.echo(f"Not backed up: {e}", err=True)
        return 3
    except (BackupError, OSError) as e:
        typer.echo(_fail("Not backed up", e), err=True)
        return 1
    typer.echo(
        f"Backed up to {a.dest.resolve()}: {n['files']} files, {n['databases']} databases, "
        f"{n['vaults']} vaults; the audit chain verifies ({n['records']} records)."
    )
    if n.get("sealed"):
        typer.echo(
            f"Sealed: {n['sealed']} encrypted files; the keys are in server/keys and in "
            f"keyring.age beside the backup folder. Keep recovery-identity.age and "
            f"keyring.age with it, and the passphrase and recovery key somewhere else."
        )
        if n["skipped_personal"]:
            typer.echo(
                f"{len(n['skipped_personal'])} removed person(s)' personal spaces were left "
                "out: their key was shredded."
            )
    typer.echo(
        "To restore: stop the server, run `keepfold business restore <backup> <new root>`, "
        "start the server on it. "
        "The copy holds every space and every key: keep it as private as the server."
    )
    return 0


def _restore_parser() -> argparse.ArgumentParser:
    """The arguments of `keepfold business restore`."""
    ap = argparse.ArgumentParser(
        parents=[ROOT],
        prog="keepfold business restore",
        description="Put a backup into a new or empty folder as a team "
        "root. The backup is checked first; forgets made since are "
        "applied again. --root names the live team root, if there is "
        "one, whose newer forgets are applied too.",
    )
    ap.add_argument("backup", type=Path, help="A folder made by `keepfold business backup`.")
    ap.add_argument("target", type=Path, help="A new or empty folder for the restored team root.")
    _add_flags(
        ap,
        {
            "--dry-run": "Check the backup and the target; write nothing.",
            "--accept-unencrypted-disk": "Restore although the disk is not encrypted.",
            "--passphrase-stdin": "Read the recovery passphrase of a sealed backup from one line "
            "of stdin.",
            "--recovery-key-stdin": "Read the written recovery key (AGE-SECRET-KEY-1...) from "
            "stdin.",
        },
    )
    return ap


def cli_restore(args: list[str]) -> int:
    """`keepfold business restore <backup> <target>`: exit 0 done, 1 refused, 3 disk."""
    a = _restore_parser().parse_args(args)
    live = getattr(a, "root", None)
    try:
        # one line each, in this order: the passphrase, then the recovery key
        pw = sys.stdin.readline().rstrip("\r\n") if a.passphrase_stdin else None
        key = sys.stdin.readline().strip() if a.recovery_key_stdin else None
        kw = {
            "ledger_from": Path(live) if live and Path(live).is_dir() else None,
            "dry_run": a.dry_run,
            "accept_unencrypted_disk": a.accept_unencrypted_disk,
        }
        try:
            n = restore_root(a.backup, a.target, passphrase=pw, recovery_key=key, **kw)
        except BackupError as e:
            if (
                e.code not in ("sealed_no_key", "sealed_wrong_key")
                or pw
                or key
                or not sys.stdin.isatty()
            ):
                raise
            n = restore_root(a.backup, a.target, passphrase=bk.prompt_passphrase(False), **kw)
    except DiskRefused as e:
        typer.echo(f"Not restored: {e}", err=True)
        return 3
    except (BackupError, VaultError, OSError) as e:
        typer.echo(_fail("Not restored", e), err=True)
        return 1
    left_out = (
        f" {len(n['shredded'])} personal space(s) were skipped because their key was "
        f"shredded: {', '.join(n['shredded'])}."
        if n.get("shredded")
        else ""
    )
    if a.dry_run:
        typer.echo(
            f"The backup verifies: {n['files']} files, {n['vaults']} vaults would be "
            f"restored to {a.target.resolve()}. Nothing was written.{left_out}"
        )
        return 0
    typer.echo(
        f"Restored to {a.target.resolve()}: {n['files']} files, {n['vaults']} vaults; the "
        f"audit chain verifies ({n['records']} records); {n['ledger']} forgets applied "
        f"again. The search caches rebuild on first use.{left_out}"
    )
    typer.echo(
        "Start the server on it with `keepfold business serve`. Keep the old root aside "
        "until you have checked the restore."
    )
    if n.get("audit_error"):
        typer.echo(
            f"Warning: the restore is in place, but its restore.create audit record was not "
            f"written ({n['audit_error']}). Run `keepfold business audit verify "
            f"{a.target.resolve()}`.",
            err=True,
        )
    return 0
