"""Connector identity mapping: who a Keepfold user is upstream.

A connector item is readable by upstream principals (`*`, `c:<cid>:u|g|d:<id>`). This module
turns a Keepfold user into the set of those principals they hold, from `conn_ids` rows (team.db),
and keeps the rows. Sources, strongest first: `admin`, `idp`, `email`; a weaker one never replaces
a stronger one (the store enforces it). Missing grants nobody; ambiguous writes nothing and is
audited as `ambiguous`; an upstream id maps to one user, a user may hold several ids.

- `ext` is the upstream immutable id, never a login. An admin may name a login instead; that is
  kept as a pending row `login:<name>` and swapped for the numeric id at the next identities pass
  (`apply_identities`), because the request path never calls upstream. A pending row grants nothing.
- Audit records (`connector.map`) hold ids only: connector, user id, source, change. Never a login.
- No member route: a member typing a login would claim someone else's access."""

from __future__ import annotations

import argparse
import re

from starlette.routing import Route

from keepfold_business import conn
from keepfold_business.store import CONN_HOW, USER_RE, Store
from keepfold_business.tokens import ROOT, cli_store
from keepfold_business.web_member import Refuse, arg, endpoint

LOGIN_RE = re.compile(r"[a-z0-9][a-z0-9._@\-]{0,99}")
PENDING = "login:"  # the ext prefix of an admin mapping by login, not yet resolved
GOOGLE = "https://accounts.google.com"  # its OIDC `sub` is the Directory user id
VALUE_MAX = 320


def _rank(how: str) -> int:
    return CONN_HOW.index(how)


def _note(
    root,
    actor: str,
    via: str,
    cid: str,
    *,
    change: str,
    how: str,
    user: str | None = None,
    ext: str | None = None,
) -> None:
    """One `connector.map` record. `ext` only when it is an upstream id (never a pending login)."""
    meta = {"connector": cid, "change": change, "how": how}
    if user:
        meta["user"] = user
    if ext and not ext.startswith(PENDING):
        meta["ext"] = ext
    conn._note(root, "connector.map", actor, via, **meta)


# ---- the caller's principals ----------------------------------------------------------------


def caller_principals(st: Store, cid: str, user_id: str) -> frozenset[str]:
    """Principals the user holds for connector `cid`: `*`, `c:<cid>:u:<ext>` for each mapping,
    `c:<cid>:d:<domain>` of their email when they have at least one mapping (upstream knows them),
    and for a Google connector the `u:` of a bound Google sign-in. Empty (fail closed) for an
    unknown or disabled connector or a user who is not active. Upstream groups are not here: the
    store joins `ext_members` onto these in SQL."""
    c = st.connectors_get(cid)
    u = st.users_get(user_id)
    if c is None or not c["enabled"] or u is None or u["status"] != "active":
        return frozenset()
    exts = {r["ext"] for r in st.conn_ids_list(cid=cid, user_id=user_id)}
    if c["kind"] in ("google", "gdrive", "gmail", "gmeet"):  # `sub` == Directory id is undocumented
        exts |= {i["subject"] for i in st.principal_rows(user_id)[1] if i["issuer"] == GOOGLE}
    exts = {e for e in exts if conn.EXT_RE.fullmatch(e)}  # a pending `login:` row grants nothing
    out = {"*", *(conn.principal(cid, "u", e) for e in exts)}
    domain = u["email"].rpartition("@")[2]
    if exts and conn.PRINCIPAL_RE.fullmatch(f"c:{cid}:d:{domain}"):
        out.add(conn.principal(cid, "d", domain))
    return frozenset(out)


# ---- the identities pass (the idp and email sources, resolving admin logins) ---------------------


def team_domains(cfg) -> frozenset[str]:
    """L4: the email domains the team's identity providers list (`domains` of every OIDC and SAML
    entry in team.yaml). None listed: empty, so an unverified upstream email grants nobody."""
    out = set()
    for e in (*cfg.oidc, *cfg.saml):
        d = e.get("domains") if isinstance(e, dict) else None
        if isinstance(d, (list, tuple)):
            out |= {x.strip().lower() for x in d if isinstance(x, str) and x.strip()}
    return frozenset(out)


def apply_identities(
    root,
    st: Store,
    cid: str,
    entries,
    *,
    actor: str = "system",
    via: str = "job",
    email_domains: frozenset[str] | None = None,
) -> dict[str, int]:
    """Apply a connector's `identities()` answer: `(ext, how, value)` with `how` in `idp` or
    `email` (value: an email matched to exactly one active user) or `login` (value: the login
    that `ext` now has, which settles a pending admin mapping). Returns counts. Nothing is written
    for a weaker source over a stronger one, nor for an ambiguous or unknown id. `email_domains`
    (L4, a kind whose upstream does not vouch for an email): an `email` entry counts only when its
    domain is in this set (empty: none does); None: no check."""
    mapper = _Mapper(root, st, cid, actor, via)
    if st.connectors_get(cid) is None:
        return mapper.n
    logins, cand = _collect_entries(st, entries, email_domains)
    mapper.load_rows()
    mapper.resolve_pending(logins)
    mapper.apply_candidates(cand)
    return mapper.n


def _valid_entry(ext, how, value) -> bool:
    """An identities entry of the right types, with an ext that fits and a value of sane length."""
    return bool(
        isinstance(ext, str)
        and isinstance(how, str)
        and isinstance(value, str)
        and conn.EXT_RE.fullmatch(ext)
        and len(value) <= VALUE_MAX
    )


def _collect_entries(st: Store, entries, email_domains: frozenset[str] | None):
    """Sort the entries into `logins` (login -> the exts that claim it) and `cand` (ext -> how ->
    the active user ids its email matches)."""
    logins: dict[str, set[str]] = {}
    cand: dict[str, dict[str, set[str]]] = {}
    for ext, how, value in entries:
        if not _valid_entry(ext, how, value):
            continue
        value = value.strip().lower()
        if how == "login":
            logins.setdefault(value, set()).add(ext)
        elif how in ("idp", "email") and "@" in value:
            if how == "email" and _outside_team(value, email_domains):
                continue  # not a team domain: this email is only the upstream's word
            u = st.users_by_email(value)
            ids = cand.setdefault(ext, {}).setdefault(how, set())
            if u and u["status"] == "active":
                ids.add(u["id"])
    return logins, cand


def _outside_team(email: str, email_domains: frozenset[str] | None) -> bool:
    """L4: is the email's domain missing from a team-domain list that is in force?"""
    return email_domains is not None and email.rpartition("@")[2] not in email_domains


class _Mapper:
    """One identities pass over one connector: its rows, its counts and its audit context."""

    def __init__(self, root, st: Store, cid: str, actor: str, via: str):
        self.root, self.st, self.cid, self.actor, self.via = root, st, cid, actor, via
        self.n = {"added": 0, "changed": 0, "ambiguous": 0}
        self.rows: dict[str, dict] = {}

    def load_rows(self) -> None:
        """Read the connector's mappings (after the entries, which may call the upstream)."""
        self.rows = {r["ext"]: r for r in self.st.conn_ids_list(cid=self.cid)}

    def note(self, change: str, how: str, user: str | None = None, ext: str | None = None) -> None:
        _note(self.root, self.actor, self.via, self.cid, change=change, how=how, user=user, ext=ext)

    def resolve_pending(self, logins: dict[str, set[str]]) -> None:
        """Swap each pending admin `login:` row for the id that now has that login."""
        for r in [r for r in self.rows.values() if r["ext"].startswith(PENDING)]:
            exts = logins.get(r["ext"][len(PENDING) :], set())
            if len(exts) == 1:  # not found yet, or two ids claim the login: stay pending
                self._resolve(r, *exts)

    def _resolve(self, pending: dict, ext: str) -> None:
        st, cid = self.st, self.cid
        held = self.rows.get(ext)
        if held and held["how"] == "admin" and held["user_id"] != pending["user_id"]:
            st.conn_ids_remove(cid, pending["ext"])  # two admin choices for one id: admin resolves
            self.note("ambiguous", "admin", pending["user_id"])
            self.n["ambiguous"] += 1
            return
        if not (held and held["how"] == "admin"):
            st.conn_ids_set(cid, ext, pending["user_id"], "admin", pending["set_by"])
        st.conn_ids_remove(cid, pending["ext"])
        self.rows[ext] = {"ext": ext, "user_id": pending["user_id"], "how": "admin"}
        self.note("resolve", "admin", pending["user_id"], ext)
        self.n["changed"] += 1

    def apply_candidates(self, cand: dict[str, dict[str, set[str]]]) -> None:
        """Map each ext whose email matched exactly one active user, by its strongest source."""
        for ext, by_how in sorted(cand.items()):
            how = min((h for h, ids in by_how.items() if ids), key=_rank, default=None)
            if how is None:
                continue  # nobody matched: grants nobody
            ids = by_how[how]
            if len(ids) > 1:
                self.note("ambiguous", how, ext=ext)
                self.n["ambiguous"] += 1
                continue
            self._map_one(ext, how, *ids)

    def _map_one(self, ext: str, how: str, uid: str) -> None:
        held = self.rows.get(ext)
        if held and (
            _rank(held["how"]) < _rank(how) or (held["how"] == how and held["user_id"] == uid)
        ):
            return  # a stronger source, or already so: no write, no gen bump
        if self.st.conn_ids_set(self.cid, ext, uid, how, self.actor):
            self.note("changed" if held else "added", how, uid, ext)
            self.n["changed" if held else "added"] += 1


# ---- admin operations (shared by the web routes and the CLI) -------------------------------------


def _key(ext, login) -> str:
    """The `conn_ids.ext` an admin means: an upstream id, or a pending `login:<name>`."""
    if (ext is None) == (login is None):
        raise ValueError("give an ext or a login")
    if ext is not None:
        if not isinstance(ext, str) or not conn.EXT_RE.fullmatch(ext):
            raise ValueError("ext")
        return ext
    if not isinstance(login, str) or not LOGIN_RE.fullmatch(login := login.strip().lower()):
        raise ValueError("login")
    return PENDING + login


def _user(st: Store, who) -> str:
    u = None
    if isinstance(who, str):
        u = st.users_get(who) if USER_RE.fullmatch(who) else st.users_by_email(who)
    if u is None or u["status"] == "deleted":
        raise ValueError("no such user")
    return u["id"]


def admin_map(root, st: Store, actor: str, via: str, cid, user, *, ext=None, login=None) -> None:
    """Map an upstream id (or login) to a user as `admin`: it replaces any other source."""
    c = conn._live(st, cid)
    key, uid = _key(ext, login), _user(st, user)
    held = next((r for r in st.conn_ids_list(cid=c["id"]) if r["ext"] == key), None)
    if held and held["user_id"] == uid and held["how"] == "admin":
        return
    st.conn_ids_set(c["id"], key, uid, "admin", actor)
    _note(
        root,
        actor,
        via,
        c["id"],
        change="changed" if held else "added",
        how="admin",
        user=uid,
        ext=key,
    )


def admin_unmap(root, st: Store, actor: str, via: str, cid, *, ext=None, login=None) -> bool:
    """Remove an admin mapping of an upstream id (or login); False when there was none."""
    c, key = conn._live(st, cid), _key(ext, login)
    held = next((r for r in st.conn_ids_list(cid=c["id"]) if r["ext"] == key), None)
    if held is None or not st.conn_ids_remove(c["id"], key):
        return False
    _note(
        root, actor, via, c["id"], change="removed", how=held["how"], user=held["user_id"], ext=key
    )
    return True


# ---- admin routes --------------------------------------------------------------------------------


def _list(request, p, view, body):
    c = conn._live(conn.store(request), arg(request, "id", 40))
    return {
        "mappings": [
            {
                "ext": r["ext"],
                "user_id": r["user_id"],
                "how": r["how"],
                "set_by": r["set_by"],
                "set_at": r["set_at"],
                "pending": r["ext"].startswith(PENDING),
            }
            for r in conn.store(request).conn_ids_list(cid=c["id"])
        ]
    }


def _map(request, p, view, body):
    """`{"id", "user", "ext" | "login"}`: `user` is a user id or an email."""
    admin_map(
        request.app.state.root,
        conn.store(request),
        p.user_id,
        "web",
        body.get("id"),
        body.get("user"),
        ext=body.get("ext"),
        login=body.get("login"),
    )
    return {"ok": True}


def _unmap(request, p, view, body):
    if not admin_unmap(
        request.app.state.root,
        conn.store(request),
        p.user_id,
        "web",
        body.get("id"),
        ext=body.get("ext"),
        login=body.get("login"),
    ):
        raise Refuse(404, "unknown_id")
    return {"ok": True}


def routes() -> list:
    """The admin routes under `/api/team/admin/connectors/map`."""
    table = [
        ("connectors/map", ["GET"], _list),
        ("connectors/map", ["POST"], _map),
        ("connectors/map/remove", ["POST"], _unmap),
    ]
    return [
        Route(f"/api/team/admin/{path}", endpoint(work, "admin"), methods=m)
        for path, m, work in table
    ]


# ---- command line (`keepfold business connector map ...`, dispatched from conn.cli_connector) ----


def cli_map(args: list[str]) -> int:
    """`keepfold business connector map ...`: the exit code."""
    ap = argparse.ArgumentParser(
        parents=[ROOT],
        prog="keepfold business connector map",
        description="Map an upstream account to a Keepfold user.",
    )
    ap.add_argument("id", help="The connector id.")
    ap.add_argument("--list", action="store_true", help="List this connector's mappings.")
    ap.add_argument("--ext", help="The upstream account id (not a login).")
    ap.add_argument("--login", help="The upstream login; resolved to its id at the next sync.")
    ap.add_argument("--user", help="A Keepfold user id or email.")
    ap.add_argument("--remove", action="store_true", help="Remove the mapping.")
    a = ap.parse_args(args)
    if (st := cli_store(getattr(a, "root", None))) is None:
        return 2
    try:
        if a.list:
            conn._live(st, a.id)
            for r in st.conn_ids_list(cid=a.id):
                print(
                    f"{r['ext']}  {r['user_id']}  {r['how']}"
                    f"{'  pending' if r['ext'].startswith(PENDING) else ''}"
                )
            return 0
        if a.remove:
            if not admin_unmap(st.root, st, "cli", "cli", a.id, ext=a.ext, login=a.login):
                print("No such mapping.")
                return 1
        elif a.user is None:
            raise ValueError("give --user")
        else:
            admin_map(st.root, st, "cli", "cli", a.id, a.user, ext=a.ext, login=a.login)
    except Refuse:
        print(f"No connector {a.id!r}.")
        return 1
    except ValueError as e:
        print(f"Not done: {e}.")
        return 1
    print("Done: map.")
    return 0
