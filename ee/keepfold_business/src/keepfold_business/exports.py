"""Exports (design §3, §7.4, §8 B8): one vault, zipped by the core's `backup.backup`, into
`server/exports/<label>-<time>-<random>/` (the folder keeps backup's own pruning and name apart from
any other export; `expire` removes folders after 7 days).

We never hold data hostage: the role check below reads team.db directly, not the View's shared sets
(which are empty once the license has expired), so exports keep working in every license state.

- `space`: a steward of the space (a grant, not the View) or an admin. An admin's export is in the
  audit as such (`meta.admin`), which is how the space's stewards are shown it.
- `personal`: the owner of the vault, or an admin for a disabled or deleted user, with a reason.

Each zips exactly one vault root, run as the maintenance caller after the check. Refusals raise
`Denied("policy")`, the same for a space that does not exist and one the caller may not export."""

from __future__ import annotations

import secrets
import shutil
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from keepfold import backup, export_notes, seams
from keepfold.events import EventLog
from keepfold.vault import Vault
from keepfold_business import access, audit, spaces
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
    return bool(sp and not sp["deleted_at"] and any(
        g["perm"] == "steward" and g["principal"] in (view.user_id, "*")
        for g in st.grants_list(sid)))


def archive(root, path: Path, label: str, fmt: str = "zip") -> Path:
    """The zip of the vault at `path` in a fresh folder of server/exports; the caller has checked
    the role and runs this under the caller the vault's gate needs. `fmt` okf or mem: the core's
    export of that one vault in that format (private pages included, as in the zip: the caller
    is role-checked and an eDiscovery export is complete), zipped, so `listing`,
    `expire` and the download keep working."""
    dest = Path(root) / "server" / "exports" / (
        f"{label}-{datetime.now(UTC):%Y%m%d-%H%M%S}-{secrets.token_hex(3)}")
    if fmt == "zip":
        return backup.backup(path, dest, private=True)
    now = datetime.now(UTC)
    v = Vault(path)
    out = dest / "export"
    export_notes.export(v, out, list(EventLog(v).iter_events()), now, fmt=fmt,
                        include_private=True)
    zp = dest / f"keepfold-{now:%Y%m%d-%H%M%S}-{fmt}.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(out.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(out).as_posix())
    shutil.rmtree(out, ignore_errors=True)
    return zp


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
    if not (st and not st["deleted_at"] and path.is_dir()
            and (admin or steward_of(root, view, sid))):
        raise Denied("policy")
    with seams.acting_as(access.SYSTEM):
        out = archive(root, path, f"space-{sid}", fmt)
    audit.record(root, "export.space", actor=view.user_id, via=_via(), space=sid,
                 meta={"admin": admin, **({} if fmt == "zip" else {"format": fmt})})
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
        if not (view.role == "admin" and (reason or "").strip() and row
                and row["status"] in GONE):
            raise Denied("policy")
    if not path.is_dir():
        raise Denied("policy")
    with seams.acting_as(access.SYSTEM):
        out = archive(root, path, f"personal-{user_id}", fmt)
    audit.record(root, "export.personal", actor=view.user_id, via=_via(),
                 meta={"owner": own, **({} if fmt == "zip" else {"format": fmt})})
    return out


def listing(root) -> list[Path]:
    """The zips in server/exports, oldest first."""
    d = Path(root) / "server" / "exports"
    return sorted(d.glob("*/keepfold-*.zip")) if d.is_dir() else []


# ---- the command line ------------------------------------------------------------------------

def operator(root) -> Caller:
    """The person at the server machine as the engines see them: an admin named `cli` who reaches
    through the command line (their records say `cli`). Like `users link`, the machine itself is
    the trust: whoever can run this can read the disk. No grants, so no shared space is read."""
    view = View("cli", "admin", Path(root).resolve() / "users" / "cli", frozenset(), frozenset(),
                frozenset(), 0)
    return Caller(Principal("cli", "cli", None, "cli"), view)


def cli_export(args: list[str]) -> int:
    """`keepfold business export <space-id | email> [--reason TEXT] [--format F] [--out FILE]
    [--root DIR]`: the twin of the pages' exports, with the same engines and rules (`space`,
    `personal`)."""
    import argparse

    import typer

    from keepfold_business.tokens import ROOT, cli_store, cli_user
    ap = argparse.ArgumentParser(parents=[ROOT], prog="keepfold business export",
                                 description="Export a shared space, or a person's personal space "
                                 "(an admin's export of someone else's needs --reason and a "
                                 "disabled or removed person). Works in every license state.")
    ap.add_argument("what", help="A space id, or a person's email or id (u-...).")
    ap.add_argument("--reason", default="", help="Why, for another person's personal space.")
    ap.add_argument("--format", choices=FORMATS, default="zip", help="zip (the vault as it is), "
                    "or okf or mem (the pages in those formats, private pages included).")
    ap.add_argument("--out", type=Path, help="Also copy the zip to this new file.")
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
            zp = (personal(root, op.view, u["id"], a.reason, a.format) if personal_of
                  else space(root, op.view, who, "cli", a.format))
    except Denied:
        typer.echo("Not exported: there is no such space, or it is a personal space of someone "
                   "still active or without --reason. An admin exports another person's personal "
                   "space only after they are disabled or removed, with --reason.", err=True)
        return 1
    typer.echo(f"Exported to {zp}")
    typer.echo(f"It stays in server/exports for {KEEP_DAYS} days. It is a plain zip, not "
               "encrypted: take it where it should go, then delete it.")
    if a.out:
        shutil.copyfile(zp, a.out)
        typer.echo(f"Copied to {a.out.resolve()}")
    return 0


def expire(root, days: float = KEEP_DAYS) -> int:
    """Remove export folders older than `days`. Returns how many went."""
    d = Path(root) / "server" / "exports"
    gone = 0
    for p in d.iterdir() if d.is_dir() else ():
        if p.is_dir() and time.time() - p.stat().st_mtime > days * 86400:
            shutil.rmtree(p, ignore_errors=True)
            gone += 1
    return gone
