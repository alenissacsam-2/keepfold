"""Restore: open the backup, check it, unpack it into a .partial folder beside the destination, give
the vault a new id, import the redaction keys, apply the forget ledger again and rename the folder
into place."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import zipfile
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path

from keepfold.vault import Vault

from . import checks, ledger, opening, paths, settings_carry

__all__ = (
    "_chat_members",
    "_unpack_name",
    "_extract",
    "_drop_git_code",
    "_unpack",
    "restore",
)


# git's own config, hooks and info/ are never unpacked: a crafted zip could plant a filter, a
# gpg.program, a core.sshCommand or a hook there that runs at the next vault commit. `.git` as a
# file (`gitdir: elsewhere`) would point git at another repo's config. `git_defaults` writes
# the identity and the pre-push block again after the unpack.
_GIT_CODE = re.compile(r"\.git(?:$|/(?:config(?:\.worktree)?|hooks|info)(?:$|/))")


def _chat_members(infos) -> list[zipfile.ZipInfo]:
    return [
        i
        for i in infos
        if i.filename.startswith(paths.CHATS_PREFIX)
        and not i.is_dir()
        and paths.CHAT_FILE.fullmatch(i.filename[len(paths.CHATS_PREFIX) :])
    ]


def _unpack_name(i: zipfile.ZipInfo, chats_back: list[zipfile.ZipInfo]) -> str | None:
    """Where member `i` goes in the restored vault, None for one that is never unpacked: the
    redaction keys, the settings (the caller's) and chats nobody asked for (`chats_back` are the
    chat files to put back, named like a chat)."""
    if i.filename == paths.KEYS_MEMBER:
        return None
    name = i.filename
    if _GIT_CODE.match(name.replace("\\", "/").casefold()):
        return None
    if name.casefold().startswith(f"{paths.EXTRA_DIR}/"):
        return f"{paths.CHAT_DIR}/{name[len(paths.CHATS_PREFIX) :]}" if i in chats_back else None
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
            raise paths._refuse(f"{i.filename[:200]!r} in this zip is not a plain file name.")
        if i.is_dir():
            out.mkdir(parents=True, exist_ok=True)
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        with z.open(i) as src, open(out, "xb") as dst:
            shutil.copyfileobj(src, dst)


def _drop_git_code(staging: Path) -> None:
    """Delete git's config, hooks and info/ (and object alternates, and the same in submodule git
    dirs) under the staged `.git` by what is on disk, whatever spelling put them there (a
    trailing dot or space, a case or short-name alias)."""
    for top in staging.iterdir():
        if top.name.casefold() != ".git":
            continue
        if top.is_dir() and not top.is_symlink():
            _drop_children(top)
        else:
            top.unlink()  # `.git` as a file points git at another repo


_GIT_DROP = {"config", "config.worktree", "hooks", "info"}
_GIT_OWN = {
    "objects",
    "refs",
    "logs",
    "hooks",
    "info",
    "modules",
    "worktrees",
}  # a git dir's folders
_ALTERNATES = {"alternates", "http-alternates"}  # objects/info: a path (UNC too) git reads from


def _rm(e: Path) -> None:
    if e.is_dir() and not e.is_symlink():
        shutil.rmtree(e)
    else:
        e.unlink()


def _subdirs(d: Path, name: str | None = None) -> list[Path]:
    """The real (not linked) folders of `d`, only those named `name` (any case) if it is given."""
    return [
        e
        for e in d.iterdir()
        if e.is_dir() and not e.is_symlink() and (name is None or e.name.casefold() == name)
    ]


def _drop_alternates(git_dir: Path) -> None:
    for objects in _subdirs(git_dir, "objects"):
        for info in _subdirs(objects, "info"):
            for a in info.iterdir():
                if a.name.casefold() in _ALTERNATES:
                    _rm(a)


def _drop_children(git_dir: Path) -> None:
    """Delete the code-bearing entries of one git dir, and the same in each submodule git dir
    under `modules` (hardening: a submodule's own config and hooks). `objects/info/alternates`
    goes too: it points git at another object store, a network share included."""
    for e in git_dir.iterdir():
        if e.name.casefold() in _GIT_DROP:
            _rm(e)
    _drop_alternates(git_dir)
    for modules in _subdirs(git_dir, "modules"):
        _drop_modules(modules)


def _drop_modules(folder: Path, in_git_dir: bool = False) -> None:
    """`_drop_children` on every folder under `folder` at any depth: a submodule named `a/b` has
    its git dir at modules/a/b. Inside a git dir its own folders (objects, refs, ...) are not
    searched. shortcut: a folder that only groups names (modules/a) is cleaned like a git dir, so
    a submodule named `a/config` loses its git dir too; the safe side, rare."""
    for sub in _subdirs(folder):
        if in_git_dir and sub.name.casefold() in _GIT_OWN:
            continue
        _drop_children(sub)
        _drop_modules(sub, True)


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
        _drop_git_code(staging)
        ledger._restamp(staging, zp, old)
        if has_keys:
            from keepfold import tombstone

            tombstone.import_keys(z.read(paths.KEYS_MEMBER))  # size checked in `_check_members`
        applied = ledger._relay(staging, ledger_from, warn, (old or {}).get("vault_id"))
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
    identities: list | None = None,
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
    (`apply_settings`, after the restore). With no `ask`, neither comes back. `identities`: the
    keys to open a sealed file with, in place of the recovery key, passphrase and keyring (a
    device's first copy from another device, `backup_for_device`). Returns `dest`."""
    zp, dest = Path(zp).resolve(), Path(dest).resolve()
    checks._require_empty(dest)
    with ExitStack() as stack:
        z, sealed = opening._open_zip(zp, passphrase, recovery_key, stack, identities)
        infos = z.infolist()
        names = checks._check_members(z, infos, sealed)
        old = checks._zip_stamp(z)
        chats = _chat_members(infos)
        take = bool(
            ask and ask({"settings": settings_carry._read_settings(z, warn), "chats": len(chats)})
        )
        checks._check_room(infos, dest)
        applied = _unpack(
            z,
            infos,
            dest,
            zp=zp,
            old=old,
            chats_back=chats if take else [],
            has_keys=sealed and paths.KEYS_MEMBER in names,
            ledger_from=ledger_from,
            warn=warn,
        )
    if (dest / ".git").is_dir():  # the zip's config and hooks were dropped: write ours
        from keepfold.vault_git import git_defaults

        git_defaults(dest, Vault(dest), [], [])
    if applied:
        from keepfold import forget

        forget.mark_applied(Vault(dest), applied)
    ledger._mirror(Vault(dest))  # the restored vault has a new id: its ledger is recorded under it
    return dest
