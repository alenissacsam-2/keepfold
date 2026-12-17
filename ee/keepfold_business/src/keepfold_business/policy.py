"""Who may see what: `Principal` (who), `View` (what, recomputed for every
call), `Caller` (what `seams.acting_as` carries) and `Denied`.

The View: `read` = live spaces granted to the user or to `*`; `write` ⊆ `read`; `steward` ⊆
`write`. Admin is not a read grant. A viewer is capped at read in shared spaces; their personal
space stays theirs. With the license expired the three shared sets are empty and the personal
space is kept (see license.py)."""

from __future__ import annotations

import hashlib
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from keepfold_business import license
from keepfold_business.store import PERMS, Store

LICENSE_TTL = 60.0  # seconds a license answer is reused; it changes by the day, not the call


@dataclass(frozen=True)
class Principal:
    """Who is asking: a user, how (`mcp` for a bearer token, `web` for a session) and the
    token's id and label."""

    user_id: str
    via: str  # "mcp" (a bearer token) | "web" (a session)
    token_id: str | None
    label: str


@dataclass(frozen=True)
class View:
    """What a user may see right now: the spaces they may read, write and steward, their
    personal space, and the policy generation it was computed at."""

    user_id: str
    role: str
    personal: Path
    read: frozenset[str]
    write: frozenset[str]
    steward: frozenset[str]
    gen: int


@dataclass(frozen=True)
class Caller:
    """A Principal with its View: what `seams.acting_as` carries."""

    principal: Principal
    view: View


class Denied(Exception):
    """Refused. `code`: auth | disabled | killed | policy | license. The text never says more
    than the code, so a refusal is no oracle."""

    CODES = ("auth", "disabled", "killed", "policy", "license")

    def __init__(self, code: str):
        if code not in self.CODES:
            code = "policy"
        super().__init__(code)
        self.code = code


_shared: dict[Path, tuple[float, bool]] = {}


def _shared_allowed(root: Path) -> bool:
    """license.shared_allowed, reused for LICENSE_TTL (its check reads team.db several times and
    verifies a signature: about 7 ms). A license error denies. Tests that move the license clock
    set LICENSE_TTL = 0."""
    hit = _shared.get(root)
    if hit and time.monotonic() < hit[0]:
        return hit[1]
    try:
        ok = license.shared_allowed(root) is True
    except Exception:  # noqa: BLE001  (fail closed: no shared spaces)
        ok = False
    _shared[root] = (time.monotonic() + LICENSE_TTL, ok)
    return ok


def view_for(root: Path, p: Principal) -> View:
    """The View of `p` now, from one snapshot of team.db (policy_gen, the user, their grants), so
    a change from any process applies on the next call; `View.gen` tells a holder whether its
    View is stale. Denied("auth") for an unknown user, ("disabled") for one not active,
    ("policy") when team.db cannot be read."""
    root = Path(root).resolve()
    try:
        gen, user, grants = Store(root).view_rows(p.user_id)
    except sqlite3.Error as e:
        raise Denied("policy") from e
    if user is None:
        raise Denied("auth")
    if user["status"] != "active":
        raise Denied("disabled")
    rank: dict[str, int] = {}
    for g in grants if _shared_allowed(root) else ():
        rank[g["space_id"]] = max(PERMS.index(g["perm"]), rank.get(g["space_id"], -1))
    if user["role"] == "viewer":
        rank = dict.fromkeys(rank, 0)
    return View(
        user_id=p.user_id,
        role=user["role"],
        personal=root / "users" / p.user_id,
        read=frozenset(rank),
        write=frozenset(s for s, r in rank.items() if r >= 1),
        steward=frozenset(s for s, r in rank.items() if r >= 2),
        gen=gen,
    )


DEFAULT_APP = "default"  # the policy row for every app with no row of its own


def app_of(store: Store, p: Principal) -> str | None:
    """Which app is calling: the OAuth client_id the server recorded when it issued the token's
    sign-in (oauth.py), read from team.db. Not the MCP `clientInfo` name (the app sends that
    itself), and not the token's label (a member picks the label of a token they make); a name
    is never trusted, a client_id is issued by this server, or is the address of the app's own
    metadata document. A token made by hand (CLI, Apps and tokens page) has no app: None, and
    it follows DEFAULT_APP. shortcut: an app can register again for a fresh client_id and so
    leave its own row; set a "default" row to hold every app that has none."""
    return store.token_client(p.token_id)


def tools_off(store: Store, p: Principal) -> tuple[str | None, frozenset[str]]:
    """(the caller's app, the tools turned off for it now): the app's row, else the DEFAULT_APP
    row, else none. Raises sqlite3.Error or ValueError when team.db or a row cannot be read: the
    caller refuses then (fail closed)."""
    app, rules = app_of(store, p), store.app_policy_all()
    row = rules[app] if app in rules else rules.get(DEFAULT_APP, [])
    return app, frozenset(row)


def known_tools() -> frozenset[str]:
    """The tools a team server lists: the core's own tables, the ones `build_server` registers
    (DESCRIPTIONS, plus keepfold_write from FIVE_DESCRIPTIONS). Not keepfold_clip or
    keepfold_browse_search: a team server never adds them."""
    from keepfold.mcp_text import DESCRIPTIONS, FIVE_DESCRIPTIONS

    return frozenset(DESCRIPTIONS) | frozenset(FIVE_DESCRIPTIONS)


def app_tag(app: str | None) -> str:
    """`app` as an audit field: the id itself when short, else a short hash (audit meta keeps no
    long strings)."""
    if app is None:
        return "-"
    return (
        app
        if len(app) <= 64 and app.isprintable() and " " not in app
        else ("sha256:" + hashlib.sha256(app.encode()).hexdigest()[:16])
    )


SHARE_ON, SHARE_MAX = "share_links", "share_max_days"  # settings keys (share.py)
SHARE_DEFAULT_DAYS, SHARE_CAP_DAYS = 7, 30


def share_policy(store: Store) -> tuple[bool, int]:
    """(share links on, the longest a link may live in days). Off by default; read from team.db
    on every call, so an admin's switch applies at once."""
    try:
        days = int(store.get(SHARE_MAX) or SHARE_DEFAULT_DAYS)
    except ValueError:
        days = SHARE_DEFAULT_DAYS
    return store.get(SHARE_ON) == "1", min(max(days, 1), SHARE_CAP_DAYS)


def share_policy_set(store: Store, on: bool, days: int | None = None) -> None:
    """Turn share links on or off and, with `days`, set the longest lifetime (1-30)."""
    if not isinstance(on, bool) or not (
        days is None
        or (isinstance(days, int) and not isinstance(days, bool) and 1 <= days <= SHARE_CAP_DAYS)
    ):
        raise ValueError(f"share links: on is true or false; days are 1-{SHARE_CAP_DAYS}")
    if days is not None:
        store.set(SHARE_MAX, str(days))
    store.set(SHARE_ON, "1" if on else "0")


def can(view: View, perm: str, sid: str) -> bool:
    """May the view's user `perm` (read | write | steward) the shared space `sid`?"""
    return sid in {"read": view.read, "write": view.write, "steward": view.steward}.get(perm, ())
