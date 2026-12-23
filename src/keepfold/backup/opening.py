"""Opening a backup file as a zip: a plain zip directly, a sealed file after every chunk's tag is
checked and then read through `SealedReader`, so no decrypted zip is written to disk. Includes the
identities that can open it, the keyring one only when a file has a keyring stanza."""

from __future__ import annotations

import zipfile
from contextlib import ExitStack
from pathlib import Path

from keepfold import backupkeys as bk
from keepfold import seal
from keepfold.seal import SealedReader, Stanza

from . import paths, sealed_files

__all__ = (
    "_LazyKeyring",
    "_identities",
    "_open_zip",
)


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


def _plain_zip(zp: Path, head: bytes, stack: ExitStack) -> zipfile.ZipFile:
    """The plain zip `zp` (its first bytes are `head`); a file that is no zip is refused."""
    try:
        return stack.enter_context(zipfile.ZipFile(zp))
    except (OSError, zipfile.BadZipFile) as e:
        why = (
            e
            if head[:2] == b"PK"
            else ("This file is neither a Keepfold backup zip nor an encrypted Keepfold backup.")
        )
        raise paths._refuse(f"{zp} cannot be read as a zip: {why}") from None


def _open_zip(
    zp: Path,
    passphrase: str | None,
    recovery_key: str | None,
    stack: ExitStack,
    identities: list | None = None,
) -> tuple[zipfile.ZipFile, bool]:
    """The zip inside the backup file `zp` and whether it was sealed. A sealed file is checked
    end to end (every chunk's tag) before anything is read from it, and read through
    `SealedReader`, so no decrypted zip is written to disk. `identities` (a device's seal key)
    open it instead of the recovery key, passphrase and keyring."""
    try:
        with open(zp, "rb") as f:
            head = f.read(len(seal.INTRO))
    except OSError as e:
        raise paths._refuse(f"{zp} cannot be read as a zip: {e}") from None
    if head != seal.INTRO:
        return _plain_zip(zp, head, stack), False
    if {st.type for st in sealed_files._stanzas(zp)} == {"keepfold-kms"}:
        for st in sealed_files._stanzas(
            zp
        ):  # only a key service opens it: core says so in plain words
            bk.kms(st.args[1] if len(st.args) > 1 else "")
    ids = identities or _identities(zp, passphrase, recovery_key)
    reader = stack.enter_context(SealedReader(zp, ids))
    while reader.read(1 << 22):  # every chunk's tag, before one byte is used
        pass
    reader.seek(0)
    try:
        return stack.enter_context(zipfile.ZipFile(reader)), True
    except OSError, zipfile.BadZipFile:
        raise seal.damaged() from None
