"""Exports (design §3, §7.4, §8 B8): one vault, zipped by the core's `backup.backup`, into
`server/exports/<label>-<time>-<random>/` (the folder keeps backup's own pruning and name apart from
any other export; `expire` removes folders after 7 days).

We never hold data hostage: the role check below reads team.db directly, not the View's shared sets
(which are empty once the license has expired), so exports keep working in every license state.

- `space`: a steward of the space (a grant, not the View) or an admin. An admin's export is in the
  audit as such (`meta.admin`), which is how the space's stewards are shown it.
- `personal`: the owner of the vault, or an admin for a disabled or deleted user, with a typed reason.

Each zips exactly one vault root, run as the maintenance caller after the check. Refusals raise
`Denied("policy")`, the same for a space that does not exist and one the caller may not export."""

from __future__ import annotations

import secrets
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path

from keepfold import backup, seams
from keepfold_business import access, audit, spaces
from keepfold_business.policy import Denied
from keepfold_business.store import Store

KEEP_DAYS = 7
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


def archive(root, path: Path, label: str) -> Path:
    """The zip of the vault at `path` in a fresh folder of server/exports; the caller has checked
    the role and runs this under the caller the vault's gate needs."""
    dest = Path(root) / "server" / "exports" / (
        f"{label}-{datetime.now(UTC):%Y%m%d-%H%M%S}-{secrets.token_hex(3)}")
    return backup.backup(path, dest, private=True)


def space(root, view, sid: str, by: str = "") -> Path:
    """The zip of shared space `sid`. Denied("policy") unless the View's user is its steward or an
    admin. `by` is the caller's own label for the record; the audited actor is always the View's."""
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
        out = archive(root, path, f"space-{sid}")
    audit.record(root, "export.space", actor=view.user_id, via=_via(), space=sid,
                 meta={"admin": admin})
    return out


def personal(root, view, user_id: str, reason: str = "") -> Path:
    """The zip of `user_id`'s personal space. Denied("policy") unless it is the View's own, or the
    View's user is an admin, `reason` is given and the user is disabled or deleted (an admin never
    exports an active user's personal space)."""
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
        out = archive(root, path, f"personal-{user_id}")
    audit.record(root, "export.personal", actor=view.user_id, via=_via(), meta={"owner": own})
    return out


def listing(root) -> list[Path]:
    """The zips in server/exports, oldest first."""
    d = Path(root) / "server" / "exports"
    return sorted(d.glob("*/keepfold-*.zip")) if d.is_dir() else []


def expire(root, days: float = KEEP_DAYS) -> int:
    """Remove export folders older than `days`. Returns how many went."""
    d = Path(root) / "server" / "exports"
    gone = 0
    for p in d.iterdir() if d.is_dir() else ():
        if p.is_dir() and time.time() - p.stat().st_mtime > days * 86400:
            shutil.rmtree(p, ignore_errors=True)
            gone += 1
    return gone
