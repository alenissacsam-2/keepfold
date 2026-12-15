"""Exports (design §3, §7.4, §8 B8): one vault, zipped by the core's `backup.backup`, into
`server/exports/<label>-<time>-<random>/` (the folder keeps backup's own pruning and name apart from
any other export; `expire` removes folders after 7 days).

We never hold data hostage: the role check below reads team.db directly, not the View's shared sets
(which are empty once the license has expired), so exports keep working in every license state.

- `space`: a steward of the space (a grant, not the View) or an admin. An admin's export is in the
  audit as such (`meta.admin`), which is how the space's stewards are shown it.
- `personal`: the owner of the vault, or an admin for a disabled or deleted user, with a reason.

Each zips exactly one vault root, run as the maintenance caller after the check. Refusals raise
`Denied("policy")`, the same for a space that does not exist and one the caller may not export.

Sealed exports (R37 T6, plan D5). Once team.yaml has a `backup_recovery` key (see rootbackup) an
export is a shreddable age file, `keepfold-<time>-<kind>.zip.age`: its key is minted per export
in the export keyring `server/keys/export-keyring.age` (sealed to the recovery key, and to the
key service when `backup_kms` is set; one lock, `rootbackup.keylock(root, "export")`), `covers`
= the vault's id. It is a separate file from the backup keyring on purpose: an export's key must
never reach the escrow copy that sits beside backups, or shredding it would not reach that copy.
`expire` shreds the key and deletes the file, so a copy that left the folder can no longer be
opened. The key is held only here: a person who downloads the file cannot open it without this
server (`open_zip` does, for the route that serves it). Staging (the core's plain zip, the okf
and mem folders) is in `<root>/server/tmp/` and removed in `finally`; no plain zip is left in
`server/exports/`."""

from __future__ import annotations

import contextlib
import secrets
import shutil
import tempfile
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from keepfold import backup, export_notes, seams
from keepfold import backupkeys as bk
from keepfold.events import EventLog
from keepfold.seal import SealedReader, SealedWriter
from keepfold.vault import Vault, VaultError
from keepfold_business import access, audit, rootbackup, spaces
from keepfold_business.policy import Caller, Denied, Principal, View
from keepfold_business.store import Store

KEEP_DAYS = 7
# zip: the vault as it is; okf and mem (R26): its pages in those formats
FORMATS = ("zip", "okf", "mem")  # not memrec: that one is the personal export
GONE = ("disabled", "deleted")


def _via() -> str:
    c = seams.caller()
    return getattr(getattr(c, "principal", None), "via", None) or "system"


def steward_of(root, view, sid: str) -> bool:
    """Does `view`'s user hold a steward grant (their own, or `*`) on live space `sid`? From
    team.db, so it holds with the license expired. A viewer is never a steward."""
    if view.role == "viewer":
        return False
    st = Store(root)
    sp = st.spaces_get(sid) if isinstance(sid, str) else None
    return bool(
        sp
        and not sp["deleted_at"]
        and any(
            g["perm"] == "steward" and g["principal"] in (view.user_id, "*")
            for g in st.grants_list(sid)
        )
    )


def _ring_op(root, s, fn):
    """`fn(ring)` on the export keyring, under its lock; a VaultError is a BackupError."""
    try:
        with rootbackup.keylock(root, "export"):
            return fn(
                rootbackup.open_ring(
                    root, s, rootbackup.keys_dir(root) / rootbackup.EXPORT_KEYRING_FILE
                )
            )
    except VaultError as e:
        raise rootbackup._vault_error(e) from None  # noqa: SLF001


def _plain(src: Path):
    """The bytes of the core's zip `src`: it is already sealed (to the core's own recovery key) when
    the server's user ran `keepfold backup setup`, and then opens with that key."""
    return SealedReader(src, bk.identities()) if src.suffix == ".age" else open(src, "rb")


def _archive_sealed(root, path: Path, dest: Path, fmt: str, s) -> Path:
    now = datetime.now(UTC)
    tmp = Path(root) / "server" / "tmp"
    tmp.mkdir(mode=0o700, parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix="export-", dir=tmp))
    out = dest / f"keepfold-{now:%Y%m%d-%H%M%S}-{'manual' if fmt == 'zip' else fmt}.zip.age"
    dest.mkdir(parents=True)
    kid = None
    try:
        kid, key = _ring_op(root, s, lambda ring: ring.add([path.name]))
        rcp = bk.recipients_for(bk.Mode.SHREDDABLE, keyring_key=(kid, key))
        with SealedWriter(out, rcp) as w:
            if fmt == "zip":
                with _plain(backup.backup(path, stage, private=True)) as f:
                    shutil.copyfileobj(f, w)
            else:
                v = Vault(path)
                export_notes.export(
                    v,
                    stage / "export",
                    list(EventLog(v).iter_events()),
                    now,
                    fmt=fmt,
                    include_private=True,
                )
                with zipfile.ZipFile(w, "w", zipfile.ZIP_DEFLATED) as z:
                    for f in sorted((stage / "export").rglob("*")):
                        if f.is_file():
                            z.write(f, f.relative_to(stage / "export").as_posix())
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        if kid is not None:  # no file uses the key now
            with contextlib.suppress(Exception):
                _ring_op(root, s, lambda ring: ring.shred([kid], lambda covers: False, ""))
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return out


def archive(root, path: Path, label: str, fmt: str = "zip", *, seal: bool | None = None) -> Path:
    """The zip of the vault at `path` in a fresh folder of server/exports; the caller has checked
    the role and runs this under the caller the vault's gate needs. `fmt` okf or mem: the core's
    export of that one vault in that format (private pages included, as in the zip: the caller
    is role-checked and an eDiscovery export is complete), zipped, so `listing`,
    `expire` and the download keep working. Sealed (a `.zip.age`, module doc) once the team has
    a recovery key; `seal` False forces a plain zip, True refuses without a key
    (`backup_no_recovery`)."""
    dest = (
        Path(root)
        / "server"
        / "exports"
        / (f"{label}-{datetime.now(UTC):%Y%m%d-%H%M%S}-{secrets.token_hex(3)}")
    )
    if (s := rootbackup.sealing(root, seal)) is not None:
        return _archive_sealed(root, Path(path), dest, fmt, s)
    if fmt == "zip":
        return backup.backup(path, dest, private=True)
    now = datetime.now(UTC)
    v = Vault(path)
    out = dest / "export"
    export_notes.export(v, out, list(EventLog(v).iter_events()), now, fmt=fmt, include_private=True)
    zp = dest / f"keepfold-{now:%Y%m%d-%H%M%S}-{fmt}.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(out.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(out).as_posix())
    shutil.rmtree(out, ignore_errors=True)
    return zp


@contextlib.contextmanager
def open_plain(root, path):
    """A binary file of the plain zip bytes of the export `path`: a plain zip opens directly, a
    sealed one is decrypted on the fly with the export keyring (only this server can; nothing
    plain touches disk). `sealed_shredded` (a BackupError) once it expired."""
    path = Path(path)
    if path.suffix != ".age":
        with open(path, "rb") as f:
            yield f
        return
    s = rootbackup.sealing(root, True)
    try:
        ring = rootbackup.open_ring(
            root, s, rootbackup.keys_dir(root) / rootbackup.EXPORT_KEYRING_FILE
        )
        with SealedReader(path, bk.keyring_identities(ring)) as r:
            yield r
    except VaultError as e:
        raise rootbackup._vault_error(e) from None  # noqa: SLF001


@contextlib.contextmanager
def open_zip(root, path):
    """The `zipfile.ZipFile` inside the export `path`, plain or sealed: for the route that serves
    an export."""
    with open_plain(root, path) as f, zipfile.ZipFile(f) as z:
        yield z


def _fmt(fmt: str) -> None:
    if fmt not in FORMATS:
        raise Denied("policy")


def space(root, view, sid: str, by: str = "", fmt: str = "zip") -> Path:
    """The zip of shared space `sid`. Denied("policy") unless the View's user is its steward or an
    admin. `by` is the caller's own label for the record; the audited actor is always the View's."""
    _fmt(fmt)
    root = Path(root).resolve()
    admin = view.role == "admin"
    try:
        path = spaces.space_root(root, sid)
    except ValueError:
        raise Denied("policy") from None
    st = Store(root).spaces_get(sid)
    if not (
        st and not st["deleted_at"] and path.is_dir() and (admin or steward_of(root, view, sid))
    ):
        raise Denied("policy")
    with seams.acting_as(access.SYSTEM):
        out = archive(root, path, f"space-{sid}", fmt)
    audit.record(
        root,
        "export.space",
        actor=view.user_id,
        via=_via(),
        space=sid,
        meta={"admin": admin, **({} if fmt == "zip" else {"format": fmt})},
    )
    return out


def personal(root, view, user_id: str, reason: str = "", fmt: str = "zip") -> Path:
    """The zip of `user_id`'s personal space. Denied("policy") unless it is the View's own, or the
    View's user is an admin, `reason` is given and the user is disabled or deleted (an admin never
    exports an active user's personal space)."""
    _fmt(fmt)
    root = Path(root).resolve()
    own = user_id == view.user_id
    try:
        path = spaces.personal_root(root, user_id)
    except ValueError:
        raise Denied("policy") from None
    if not own:
        row = Store(root).users_get(user_id)
        if not (view.role == "admin" and (reason or "").strip() and row and row["status"] in GONE):
            raise Denied("policy")
    if not path.is_dir():
        raise Denied("policy")
    with seams.acting_as(access.SYSTEM):
        out = archive(root, path, f"personal-{user_id}", fmt)
    audit.record(
        root,
        "export.personal",
        actor=view.user_id,
        via=_via(),
        meta={"owner": own, **({} if fmt == "zip" else {"format": fmt})},
    )
    return out


def listing(root) -> list[Path]:
    """The zips (plain or sealed) in server/exports, oldest first."""
    d = Path(root) / "server" / "exports"
    return (
        sorted([*d.glob("*/keepfold-*.zip"), *d.glob("*/keepfold-*.zip.age")]) if d.is_dir() else []
    )


# ---- the command line ------------------------------------------------------------------------


def operator(root) -> Caller:
    """The person at the server machine as the engines see them: an admin named `cli` who reaches
    through the command line (their records say `cli`). Like `users link`, the machine itself is
    the trust: whoever can run this can read the disk. No grants, so no shared space is read."""
    view = View(
        "cli",
        "admin",
        Path(root).resolve() / "users" / "cli",
        frozenset(),
        frozenset(),
        frozenset(),
        0,
    )
    return Caller(Principal("cli", "cli", None, "cli"), view)


def cli_export(args: list[str]) -> int:
    """`keepfold business export <space-id | email> [--reason TEXT] [--format F] [--out FILE]
    [--root DIR]`: the twin of the pages' exports, with the same engines and rules (`space`,
    `personal`)."""
    import argparse

    import typer

    from keepfold_business.tokens import ROOT, cli_store, cli_user

    ap = argparse.ArgumentParser(
        parents=[ROOT],
        prog="keepfold business export",
        description="Export a shared space, or a person's personal space "
        "(an admin's export of someone else's needs --reason and a "
        "disabled or removed person). Works in every license state.",
    )
    ap.add_argument("what", help="A space id, or a person's email or id (u-...).")
    ap.add_argument("--reason", default="", help="Why, for another person's personal space.")
    ap.add_argument(
        "--format",
        choices=FORMATS,
        default="zip",
        help="zip (the vault as it is), "
        "or okf or mem (the pages in those formats, private pages included).",
    )
    ap.add_argument(
        "--out",
        type=Path,
        help="Also write the zip to this new file, as a plain "
        "unencrypted zip (a sealed export is decrypted for it).",
    )
    a = ap.parse_args(args)
    if (store := cli_store(getattr(a, "root", None))) is None:
        return 2
    root, who = store.root.resolve(), a.what.strip()
    if a.out and a.out.exists():
        typer.echo(f"Not exported: {a.out} exists.", err=True)
        return 1
    op = operator(root)
    personal_of = "@" in who or who.startswith("u-")
    if personal_of and (u := cli_user(store, who)) is None:
        return 1
    try:
        with seams.acting_as(op):
            zp = (
                personal(root, op.view, u["id"], a.reason, a.format)
                if personal_of
                else space(root, op.view, who, "cli", a.format)
            )
    except Denied:
        typer.echo(
            "Not exported: there is no such space, or it is a personal space of someone "
            "still active or without --reason. An admin exports another person's personal "
            "space only after they are disabled or removed, with --reason.",
            err=True,
        )
        return 1
    typer.echo(f"Exported to {zp}")
    if zp.name.endswith(".age"):
        typer.echo(
            f"It stays in server/exports for {KEEP_DAYS} days. It is encrypted with a key "
            "only this server holds, destroyed when the export expires: a copy cannot be "
            "opened after that, or elsewhere."
        )
    else:
        typer.echo(
            f"It stays in server/exports for {KEEP_DAYS} days. It is a plain zip, not "
            "encrypted: take it where it should go, then delete it."
        )
    if a.out:
        try:
            with open_plain(root, zp) as src, open(a.out, "xb") as dst:
                shutil.copyfileobj(src, dst)
        except (rootbackup.BackupError, OSError) as e:
            a.out.unlink(missing_ok=True)
            typer.echo(f"Exported, but the copy to {a.out} failed: {e}", err=True)
            return 1
        typer.echo(
            f"Wrote {a.out.resolve()}: a plain, unencrypted zip. Protect it as you would "
            "the vault itself."
        )
        if zp.name.endswith(".age"):
            typer.echo(
                "The sealed original in server/exports is destroyed at expiry; this copy is not."
            )
    return 0


def _shred_expired(root, folder: Path) -> bool:
    """Shred the keys of the sealed exports in `folder`. A key counts only when it opens the file
    under the export keyring (the key id in a header is not authenticated, so a forged file cannot
    name another key). True when it is done (or there is nothing to shred)."""
    files = sorted(folder.glob("*.zip.age"))
    if not files:
        return True

    def go(ring):
        kids = []
        for f in files:
            kid = next((st.args[1] for st in _stanzas(f) if st.type == bk.KEYRING), None)
            try:
                with SealedReader(f, bk.keyring_identities(ring)):
                    kids.append(kid)
            except VaultError:
                continue  # shredded already, forged or damaged: nothing to shred
        ring.shred(kids, lambda covers: False, "")

    try:
        _ring_op(root, rootbackup.sealing(root, True), go)
    except rootbackup.BackupError, OSError:
        return False
    return True


def _stanzas(f: Path):
    from keepfold import seal

    try:
        return seal.read_stanzas(f)
    except OSError, VaultError:
        return []


def expire(root, days: float = KEEP_DAYS) -> int:
    """Remove export folders older than `days`, after shredding the key of each sealed export in
    them (a folder whose key cannot be shredded now stays, and is tried again next run). Returns
    how many went."""
    d = Path(root) / "server" / "exports"
    gone = 0
    for p in d.iterdir() if d.is_dir() else ():
        if (
            p.is_dir()
            and time.time() - p.stat().st_mtime > days * 86400
            and _shred_expired(root, p)
        ):
            shutil.rmtree(p, ignore_errors=True)
            gone += 1
    return gone
