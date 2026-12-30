"""The team web pages, member side: the page shell and the `/api/team/*` routes a
signed-in member uses. `web_admin.py` adds the admin routes on the same helpers.

Every handler goes through `endpoint`: `web_auth.require(request, need)` first (session, CSRF,
role), then the JSON body, then the work in a worker thread **as the caller** (`seams.acting_as`
with the caller's View), so the core read gate applies to every vault read; nothing here filters
pages itself. Answers are JSON. A refusal is a short fixed string with a fixed code: it never
repeats the caller's input or any page text, and a page that is missing and one the caller may not
see read the same (404).

Pages: `/team/` (the shell) and `/team/team.js`, `admin.js`, `team.css` need a signed-in session
(an anonymous `/team/` is a 401 whose tiny page sends the browser to the login). `/auth/app.css`
(the core app's stylesheet, read from the installed `keepfold` package) and `/auth/team.css` are
public, so the login page is styled too."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import Route

from keepfold import receipts, seams
from keepfold.render import plain as render_plain
from keepfold.vault import Vault, VaultError
from keepfold_business import audit, exports, federate, license, queue, spaces, tokens, web_auth
from keepfold_business.policy import Caller, Denied
from keepfold_business.store import Store

TEAM = web_auth.ASSETS / "team"
APP_CSS = web_auth.ASSETS / "app.css"  # was the core app's; the Business pages keep their own copy
SIGN_IN = (
    '<!doctype html><meta charset="utf-8"><title>Keepfold</title>'
    '<meta http-equiv="refresh" content="0;url=/login"><p><a href="/login">Sign in</a></p>'
)
MESSAGES = {
    400: "Check what you entered and try again.",
    403: "Forbidden.",
    404: "Not found.",
    "license": "The license does not allow that.",
    "yourself": "You cannot do that to your own account.",
    "email_mismatch": "That is not this person's email.",
    "confirm": "Type STOP to confirm.",
    "bad_key": "That key was not accepted.",
    "disabled": "Turn this person on first.",
    "uses_provider": "This person signs in with your sign-in provider.",
}
CODE = re.compile(r"^[a-z_]{1,32}$")
SNIPPET = 240
LINE_MAX = 20_000  # a connector item's line (share.py's bound)
RECEIPT_DAYS = 30


class Refuse(Exception):
    """Stop with a fixed answer: an HTTP status and a short code (never the caller's input)."""

    def __init__(self, status: int, code: str = "bad_request"):
        super().__init__(code)
        self.status, self.code = status, code


def fail(status: int, code: str = "bad_request") -> JSONResponse:
    """A JSON refusal with the fixed message of its code, never the caller's input."""
    return JSONResponse(
        {"error": code, "message": MESSAGES.get(code, MESSAGES.get(status, "No."))}, status
    )


def endpoint(work, need="signed_in"):
    """A route handler: `require` (`need` is a string, or a function of the request), the JSON body
    of a POST, then `work(request, principal, view, body)` in a thread as the caller. `work`
    returns a dict (the JSON answer) or a Response."""

    async def handler(request: Request) -> Response:
        p, view = web_auth.require(request, need(request) if callable(need) else need)
        body = await web_auth._json(request) if request.method == "POST" else {}

        def job():
            with seams.acting_as(Caller(p, view)):
                return work(request, p, view, body)

        try:
            out = await run_in_threadpool(job)
        except Refuse as e:
            return fail(e.status, e.code)
        except Denied as d:
            return fail(403, d.code if d.code == "license" else "forbidden")
        except VaultError as e:
            return fail(404, "unknown_id") if e.code == "unknown_id" else fail(400, "bad_request")
        except ValueError, TypeError, KeyError:
            return fail(400)
        return out if isinstance(out, Response) else JSONResponse(out)

    return handler


def done(out: dict, **keep) -> dict:
    """A core or queue answer: its error becomes a fixed refusal, else `{"ok": True, **keep}`."""
    if "error" in out:
        code = out["error"] if isinstance(out["error"], str) and CODE.match(out["error"]) else ""
        raise Refuse(404 if code == "unknown_id" else 400, code or "bad_request")
    return {"ok": True, **keep}


def store(request: Request) -> Store:
    """The team Store of the request's root."""
    return Store(request.app.state.root)


def arg(request: Request, name: str, n: int = 200) -> str:
    """A query parameter as text, cut at `n` characters ("" when absent)."""
    return str(request.query_params.get(name, ""))[:n]


def text(body: dict, key: str, n: int = 200) -> str:
    """A required string of the body, trimmed; ValueError (a 400) when it is missing or long."""
    v = body.get(key)
    if not isinstance(v, str) or not v.strip() or len(v) > n:
        raise ValueError(key)
    return v.strip()


def note(root, action: str, uid: str, space: str | None = None, ids=(), **meta) -> None:
    """One audit record for a web action. A space id the audit chain does not take (it forbids
    dots) goes in `meta` instead, without hashed ids."""
    if space is not None and not audit._SPACE.fullmatch(space):
        meta["space"], space, ids = space, None, ()
    audit.record(root, action, actor=uid, via="web", space=space, ids=ids, meta=meta or None)


def who(st: Store, stamp: str) -> str:
    """`<user-id>/<label>` as `<name> / <label>`."""
    uid, _, label = stamp.partition("/")
    u = st.users_get(uid)
    return f"{(u['name'] or u['email']) if u else uid} / {label}" if label else uid


_indexes: dict[Path, spaces.Indexes] = {}


def indexes(root) -> spaces.Indexes:
    """The page indexes of a team root: one set per root in this process."""
    root = Path(root).resolve()
    return _indexes.setdefault(root, spaces.Indexes(root))


# ---- who am I, my spaces ------------------------------------------------------------------------


def license_line(root) -> dict:
    """The license summary the member pages show: mode, firm, seats, used, days left, end date."""
    s = license.state(root)
    until = None
    if s["mode"] in ("licensed", "grace", "evaluation"):
        until = (datetime.now(UTC).date() + timedelta(days=s["days_left"])).isoformat()
    return {k: s[k] for k in ("mode", "firm", "seats", "used", "days_left")} | {"until": until}


def _me(request, p, view, body):
    u = store(request).users_get(p.user_id)
    return {
        "id": p.user_id,
        "name": u["name"],
        "email": u["email"],
        "role": view.role,
        "license": license_line(request.app.state.root),
    }


def _spaces(request, p, view, body):
    st, out = store(request), []
    for sid in sorted(view.read):
        row = st.spaces_get(sid)
        perm = "steward" if sid in view.steward else "write" if sid in view.write else "read"
        out.append({"id": sid, "name": row["name"] if row else sid, "perm": perm})
    return {"spaces": out}


# ---- search and read -------------------------------------------------------------------------


def plain(wrapped: str) -> str:
    """The text inside the `<untrusted_note>` wrapper `federate` puts on it for AI apps."""
    lines = wrapped.splitlines()
    if lines and lines[0].startswith("<untrusted_note"):
        lines = lines[1:]
    if lines and lines[-1].startswith("</untrusted_note"):
        lines = lines[:-1]
    return "\n".join(lines)


def _hit(h: dict) -> dict:
    head, *rest = plain(h["text"]).splitlines() or [""]
    title = head.split("]] ", 1)[1] if head.startswith("- [[") and "]] " in head else head
    # a connector hit also shows where it came from: `origin` (member or external) and the
    # upstream `url`, a citation shown as text and never a link; its title is already plain
    extra = {"origin": h["origin"], "url": h["url"]} if "url" in h else {}
    return {
        "id": h["id"],
        "space": h["space"],
        "kind": h["kind"],
        "title": render_plain(h.get("title") or title, 200),
        "snippet": " ".join(" ".join(rest).split())[:SNIPPET],
        **extra,
    }


def _search(request, p, view, body):
    root, q = request.app.state.root, arg(request, "q")
    hits = federate.find(view, indexes(root), q, limit=20) if q.strip() else []
    note(root, "web.read", p.user_id, op="search")
    return {"results": [_hit(h) for h in hits]}


def _read(request, p, view, body):
    root = request.app.state.root
    try:
        out = federate.read(view, indexes(root), arg(request, "ref"))
    except VaultError:
        raise Refuse(404, "unknown_id") from None  # missing, forbidden and malformed read alike
    ref = out["id"]
    if cfound := federate.conn_ref(ref):  # a connector item: audited as space conn-<cid>
        note(root, "web.read", p.user_id, space=out["space"], ids=[cfound[1]], op="read")
        lines = (render_plain(ln, LINE_MAX) for ln in plain(out["text"]).splitlines())
        return {
            "id": ref,
            "title": out["title"],
            "space": out["space"],
            "attribution": None,
            "text": "\n".join(ln for ln in lines if ln),  # links, images and tags stripped
            "url": out["url"],
            "origin": out["origin"],
            "updated": out["updated"],
        }
    found = spaces.parse_ref(ref)
    note(
        root,
        "web.read",
        p.user_id,
        space=found[0] if found else None,
        ids=[found[1] if found else ref],
        op="read",
    )
    return {
        "id": ref,
        "title": out["title"],
        "space": out.get("space"),
        "text": plain(out["text"]),
        "attribution": _attribution(store(request), root, found),
    }


def _member(st: Store, uid) -> str | None:
    """A display name; "a former member" for a user who is gone. Never an email."""
    if uid is None:
        return None
    u = st.users_get(uid)
    return (u["name"] or "a member") if u and u["status"] != "deleted" else "a former member"


def _attribution(st: Store, root, found) -> list[dict] | None:
    """Per-line attribution of a shared page, after `federate.read` passed the read gate for it;
    None for a personal page."""
    if found is None:
        return None
    rows = queue.attribution(Vault(spaces.space_root(root, found[0])), found[1])
    return [
        {
            "line": r["line"],
            "proposer": _member(st, r["proposer"]),
            "approver": _member(st, r["approver"]),
            "day": r["day"],
        }
        for r in rows
    ]


# ---- the queue and my proposals --------------------------------------------------------------


def _item(st: Store, r: dict) -> dict:
    return {
        "id": r["id"],
        "space": r["space"],
        "tool": r["tool"],
        "who": who(st, r["client"]),
        "ts": r["ts"],
        "args": r["args"],
        "looks_like": r.get("looks_like", []),
        **({"conflicts": r["conflicts"]} if "conflicts" in r else {}),
        **({"decisions": r["decisions"]} if "decisions" in r else {}),
    }  # a steward's rows only


def _queue(request, p, view, body):
    st = store(request)
    return {
        "items": [
            _item(st, r) for r in queue.pending(request.app.state.root, view, arg(request, "space"))
        ]
    }


def _mine(request, p, view, body):
    st = store(request)
    return {"items": [_item(st, r) for r in queue.mine(request.app.state.root, view)]}


def _queue_act(fn):
    def work(request, p, view, body):
        sid, qid = text(body, "space"), text(body, "id")
        return done(fn(request.app.state.root, view, sid, qid, body), id=qid)

    return work


# ---- receipts --------------------------------------------------------------------------------


def _receipts(request, p, view, body):
    sid, st = arg(request, "space"), store(request)
    if sid not in view.read:
        raise Denied("policy")
    rows = receipts.fold(
        Vault(spaces.space_root(request.app.state.root, sid)),
        datetime.now(UTC) - timedelta(days=RECEIPT_DAYS),
    )
    return {
        "receipts": [
            {
                "id": r["id"],
                "day": r["day"],
                "time": r["time"],
                "undone": r["undone"],
                "text": r["text"].replace(r["client"], who(st, r["client"]), 1),
                "lines": r["lines"],
            }
            for r in rows[:50]
        ]
    }


# ---- tokens ----------------------------------------------------------------------------------


def token_row(r: dict) -> dict:
    """A token row as the pages show it: no hash, and a `state` of live or revoked."""
    return {
        **{
            k: r[k]
            for k in ("id", "label", "created_at", "expires_at", "last_used_at", "revoked_at")
        },
        "state": "revoked" if r["revoked_at"] else "live",
    }


def _tokens(request, p, view, body):
    return {"tokens": [token_row(r) for r in store(request).tokens_list(p.user_id)]}


def _token_new(request, p, view, body):
    days = body.get("days", request.app.state.cfg.token_ttl_days)
    tid, raw = tokens.issue(
        store(request), p.user_id, text(body, "label", 40), days, by=p.user_id, via="web"
    )
    return {"id": tid, "code": raw}


def _token_revoke(request, p, view, body):
    tid = text(body, "id")
    st = store(request)
    if not any(t["id"] == tid for t in st.tokens_list(p.user_id)):
        raise Refuse(404, "unknown_id")
    tokens.revoke(st, token_id=tid, by=p.user_id, via="web")
    return {"ok": True}


# ---- export ----------------------------------------------------------------------------------


def _export(request, p, view, body):
    """A zip download: a space (a steward or an admin), else the caller's own space."""
    root = request.app.state.root
    sid = body.get("space")
    fmt = body.get("format") or "zip"
    path = (
        exports.space(root, view, sid, p.user_id, fmt)
        if isinstance(sid, str) and sid
        else exports.personal(root, view, p.user_id, "", fmt)
    )
    if path.suffix != ".age":
        return FileResponse(path, media_type="application/zip", filename=path.name)

    def chunks():  # a sync generator: starlette runs it in the threadpool
        with exports.open_plain(root, path) as f:
            while block := f.read(1 << 20):
                yield block

    return StreamingResponse(
        chunks(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{path.name.removesuffix(".age")}"'},
    )


# ---- the page shell --------------------------------------------------------------------------


def _asset(name: str, media: str, public: Path | None = None):
    def handler(request: Request) -> Response:
        if public is None:
            try:
                web_auth.require(request)
            except HTTPException as e:
                if e.status_code == 401 and name == "index.html":
                    return HTMLResponse(SIGN_IN, 401)
                raise
        return Response((public or TEAM / name).read_text("utf-8"), media_type=media)

    return handler


def routes() -> list:
    """The page shell and the member `/api/team/*` routes."""
    g, js, css = ["GET"], "text/javascript; charset=utf-8", "text/css; charset=utf-8"
    page = [
        ("/team/", "index.html", "text/html; charset=utf-8"),
        ("/team/team.js", "team.js", js),
        ("/team/admin.js", "admin.js", js),
        ("/team/team.css", "team.css", css),
    ]
    api = [
        ("/api/team/me", g, _me),
        ("/api/team/spaces", g, _spaces),
        ("/api/team/search", g, _search),
        ("/api/team/read", g, _read),
        ("/api/team/queue/mine", g, _mine),
        ("/api/team/receipts", g, _receipts),
        ("/api/team/tokens", g, _tokens),
        ("/api/team/tokens", ["POST"], _token_new),
        ("/api/team/tokens/revoke", ["POST"], _token_revoke),
        ("/api/team/export", ["POST"], _export),
    ]
    return (
        [Route(path, _asset(name, media), methods=g) for path, name, media in page]
        + [
            Route("/auth/app.css", _asset("app.css", css, APP_CSS), methods=g),
            Route("/auth/team.css", _asset("team.css", css, TEAM / "team.css"), methods=g),
        ]
        + [Route(path, endpoint(work), methods=m) for path, m, work in api]
        + [
            Route(
                "/api/team/queue",
                endpoint(_queue, lambda r: "steward:" + arg(r, "space")),
                methods=g,
            )
        ]
        + [
            Route(f"/api/team/queue/{name}", endpoint(_queue_act(fn)), methods=["POST"])
            for name, fn in (
                (
                    "approve",
                    lambda r, v, s, q, b: queue.approve(
                        r, v, s, q, b.get("edits"), b.get("reason")
                    ),
                ),
                ("reject", lambda r, v, s, q, b: queue.reject(r, v, s, q, b.get("reason"))),
                ("undo", lambda r, v, s, q, b: queue.undo_approval(r, v, s, q)),
            )
        ]
    )


def team_parts(root, cfg) -> tuple[list, list]:
    """The routes and jobs this module adds to the team server: (routes, jobs); no jobs."""
    return routes(), []
