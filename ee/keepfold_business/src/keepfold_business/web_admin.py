"""The team web pages, admin side: `/api/team/admin/*`, every route
`need="admin"`. It shows names, emails, roles, counts, dates and hashed ids, never page text, and
it is not a vault read (the one reach into a vault, a forget, goes through `cascade`, which does
its own role checks and returns counts).

`policy` reads and sets which tools are off for an AI app (hooks.py enforces it; no page yet).

Each change is audited here (`user.*`, `space.*`, `grant.*`, `policy.set`, `license.install`,
`kill.*` and token records come from `tokens`); `cascade.remove_user` and `cascade.forget` write
their own records. An admin cannot change their own role or status, or remove themselves, so the
team is never left without one.

A new person is invited: they take a seat at their first sign-in. With no sign-in provider
(team.yaml `oidc` empty), adding them also returns a one-time sign-in link (`web_auth.invite_code`),
and "New sign-in link" (`users/link`) gives an invited person another one, or an active person a
reset (lost phone or password: password and TOTP cleared, web sessions ended, AI app tokens kept).
With a provider, the provider signs people in: no link, except a reset for someone who already has
a local password (the bootstrap admin, say), since local sign-in stays on beside OIDC.

The kill switch also ends every web session, the admin's own included."""

from __future__ import annotations

import difflib
import json
import re
import shutil
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from keepfold import fde
from keepfold.vault import Vault
from keepfold_business import (
    audit,
    cascade,
    conn_sync,
    exports,
    license,
    oidc,
    policy,
    queue,
    rootbackup,
    scim,
    spaces,
    tls,
    tokens,
    web_auth,
)
from keepfold_business.store import GROUP_RE, PERMS, ROLES
from keepfold_business.web_member import (
    Refuse,
    arg,
    done,
    endpoint,
    note,
    store,
    text,
    token_row,
)

AUDIT_PAGE = 200
NOT_ACTIVE = frozenset({"auth.fail", "auth.lockout", "oauth.fail", "oauth.reuse"})  # not a use
LINK = "/auth/invite#"


def _user(st, uid: str, *, other_than: str | None = None) -> dict:
    """The live user `uid`; 404 for none or a deleted one, 400 when it is `other_than` (you)."""
    u = st.users_get(uid) if isinstance(uid, str) else None
    if u is None or u["status"] == "deleted":
        raise Refuse(404, "unknown_id")
    if uid == other_than:
        raise Refuse(400, "yourself")
    return u


# ---- people ----------------------------------------------------------------------------------


def _linkable(request, st, u) -> bool:
    """May `u` get a sign-in link: invited or active, and local sign-in is how they get in (no
    provider, or they already have a local password)."""
    if u["status"] not in ("invited", "active"):
        return False
    c = st.creds_get(u["id"])
    return not request.app.state.cfg.oidc or bool(c and c["pw"])


def _users(request, p, view, body):
    st = store(request)
    live: dict[str, int] = {}
    for t in st.tokens_list(live=True):
        live[t["user_id"]] = live.get(t["user_id"], 0) + 1
    return {
        "users": [
            {
                **{k: u[k] for k in ("id", "email", "name", "role", "status", "created_at")},
                "tokens": live.get(u["id"], 0),
                "link": _linkable(request, st, u),
            }
            for u in st.users_list()
            if u["status"] != "deleted"
        ],
        "roles": list(ROLES),
    }


def _user_add(request, p, view, body):
    st = store(request)
    uid = st.users_add(
        text(body, "email", 120),
        str(body.get("name") or "")[:80],
        str(body.get("role") or "member"),
        "invited",
    )
    note(request.app.state.root, "user.create", p.user_id, user=uid, role=body.get("role"))
    if request.app.state.cfg.oidc:
        return {"ok": True, "id": uid}
    return {"ok": True, "id": uid, "link": LINK + web_auth.invite_code(st, uid, by=p.user_id)}


def _user_link(request, p, view, body):
    st = store(request)
    u = _user(st, body.get("id"), other_than=p.user_id)
    if u["status"] not in ("invited", "active"):
        raise Refuse(400, "disabled")
    if not _linkable(request, st, u):
        raise Refuse(400, "uses_provider")
    code = web_auth.invite_code(st, u["id"], by=p.user_id, reset=u["status"] == "active")
    return {"ok": True, "link": LINK + code}


def _user_role(request, p, view, body):
    st = store(request)
    u = _user(st, body.get("id"), other_than=p.user_id)
    role = str(body.get("role"))
    st.users_set(u["id"], role=role)  # ValueError for an unknown role
    note(request.app.state.root, "user.role", p.user_id, user=u["id"], role=role)
    return {"ok": True}


def _user_status(request, p, view, body):
    st, status = store(request), body.get("status")
    if status not in ("active", "disabled"):
        raise ValueError("status")
    u = _user(st, body.get("id"), other_than=p.user_id)
    st.users_set(u["id"], status=status, disabled_by="admin" if status == "disabled" else None)
    note(
        request.app.state.root,
        "user.enable" if status == "active" else "user.disable",
        p.user_id,
        user=u["id"],
    )
    return {"ok": True}


def _user_remove(request, p, view, body):
    """Offboard a disabled user: only when the email typed is theirs."""
    st = store(request)
    u = _user(st, body.get("id"), other_than=p.user_id)
    if text(body, "email", 120).lower() != u["email"]:
        raise Refuse(400, "email_mismatch")
    out = cascade.remove_user(request.app.state.root, st, u["id"], p.user_id)
    return done(out, proposals=out.get("proposals", 0), grants=out.get("grants", 0))


# ---- spaces, grants, retention ---------------------------------------------------------------


def _spaces(request, p, view, body):
    st = store(request)
    names = {u["id"]: u["name"] or u["email"] for u in st.users_list() if u["status"] != "deleted"}
    labels = {**names, **{g["id"]: g["name"] for g in st.groups_list()}}
    grants: dict[str, list] = {}
    for g in st.grants_list():
        grants.setdefault(g["space_id"], []).append(
            {
                "user": g["principal"],
                "who": "Everyone"
                if g["principal"] == "*"
                else labels.get(g["principal"], "Removed person"),
                "perm": g["perm"],
            }
        )
    return {
        "spaces": [
            {
                "id": s["id"],
                "name": s["name"],
                "retention_days": s["retention_days"],
                "grants": grants.get(s["id"], []),
            }
            for s in st.spaces_list()
        ],
        "people": [
            {"id": i, "name": n}
            for i, n in names.items()
            if st.users_get(i)["status"] in ("active", "invited")
        ],
        "perms": list(PERMS),
    }


def _space_add(request, p, view, body):
    sid = text(body, "id", 80)
    root = request.app.state.root
    spaces.create(root, store(request), sid, str(body.get("name") or sid)[:80], by=p.user_id)
    note(root, "space.create", p.user_id, space=sid)
    return {"ok": True}


def _space_row(st, sid) -> dict:
    row = st.spaces_get(sid) if isinstance(sid, str) else None
    if row is None or row["deleted_at"]:
        raise Refuse(404, "unknown_id")
    return row


def _retention(request, p, view, body):
    st, days = store(request), body.get("days")
    sid = _space_row(st, body.get("id"))["id"]
    if days is not None and not (isinstance(days, int) and 1 <= days <= 3650):
        raise ValueError("days")
    st.spaces_set(sid, retention_days=days)
    note(request.app.state.root, "space.update", p.user_id, space=sid, retention_days=days)
    return {"ok": True}


def _hold(request, p, view, body):
    """Set (`hold: true`, with a `reason`) or lift (`hold: false`) the legal hold on a space."""
    on, sid = body.get("hold"), body.get("id")
    if not isinstance(on, bool):
        raise ValueError("hold")
    if isinstance(sid, str) and sid.startswith("u-"):
        raise Refuse(400, "personal_space")
    _space_row(store(request), sid)
    reason = body.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise ValueError("reason")
    done(cascade.set_hold(request.app.state.root, store(request), sid, on, reason, p.user_id))
    return {"ok": True}


def _grant(request, p, view, body):
    st, who = store(request), body.get("user")
    sid, perm = _space_row(st, body.get("space"))["id"], body.get("perm")
    if who != "*" and not (isinstance(who, str) and GROUP_RE.fullmatch(who)):  # a group: grants_add
        _user(st, who)
    st.grants_add(sid, who, perm, p.user_id)  # ValueError for an unknown permission
    note(request.app.state.root, "grant.add", p.user_id, space=sid, user=who, perm=perm)
    return {"ok": True}


def _ungrant(request, p, view, body):
    st, who = store(request), body.get("user")
    sid = _space_row(st, body.get("space"))["id"]
    if not (isinstance(who, str) and st.grants_remove(sid, who)):
        raise Refuse(404, "unknown_id")
    note(request.app.state.root, "grant.remove", p.user_id, space=sid, user=who)
    return {"ok": True}


# ---- groups ----------------------------------------------------------------------------------


def _group(st, gid) -> dict:
    g = st.groups_get(gid) if isinstance(gid, str) and GROUP_RE.fullmatch(gid) else None
    if g is None:
        raise Refuse(404, "unknown_id")
    return g


def _groups(request, p, view, body):
    return {
        "groups": [
            {k: g[k] for k in ("id", "name", "source", "external_id", "members", "member_ids")}
            for g in store(request).groups_list()
        ]
    }


def _group_add(request, p, view, body):
    gid = store(request).groups_add(text(body, "name", 80), p.user_id)
    note(request.app.state.root, "group.create", p.user_id, group=gid)
    return {"ok": True, "id": gid}


def _group_remove(request, p, view, body):
    gid = _group(store(request), body.get("id"))["id"]
    grants, members = store(request).groups_delete(gid) or (0, 0)
    note(
        request.app.state.root, "group.delete", p.user_id, group=gid, grants=grants, members=members
    )
    return {"ok": True, "grants": grants, "members": members}


def _group_member(request, p, view, body):
    """`{"id": group, "user": user id, "action": "add" | "remove"}`."""
    st, action = store(request), body.get("action")
    if action not in ("add", "remove"):
        raise ValueError("action")
    gid, uid = _group(st, body.get("id"))["id"], body.get("user")
    if not isinstance(uid, str):
        raise ValueError("user")
    if action == "add":
        _user(st, uid)  # a live user
    if st.groups_member(gid, uid, p.user_id, action == "add"):
        note(request.app.state.root, f"group.member.{action}", p.user_id, group=gid, user=uid)
    return {"ok": True}


def _group_map(request, p, view, body):
    """`{"id": group, "issuer": a configured provider's issuer, "external_id": the provider's
    group value}`; both null makes the group local again."""
    st, issuer, ext = store(request), body.get("issuer"), body.get("external_id")
    gid = _group(st, body.get("id"))["id"]
    if issuer is not None and (
        issuer not in {o.issuer for o in oidc.providers(request.app.state.cfg)}
        or not isinstance(ext, str)
        or not 0 < len(ext) <= 256
        or not ext.isprintable()
    ):
        raise ValueError("map")
    st.groups_map(gid, issuer, ext if issuer is not None else None)  # ValueError: taken
    note(request.app.state.root, "group.map", p.user_id, group=gid, mapped=issuer is not None)
    return {"ok": True}


# ---- per-app tool policy ---------------------------------------------------------------------

APP_RE = re.compile(r"^[\x21-\x7e]{1,512}$")  # a client_id: printable ASCII, no spaces


def _policy(request, p, view, body):
    rules = store(request).app_policy_all()
    return {
        "default": rules.get(policy.DEFAULT_APP),
        "apps": {a: t for a, t in rules.items() if a != policy.DEFAULT_APP},
    }


def _policy_set(request, p, view, body):
    """`{"app": <client_id> | "default", "tools": [names] | null}`: turn those tools off for that
    app (null removes its row; an empty list exempts the app from "default")."""
    app, tools = body.get("app"), body.get("tools")
    if (
        not isinstance(app, str)
        or not APP_RE.match(app)
        or not (
            tools is None
            or (
                isinstance(tools, list)
                and len(tools) <= 64
                and all(isinstance(t, str) and len(t) <= 64 for t in tools)
            )
        )
    ):
        raise ValueError("policy")
    known = policy.known_tools()
    if unknown := [t for t in tools or () if t not in known]:  # a typo here would do nothing
        near = sorted({m for t in unknown for m in difflib.get_close_matches(t, known, 3)})
        return JSONResponse(
            {
                "error": "unknown_tool",
                "message": "A name is not a Keepfold tool.",
                "did_you_mean": near,
            },
            400,
        )  # server names only: no input echoed
    store(request).app_policy_set(app, tools, p.user_id)
    note(
        request.app.state.root,
        "policy.set",
        p.user_id,
        app=policy.app_tag(app),
        count=None if tools is None else len(set(tools)),
        tools=None if tools is None else ",".join(sorted(set(tools))),
    )
    return {"ok": True}


# ---- tokens and the kill switch --------------------------------------------------------------


def _tokens(request, p, view, body):
    st = store(request)
    names = {u["id"]: u["name"] or u["email"] for u in st.users_list()}
    return {
        "killed": tokens.killed(st),
        "tokens": [
            {**token_row(t), "who": names.get(t["user_id"], "Removed person")}
            for t in st.tokens_list()
        ],
    }


def _token_revoke(request, p, view, body):
    if not tokens.revoke(store(request), token_id=text(body, "id"), by=p.user_id, via="web"):
        raise Refuse(404, "unknown_id")
    return {"ok": True}


def _kill(request, p, view, body):
    st = store(request)
    if body.get("off") is True:
        tokens.kill(st, False, p.user_id, via="web")
        return {"ok": True, "killed": False}
    if body.get("confirm") != "STOP":
        raise Refuse(400, "confirm")
    tokens.kill(st, True, p.user_id, via="web")  # ends the MCP servers at once (on_revoke)
    for u in st.users_list():
        st.sessions_remove(user_id=u["id"])  # every web session, this admin's too
    r = JSONResponse({"ok": True, "killed": True})
    r.delete_cookie(web_auth.COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    return r


# ---- SCIM tokens (scim.py): valid on /scim/v2 only ---------------------------------------------


def _scim_tokens(request, p, view, body):
    return {
        "tokens": [token_row(t) for t in store(request).scim_tokens_list()],
        "url": str(request.base_url).rstrip("/") + scim.BASE,
    }


def _scim_token_new(request, p, view, body):
    days = body.get("days", scim.TTL_DAYS)
    tid, raw = scim.issue(store(request), text(body, "label", 40), days, by=p.user_id, via="web")
    return {"id": tid, "code": raw, "url": str(request.base_url).rstrip("/") + scim.BASE}


def _scim_token_revoke(request, p, view, body):
    if not scim.revoke(store(request), text(body, "id"), by=p.user_id, via="web"):
        raise Refuse(404, "unknown_id")
    return {"ok": True}


# ---- audit -----------------------------------------------------------------------------------


def _filters(request) -> dict:
    keys = {"actor": "actor", "action": "action", "hid": "hid", "since": "from", "until": "to"}
    return {k: v for k, q in keys.items() if (v := arg(request, q, 80))}


def _audit(request, p, view, body):
    try:
        offset = max(0, int(arg(request, "offset") or 0))
    except ValueError:
        offset = 0
    rows = audit.rows(request.app.state.root, _filters(request), offset, AUDIT_PAGE)
    return {
        "rows": [
            {k: r[k] for k in ("ts", "action", "actor", "via", "space", "ids", "result", "meta")}
            for r in rows
        ]
    }


def _audit_verify(request, p, view, body):
    r = audit.verify(request.app.state.root)
    return {"ok": r["ok"], "records": r.get("records"), "broken": r["error"]}


def _audit_export(request, p, view, body):
    root = request.app.state.root
    with tempfile.TemporaryDirectory(dir=Path(root) / "server") as d:
        out = Path(d) / "audit.jsonl"
        audit.export(
            root,
            out,
            str(body.get("from") or "")[:80] or None,
            str(body.get("to") or "")[:80] or None,
            actor=p.user_id,
            via="web",
        )
        data = out.read_bytes()
    return Response(
        data,
        media_type="application/x-ndjson",
        headers={"content-disposition": 'attachment; filename="keepfold-audit.jsonl"'},
    )


# ---- exports, forget, license, settings ------------------------------------------------------


def _exports(request, p, view, body):
    return {
        "exports": [
            {
                "name": z.parent.name,
                "bytes": z.stat().st_size,
                "made": datetime.fromtimestamp(z.stat().st_mtime, UTC).strftime("%Y-%m-%d %H:%M"),
            }
            for z in exports.listing(request.app.state.root)
        ]
    }


def _forget(request, p, view, body):
    ref, reason = text(body, "ref"), body.get("reason")
    if reason not in cascade.FORGET_REASONS:  # a code, never free text: nothing is kept or logged
        raise Refuse(400, "bad_reason")
    out = cascade.forget(request.app.state.root, view, "all", ref, reason)
    done(out)
    return {
        "ok": True,
        "vaults": out["vaults"],
        "removed": out["removed"],
        "left": [x for x in out["left"] if not x.startswith(cascade.QUOTES)],
    }


def _license(request, p, view, body):
    return {**license.state(request.app.state.root)}


def _license_install(request, p, view, body):
    root = request.app.state.root
    try:
        st = license.install(root, text(body, "key", 4000))
    except license.LicenseError:
        raise Refuse(400, "bad_key") from None
    note(root, "license.install", p.user_id, mode=st["mode"])
    return {"ok": True, **st}


def _settings(request, p, view, body):
    root, cfg = request.app.state.root, request.app.state.cfg
    pem = tls.folder(root) / "ca.pem" if cfg.tls == "generated" else Path(cfg.tls_cert)
    disk = fde.status(Path(root))
    fingerprint = tls.fingerprint(pem) if pem.is_file() else None
    return {
        "tls": {"mode": cfg.tls, "fingerprint": fingerprint},
        "disk": {"state": disk.state, "method": disk.method},
        "zero_egress": cfg.zero_egress,
        "oidc": [{"id": o.id, "name": o.name, "issuer": o.issuer} for o in oidc.providers(cfg)],
    }


def _last_backup(root, cfg) -> dict:
    """The newest backup the server knows: a manifest in team.yaml's `backup_dir` (itself or a
    folder in it), else the last `backup.create` record. Numbers and a date, never a path.
    shortcut: reads up to 200 manifests unverified (a status page must stay cheap); `restore`
    verifies. Upgrade when a firm keeps more backups than that in one folder."""
    best = None
    d = Path(cfg.backup_dir) if cfg.backup_dir else None
    if d and d.is_dir():
        try:
            kids = [p for p in sorted(d.iterdir()) if p.is_dir() and not p.is_symlink()][:200]
        except OSError:
            kids = []
        for c in [d, *kids]:
            m = rootbackup.read_manifest(c)
            if (
                m
                and isinstance(m.get("made"), str)
                and isinstance(m.get("bytes"), int)
                and (best is None or m["made"] > best["made"])
            ):
                best = {"made": m["made"][:32], "bytes": m["bytes"], "source": "manifest"}
    if best:
        return best
    last = audit.rows(root, {"action": "backup.create"}, 0, 1)
    if last:
        return {"made": str(last[0]["ts"])[:32], "bytes": None, "source": "audit"}
    return {"made": None, "bytes": None, "source": None}


def status(root, cfg, st) -> dict:
    """Health facts for the Status page: counts, dates and yes/no, never page text or a path."""
    chain = audit.verify(root)
    disk = shutil.disk_usage(root)
    vaults = rootbackup._vaults(Path(root))  # noqa: SLF001
    return {
        "backup": _last_backup(root, cfg),
        "audit": {
            "ok": chain["ok"],
            "records": chain.get("records"),
            "head": chain.get("head"),
            "why": None if chain["ok"] else str(chain["error"]["why"])[:120],
        },
        "disk": {"free": disk.free, "total": disk.total},
        "egress_exceptions": [
            {"connector": c, "host": h}
            for c, h in conn_sync.egress_exceptions(cfg, st.connectors_list())[0]
        ]
        if cfg.zero_egress
        else [],
        "counts": {
            "users": sum(u["status"] != "deleted" for u in st.users_list()),
            "spaces": len(st.spaces_list()),
        },
        # only whether the files are there: nothing here opens or builds an index
        "store": {
            "team_db": "ok",
            "vaults": len(vaults),
            "indexed": sum((v / ".keepfold" / "index.db").is_file() for v in vaults),
        },
    }


def _status(request, p, view, body):
    return status(request.app.state.root, request.app.state.cfg, store(request))


# one audit action -> the usage column it counts under
USAGE_COLUMNS = {
    "mcp.read": "reads",
    "web.read": "reads",
    "mcp.write": "writes",
    "queue.propose": "proposals",
    "queue.approve": "approvals",
}


class _Usage:
    """Counts per user, space and day, built one audit record at a time (`add`)."""

    def __init__(self, st, first: date, days: int):
        self.since = first.isoformat()
        self.users = {
            u["id"]: {"reads": 0, "writes": 0, "proposals": 0, "approvals": 0}
            for u in st.users_list()
            if u["status"] != "deleted"
        }
        self.spaces = {s["id"]: {"writes": 0, "proposals_open": 0} for s in st.spaces_list()}
        self.last: dict[str, str] = {}
        self.signin: dict[str, str] = {}
        self.daily = {(first + timedelta(days=i)).isoformat(): [set(), 0, 0] for i in range(days)}

    def add(self, r: dict) -> None:
        """Count one audit record, if it is inside the window and is a use."""
        ts, who, action = r["ts"], r["actor"], r["action"]
        if ts[:10] < self.since or action in NOT_ACTIVE:
            return
        if who in self.users:
            self.last[who] = max(self.last.get(who, ""), ts)
            if action == "auth.signin" and r["result"] == "ok":
                self.signin[who] = max(self.signin.get(who, ""), ts)
        day = self.daily.get(ts[:10])
        if day is None:
            return
        day[0].add(who)
        column = USAGE_COLUMNS.get(action)
        if column is not None and r["result"] == "ok":
            self._count(who, column, day, r)

    def _count(self, who: str, column: str, day: list, r: dict) -> None:
        if who in self.users:
            self.users[who][column] += 1
        if column in ("reads", "writes"):
            day[1 if column == "reads" else 2] += 1
        if column == "writes" and r["space"] in self.spaces:
            self.spaces[r["space"]]["writes"] += 1


def _usage(request, p, view, body):
    """Counts per user, space and day from one pass over the audit records of the window (older
    month files are not opened, so `last_active` and `last_signin` look back only that far). A
    read record counts as one read: a batched read has no count of its own, each is a record."""
    root, st = request.app.state.root, store(request)
    try:
        days = min(365, max(1, int(arg(request, "days") or 30)))
    except ValueError:
        days = 30
    first = datetime.now(UTC).date() - timedelta(days=days - 1)
    audit.flush(root)
    segs = [g for g in audit._segments(root) if g.stem >= first.isoformat()[:7]]
    usage = _Usage(st, first, days)
    for _seg, _n, raw in audit._iter(root, segs):
        try:
            r = json.loads(raw)
        except ValueError:
            continue
        usage.add(r)
    members: dict[str, int] = {}
    for g in st.grants_list():
        members[g["space_id"]] = members.get(g["space_id"], 0) + 1
    for sid, row in usage.spaces.items():  # a count of queued files: no proposal is opened
        path = spaces.space_root(root, sid)  # (so no SYSTEM)
        row["proposals_open"] = len(queue._files(Vault(path))) if path.is_dir() else 0
    return _usage_answer(st, usage, members, license.state(root))


def _usage_answer(st, usage: _Usage, members: dict[str, int], lic: dict) -> dict:
    return {
        "seats": {"licensed": lic["seats"], "used": lic["used"], "mode": lic["mode"]},
        "users": [
            {
                "id": u["id"],
                "name": u["name"],
                "email": u["email"],
                "role": u["role"],
                "status": u["status"],
                "last_signin": usage.signin.get(u["id"]),
                "last_active": usage.last.get(u["id"]),
                **usage.users[u["id"]],
            }
            for u in st.users_list()
            if u["id"] in usage.users
        ],
        "spaces": [
            {
                "id": s["id"],
                "name": s["name"],
                "members": members.get(s["id"], 0),
                **usage.spaces[s["id"]],
            }
            for s in st.spaces_list()
        ],
        "daily": [
            {
                "day": d,
                "active_users": len(v[0] & usage.users.keys()),
                "reads": v[1],
                "writes": v[2],
            }
            for d, v in usage.daily.items()
        ],
    }


def routes() -> list:
    """The admin routes (`/api/team/admin/*`), each needing the admin role."""
    g, po = ["GET"], ["POST"]
    table = [
        ("users", g, _users),
        ("users", po, _user_add),
        ("users/role", po, _user_role),
        ("users/status", po, _user_status),
        ("users/remove", po, _user_remove),
        ("users/link", po, _user_link),
        ("spaces", g, _spaces),
        ("spaces", po, _space_add),
        ("spaces/retention", po, _retention),
        ("spaces/hold", po, _hold),
        ("groups", g, _groups),
        ("groups", po, _group_add),
        ("groups/remove", po, _group_remove),
        ("groups/members", po, _group_member),
        ("groups/map", po, _group_map),
        ("grants", po, _grant),
        ("grants/remove", po, _ungrant),
        ("policy", g, _policy),
        ("policy", po, _policy_set),
        ("tokens", g, _tokens),
        ("tokens/revoke", po, _token_revoke),
        ("scim/tokens", g, _scim_tokens),
        ("scim/tokens/new", po, _scim_token_new),
        ("scim/tokens/revoke", po, _scim_token_revoke),
        ("kill", po, _kill),
        ("audit", g, _audit),
        ("audit/verify", g, _audit_verify),
        ("audit/export", po, _audit_export),
        ("exports", g, _exports),
        ("forget", po, _forget),
        ("license", g, _license),
        ("license", po, _license_install),
        ("settings", g, _settings),
        ("status", g, _status),
        ("usage", g, _usage),
    ]
    return [
        Route(f"/api/team/admin/{path}", endpoint(work, "admin"), methods=m)
        for path, m, work in table
    ]


def team_parts(root, cfg) -> tuple[list, list]:
    """The routes and jobs this module adds to the team server: (routes, jobs); no jobs."""
    return routes(), []
