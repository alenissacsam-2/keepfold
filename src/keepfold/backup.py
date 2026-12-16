"""Vault backup copies: one zip of the whole vault, .git included, and the durable
browse stores in .keepfold/browse (sites.json, state.json, browse.legacy's *.migrated backups,
inbox-archive/, any not-yet-imported inbox-*.jsonl the capture extension left before 0.3.2,
filtered like the archive), which hold browsing the browsers have already forgotten. The SQLite
stores (DBS: the browsing store, two vector stores (minutes to embed again) and each other search
model's copy of them, the night ledger and the chat import's state) are copied by SQLite's own
backup, a consistent snapshot, never the live file and its WAL. .git and .gitignore are copied
under the vault lock, which commits take too, so a ref never precedes its objects. Left out: old
backups, the old extension's pairing token (a leftover file), the local chat history
(.keepfold/browse/chat), lock files, the rebuilt dashboard, the search caches (index.db with its
WAL and quarantined copies, index-snapshot.json, .keepfold/vectors/: restore rebuilds them from
the pages; .keepfold/folds/, the fold checkpoints: a refold makes them), stray *.tmp files and
damaged stores
moved aside (`quarantine.found`: no use restored, and the chat import's holds raw chat turns,
private ones too). A zip holds private
browsing: keep it as private as the vault.

Zips go to `folder(root)`: ~/.keepfold/backups/<vault_id>, or `backup.folder` in config.yaml
(never inside the vault, which may be synced and which forget sweeps), named
keepfold-<time>-<reason>.zip; the newest KEEP[reason] zips of each reason are kept.

Once `keepfold backup setup` has run (`backup.recovery` in config.yaml), every backup is a
sealed age v1 file, keepfold-<time>-<reason>.zip.age (keepfold.seal, keepfold.backupkeys): the
zip streams straight into the encrypted file, so no plain zip ever touches the disk. Portable by
default (the recovery key plus a passphrase stanza open it anywhere); `backup.shreddable: true`
makes it open only through the keyring, so `shred_before` makes old ones unreadable. A sealed
zip also holds `.keepfold-sealed/redaction-keys` (this device's forget keys, so a restore on a new
device can apply the forget ledger); restore reads that member and never unpacks it, and a plain
zip that holds one is refused. A backup never falls back to plaintext once set up: a missing key
file stops it. SQLite snapshots go to ~/.keepfold/tmp/backup-snap-*.db, never beside the zip.

`private=False` (`keepfold backup --no-private`) also leaves out what Claude and cloud apps may
never see: private pages and pages under a private subject (`ask.private_pages`, the access
gate's LOCAL audience), the raw sources of private resources, browse/private/, the browse
store in .keepfold/browse (its visits mix private browsing in), the chat import's state
(.keepfold/chat-import.sqlite: the raw turns of private chats too), and .git, whose history
holds every private page.

A backup also carries, as one small file (`.keepfold-extra/keepfold-settings.yaml`, sealed with
the rest), an allow-listed subset of config.yaml (`SETTINGS_KEYS`; `settings()` drops by key name
anything that looks like a key, token, secret, password or address, and never packs the vault
path or `backup.recovery`), and, only with `with_chats=True` (`keepfold backup --with-chats`), the
local chat history under `.keepfold-extra/chats/`. Restore never applies either on its own: the
`ask` callback of `restore` decides (the CLI prompts); the library default applies nothing.

`restore` unpacks a zip into a new or empty folder only, after checking every member, and gives
the restored vault a new vault_id (`restored_from` in its stamp names the old one)."""

from __future__ import annotations

import json
import logging
import os
import posixpath
import re
import shutil
import sqlite3
import stat
import tempfile
import time
import zipfile
from collections.abc import Callable
from contextlib import ExitStack, closing, nullcontext
from dataclasses import dataclass
from datetime import date, datetime
from functools import partial
from pathlib import Path

from keepfold import atomic, quarantine, seal, seams, taint, vault_format
from keepfold import backupkeys as bk
from keepfold.seal import SealedReader, SealedWriter, Stanza, X25519Identity, X25519Recipient
from keepfold.vault import PRIVATE_BROWSE_DIR, Vault, VaultError, check_day, sqlite_ro_uri

# the newest zips kept per reason; manual's 10 is the owner's choice
KEEP = {
    "manual": 10,
    "update": 3,
    "migrate": 3,  # migrate: keepfold.migrations, before a run
    "auto": 4,
}  # auto: the app's weekly backup, only once backups are encrypted
SEALED_DIR = ".keepfold-sealed"  # a sealed zip's own folder: never unpacked into a vault
KEYS_MEMBER = f"{SEALED_DIR}/redaction-keys"
MAX_KEYS = 1 << 20  # a restore reads at most this many bytes of redaction keys (32 bytes each)
SNAP_PREFIX, SNAP_MAX_AGE = "backup-snap-", 86400  # a crash's leftover is swept after a day
CHAT_STATE = ".keepfold/chat-import.sqlite"  # chat_import.STATE
# store.PATH, vectors.CACHE and semantic.CACHE (not imported: numpy is slow to load), and the
# night ledger (night.ledger.PATH: ids, hashes and counts only, so --no-private keeps it)
DBS = (
    ".keepfold/browse/store.db",
    ".keepfold/browse/vectors-private.db",
    ".keepfold/vectors.db",
    CHAT_STATE,
    ".keepfold/night.sqlite",
)
EXTRA_DIR = ".keepfold-extra"  # a backup's own extras; restore never unpacks them as files
SETTINGS_MEMBER = f"{EXTRA_DIR}/keepfold-settings.yaml"
CHATS_PREFIX = f"{EXTRA_DIR}/chats/"
CHAT_DIR = ".keepfold/browse/chat"  # chat.DIR (not imported: chat loads the search stack)
CHAT_FILE = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}\.jsonl")  # chat.ID_RE
MAX_SETTINGS = 1 << 20
# config.yaml keys a backup may carry; never `vault`, `backup`, `cloudllm`, `privacy`, `web`...
SETTINGS_KEYS = ("exclude", "browse", "chat", "mcp", "localllm", "git")
# inside them, a key whose name holds one of these is dropped (secrets, and any address: the
# localllm `url`, a cloud model's `base_url`)
DENY = (
    "key",
    "token",
    "secret",
    "passw",
    "credential",
    "auth",
    "cookie",
    "bearer",
    "url",
    "uri",
    "endpoint",
    "address",
    "host",
)
_SECRETISH = re.compile(r"AGE-SECRET-KEY-|\bsk-[A-Za-z0-9_-]{16,}|\bBearer\s", re.IGNORECASE)
VECTOR_DBS = (".keepfold/browse/vectors-private.db", ".keepfold/vectors.db")
log = logging.getLogger(__name__)


def _dbs(root: Path) -> list[str]:
    """DBS with every search model's copy of a vector store that exists (semantic.store_rel's
    `<name>-<tag>.db`, found by name: semantic loads numpy)."""
    return [
        *DBS,
        *(
            p.relative_to(root).as_posix()
            for d in VECTOR_DBS
            for p in sorted(root.glob(f"{d[:-3]}-*.db"))
        ),
    ]


# group 3 is ".age": a sealed backup. No reason: a 0.x manual zip
ZIP_RE = re.compile(r"keepfold-(\d{8}-\d{6})(?:-([a-z]+))?\.zip(\.age)?")
ID_RE = re.compile(r"[0-9A-Za-z]{10,40}")  # a vault_id fit to name a folder
# restore's limits against zip bombs: one member, all of them, and the compression ratio of a
# member over RATIO_FROM bytes
MAX_MEMBER, MAX_TOTAL, RATIO, RATIO_FROM = 8 << 30, 64 << 30, 100, 1 << 20


def private_files(root: Path) -> set[Path]:
    """The private pages of the vault at `root` (`ask.private_pages`: `vault.is_private`, or
    under a private subject) and the raw files private resources name as their source."""
    from keepfold import ask
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    v = Vault(root)
    pages = ask.private_pages(v, Index(v, Catalog.load(v))).values()
    return {(root / path).resolve() for path, _ in pages} | {
        (root / str(n["fields"]["source"])).resolve() for _, n in pages if n["fields"].get("source")
    }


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


def zips(d: Path, reason: str | None = None) -> list[Path]:
    """The backup files in `d` (plain `.zip` and sealed `.zip.age`; of `reason`, if given),
    oldest first."""
    out = [
        (m[1], p)
        for p in Path(d).glob("keepfold-*.zip*")
        if (m := ZIP_RE.fullmatch(p.name)) and reason in (None, m[2] or "manual")
    ]
    return [p for _, p in sorted(out)]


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


def _walk(top: Path, skip_dirs, skip_files):
    for dirpath, dirnames, filenames in os.walk(top):
        d = Path(dirpath)
        dirnames[:] = [n for n in dirnames if d / n not in skip_dirs]
        for name in filenames:
            p = d / name
            if p not in skip_files and p.suffix != ".tmp":
                yield p


def _git_files(git: Path, skip_dirs, skip_files):
    # git's *.lock files are transient (maintenance makes and removes them while we copy)
    return (p for p in _walk(git, skip_dirs, skip_files) if p.suffix != ".lock")


def _add(z: zipfile.ZipFile, p: Path, root: Path) -> bool:
    """Zip `p`; False when it vanished since the walk (a lock, a -journal, a sync tool's temp
    file). Any other error, a file that exists but cannot be read, still fails the backup."""
    try:
        z.write(p, p.relative_to(root).as_posix())  # stat and open come before any zip entry
    except FileNotFoundError:
        return False
    return True


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:  # gone since the walk
        return 0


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


def _sealing(root: Path, dest_dir: Path) -> tuple[X25519Recipient, bytes] | None:
    """None before `keepfold backup setup` has run (no recovery key in the credential store and no
    `backup.recovery` in config.yaml): the backup is a plain zip. After it: (the recovery public
    key, the bytes of its passphrase-sealed copy, recovery-identity.age). It never falls back to
    plaintext once set up: an unreadable config.yaml (`config_unreadable`: Keepfold cannot tell
    whether backups are set up) and a missing recovery-identity.age (`backup_key_missing`) both
    stop the backup. A recovery key in the credential store counts as set up even when
    config.yaml lost `backup.recovery`."""
    from keepfold import credstore

    if taint.config_error():
        raise VaultError(
            "config_unreadable",
            "Keepfold cannot read ~/.keepfold/config.yaml, so "
            "it cannot tell whether your backups are meant to be encrypted, and no "
            "backup was made (a plain one would be unprotected). Fix the file "
            "(`keepfold doctor` says where), then back up again.",
        )
    pub = _backup_cfg().get("recovery")
    stored = credstore.get(bk.CRED_NAME)
    if isinstance(pub, str) and pub.strip():
        rec = X25519Recipient.parse(pub.strip())
    elif stored is not None:
        try:
            rec = X25519Identity.parse(stored.decode("ascii")).recipient()
        except VaultError, UnicodeDecodeError:
            raise VaultError(
                "credstore_error",
                "The stored recovery key is damaged; Keepfold "
                "leaves it as it is, and no backup was made.",
            ) from None
    else:
        return None
    places: list[Path] = []
    for where in (lambda: base(root), lambda: dest_dir, lambda: folder(root)):
        try:
            places.append(where())
        except VaultError:  # backup.folder inside the vault: a --to folder still works
            pass
    for d in dict.fromkeys(places):
        try:
            return rec, (d / bk.IDENTITY_FILE).read_bytes()
        except OSError:
            continue
    raise VaultError(
        "backup_key_missing",
        "Backups are set up to be encrypted, but "
        f"{bk.IDENTITY_FILE} is missing from the backup folder, so no backup was "
        "made (a plain one would be unprotected). Put the file back.",
    )


def _shreddable() -> bool:
    return _backup_cfg().get("shreddable") is True


def _lock(v: Vault, root: Path):
    # a too-new or unreadable vault takes no lock (Vault._take refuses it) yet still backs up
    return v.lock(timeout=30) if vault_format.writable(root) else nullcontext()


def _own_folder(root: Path, d: Path) -> bool:
    """`d` is this vault's own backup folder, where a stale escrow file is ours to refresh."""
    try:
        return Path(d).resolve() == folder(root)
    except VaultError:
        return False


def _escrow_clash(name: str) -> VaultError:
    return VaultError(
        "backup_escrow_differs",
        f"This backup folder already holds a {name} that "
        "is not this computer's (another computer's, or from before the passphrase "
        "was changed), so nothing was written. Move that file away, or back up to "
        "another folder.",
    )


def _ring(rec: X25519Recipient, where: Path, ids=None) -> bk.Keyring:
    """The keyring: the live copy in ~/.keepfold/keys and the escrow copy keyring.age in `where`.
    An escrow file there that this computer's keys cannot open is another computer's: refused
    (`backup_escrow_differs`), never overwritten."""
    ids = bk.identities() if ids is None else ids
    esc = Path(where) / "keyring.age"
    if esc.exists():
        try:
            seal.open_bytes(esc.read_bytes(), list(ids))
        except VaultError:
            raise _escrow_clash("keyring.age") from None
    return bk.Keyring.load(
        bk.default_live(), Path(where) / "keyring.age", identities=ids, recipients=[rec]
    )


_DROP = object()


def _clean(v, key: str = ""):
    """`v` without what must not travel: a dict key that holds a DENY word, a string that holds
    a link or looks like a key (an address, a secret), and what that leaves empty."""
    if isinstance(v, dict):
        out = {
            k: c
            for k, x in v.items()
            if isinstance(k, str)
            and not any(d in k.lower() for d in DENY)
            and (c := _clean(x, k)) is not _DROP
        }
        return out or _DROP
    if isinstance(v, list):
        out = [c for x in v if (c := _clean(x)) is not _DROP]
        return out or _DROP
    if isinstance(v, str) and ("://" in v or _SECRETISH.search(v)):
        return _DROP
    return v


def settings(cfg: dict | None = None) -> dict:
    """The part of config.yaml (`cfg`, default the live one) a backup carries: `SETTINGS_KEYS`
    only, each through `_clean`. Limit: a secret kept under an innocent key name and shaped like
    nothing in `_SECRETISH` is not caught; none of these sections holds one today."""
    cfg = taint.config() if cfg is None else cfg
    return {k: c for k in SETTINGS_KEYS if k in cfg and (c := _clean(cfg[k])) is not _DROP}


def _flat(d: dict, pre: str = "") -> dict[str, object]:
    """`d` as {dotted.key: leaf}; a list is one leaf."""
    out: dict[str, object] = {}
    for k, v in d.items():
        out.update(_flat(v, f"{pre}{k}.") if isinstance(v, dict) else {f"{pre}{k}": v})
    return out


def settings_diff(new: dict) -> list[tuple[str, object, object]]:
    """(key, this computer's value or None, the backup's value) for each setting in `new` that
    would change the live config."""
    old = _flat(taint.config())
    return [(k, old.get(k), v) for k, v in _flat(new).items() if old.get(k) != v]


def apply_settings(new: dict) -> None:
    """Write `new` (already allowed by `settings`: filtered again here) into config.yaml through
    `taint.write_config`: a section merges into this computer's, so what a backup never carries
    (an address, a key) stays as it is here."""
    new = settings(new)

    def merge(cfg: dict) -> dict:
        return {
            k: ({**cfg[k], **v} if isinstance(v, dict) and isinstance(cfg.get(k), dict) else v)
            for k, v in new.items()
        }

    taint.write_config(merge)


def _settings_text(cfg: dict) -> str:
    import io

    from ruamel.yaml import YAML

    if not (got := settings(cfg)):
        return ""
    buf = io.StringIO()
    YAML(typ="safe").dump(got, buf)
    return buf.getvalue()


def _read_settings(z: zipfile.ZipFile, warn: list[str] | None) -> dict | None:
    """The backup's settings, filtered again (a crafted zip must not slip a key in); None when
    there are none or the file is too big or unreadable (a warning then)."""
    try:
        info = z.getinfo(SETTINGS_MEMBER)
    except KeyError:
        return None
    from ruamel.yaml import YAML, YAMLError

    try:
        if info.file_size > MAX_SETTINGS:
            raise ValueError
        got = YAML(typ="safe").load(z.read(info).decode("utf-8"))
        if not isinstance(got, dict):
            raise ValueError
        return settings(got) or None
    except ValueError, YAMLError, OSError, zipfile.BadZipFile, VaultError:
        msg = "The settings in this backup could not be read, so none were offered."
        log.warning("%s", msg)
        if warn is not None:
            warn.append(msg)
        return None


def _chat_members(infos) -> list[zipfile.ZipInfo]:
    return [
        i
        for i in infos
        if i.filename.startswith(CHATS_PREFIX)
        and not i.is_dir()
        and CHAT_FILE.fullmatch(i.filename[len(CHATS_PREFIX) :])
    ]


@dataclass
class _Plan:
    """What one backup puts in its zip and what it leaves out."""

    root: Path
    private: bool
    with_chats: bool
    dest: Path
    skip_dirs: set[Path]
    skip_files: set[Path]
    files: list[Path]
    dbs: list[Path]

    @property
    def git(self) -> Path:
        return self.root / ".git"

    @property
    def gitignore(self) -> Path:
        return self.root / ".gitignore"

    def git_files(self):
        return _git_files(self.git, self.skip_dirs, self.skip_files)


def _exclusions(
    root: Path, private: bool, dest: Path, tmp: Path
) -> tuple[set[Path], set[Path], list[Path]]:
    """(folders, files, SQLite stores) of `root` that a backup handles apart from the plain file
    walk: what it leaves out (caches, locks, the zip itself, and with `private` False the private
    data) and the stores that SQLite's own backup copies."""
    browse = root / ".keepfold" / "browse"
    git, kf = root / ".git", root / ".keepfold"
    # vectors: f32 search caches; folds: fold checkpoints (question text, rebuilt by a refold)
    skip_dirs = {
        kf / "backups",
        browse / "chat",
        kf / "vectors",
        kf / "folds",
        root / SEALED_DIR,
        *(() if private else (git, browse, root / PRIVATE_BROWSE_DIR)),
    }
    every = _dbs(root)
    # search caches, never zipped: a live SQLite file plus its WAL is no consistent copy, and a
    # zip made before a forget keeps the forgotten text. Literals: index_store.DB_FILE (+ .bad-<ts>
    # copies) and index.SNAPSHOT, not imported here, as for DBS
    caches = {kf / n for n in ("index.db", "index.db-wal", "index.db-shm", "index-snapshot.json")}
    caches |= set(kf.glob("index.db.bad-*"))
    dbs = [
        root / d
        for d in every
        if private or not ((root / d).is_relative_to(browse) or d == CHAT_STATE)
    ]
    skip_files = {
        tmp,
        dest,
        root / ".keepfold" / "lock",
        root / ".keepfold" / "dashboard.html",
        browse / "lock",
        browse / "token",
        *caches,
        *(() if private else (kf / "private-contra.json",)),  # nli.PRIVATE_FILE
        *(Path(f"{root / db}{s}") for db in every for s in ("", "-wal", "-shm")),
        *(() if private else private_files(root)),
        *quarantine.found(root),
    }
    return skip_dirs, skip_files, dbs


def _plan(root: Path, private: bool, with_chats: bool, dest: Path, tmp: Path) -> _Plan:
    """Decide what the backup of `root` takes (walks the vault once)."""
    skip_dirs, skip_files, dbs = _exclusions(root, private, dest, tmp)
    git, gitignore = root / ".git", root / ".gitignore"
    files = list(_walk(root, skip_dirs | {git}, skip_files | {gitignore}))
    return _Plan(root, private, with_chats, dest, skip_dirs, skip_files, files, dbs)


def _check_space(dest_dir: Path, plan: _Plan) -> None:
    """Refuse when `dest_dir` has less free space than twice the size of what is to be zipped."""
    sizes = [*plan.files, plan.gitignore, *plan.dbs, *(plan.git_files() if plan.private else ())]
    need = 2 * sum(map(_size, sizes))
    if (free := shutil.disk_usage(dest_dir).free) < need:
        raise _refuse(
            f"Not enough free space to back up: {dest_dir} has {free >> 20:,} MB free "
            f"and a backup needs twice the vault's size ({need >> 20:,} MB). Free "
            "some space, or set backup.folder to a folder on another drive."
        )


def _add_db_snapshot(z: zipfile.ZipFile, db: Path, root: Path) -> None:
    """Zip a consistent SQLite snapshot of `db` (SQLite's own backup, through a temp file in
    ~/.keepfold/tmp), never the live file and its WAL."""
    fd, name = tempfile.mkstemp(dir=tmp_dir(), prefix=SNAP_PREFIX, suffix=".db")
    os.close(fd)
    snap = Path(name)
    try:
        with (
            closing(sqlite3.connect(sqlite_ro_uri(db), uri=True)) as src,
            closing(sqlite3.connect(snap)) as dst,
        ):
            src.backup(dst)
        z.write(snap, db.relative_to(root).as_posix())
    finally:
        snap.unlink(missing_ok=True)


def _add_chats(z: zipfile.ZipFile, root: Path) -> None:
    """Zip the local chat history under `.keepfold-extra/chats/`."""
    for p in sorted((root / CHAT_DIR).glob("*.jsonl")):
        if not CHAT_FILE.fullmatch(p.name):
            continue
        try:
            z.write(p, CHATS_PREFIX + p.name)
        except FileNotFoundError:  # deleted since the listing
            pass


def _fill(z: zipfile.ZipFile, *, plan: _Plan, lock) -> None:
    """Put everything of `plan` into the open zip `z`; `.git` and `.gitignore` go in under `lock`,
    which commits take too, so a ref never precedes its objects."""
    root = plan.root
    gone = sum(not _add(z, p, root) for p in plan.files)
    for db in [db for db in plan.dbs if db.is_file()]:
        _add_db_snapshot(z, db, root)
    with lock:
        later = [*plan.git_files()] if plan.private else []
        gitignore = [plan.gitignore] if plan.gitignore.is_file() else []
        gone += sum(not _add(z, p, root) for p in gitignore + later)
    # a --no-private zip is the one meant to be shared: browse.private_domains and
    # deny_domains name sites the user keeps private, so it carries no settings
    if plan.private and (text := _settings_text(taint.config())):
        z.writestr(SETTINGS_MEMBER, text)
    if plan.with_chats:
        _add_chats(z, root)
    if gone:
        log.debug("backup %s: skipped %d file(s) that vanished while zipping", plan.dest.name, gone)


def _write_plain(tmp: Path, dest: Path, fill: Callable[[zipfile.ZipFile], None]) -> None:
    """Write the zip to `tmp` and move it to `dest`."""
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        fill(z)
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
    once `keepfold backup setup` has run, a sealed `.zip.age` (module docstring). An unstamped
    vault is stamped first (its vault_id names the folder). Refused when dest_dir is inside the
    vault or has less free space than twice the vault's size. `private` False leaves out the
    private pages and stores (module docstring). `with_chats` adds the local chat history
    (refused with `private=False`: it is private browsing's neighbour and a shared copy must not
    carry it)."""
    from keepfold import tombstone

    root = Path(root).resolve()
    seams.check(root, "read")
    if with_chats and not private:
        raise _refuse("--with-chats cannot go with --no-private: chat history is private data.")
    keep = KEEP[reason]
    v = Vault(root)
    if not (root / vault_format.STAMP).exists() and vault_format.writable(root):  # not in safe mode
        vault_format.write_stamp(v)
    _mirror(v)  # this device's record of the forgets, for a restore after the vault is lost
    dest_dir = Path(dest_dir).resolve() if dest_dir else folder(root)
    if dest_dir.is_relative_to(root):
        raise _refuse(f"{dest_dir} is inside the vault; back up to a folder outside it.")
    dest_dir.mkdir(parents=True, exist_ok=True)
    sealing = _sealing(root, dest_dir)
    ext = ".zip.age" if sealing else ".zip"
    dest = dest_dir / f"keepfold-{datetime.now():%Y%m%d-%H%M%S}-{reason}{ext}"
    tmp = dest.with_name(dest.name + ".tmp")  # a sealed file's own temp has this name too
    plan = _plan(root, private, with_chats, dest, tmp)
    _check_space(dest_dir, plan)
    fill = partial(_fill, plan=plan, lock=_lock(v, root))
    try:
        if sealing is None:
            _write_plain(tmp, dest, fill)
        else:
            # a --no-private backup leaves the redaction keys out too: a copy shared as "public"
            # must not carry what unlocks the forget ledger
            keys = tombstone.export_keys() if private else b""
            _write_sealed(v, root, dest, dest_dir, sealing, fill=fill, keys=keys)
    finally:
        tmp.unlink(missing_ok=True)
    _prune(v, root, dest_dir, reason, keep=keep, sealing=sealing)
    return dest


def _prune(v: Vault, root: Path, dest_dir: Path, reason: str, *, keep: int, sealing) -> None:
    """Delete all but the newest `keep` backups of `reason`; the key of a deleted shreddable one
    is shredded too (only a key that opens the file under the keyring: `_authentic`), so a copy of
    it that left the folder dies with it. A failed shred is logged, never fails the backup."""
    old = zips(dest_dir, reason)[:-keep]
    if sealing is not None and any(p.name.endswith(".age") and _kid(p) for p in old):
        try:
            with _lock(v, root):
                ring = _ring(sealing[0], dest_dir)
                kids = _authentic(old, ring)[0]
                if kids:
                    _shred(ring, kids)
        except (OSError, VaultError) as e:
            log.warning("old backups were deleted but their keys were not shredded (%s)", e)
    for p in old:
        p.unlink(missing_ok=True)


def _shred(ring: bk.Keyring, kids: list[str]) -> list[str]:
    """Shred the keys `kids` in `ring`; the ids shredded. No file is ever covered (`covers`) here:
    every kid named is for a file that is going or has gone."""
    return ring.shred(kids, lambda covers: False, "")


def _authentic(files: list[Path], ring: bk.Keyring) -> tuple[list[str], list[str], list[str]]:
    """(kids to shred, kids already shredded, names skipped) for the shreddable `files`. The kid in
    a header is not authenticated, so a file counts only when it opens under the keyring (the
    header MAC checks out under the key held for that kid); a forged or damaged file, or one whose
    key this keyring never held, is skipped."""
    kids, gone, skipped = [], [], []
    for p in files:
        kid = _kid(p)
        if kid is None:
            continue
        try:
            with SealedReader(p, bk.keyring_identities(ring)):
                kids.append(kid)
        except VaultError as e:
            (gone if e.code == "sealed_shredded" else skipped).append(
                kid if e.code == "sealed_shredded" else p.name
            )
    return list(dict.fromkeys(kids)), gone, skipped


def _put_identity(root: Path, dest_dir: Path, sealed: bytes) -> None:
    """Put a copy of recovery-identity.age beside the backup, so a stick holds all it needs.
    Refused when another computer's copy is there."""
    ident = dest_dir / bk.IDENTITY_FILE
    if not ident.exists() or ident.read_bytes() != sealed:
        if ident.exists() and not _own_folder(root, dest_dir):
            raise _escrow_clash(bk.IDENTITY_FILE)
        atomic.replace(ident, sealed)


def _recipients(v: Vault, root: Path, dest_dir: Path, sealing: tuple[X25519Recipient, bytes]):
    """(the recipients of a new sealed file, its keyring, its key id). Portable (the default):
    the recovery key and a passphrase stanza, no keyring. Shreddable (`backup.shreddable`): one
    keyring stanza; the file's key is minted here and exists only in the keyring, whose live and
    escrow (`dest_dir`) copies are written before the file."""
    rec, sealed = sealing
    if not _shreddable():
        rcp = bk.recipients_for(bk.Mode.PORTABLE, recovery=rec, sealed_identity=sealed)
        return rcp, None, None
    vid = _vault_id(root)
    with _lock(v, root):
        ring = _ring(rec, dest_dir)
        kid, key = ring.add([str(vid)] if vid else [])
    return bk.recipients_for(bk.Mode.SHREDDABLE, keyring_key=(kid, key)), ring, kid


def _write_sealed(
    v: Vault,
    root: Path,
    dest: Path,
    dest_dir: Path,
    sealing: tuple[X25519Recipient, bytes],
    *,
    fill: Callable[[zipfile.ZipFile], None],
    keys: bytes,
) -> None:
    """Stream the zip into the sealed file `dest` (see `_recipients` for who can open it); a
    failed backup shreds the key it minted again."""
    _put_identity(root, dest_dir, sealing[1])
    rcp, ring, kid = _recipients(v, root, dest_dir, sealing)
    try:
        with SealedWriter(dest, rcp) as w, zipfile.ZipFile(w, "w", zipfile.ZIP_DEFLATED) as z:
            fill(z)
            if keys:  # only the sealed path carries them, and restore never unpacks them
                z.writestr(KEYS_MEMBER, keys)
    except BaseException:
        if ring is not None:
            with _lock(v, root):
                _shred(ring, [kid])
        raise


# ---- sealed backups: which are which, and shred ----------------------------------------------


def _stanzas(zp: Path) -> list[Stanza]:
    """The key stanzas in the header of the sealed file `zp` (nothing is decrypted)."""
    return seal.read_stanzas(zp)


def _kid(zp: Path) -> str | None:
    """The keyring key id of a shreddable file, None for a portable (or unreadable) one."""
    try:
        for st in _stanzas(zp):
            if st.type in (bk.KEYRING, bk.SUBJECT) and len(st.args) > 1:
                return st.args[1]
    except OSError, VaultError:
        pass
    return None


def kinds(d: Path) -> dict[str, int]:
    """How many of the backups in `d` are plain zips, portable sealed files (their own key sits
    in the file) and shreddable sealed files (their key is only in the keyring)."""
    out = {"plain": 0, "portable": 0, "shreddable": 0}
    for zp in zips(d):
        out[
            "plain" if not zp.name.endswith(".age") else "shreddable" if _kid(zp) else "portable"
        ] += 1
    return out


def shred_before(root: Path, before: date) -> dict:
    """Shred the keys of every shreddable backup of `root` made before `before` (the date in the
    file name): they can no longer be opened, by Keepfold or anyone, wherever the file is. The
    files stay where they are; a restore says when the key was shredded. Returns {"shredded":
    key ids shredded now, "files": the shreddable files made before `before`, "portable": the
    sealed files made before `before` that carry their own key and cannot be shredded (delete the
    file), "plain": the plain zips before `before`, "skipped": shreddable-looking files whose key id
    is not authentic (they do not open under the keyring: forged, damaged, or another computer's;
    nothing is shredded for them)}. Limits: a copy of keyring.age made earlier
    (another disk, a sync service's history), and escrow copies in other folders, still hold the
    keys; core has no legal hold, so nothing blocks a shred."""
    root = Path(root).resolve()
    d = folder(root)
    out = {"shredded": [], "files": [], "portable": [], "plain": [], "skipped": []}
    cand: list[Path] = []
    for zp in zips(d):
        m = ZIP_RE.fullmatch(zp.name)
        if datetime.strptime(m[1][:8], "%Y%m%d").date() >= before:
            continue
        if not m[3]:
            out["plain"].append(zp.name)
        elif _kid(zp):
            cand.append(zp)
        else:
            out["portable"].append(zp.name)
    if cand:
        sealing = _sealing(root, d)
        if sealing is None:
            raise _refuse("Backups are not set up to be encrypted, so there is nothing to shred.")
        with _lock(Vault(root), root):
            ring = _ring(sealing[0], d)
            kids, _gone, out["skipped"] = _authentic(cand, ring)
            out["files"] = [p.name for p in cand if p.name not in out["skipped"]]
            if kids:
                out["shredded"] = _shred(ring, kids)
    return out


def same_drive(a: Path, b: Path) -> bool:
    """Whether the two paths are on one drive (device id)."""
    return Path(a).stat().st_dev == Path(b).stat().st_dev


# ---- restore ---------------------------------------------------------------------------------


def _check(i: zipfile.ZipInfo) -> None:
    n = i.filename
    if (
        n.startswith("/")
        or "\\" in n
        or ":" in n
        or "\0" in n
        or ".." in n.split("/")
        or {"", "."} & set(n.rstrip("/").split("/"))
        or stat.S_ISLNK(i.external_attr >> 16)
    ):
        raise _refuse(
            f"This zip holds {n[:200]!r}: an absolute path, a drive letter, a '..', a "
            "'.' or empty part, or a symlink, which restore never unpacks."
        )
    if i.file_size > MAX_MEMBER:
        raise _refuse(
            f"{n[:200]!r} in this zip is {i.file_size >> 20:,} MB, over the "
            f"{MAX_MEMBER >> 20:,} MB restore unpacks for one file."
        )
    if i.file_size > RATIO_FROM and i.file_size > RATIO * max(i.compress_size, 1):
        raise _refuse(
            f"{n[:200]!r} in this zip unpacks to over {RATIO} times its packed size, "
            "as a zip bomb does; restore never unpacks it."
        )


def _zip_stamp(z: zipfile.ZipFile) -> dict | None:
    """The zip's format stamp; None when it has none (a 0.x backup). Refused when it cannot be
    read or is newer than this Keepfold's format."""
    if vault_format.STAMP not in z.namelist():
        return None
    try:
        stamp = json.loads(z.read(vault_format.STAMP).decode("utf-8"))
    except ValueError:
        stamp = None
    f = stamp.get("format") if isinstance(stamp, dict) else None
    if not isinstance(f, int) or isinstance(f, bool) or f < 1:
        raise _refuse(
            f"This zip's format stamp ({vault_format.STAMP}) cannot be read, so "
            "restore will not unpack it."
        )
    if f > vault_format.CODE_FORMAT:
        raise _refuse(
            f"This backup was made by a newer Keepfold (vault format {f}). Update "
            "Keepfold, then restore it."
        )
    return stamp


class _LazyKeyring:
    """An identity for `keepfold-keyring` and `keepfold-subject` stanzas that opens the keyring
    only when a file has such a stanza (a portable file never needs it): the live copy in
    ~/.keepfold/keys and `keyring.age` beside the backup."""

    def __init__(self, stanza_type: str, ring):
        self.stanza_type, self._ring = stanza_type, ring

    def unwrap(self, st: Stanza) -> bytes | None:
        ids = bk.keyring_identities(self._ring())
        return next(i for i in ids if i.stanza_type == st.type).unwrap(st)


def _identities(zp: Path, passphrase: str | None, recovery_key: str | None) -> list:
    """The identities that can open the sealed file `zp`: this device's recovery key, a written
    recovery key, the passphrase (through the file's own stanza, or `recovery-identity.age` beside
    it), and the keyring."""
    ids = bk.identities(passphrase, recovery_key, folder=zp.parent)
    box: list[bk.Keyring] = []

    def ring() -> bk.Keyring:
        if not box:
            box.append(
                bk.Keyring.load(
                    bk.default_live(), zp.parent / "keyring.age", identities=ids, recipients=[]
                )
            )
        return box[0]

    return [*ids, *(_LazyKeyring(t, ring) for t in (bk.KEYRING, bk.SUBJECT))]


def _open_zip(
    zp: Path, passphrase: str | None, recovery_key: str | None, stack: ExitStack
) -> tuple[zipfile.ZipFile, bool]:
    """The zip inside the backup file `zp` and whether it was sealed. A sealed file is checked
    end to end (every chunk's tag) before anything is read from it, and read through
    `SealedReader`, so no decrypted zip is written to disk."""
    try:
        with open(zp, "rb") as f:
            head = f.read(len(seal.INTRO))
    except OSError as e:
        raise _refuse(f"{zp} cannot be read as a zip: {e}") from None
    if head != seal.INTRO:
        try:
            return stack.enter_context(zipfile.ZipFile(zp)), False
        except (OSError, zipfile.BadZipFile) as e:
            why = (
                e
                if head[:2] == b"PK"
                else (
                    "This file is neither a Keepfold backup zip nor an encrypted Keepfold backup."
                )
            )
            raise _refuse(f"{zp} cannot be read as a zip: {why}") from None
    if {st.type for st in _stanzas(zp)} == {"keepfold-kms"}:
        for st in _stanzas(zp):  # only a key service opens it: core says so in plain words
            bk.kms(st.args[1] if len(st.args) > 1 else "")
    reader = stack.enter_context(SealedReader(zp, _identities(zp, passphrase, recovery_key)))
    while reader.read(1 << 22):  # every chunk's tag, before one byte is used
        pass
    reader.seek(0)
    try:
        return stack.enter_context(zipfile.ZipFile(reader)), True
    except OSError, zipfile.BadZipFile:
        raise seal.damaged() from None


def _require_empty(dest: Path) -> None:
    """Refuse a `dest` that is not a new or empty folder, so nothing is restored over a vault."""
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise _refuse(
            f"{dest} is not an empty folder. Restore only into a new or empty folder, "
            "so nothing is ever restored over a vault."
        )


def _check_members(z: zipfile.ZipFile, infos: list[zipfile.ZipInfo], sealed: bool) -> list[str]:
    """Check every member of the zip before anything is unpacked; the member names, folded. A name
    must be a plain relative one, appear once, and not sit in `.keepfold-sealed/` (a sealed
    backup's redaction keys, which are read and never unpacked, excepted); those keys must be
    the size Keepfold writes them."""
    for i in infos:
        _check(i)
    names = [i.filename.rstrip("/").casefold() for i in infos]
    if len(set(names)) != len(names):
        raise _refuse("This zip names one file twice, which restore never unpacks.")
    # names are normalised again here (`_check` already refuses '.', '..' and empty parts)
    held = [
        i.filename
        for i in infos
        if posixpath.normpath(i.filename).casefold().startswith(SEALED_DIR)
        and not (sealed and posixpath.normpath(i.filename) == KEYS_MEMBER)
    ]
    if held:
        raise _refuse(
            f"This backup holds {held[0][:200]!r}, which only Keepfold's own sealed "
            "backups carry (and restore never unpacks): it looks crafted, so "
            "nothing was restored."
        )
    if sealed and KEYS_MEMBER in names:  # a forged file cannot bloat the key file
        from keepfold.tombstone import KEY_BYTES

        size = z.getinfo(KEYS_MEMBER).file_size
        if not 0 < size <= MAX_KEYS or size % KEY_BYTES:
            raise _refuse(
                "The redaction keys in this backup are not the size Keepfold "
                "writes them, so it looks crafted and nothing was restored."
            )
    return names


def _check_room(infos: list[zipfile.ZipInfo], dest: Path) -> None:
    """Refuse a zip that unpacks to more than MAX_TOTAL or than the disk under `dest` has free."""
    total = sum(i.file_size for i in infos)
    parent = next(p for p in dest.parents if p.exists())
    if total > MAX_TOTAL or total >= shutil.disk_usage(parent).free:
        raise _refuse(
            f"This zip unpacks to {total >> 20:,} MB: more than {parent} has free "
            f"or than restore unpacks ({MAX_TOTAL >> 30} GB)."
        )


def _unpack_name(i: zipfile.ZipInfo, chats_back: list[zipfile.ZipInfo]) -> str | None:
    """Where member `i` goes in the restored vault, None for one that is never unpacked: the
    redaction keys, the settings (the caller's) and chats nobody asked for (`chats_back` are the
    chat files to put back, named like a chat)."""
    if i.filename == KEYS_MEMBER:
        return None
    name = i.filename
    if name.casefold().startswith(f"{EXTRA_DIR}/"):
        return f"{CHAT_DIR}/{name[len(CHATS_PREFIX) :]}" if i in chats_back else None
    return name


def _extract(
    z: zipfile.ZipFile, infos: list[zipfile.ZipInfo], staging: Path, chats_back: list
) -> None:
    """Unpack the members into the folder `staging`, each one a new file inside it."""
    for i in infos:
        name = _unpack_name(i, chats_back)
        if name is None:
            continue
        out = staging / name
        if not out.resolve().is_relative_to(staging.resolve()):  # CON, AUX on Windows
            raise _refuse(f"{i.filename[:200]!r} in this zip is not a plain file name.")
        if i.is_dir():
            out.mkdir(parents=True, exist_ok=True)
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        with z.open(i) as src, open(out, "xb") as dst:
            shutil.copyfileobj(src, dst)


def _unpack(
    z: zipfile.ZipFile,
    infos: list[zipfile.ZipInfo],
    dest: Path,
    *,
    zp: Path,
    old: dict | None,
    chats_back: list[zipfile.ZipInfo],
    has_keys: bool,
    ledger_from: Path | None,
    warn: list[str] | None,
) -> list[str]:
    """Unpack into a .partial folder beside `dest`, give the vault its new id, import the
    redaction keys, apply the ledger again (`_relay`), then rename it to `dest`. The ids of the
    ledger events applied. A failure removes the .partial folder."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f"{dest.name}.partial-", dir=dest.parent))
    try:
        _extract(z, infos, staging, chats_back)
        _restamp(staging, zp, old)
        if has_keys:
            from keepfold import tombstone

            tombstone.import_keys(z.read(KEYS_MEMBER))  # size checked in `_check_members`
        applied = _relay(staging, ledger_from, warn, (old or {}).get("vault_id"))
        if dest.exists():
            dest.rmdir()
        os.replace(staging, dest)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return applied


def restore(
    zp: Path,
    dest: Path,
    ledger_from: Path | None = None,
    warn: list[str] | None = None,
    *,
    passphrase: str | None = None,
    recovery_key: str | None = None,
    ask: Callable[[dict], bool] | None = None,
) -> Path:
    """Unpack backup `zp` into `dest`, a new or empty folder. `zp` is a plain zip or a sealed
    `.zip.age` (the first bytes decide). A sealed file is opened with this device's recovery
    key, else `passphrase` or `recovery_key`; one that cannot be opened, was damaged, truncated
    or changed raises a `sealed_*` VaultError before anything is written. Every member is
    checked first (`_check`; the total against MAX_TOTAL and the free space), a zip stamped by a
    newer Keepfold is refused, the zip unpacks into a .partial folder beside `dest` that is then
    renamed, and the restored vault gets a new vault_id, `restored_from` naming the old one.
    A sealed zip's `.keepfold-sealed/redaction-keys` member (this device family's forget keys)
    is imported before the ledger is applied and never unpacked; a plain zip, or a sealed one,
    that holds any other `.keepfold-sealed/` member is refused as crafted.
    The forget ledger of `ledger_from` (the vault restored beside, which may hold forgets
    newer than the zip) joins the zip's, and the whole ledger is applied again before the
    rename (`_relay`), so nothing forgotten comes back. A key the zip's own ledger names that
    this device lacks does not stop the restore (those forgets were swept before the zip was
    made): a warning is appended to `warn` and logged. A forget newer than the zip, from
    `ledger_from`, under a key this device lacks does stop it (key_missing). Nothing outside
    `dest` and its .partial folder is written but this device's record of the ledger applied,
    and the redaction keys a sealed backup brought. `.keepfold-extra/` is never unpacked as
    files. `ask`, when given, is called once, before anything is unpacked, with {"settings": the
    backup's allowed settings or None, "chats": how many chat files it holds}; it returns True to
    put the chats back into `dest/.keepfold/browse/chat`. Applying the settings is the caller's
    (`apply_settings`, after the restore). With no `ask`, neither comes back. Returns `dest`."""
    zp, dest = Path(zp).resolve(), Path(dest).resolve()
    _require_empty(dest)
    with ExitStack() as stack:
        z, sealed = _open_zip(zp, passphrase, recovery_key, stack)
        infos = z.infolist()
        names = _check_members(z, infos, sealed)
        old = _zip_stamp(z)
        chats = _chat_members(infos)
        take = bool(ask and ask({"settings": _read_settings(z, warn), "chats": len(chats)}))
        _check_room(infos, dest)
        applied = _unpack(
            z,
            infos,
            dest,
            zp=zp,
            old=old,
            chats_back=chats if take else [],
            has_keys=sealed and KEYS_MEMBER in names,
            ledger_from=ledger_from,
            warn=warn,
        )
    if applied:
        from keepfold import forget

        forget.mark_applied(Vault(dest), applied)
    _mirror(Vault(dest))  # the restored vault has a new id: its ledger is recorded under it
    return dest


def _mirror(v: Vault) -> None:
    """`tombstone.mirror`, which a backup or a restore never fails for."""
    from keepfold import tombstone

    try:
        tombstone.mirror(v)
    except (OSError, VaultError) as e:
        log.warning("the forget ledger of %s was not recorded on this device (%s)", v.root, e)


def _new_ledger_events(
    v: Vault, src: Path | None, vault_id: str | None, have: set[str]
) -> tuple[list[dict], dict[Path, list[str]]]:
    """The ledger events of the vault at `src` and of this device's record for `vault_id` that the
    vault `v` lacks (ids not in `have`, which gains them): the events, and their JSON lines by the
    event file each belongs in. An event with no real `day` is left out."""
    from keepfold import tombstone

    added: list[dict] = []
    new: dict[Path, list[str]] = {}
    other = (
        tombstone.ledger(Vault(src)) if src is not None and Path(src).resolve() != v.root else []
    )
    for e in [*other, *(tombstone.mirrored(vault_id) if vault_id else [])]:
        try:
            check_day("day", e.get("day"))
        except VaultError:  # a path is made of it: only a real day will do
            continue
        if e["id"] in have:
            continue
        day = e["day"]
        have.add(e["id"])
        added.append(e)
        p = v.root / "events" / day[:4] / day[5:7] / f"{tombstone.SESSION}.jsonl"
        new.setdefault(p, []).append(json.dumps(e, ensure_ascii=False, separators=(",", ":")))
    return added, new


def _check_ledger_keys(added: list[dict], tomb, warn: list[str] | None) -> None:
    """Refuse (key_missing) when an event copied in names a key this device lacks and nobody
    retired: that forget is newer than the zip and cannot be applied. A key only the zip's own
    ledger names is a warning (logged, and added to `warn`)."""
    from keepfold import tombstone

    if lacking := sorted(
        tombstone.names(e["payload"] for e in added if isinstance(e.get("payload"), dict))[0]
        & tomb.missing
    ):
        raise VaultError(
            "key_missing",
            "A forget you made after this backup is locked with a "
            f"key this device does not have ({', '.join(lacking)}), so Keepfold "
            "will not restore here: forgotten text would come back. Restore on "
            "the device where you forgot it, or, if that key is gone for good, "
            f"run `keepfold retire-key {lacking[0]}` first; then phrases forgotten "
            "under it can come back through an import.",
        )
    if tomb.missing:
        msg = (
            f"This backup's forget list names a key this device does not have "
            f"({', '.join(sorted(tomb.missing))}). What was forgotten under it was removed "
            "before the backup was made, so the restore went ahead. Keepfold will not import "
            "into the restored vault until you carry the key here or run `keepfold "
            "retire-key <id>`; then phrases forgotten under that key can come back through "
            "an import."
        )
        log.warning("%s", msg)
        if warn is not None:
            warn.append(msg)


def _append_ledger_rows(v: Vault, new: dict[Path, list[str]]) -> None:
    """Append the JSON lines to their event files, as they are (a merge keeps ids and stamps)."""
    for p, rows in new.items():
        p.parent.mkdir(parents=True, exist_ok=True)
        old = p.read_text("utf-8") if p.is_file() else ""
        v._atomic_write(
            p,
            old
            + ("\n" if old and not old.endswith("\n") else "")
            + "".join(r + "\n" for r in rows),
        )


def _relay(
    root: Path, src: Path | None, warn: list[str] | None = None, vault_id: str | None = None
) -> list[str]:
    """The ledger events of the vault at `src`, and those this device recorded for the
    zip's vault (`vault_id`: the vault may be lost, with nothing at `src`), that the vault
    unpacked at `root` lacks, copied in as they are (ids and stamps kept, as a merge keeps
    them; an event with no real `day` is left out), then the whole ledger applied again
    (`forget.reapply`). Refused, and with it the restore, when an event copied in names a key
    this device lacks and nobody retired: that forget is newer than the zip and cannot be
    applied. A key only the zip's own ledger names is a warning (added to `warn`, and logged):
    its forgets were swept before the zip was made. The ids of the ledger events applied here
    (those under a key this device holds)."""
    from keepfold import forget, tombstone

    v = Vault(root)
    zipped = tombstone.ledger(v)
    have = {e["id"] for e in zipped}
    added, new = _new_ledger_events(v, src, vault_id, have)
    tomb = tombstone.of([*zipped, *added])
    _check_ledger_keys(added, tomb, warn)
    _append_ledger_rows(v, new)
    tombstone._LEDGER.pop(v.root, None)
    if not have:
        return []
    forget.reapply(v, tomb)
    return sorted(tombstone.applicable([*zipped, *added], tomb))


def _restamp(root: Path, zp: Path, old: dict | None) -> None:
    """Give the vault unpacked at `root` a new vault_id: its stamp names the old id in
    `restored_from` ({vault_id, zip, at}), and a format event copies the stamp into the log
    (vault_format.write_stamp rebuilds a lost stamp from the newest one)."""
    from ulid import ULID

    from keepfold.events import EventLog

    v = Vault(root)
    vault_format.write_stamp(v)  # a 0.x zip has no stamp: it gets an upgraded vault's first
    path = root / vault_format.STAMP
    stamp = json.loads(path.read_text(encoding="utf-8"))
    stamp |= {
        "vault_id": str(ULID()),
        "restored_from": {
            "vault_id": (old or {}).get("vault_id"),
            "zip": zp.name,
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        },
    }
    with v.lock():
        EventLog(v).append(
            session="cli",
            kind="change",
            source="tutor",
            fields={
                "payload": {
                    "note": "format",
                    "format": stamp["format"],
                    "vault_id": stamp["vault_id"],
                    "applied": stamp.get("applied") or [],
                    "by": vault_format._version(),
                    "restored_from": stamp["restored_from"]["vault_id"],
                }
            },
        )
        atomic.replace(path, json.dumps(stamp, indent=2) + "\n")
        v._track(path)


# ---- verify: does the newest backup really unpack to what the vault holds? -------------------


def _kept(root: Path) -> dict[str, Path]:
    """Pages (*.md) and event logs (events/**/*.jsonl) of `root`, by relative posix path."""
    out = {}
    for p in root.rglob("*"):
        rel = p.relative_to(root)
        if rel.parts[0] in (".git", ".keepfold") or not p.is_file():
            continue
        if p.suffix == ".md" or (rel.parts[0] == "events" and p.suffix == ".jsonl"):
            out[rel.as_posix()] = p
    return out


def _unrestamp(data: bytes) -> bytes:
    """A restored log without the format event `restore` appended (it names `restored_from`)."""
    lines = data.splitlines(keepends=True)
    if lines and b'"restored_from"' in lines[-1] and b'"format"' in lines[-1]:
        lines.pop()
    return b"".join(lines)


def record_verified(ok: bool) -> None:
    """Stamp when a backup was last restored and compared (the doctor's restore test)."""
    taint.write_config(
        lambda cfg: {
            "backup": {
                **(cfg.get("backup") or {}),
                "verified": {"at": datetime.now().date().isoformat(), "ok": ok},
            }
        }
    )


def newer_line(res: dict) -> str | None:
    """The `verify` line for edits made after the backup (expected), None when there are none."""
    n = res["newer"]
    return (
        (
            f"{len(n)} file(s) changed since the backup (expected): "
            + ", ".join(n[:5])
            + (" ..." if len(n) > 5 else "")
        )
        if n
        else None
    )


def _compare_restored(res: dict, rel: str, p: Path, live: dict[str, Path], when: float) -> None:
    """Add one restored file `rel` to the `verify` result `res`: the format event `restore`
    appended to a log does not count, and a log that only grew is a newer edit."""
    data = p.read_bytes()
    is_log = rel.endswith(".jsonl")
    if is_log:
        data = _unrestamp(data)
        res["events"] += data.count(b"\n")
    if rel not in live:
        res["extra"].append(rel)
        return
    cur = live[rel].read_bytes()
    if cur == data:
        return
    fresh = live[rel].stat().st_mtime > when
    grew = is_log and cur.startswith(data)  # logs only grow
    res["newer" if fresh or grew else "changed"].append(rel)


def _compare_kept(got: dict[str, Path], live: dict[str, Path], when: float) -> dict:
    """The `verify` result of comparing the restored files `got` with the live ones: `newer` holds
    the differences that come from edits made after the backup's time `when`."""
    res: dict = {
        "when": when,
        "missing": [],
        "extra": [],
        "changed": [],
        "newer": [],
        "pages": sum(k.endswith(".md") for k in got),
        "events": 0,
    }
    for rel, p in got.items():
        _compare_restored(res, rel, p, live, when)
    for rel, p in live.items():
        if rel not in got:
            res["newer" if p.stat().st_mtime > when else "missing"].append(rel)
    return res


def verify(
    root: Path, zp: Path, *, passphrase: str | None = None, recovery_key: str | None = None
) -> dict:
    """Restore backup `zp` into a fresh temp folder and compare it with the live vault `root`:
    {"when": zip time, "pages", "events" (counts in the backup), "missing" (live, not in the
    backup), "extra" (in the backup, deleted from the vault since: expected), "changed", "newer"
    (differences from edits made after the backup's time: expected, not failures)}. The temp
    folder, and the ledger record restore writes for its new vault id, are always deleted. Raises
    VaultError when the backup cannot be opened."""
    from keepfold import tombstone

    root, zp = Path(root).resolve(), Path(zp)
    when = zp.stat().st_mtime
    tmp, temp_id = Path(tempfile.mkdtemp(prefix="keepfold-verify-")), None
    try:
        dest = restore(zp, tmp / "restored", passphrase=passphrase, recovery_key=recovery_key)
        temp_id = tombstone._vault_id(Vault(dest))
        return _compare_kept(_kept(dest), _kept(root), when)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        if temp_id and (m := tombstone.mirror_file(temp_id)) is not None:
            m.unlink(missing_ok=True)  # the temp copy's ledger record would outlive it
