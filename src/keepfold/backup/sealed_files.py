"""Sealed backups: whether backups are set up to be encrypted, who may open a new sealed file (the
recovery key, a passphrase stanza, or the keyring for a shreddable one), writing the zip into the
sealed file, telling the kinds of backup apart, and shredding the keys of old shreddable ones."""

from __future__ import annotations

import zipfile
from collections.abc import Callable
from contextlib import nullcontext, suppress
from datetime import date, datetime
from pathlib import Path

from keepfold import atomic, seal, taint, vault_format
from keepfold import backupkeys as bk
from keepfold.seal import SealedReader, SealedWriter, Stanza, X25519Identity, X25519Recipient
from keepfold.vault import Vault, VaultError

from . import paths

__all__ = (
    "_sealing",
    "_shreddable",
    "_lock",
    "_own_folder",
    "_escrow_clash",
    "_ring",
    "_shred",
    "_authentic",
    "_put_identity",
    "_recipients",
    "_write_sealed",
    "_stanzas",
    "_kid",
    "kinds",
    "shred_before",
)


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
    pub = paths._backup_cfg().get("recovery")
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
    for where in (lambda: paths.base(root), lambda: dest_dir, lambda: paths.folder(root)):
        # backup.folder inside the vault: a --to folder still works
        with suppress(VaultError):
            places.append(where())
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
    return paths._backup_cfg().get("shreddable") is True


def _lock(v: Vault, root: Path):
    # a too-new or unreadable vault takes no lock (Vault._take refuses it) yet still backs up
    return v.lock(timeout=30) if vault_format.writable(root) else nullcontext()


def _own_folder(root: Path, d: Path) -> bool:
    """`d` is this vault's own backup folder, where a stale escrow file is ours to refresh."""
    try:
        return Path(d).resolve() == paths.folder(root)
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
    vid = paths._vault_id(root)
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
                z.writestr(paths.KEYS_MEMBER, keys)
    except BaseException:
        if ring is not None:
            with _lock(v, root):
                _shred(ring, [kid])
        raise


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
    for zp in paths.zips(d):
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
    out = {"shredded": [], "files": [], "portable": [], "plain": [], "skipped": []}
    # a restored vault's earlier backups sit under the vault_id it was restored from
    for d in (paths.folder(root), paths.restored_folder(root)):
        if d is not None:
            _shred_folder(root, d, before, out)
    return out


def _shred_folder(root: Path, d: Path, before: date, out: dict) -> None:
    """`shred_before` for the backups in the folder `d`: adds what it found to `out`."""
    cand: list[Path] = []
    for zp in paths.zips(d):
        m = paths.ZIP_RE.fullmatch(zp.name)
        if m is None:  # `paths.zips` yields only names that match
            continue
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
            raise paths._refuse(
                "Backups are not set up to be encrypted, so there is nothing to shred."
            )
        with _lock(Vault(root), root):
            ring = _ring(sealing[0], d)
            kids, _gone, skipped = _authentic(cand, ring)
            out["skipped"] += skipped
            out["files"] += [p.name for p in cand if p.name not in skipped]
            if kids:
                out["shredded"] += _shred(ring, kids)
