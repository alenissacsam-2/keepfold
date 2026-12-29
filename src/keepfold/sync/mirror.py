"""Copy relay files between two places: the rules every transport (USB drive, LAN peer, git tree)
shares, so they cannot disagree (see `keepfold.sync`). `merge(vault, src, dst, ...)` brings the
allowed relay files of a `Source` into the folder `dst` and deletes what no device needs there any
more. It never opens a bundle and never needs a private key: signatures are checked by the engine,
and the one trust decision here, the device list, goes through `devicekeys.adopt_list`.

Everything from a source is untrusted. Only the names in `classify` exist; any other name is
ignored, so a planted file, a path with `..` or a sync tool's conflict copy is never copied.
Sizes are capped before reading, every read is checked against the size and sha256 the source
listed, and a link (symlink or junction) is never followed or written through.

The rules, in order: (1) the device list is only adopted, never copied into a device's own relay;
(2) pending entries, and the pairing challenges and reveals that go with them; (3) the snapshot
pair, `.age` first and `.sig` last; (4) acks; (5) bundles above the ack floor; (6) deletions. A
device's own folder (`dst/<me>/`, when `dst_is_mine`) is written only by the engine: bundles and
acks are never copied into it or deleted from it."""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import shutil
import stat
import tempfile
import time
from contextlib import nullcontext, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, NamedTuple, Protocol

from keepfold import atomic
from keepfold import devicekeys as dk
from keepfold.vault import Vault, VaultError, invalid

from . import bundle, engine, pairing, relay

SNAPSHOT_MAX = 8 << 30  # a snapshot streams to disk, so it has a cap of its own
PENDING_MAX = 64  # pending entries kept at one destination (people pair a device at a time)
CHUNK = 1 << 20
STALE_TMP_SECONDS = 3600  # a temp file left by a dropped copy is removed after an hour
UNBOUNDED = 1 << 62  # the ack floor of a device nobody else needs bundles from
TMP_PREFIX = ".kfmirror-"
_STALE_TMP = re.compile(
    r"\.(?:kfmirror-.*|(?:devices\.json|[0-9]+\.bundle|acks\.json|snapshot\.(?:age|sig)"
    r"|[0-9a-f]{16}(?:\.challenge|\.reveal)?\.json)\..*)\.tmp"
)
_PENDING = re.compile(r"([0-9a-f]{16})(?:\.(challenge|reveal))?\.json")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_PAIRING = (
    "pending",
    "challenge",
    "reveal",
)  # the pairing files in `pending/`, in the order of use
_KIND_OF = {relay.ACKS: "acks", relay.SNAPSHOT: "age", relay.SNAPSHOT_SIG: "sig"}
_CAP = {
    "list": relay.LIST_MAX,
    "pending": relay.SMALL_MAX,
    "challenge": relay.SMALL_MAX,
    "reveal": relay.SMALL_MAX,
    "acks": relay.SMALL_MAX,
    "sig": relay.SMALL_MAX,
    "bundle": relay.BUNDLE_MAX,
    "age": SNAPSHOT_MAX,
}
_HASHES: dict[tuple[str, int, int], str] = {}  # (path, size, mtime_ns) -> sha256, for big files


class Name(NamedTuple):
    """A relay path that is allowed: `kind` is list, pending, challenge, reveal, bundle, acks, age
    or sig."""

    kind: str
    kid: str = ""
    seq: int = 0


class Source(Protocol):
    """Where files come from: a folder, a LAN peer, a git tree. Paths are relay paths with `/`;
    `merge` only passes ones that `classify` accepts, and a Source must still not follow links."""

    def files(self) -> dict[str, tuple[int, str]]:
        """relay path -> (size, sha256 hex)."""
        ...

    def read(self, path: str, cap: int) -> bytes:
        """The whole file; `relay_file_too_big` over `cap`."""
        ...

    def copy_to(self, path: str, out_path: Path, cap: int) -> None:
        """Stream the file into `out_path` (a snapshot); `relay_file_too_big` over `cap`."""
        ...


@dataclass
class MergeReport:
    copied: int = 0
    deleted: int = 0
    bytes: int = 0  # bytes copied
    ignored: int = 0  # names in the source that are not relay files
    refused: int = 0  # relay files left out: too big, changed while reading, damaged
    list_state: str = ""  # "same", "adopted", "ahead" (ours was newer), "written" (to a carrier)
    problems: list[str] = field(default_factory=list)  # plain text, never a name from the source
    io_problems: int = 0  # how many of `problems` are a write or delete the drive refused (full,
    # unplugged), not a refusal of the source's content


class _Stop(Exception):
    """The merge cannot go on (the source's device list is not ours): nothing more is done."""


class _Halt(Exception):
    """A write failed (a full drive): no more copies, the deletions still run."""


def classify(path: object) -> Name | None:
    """The allowed relay file `path` names, None for anything else (a longer or shorter path, a
    `..`, a backslash, a drive, a name that is not exactly a kid or a bundle number)."""
    if not isinstance(path, str):
        return None
    if path == relay.LIST_FILE:
        return Name("list")
    parts = path.split("/")
    return _classify_in_folder(*parts) if len(parts) == 2 else None


def _classify_in_folder(head: str, tail: str) -> Name | None:
    if head == relay.PENDING_DIR:
        match = _PENDING.fullmatch(tail)
        return Name(match[2] or "pending", match[1]) if match else None
    if not relay.KID.fullmatch(head):
        return None
    if match := relay.BUNDLE_NAME.fullmatch(tail):
        return Name("bundle", head, int(match[1]))
    kind = _KIND_OF.get(tail)
    return Name(kind, head) if kind else None


def merge(
    vault: Vault | None, src: Source, dst: Path, *, me: str | None, dst_is_mine: bool
) -> MergeReport:
    """Bring the allowed files of `src` into the folder `dst` (module doc). `me` is this device's
    kid; `dst_is_mine` is True for this device's own relay, False for a carrier (a drive, a git
    tree being built, a peer's inbox). `vault` is None only on a new device, which has none yet.
    A merge into the own relay holds the sync job lock. Problems with the source go in the
    report; `invalid_argument` for `dst` inside the vault or a bad `me`, `busy` for the lock."""
    if me is not None and not relay.KID.fullmatch(me):
        raise invalid("That is not a device id.")
    if dst_is_mine and me is None:
        raise invalid("A device's own relay needs the device id.")
    folder = relay.check_folder(dst, vault.root if vault else None)
    lock = (
        vault.job_lock(engine.LOCK, 2.0, "Another sync is already running.")
        if vault is not None and dst_is_mine
        else nullcontext()
    )
    with lock:
        return _Merge(vault, src, folder, me, dst_is_mine).run()


class FolderSource:
    """A local folder (a USB drive, a staging folder, another relay) as a `Source`."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def files(self) -> dict[str, tuple[int, str]]:
        found = {}
        for path, size in _walk(self.root).items():
            try:
                found[path] = (size, _sha256_file(self._path(path)))
            except OSError, VaultError:  # gone or replaced by a link since the listing
                continue
        return found

    def read(self, path: str, cap: int) -> bytes:
        with _open_regular(self._path(path)) as f:
            data = f.read(cap + 1)
        if len(data) > cap:
            raise VaultError("relay_file_too_big", "A file in the sync folder is too big.")
        return data

    def copy_to(self, path: str, out_path: Path, cap: int) -> None:
        total = 0
        with _open_regular(self._path(path)) as f, open(out_path, "wb") as out:
            while chunk := f.read(CHUNK):
                total += len(chunk)
                if total > cap:
                    raise VaultError("relay_file_too_big", "A file in the sync folder is too big.")
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())

    def _path(self, path: str) -> Path:
        if classify(path) is None:
            raise invalid("That is not a relay file.")
        return self.root.joinpath(*path.split("/"))


# ---- the merge ---------------------------------------------------------------------------------


class _Merge:
    def __init__(
        self, vault: Vault | None, src: Source, dst: Path, me: str | None, dst_is_mine: bool
    ):
        self.vault, self.src, self.dst, self.me, self.dst_is_mine = vault, src, dst, me, dst_is_mine
        self.report = MergeReport()
        self.listing: dict[str, tuple[int, str]] = {}  # what the source offers (allowed only)
        self.have: dict[str, int] = {}  # what `dst` holds (allowed only, no links): path -> size
        self.devs: list[dict] = []
        self.live: set[str] = set()
        self.known: set[str] = set()  # every kid on the list, revoked ones too
        self.src_acks: dict[str, dict[str, int]] = {}  # verified acks of a live device, source
        self.src_ack_raw: dict[str, bytes] = {}
        self.dst_acks: dict[str, dict[str, int]] = {}  # verified acks of a live device, dst

    def run(self) -> MergeReport:
        self._list_source()
        self.have = _walk(self.dst, sweep=True)
        try:
            self._set_device_list()
            with tempfile.TemporaryDirectory(prefix="keepfold-acks-") as scratch:
                self._load_acks(Path(scratch))
                try:
                    self._pending()
                    self._snapshots()
                    self._copy_acks()
                    self._bundles()
                except _Halt:
                    pass
            self._delete_stale()
        except _Stop as stop:
            self.report.problems.append(str(stop))
        return self.report

    def _list_source(self) -> None:
        for path, value in self.src.files().items():
            ok = isinstance(value, (tuple, list)) and len(value) == 2
            ok = ok and type(value[0]) is int and value[0] >= 0 and isinstance(value[1], str)
            if classify(path) is None or not ok:
                self.report.ignored += 1
            else:
                self.listing[path] = (value[0], value[1])

    def _items(self, kind: str) -> list[tuple[str, Name]]:
        """The source's files of `kind`, in kid then number order."""
        named = [(p, n) for p in self.listing if (n := classify(p)) and n.kind == kind]
        return sorted(named, key=lambda item: (item[1].kid, item[1].seq))

    # -- rule 1: the device list

    def _set_device_list(self) -> None:
        try:
            recs = self._source_records()
            if self.vault is None:
                self._standalone_list(recs)
            else:
                self._vault_list(self.vault, recs)
        except VaultError as e:
            raise _Stop(
                f"The device list could not be used ({e.code}); nothing was merged."
            ) from None
        self.live = {d["kid"] for d in self.devs if d["revoked_at"] is None}
        self.known = {d["kid"] for d in self.devs}

    def _source_records(self) -> list | None:
        if relay.LIST_FILE not in self.listing:
            return None
        data = self._fetch(relay.LIST_FILE)
        doc = None
        if data is not None:
            with suppress(ValueError):
                doc = relay.loads(data)
        recs = doc.get("records") if isinstance(doc, dict) and doc.get("v") == 1 else None
        if not isinstance(recs, list):
            raise _Stop("The device list there is damaged or too big; nothing was merged.")
        return recs

    def _vault_list(self, vault: Vault, recs: list | None) -> None:
        """Rule 1 with a vault: the source's list is adopted when it extends ours; a carrier gets
        ours when it holds a shorter copy. A vault with no list yet adopts nothing from anywhere."""
        if not dk.devices(vault):
            raise _Stop("This computer has no device list yet; nothing was merged.")
        if recs is not None:
            self.report.list_state = dk.adopt_list(vault, recs)
        self.devs = dk.devices(vault)
        if not self.dst_is_mine:
            self._publish_ours(dk.list_records(vault))

    def _publish_ours(self, ours: list[dict]) -> None:
        theirs = _records_at(self.dst)
        if theirs is None or (len(theirs) < len(ours) and ours[: len(theirs)] == theirs):
            relay.publish_list(self.dst, ours)
            self.report.list_state = "written"
        elif theirs[: len(ours)] != ours:
            self.report.problems.append(
                "The device list there has a different history; left alone."
            )

    def _standalone_list(self, recs: list | None) -> None:
        """Rule 1 with no vault (a new device pairing): the longer of the two lists that agree is
        used, and a source list longer than the one in `dst` is copied as it is."""
        theirs = _records_at(self.dst) or []
        use = theirs if recs is None else recs
        if recs is not None and theirs:
            if theirs[: len(recs)] == recs:
                use = theirs
            elif recs[: len(theirs)] != theirs:
                raise _Stop("The device list there has a different history; nothing was merged.")
        self.devs = dk.verify_list(use) if use else []
        if use is recs and recs and recs != theirs:
            relay.publish_list(self.dst, recs)
            self.report.list_state = "written"

    # -- rule 2: pending entries

    def _pending(self) -> None:
        """Pending entries and their challenges and reveals. A file that is here already is
        replaced only by a copy with a later `at`, so a request that starts over (a new commitment)
        travels, and an older copy coming back from another carrier never undoes it."""
        self._prune_expired_pairing()
        for kind in _PAIRING:
            for path, name in self._items(kind):
                if name.kid in self.known or (path in self.have and self._same(path)):
                    continue
                if path not in self.have and self._pending_full():
                    return
                self._take_pairing(kind, path, name.kid)

    def _prune_expired_pairing(self) -> None:
        """Delete pairing files of kids that are not on the list once nobody can approve them
        (older than the pairing window plus clock slack; `at`, else the file's mtime), so strangers'
        junk frees its slot. Nothing inside the window is evicted, so a flood cannot push out the
        entry the owner is about to approve; known kids are handled by rule 6."""
        now = time.time()
        for path in sorted(self.have):
            name = classify(path)
            if name is None or name.kind not in _PAIRING or name.kid in self.known:
                continue
            try:
                at = _at(relay.read_capped(self._target(path), relay.SMALL_MAX))
                age = pairing._age(at, now)
                if age is None:
                    age = now - self._target(path).stat().st_mtime
            except OSError, VaultError:
                continue
            if age > pairing.PENDING_TTL + pairing.CLOCK_SLACK:
                self._remove(path)

    def _pending_full(self) -> bool:
        return sum(p.startswith(relay.PENDING_DIR + "/") for p in self.have) >= PENDING_MAX

    def _take_pairing(self, kind: str, path: str, kid: str) -> None:
        data = self._fetch(path)
        if data is None:
            return
        if not _is_pairing_file(kind, data, kid):
            self._refuse(f"A pending device {kind} ({kid}) is damaged.")
        elif path not in self.have or _at(data) > _at(
            relay.read_capped(self._target(path), relay.SMALL_MAX)
        ):
            self._put(path, data)

    # -- rule 3: the snapshot pair

    def _snapshots(self) -> None:
        for path, name in self._items("age"):
            sig = f"{name.kid}/{relay.SNAPSHOT_SIG}"
            if name.kid not in self.live or self._joined(name.kid) or sig not in self.listing:
                continue
            if not self._same(path) or not self._same(sig):
                self._copy_snapshot(name.kid, path, sig)

    def _joined(self, kid: str) -> bool:
        """Whether device `kid` has acked anything, so its snapshot is no longer needed."""
        return bool(self.dst_acks.get(kid) or self.src_acks.get(kid))

    def _same(self, path: str) -> bool:
        """Whether `dst` holds this file with the size and sha256 the source listed."""
        size, digest = self.listing[path]
        if self.have.get(path) != size:
            return False
        try:
            return _sha256_file(self._target(path)) == digest
        except OSError, VaultError:
            return False

    def _copy_snapshot(self, kid: str, age: str, sig: str) -> None:
        """The `.sig` is removed first and written last: a half pair never verifies."""
        self._remove(sig)
        if not self._same(age):
            self._stream(age)
        data = self._fetch(sig)
        if data is not None and age in self.have:
            self._put(sig, data)

    # -- rule 4: acks

    def _load_acks(self, scratch: Path) -> None:
        """Verify each live device's acks in the source (copied to `scratch` to use `bundle.
        read_acks`) and in `dst`, so a later step only reads signed ones."""
        for kid in sorted(self.live):
            path = f"{kid}/{relay.ACKS}"
            if path in self.listing and (data := self._fetch(path)) is not None:
                (scratch / kid).mkdir()
                (scratch / kid / relay.ACKS).write_bytes(data)
                if acks := _acks_in(scratch, kid, self.devs):
                    self.src_acks[kid], self.src_ack_raw[kid] = acks, data
            self.dst_acks[kid] = _acks_in(self.dst, kid, self.devs) if path in self.have else {}

    def _copy_acks(self) -> None:
        for kid, theirs in sorted(self.src_acks.items()):
            ours = self.dst_acks[kid]
            if self._is_own(kid) or (ours and not _dominates(theirs, ours)):
                continue
            if theirs != ours:
                self._put(f"{kid}/{relay.ACKS}", self.src_ack_raw[kid])
                self.dst_acks[kid] = theirs

    # -- rule 5: bundles above the floor

    def _bundles(self) -> None:
        for path, name in self._items("bundle"):
            if name.kid not in self.live or self._is_own(name.kid) or path in self.have:
                continue
            if name.seq > self._floor(name.kid) and (data := self._fetch(path)) is not None:
                self._put(path, data)

    def _floor(self, kid: str) -> int:
        """The lowest ack for `kid`'s bundles among the other live devices: no bundle at or below
        it is needed. Every live device counts, not a bundle's `to`, which keeps a bundle a
        little longer than its owner's prune does; no other device: UNBOUNDED."""
        others = [self.dst_acks.get(k, {}).get(kid, 0) for k in self.live if k != kid]
        return min(others, default=UNBOUNDED)

    # -- rule 6: deletions

    def _delete_stale(self) -> None:
        for path in sorted(self.have):
            name = classify(path)
            if name is not None and self._is_stale(name):
                self._remove(path)
        for kid in sorted(self.known - self.live):
            if not self._is_own(kid):
                _rmdir_quiet(self.dst / kid)

    def _is_stale(self, name: Name) -> bool:
        kid, kind = name.kid, name.kind
        if kid not in self.known:  # a device that is not on the list: its files are not ours
            return False
        if kind in _PAIRING:
            return True
        if kind in ("age", "sig") and kid in self.live:
            return self._joined(kid)
        if kind not in ("bundle", "acks", "age", "sig") or self._is_own(kid):
            return False
        if kid in self.known - self.live:  # a revoked device's folder is emptied
            return True
        return kind == "bundle" and name.seq <= self._floor(kid)

    def _is_own(self, kid: str) -> bool:
        """`dst/<kid>/` is this device's own folder, which only the engine writes."""
        return self.dst_is_mine and kid == self.me

    # -- reading and writing

    def _fetch(self, path: str) -> bytes | None:
        size, digest = self.listing[path]
        name = classify(path)
        kind = name.kind if name else "relay"
        cap = _CAP.get(kind, relay.SMALL_MAX)
        if size > cap:
            return self._refuse(f"A {kind} file ({size} bytes) is larger than Keepfold accepts.")
        try:
            data = self.src.read(path, cap)
        except (OSError, VaultError) as e:
            return self._refuse(f"A {kind} file could not be read ({_why(e)}).")
        if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
            return self._refuse(f"A {kind} file changed while it was read; left for later.")
        return data

    def _io(self, text: str) -> None:
        self.report.problems.append(text)
        self.report.io_problems += 1

    def _refuse(self, text: str) -> None:
        """Count and name a file that was left out; returns None, so a caller can `return` it."""
        self.report.refused += 1
        self.report.problems.append(text)

    def _target(self, path: str) -> Path:
        return self.dst.joinpath(*path.split("/"))

    def _safe_parent(self, target: Path) -> bool:
        """The folder of `target`, made when missing, is not a link (a write would leave `dst`)."""
        folder = target.parent
        if folder.is_symlink() or folder.is_junction():
            self._refuse("A folder in the destination is a link, so nothing was written into it.")
            return False
        folder.mkdir(parents=True, exist_ok=True)
        return True

    def _put(self, path: str, data: bytes) -> None:
        target = self._target(path)
        if not self._safe_parent(target):
            return
        try:
            relay.write_bytes(target, data)
        except OSError as e:
            self._io(f"A file could not be written ({_why(e)}); stopped.")
            raise _Halt from None
        self._done(path, len(data))

    def _stream(self, path: str) -> None:
        """A big file (the snapshot): streamed to a temp file, checked, then renamed."""
        size, digest = self.listing[path]
        target = self._target(path)
        if not self._safe_parent(target):
            return
        temp = target.parent / f"{TMP_PREFIX}{secrets.token_hex(6)}.tmp"
        try:
            if shutil.disk_usage(target.parent).free < size + CHUNK:
                self._io("Not enough room to copy the snapshot; stopped.")
                raise _Halt
            self.src.copy_to(path, temp, _CAP["age"])
            if _sha256_file(temp, cache=False, sync=True) != digest or temp.stat().st_size != size:
                self._refuse("A snapshot changed while it was copied; left for later.")
                return
            _replace(temp, target)
        except VaultError as e:
            self._refuse(f"A snapshot could not be copied ({_why(e)}).")
            return
        except OSError as e:
            self._io(f"A file could not be written ({_why(e)}); stopped.")
            raise _Halt from None
        finally:
            temp.unlink(missing_ok=True)
        self._done(path, size)

    def _done(self, path: str, size: int) -> None:
        self.have[path] = size
        self.report.copied += 1
        self.report.bytes += size

    def _remove(self, path: str) -> None:
        if path not in self.have:
            return
        try:
            self._target(path).unlink(missing_ok=True)
        except OSError as e:
            self._io(f"A file could not be deleted ({_why(e)}).")
            return
        del self.have[path]
        self.report.deleted += 1


# ---- helpers -----------------------------------------------------------------------------------


def _why(error: Exception) -> str:
    """A short reason for the report: a code or an error class, never text from a file."""
    return getattr(error, "code", None) or type(error).__name__


def _walk(root: Path, *, sweep: bool = False) -> dict[str, int]:
    """The allowed files under `root` (relay path -> size), links never followed. `sweep` also
    removes the temp files of a copy that was cut off, once they are an hour old."""
    found: dict[str, int] = {}
    for prefix, entries in _relay_folders(root):
        for entry in entries:
            if not entry.is_file(follow_symlinks=False):
                continue
            if classify(prefix + entry.name):
                found[prefix + entry.name] = entry.stat(follow_symlinks=False).st_size
            elif sweep and _STALE_TMP.fullmatch(entry.name):
                _remove_if_stale(Path(entry.path))
    return found


def _relay_folders(root: Path) -> list[tuple[str, list[os.DirEntry]]]:
    """(path prefix, entries) of `root` and of each folder in it that can hold relay files
    (`pending` and the kids); a link to a folder is not entered."""
    try:
        top = list(os.scandir(root))
    except OSError:
        return []
    folders = [("", top)]
    for entry in top:
        holds_files = entry.name == relay.PENDING_DIR or relay.KID.fullmatch(entry.name)
        if not holds_files or not entry.is_dir(follow_symlinks=False) or entry.is_junction():
            continue
        try:
            folders.append((entry.name + "/", list(os.scandir(entry.path))))
        except OSError:
            continue
    return folders


def _remove_if_stale(path: Path) -> None:
    try:
        if time.time() - path.stat().st_mtime > STALE_TMP_SECONDS:
            path.unlink()
    except OSError:
        pass


def _open_regular(path: Path) -> BinaryIO:
    """`path` opened for reading when it is a regular file, never through a link."""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            raise OSError("not a regular file")
        return os.fdopen(os.open(path, flags), "rb")
    except OSError:
        raise VaultError("relay_unreadable", "A file in the sync folder cannot be read.") from None


def _sha256_file(path: Path, *, cache: bool = True, sync: bool = False) -> str:
    """The sha256 of a file; remembered by (path, size, mtime) so a big snapshot is hashed once.
    `sync` also fsyncs it, for a file just written."""
    key = None
    if cache:
        info = os.lstat(path)
        key = (str(path), info.st_size, info.st_mtime_ns)
        if key in _HASHES:
            return _HASHES[key]
    digest = hashlib.sha256()
    with open(path, "r+b" if sync else "rb") as f:
        while chunk := f.read(CHUNK):
            digest.update(chunk)
        if sync:
            os.fsync(f.fileno())
    if key is not None:
        if len(_HASHES) > 4096:
            _HASHES.clear()
        _HASHES[key] = digest.hexdigest()
    return digest.hexdigest()


def _replace(temp: Path, target: Path) -> None:
    """`os.replace` with the retries `atomic.replace` uses (Windows: a scanner holds the file)."""
    for attempt in range(atomic.REPLACE_TRIES):
        try:
            os.replace(temp, target)
            atomic.sync_dir(target)
            return
        except PermissionError:
            if attempt == atomic.REPLACE_TRIES - 1:
                raise
            time.sleep(0.05 * 2**attempt)


def _records_at(folder: Path) -> list[dict] | None:
    """The device list in `folder`; None when there is none or it is damaged (to be replaced)."""
    if not (folder / relay.LIST_FILE).is_file() or (folder / relay.LIST_FILE).is_symlink():
        return None
    try:
        return relay.read_list(folder)
    except VaultError:
        return None


def _acks_in(folder: Path, kid: str, devs: list[dict]) -> dict[str, int]:
    try:
        return bundle.read_acks(folder, kid, devs)
    except VaultError:
        return {}


def _dominates(new: dict[str, int], old: dict[str, int]) -> bool:
    """Every number in `old` is at or below the same one in `new`."""
    return all(new.get(kid, 0) >= seq for kid, seq in old.items())


def _is_pairing_file(kind: str, data: bytes, kid: str) -> bool:
    """Whether `data` is a good pending file of `kind` for device `kid`: the entry of `kid` (checked
    as `pairing` checks it), or a challenge or reveal with a commitment and a 32-byte number."""
    try:
        doc = relay.loads(data)
        if not isinstance(doc, dict):
            return False
        if kind == "pending":
            return dk.checked_entry(doc.get("entry"))["kid"] == kid
        number = doc["nonce" if kind == "challenge" else "r"]
        return all(isinstance(x, str) and _HEX64.fullmatch(x) for x in (doc["commit"], number))
    except ValueError, VaultError, KeyError:
        return False


def _at(data: bytes | None) -> str:
    """The `at` time of a pairing file (a fixed-width UTC stamp, so it sorts as text); "" when
    there is none."""
    try:
        at = relay.loads(data or b"").get("at")
    except ValueError, AttributeError:
        return ""
    return at if isinstance(at, str) else ""


def _rmdir_quiet(folder: Path) -> None:
    try:
        if not folder.is_symlink():
            folder.rmdir()
    except OSError:
        pass
