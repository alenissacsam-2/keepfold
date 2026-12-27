"""Share links: a member shares one page of a shared space with someone who has no account.

Off by default; an admin turns it on in the team policy (`policy.share_policy`) with the longest a
link may live (default 7 days, at most 30). A link is `/s/<token>`: `secrets.token_urlsafe(32)`,
shown once, kept as a SHA-256 in `shares` (store.py). Opening it needs no sign-in, so the open
re-checks everything, every time, and every failure is the one plain 404 an unknown token gets (no
oracle): the policy is off, the link expired or was revoked, the creator's CURRENT View (read fresh
from team.db) no longer reads that space, the creator is disabled or deleted, the space or the page
is gone. Nothing is swept: a forget, a removed creator or the switch going off just makes the check
fail.

The open does not use `access.SYSTEM`. It reads as the creator's own View narrowed to the one
space the link names, nothing writable and no personal space, through `federate.read` of the one
page id the link holds, so the core's read gate still applies and a link can show no other page.
The page is shown the way the member read view shows it (the `<untrusted_note>` wrapper off,
HTML-escaped, and here also with links, images, URLs and tags stripped), on its own tiny page.

Audit: `share.create`, `share.revoke`, `share.open` (batched like `web.read`). The record names the
link id, never the token, a title or page text; an open is recorded as the creator, via `share`."""

from __future__ import annotations

import hashlib
import hmac
import html
import re
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, PlainTextResponse, Response
from starlette.routing import Route
from ulid import ULID

from keepfold import seams
from keepfold.render import plain as render_plain
from keepfold.vault import VaultError
from keepfold_business import audit, federate, policy, spaces, web_auth
from keepfold_business import store as storemod
from keepfold_business.policy import Caller, Denied, Principal, View
from keepfold_business.server import Job
from keepfold_business.store import Store
from keepfold_business.web_member import Refuse, endpoint, indexes, plain, text

TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")  # token_urlsafe(32)
KEEP_DAYS = 30  # a dead link's row stays this long (the creator's list shows it), then it is pruned
LINE_MAX = 20_000
NO_STORE = {"cache-control": "no-store", "referrer-policy": "no-referrer"}  # the server's CSP joins


def _h(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _stamp(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _note(root, action: str, actor: str, via: str, row: dict | None = None, **meta) -> None:
    """One audit record naming the link by id. A space id the chain does not take (dots) goes in
    `meta`. Never the token, a title or page text."""
    space, ids = None, ()
    if row:
        space, ids = row["space"], [row["page"]]
        if not audit._SPACE.fullmatch(space):
            meta["space"], space, ids = space, None, ()
        meta["link"] = row["id"]
    audit.record(root, action, actor=actor, via=via, space=space, ids=ids, meta=meta or None)


def state(row: dict) -> str:
    """ "revoked", "expired" or "live" for a link row."""
    if row["revoked_at"]:
        return "revoked"
    return "expired" if row["expires"] <= storemod.now() else "live"


# ---- create, list, revoke (a signed-in member) ---------------------------------------------------


def _create(request, p, view, body):
    st, root = Store(request.app.state.root), request.app.state.root
    on, longest = policy.share_policy(st)
    if not on:
        raise Refuse(403, "forbidden")
    ref = text(body, "ref")
    found = spaces.parse_ref(ref)  # a bare id is a personal page: never shared
    if ref.startswith("@conn/"):  # a connector item: a link would open it outside its ACL
        raise Refuse(404, "unknown_id")
    if found is None or found[0] not in view.read:
        raise Refuse(404, "unknown_id")
    days = body.get("days", longest)
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= longest:
        raise Refuse(400)
    try:
        out = federate.read(view, indexes(root), ref)  # the creator must read it now
    except VaultError:
        raise Refuse(404, "unknown_id") from None
    sid, pid = found
    raw, link_id = secrets.token_urlsafe(32), f"sl-{str(ULID()).lower()}"
    expires = _stamp(datetime.now(UTC) + timedelta(days=days))
    st.shares_add(link_id, _h(raw), sid, pid, p.user_id, expires)
    _note(
        root,
        "share.create",
        p.user_id,
        "web",
        {"id": link_id, "space": sid, "page": pid},
        days=days,
    )
    return {
        "id": link_id,
        "token": raw,
        "path": f"/s/{raw}",
        "expires_at": expires,
        "title": out["title"],
    }


def _list(request, p, view, body):
    st = Store(request.app.state.root)
    return {
        "links": [
            {**{k: r[k] for k in ("id", "space", "page", "created", "expires")}, "state": state(r)}
            for r in st.shares_list(p.user_id)
        ]
    }


def _revoke(request, p, view, body):
    st, root = Store(request.app.state.root), request.app.state.root
    row = st.shares_get(text(body, "id"))
    if row is None or not (
        row["creator"] == p.user_id or view.role == "admin" or row["space"] in view.steward
    ):
        raise Refuse(404, "unknown_id")  # unknown and not yours read the same
    if st.shares_revoke(row["id"], p.user_id):
        _note(root, "share.revoke", p.user_id, "web", row)
    return {"ok": True}


# ---- the admin switch ------------------------------------------------------------------------


def _policy(request, p, view, body):
    on, days = policy.share_policy(Store(request.app.state.root))
    return {"on": on, "max_days": days}


def _policy_set(request, p, view, body):
    st = Store(request.app.state.root)
    on, days = body.get("on"), body.get("max_days")
    policy.share_policy_set(st, on, days)  # a ValueError is a 400
    _note(
        request.app.state.root,
        "policy.set",
        p.user_id,
        "web",
        share="on" if on else "off",
        days=policy.share_policy(st)[1],
    )
    return {"ok": True}


# ---- open (no sign-in) -----------------------------------------------------------------------


def _gone() -> Response:
    return PlainTextResponse("Not found.", 404, NO_STORE)


def _narrow(root, cur: View, sid: str) -> Caller:
    """The creator, reading the one space `sid` and nothing else."""
    root = Path(root)
    return Caller(
        Principal(cur.user_id, "web", None, "share"),
        View(
            user_id=cur.user_id,
            role=cur.role,
            personal=root / "users" / "share-link",
            read=frozenset({sid}),
            write=frozenset(),
            steward=frozenset(),
            gen=cur.gen,
        ),
    )


def _live_link(st: Store, token: str) -> dict | None:
    """The row of the link `token` names while it is live; None for anything else."""
    if not TOKEN_RE.fullmatch(token):
        return None
    row = st.shares_by_hash(_h(token))
    if row is None or not hmac.compare_digest(row["hash"], _h(token)) or state(row) != "live":
        return None
    return row


def _creator_view(root, st: Store, row: dict) -> View | None:
    """The creator's current View when the policy is on and it still reads the link's space."""
    if not policy.share_policy(st)[0]:
        return None
    try:
        cur = policy.view_for(root, Principal(row["creator"], "web", None, "share"))
    except Denied:
        return None
    return cur if row["space"] in cur.read else None


def _read_linked_page(root, caller: Caller, row: dict) -> dict | None:
    """The one page the link holds, read as `caller` through the core's gate; None if it is gone."""
    try:
        with seams.acting_as(caller):
            return federate.read(caller.view, indexes(root), f"@{row['space']}/{row['page']}")
    except VaultError, ValueError:
        return None


def _page_html(out: dict) -> HTMLResponse:
    """The page as a tiny HTML document: text only, every line escaped."""
    lines = [render_plain(ln, LINE_MAX) for ln in plain(out["text"]).splitlines()]
    body = "".join(f"<p>{html.escape(ln)}</p>" for ln in lines if ln)
    title = html.escape(render_plain(out["title"], 200))
    return HTMLResponse(
        f'<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer">'
        f"<title>{title}</title><h1>{title}</h1>{body}",
        headers=NO_STORE,
    )


def _open_page(root, token: str) -> Response:
    st = Store(root)
    row = _live_link(st, token)
    cur = _creator_view(root, st, row) if row else None
    if cur is None:
        return _gone()
    caller = _narrow(root, cur, row["space"])
    out = _read_linked_page(root, caller, row)
    if out is None:
        return _gone()
    _note(root, "share.open", row["creator"], "share", row)
    return _page_html(out)


async def _open(request: Request) -> Response:
    # its own key per address: opens never use up the sign-in budget, nor sign-ins the opens'
    if not web_auth.limiter.allow("share:" + (web_auth._ip(request) or "-")):
        return PlainTextResponse("Too many attempts. Wait a few minutes.", 429)
    return await run_in_threadpool(_open_page, request.app.state.root, request.path_params["token"])


def routes() -> list:
    """The open page (no sign-in) and the member and admin endpoints."""
    g, post = ["GET"], ["POST"]
    return [
        Route("/s/{token}", _open, methods=g),
        Route("/api/team/share", endpoint(_list), methods=g),
        Route("/api/team/share", endpoint(_create), methods=post),
        Route("/api/team/share/revoke", endpoint(_revoke), methods=post),
        Route("/api/team/admin/share", endpoint(_policy, "admin"), methods=g),
        Route("/api/team/admin/share", endpoint(_policy_set, "admin"), methods=post),
    ]


def prune(root) -> int:
    """Delete links that have been dead for KEEP_DAYS; how many."""
    return Store(root).shares_prune(_stamp(datetime.now(UTC) - timedelta(days=KEEP_DAYS)))


def team_parts(root, cfg) -> tuple[list, list]:
    """The routes and the job that prunes long-dead links."""
    return routes(), [Job("share.prune", lambda: prune(root), every=3600)]
