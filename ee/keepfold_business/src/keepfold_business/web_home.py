"""The business Home API (PLAN-1.0 §10): `GET /api/team/home`, one JSON answer for a signed-in
member: what changed, the review queue and, for an admin, health and the last audit records.

Every read is the caller's: spaces come from their View, and the endpoint runs as them (the core
read gate applies). One request opens no vault index: it reads event logs, proposal files and
single pages only, and no page body is ever returned."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from starlette.routing import Route

from keepfold.events import EventLog, parse_ts
from keepfold.vault import Vault, VaultError
from keepfold_business import audit, queue, spaces, web_admin
from keepfold_business.web_member import arg, endpoint, store

CHANGED, REVIEW, TITLE = 20, 20, 120


def _name(st, uid: str) -> str:
    u = st.users_get(uid)
    return (u["name"] or u["email"]) if u else "Someone"


def _changed(root, st, view, since: str) -> list[dict]:
    """The newest page writes in the spaces `view` can read, from each space's event log (a
    `change` event is a write that took effect, whether direct or approved), one row per page.
    Source chosen over the audit log: audit stores hashed ids only, so it cannot name a page."""
    rows: dict[tuple, dict] = {}
    for s in st.spaces_list():
        sid = s["id"]
        if sid not in view.read:
            continue
        vault = Vault(spaces.space_root(root, sid))
        opened: dict = {}  # session -> the client that opened it, as queue.provenance reads it
        for e in EventLog(vault).iter_events():
            if e.get("kind") == "open":
                opened[e["session"]] = (e.get("payload") or {}).get("client")
            c = (e.get("payload") or {}).get("change") if e.get("kind") == "change" else None
            if not (isinstance(c, dict) and e["ts"] >= since and isinstance(c.get("id"), str)
                    and isinstance(c.get("kind"), str) and c["kind"] != "me"):
                continue
            try:
                title = str(vault.read(c["kind"], c["id"]).fields.get("title") or c["id"])
            except (VaultError, ValueError):
                continue  # a page that is gone is not news
            stamp = str((e.get("grader") or {}).get("client") or opened.get(e.get("session")) or "")
            rows[sid, c["id"]] = {"space": sid, "space_name": s["name"],
                                  "page": f"@{sid}/{c['id']}", "title": title[:120],
                                  "when": e["ts"],
                                  "by_name": _name(st, stamp.partition("/")[0])}
    return sorted(rows.values(), key=lambda r: r["when"], reverse=True)[:CHANGED]


def _review(root, st, view) -> dict:
    now, out, n = datetime.now(UTC), [], 0
    for sid in sorted(view.steward):
        for r in queue.pending(root, view, sid):
            n += 1
            if len(out) < REVIEW:
                out.append({"qid": r["id"], "space": sid, "tool": r["tool"],
                            "age_days": max(0, (now - parse_ts(r["ts"])).days),
                            "proposer_name": _name(st, r["by"])})
    return {"count": n, "rows": out, "mine_open": len(queue.mine(root, view))}


def _last_records(root, n: int) -> list[dict]:
    """The newest `n` audit records, newest first. Parses only those lines (audit.rows parses
    them all), and reads the newest month files only until it has `n`."""
    audit.flush(root)
    out: list[str] = []
    for seg in reversed(audit._segments(root)):
        out = [raw for _s, _n, raw in audit._iter(root, [seg])][-(n - len(out)):] + out
        if len(out) >= n:
            break
    return [json.loads(raw) for raw in reversed(out)]


def _home(request, p, view, body):
    root, st = request.app.state.root, store(request)
    try:
        days = min(90, max(1, int(arg(request, "days") or 7)))
    except ValueError:
        days = 7
    since = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = {"changed": _changed(root, st, view, since), "review": _review(root, st, view)}
    if view.role == "admin":
        out["health"] = web_admin.status(root, request.app.state.cfg, st)
        out["audit"] = [{"action": r["action"], "actor_name": _name(st, r["actor"]), "ts": r["ts"],
                         "result": r["result"]} for r in _last_records(root, 10)]
    return out


def team_parts(root, cfg) -> tuple[list, list]:
    return [Route("/api/team/home", endpoint(_home), methods=["GET"])], []
