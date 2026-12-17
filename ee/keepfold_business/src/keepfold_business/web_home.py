"""The business Home API: `GET /api/team/home`, one JSON answer for a signed-in
member: what changed, the review queue and, for an admin, health and the last audit records.

Every read is the caller's: spaces come from their View, and the endpoint runs as them (the core
read gate applies). One request opens no vault index: it reads event logs, proposal files and
single pages only, and no page body is ever returned."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta

from starlette.routing import Route

from keepfold.events import EventLog, parse_ts
from keepfold.render import plain
from keepfold.vault import Vault, VaultError
from keepfold_business import audit, queue, spaces, web_admin
from keepfold_business.policy import Denied
from keepfold_business.web_member import _member, arg, endpoint, store

CHANGED, REVIEW, TITLE = 20, 20, 120
TTL = 60.0  # seconds the admin health dict is kept
_HEALTH: dict[str, tuple[float, dict]] = {}


def _clock() -> float:
    return time.monotonic()


def _name(st, uid) -> str:
    """The member pages' rule (`web_member._member`): a name, "a member" or "a former member",
    never an email."""
    if not str(uid).startswith("u-"):
        return "a member"  # a client label, not a user id: nobody left
    return _member(st, uid) or "a former member"


def _changed(root, st, view, since: str) -> list[dict]:
    """The newest page writes in the spaces `view` can read, from each space's event log (a
    `change` event is a write that took effect, whether direct or approved), one row per page.
    Source chosen over the audit log: audit stores hashed ids only, so it cannot name a page.
    Candidates (the latest event per page) are sorted first; titles are read only until 20 rows
    are found."""
    cands: dict[tuple, tuple] = {}
    for s in st.spaces_list():
        if s["id"] in view.read:
            _add_candidates(cands, root, s, since)
    return _newest_rows(st, cands)


def _add_candidates(cands: dict, root, s: dict, since: str) -> None:
    """Add the latest write per page of one space (made since `since`) to `cands`."""
    sid = s["id"]
    vault = Vault(spaces.space_root(root, sid))
    opened: dict = {}  # session -> the client that opened it, as queue.provenance reads it
    # shortcut: full log scan per request (EventLog has no since/tail API); upgrade when a
    # space's log passes ~50k events
    for e in EventLog(vault).iter_events():
        if e.get("kind") == "open":
            opened[e["session"]] = (e.get("payload") or {}).get("client")
        c = (e.get("payload") or {}).get("change") if e.get("kind") == "change" else None
        if not (
            isinstance(c, dict)
            and e["ts"] >= since
            and isinstance(c.get("id"), str)
            and isinstance(c.get("kind"), str)
            and c["kind"] != "me"
        ):
            continue
        stamp = str((e.get("grader") or {}).get("client") or opened.get(e.get("session")) or "")
        cands[sid, c["id"]] = (e["ts"], s["name"], c["kind"], stamp.partition("/")[0], vault)


def _newest_rows(st, cands: dict) -> list[dict]:
    """The CHANGED newest candidates that still have a page, with their titles."""
    rows: list[dict] = []
    for (sid, pid), (when, sname, kind, who, vault) in sorted(
        cands.items(), key=lambda kv: kv[1][0], reverse=True
    ):
        try:
            title = plain(str(vault.read(kind, pid).fields.get("title") or pid), TITLE)
        except VaultError, ValueError:
            continue  # a page that is gone is not news
        rows.append(
            {
                "space": sid,
                "space_name": sname,
                "page": f"@{sid}/{pid}",
                "title": title,
                "when": when,
                "by_name": _name(st, who),
            }
        )
        if len(rows) == CHANGED:
            break
    return rows


def _review(root, st, view) -> dict:
    now, out, n = datetime.now(UTC), [], 0
    for sid in sorted(view.steward):
        try:
            pending = queue.pending(root, view, sid)
        except Denied:
            continue  # a space whose folder is gone is left out, not a failed Home
        for r in pending:
            n += 1
            if len(out) < REVIEW:
                out.append(
                    {
                        "qid": r["id"],
                        "space": sid,
                        "tool": r["tool"],
                        "age_days": max(0, (now - parse_ts(r["ts"])).days),
                        "proposer_name": _name(st, r["by"]),
                    }
                )
    return {"count": n, "rows": out, "mine_open": len(queue.mine(root, view))}


def _last_records(root, n: int) -> list[dict]:
    """The newest `n` audit records, newest first. Parses only those lines (audit.rows parses
    them all), and reads the newest month files only until it has `n`."""
    audit.flush(root)
    out: list[str] = []
    for seg in reversed(audit._segments(root)):
        out = [raw for _s, _n, raw in audit._iter(root, [seg])][-(n - len(out)) :] + out
        if len(out) >= n:
            break
    return [json.loads(raw) for raw in reversed(out)]


def _health(root, cfg, st) -> dict:
    """`web_admin.status`, kept 60 s per root: it verifies the whole audit chain and scans the
    audit log for a backup, too much for a landing screen. The Status route stays live."""
    now = _clock()
    hit = _HEALTH.get(str(root))
    if hit is None or now - hit[0] >= TTL:
        _HEALTH[str(root)] = hit = (now, web_admin.status(root, cfg, st))
    return hit[1]


def _actor(st, actor: str) -> str:
    """A user id gets the member rule; a system label (a job, `system`) stays as it is."""
    return _name(st, actor) if actor.startswith("u-") else actor


def _home(request, p, view, body):
    root, st = request.app.state.root, store(request)
    try:
        days = min(90, max(1, int(arg(request, "days") or 7)))
    except ValueError:
        days = 7
    since = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = {"changed": _changed(root, st, view, since), "review": _review(root, st, view)}
    if view.role == "admin":
        out["health"] = _health(root, request.app.state.cfg, st)
        out["audit"] = [
            {
                "action": r["action"],
                "actor_name": _actor(st, r["actor"]),
                "ts": r["ts"],
                "result": r["result"],
            }
            for r in _last_records(root, 10)
        ]
    return out


def team_parts(root, cfg) -> tuple[list, list]:
    """The routes and jobs this module adds to the team server: (routes, jobs); no jobs."""
    return [Route("/api/team/home", endpoint(_home), methods=["GET"])], []
