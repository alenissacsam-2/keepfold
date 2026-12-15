"""R30, the generic part: a new-hire pack from the org's own pages and "who knows X". Member
routes, read-only: the one write is an audit note. Every page and event read happens as the caller
(`web_member.endpoint`), so the core read gate applies; a space the caller cannot read is never
asked for, and no title, ref, name or count of one reaches an answer.

- `GET /api/team/who?q=`: `federate.find` over the caller's spaces (the gate), then the per-line
  attribution (`queue.attribution`) of each shared hit, counted per user. Names only, never an
  email or a user id; a deleted user and a line with no proposer are left out.
- `GET /api/team/onboarding`: per readable shared space, from the space's own index (decision
  pages) and its event log (approved writes of the last 90 days); no page body text."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta

from starlette.routing import Route

from keepfold.events import EventLog
from keepfold.render import plain
from keepfold.vault import Vault, VaultError
from keepfold_business import federate, queue, spaces
from keepfold_business.web_member import (
    _hit,
    _spaces,
    arg,
    endpoint,
    indexes,
    note,
    store,
)

WINDOW_DAYS, LIST, PEOPLE, WHO_PEOPLE, REFS = 90, 10, 5, 10, 5


def _name(st, cache: dict, uid) -> str | None:
    """A display name for a live user; None for no user or a deleted one (nobody to ask)."""
    if uid not in cache:
        u = st.users_get(uid) if uid else None
        cache[uid] = (u["name"] or "a member") if u and u["status"] != "deleted" else None
    return cache[uid]


# ---- who knows X ------------------------------------------------------------------------------


def _who(request, p, view, body):
    root, q = request.app.state.root, arg(request, "q")
    note(root, "web.read", p.user_id, op="who")
    hits = (
        [
            h
            for h in federate.find(view, indexes(root), q, limit=20, connectors=False)
            if spaces.parse_ref(h["id"])
        ]
        if q.strip()
        else []
    )
    st, names = store(request), {}
    lines, approved, last, pages = Counter(), Counter(), {}, {}
    logs: dict[str, list] = {}  # space -> its event log, read once per request
    for h in hits:
        sid, pid = spaces.parse_ref(h["id"])
        vault = Vault(spaces.space_root(root, sid))
        if sid not in logs:
            logs[sid] = list(EventLog(vault).iter_events())
        for r in queue.attribution(vault, pid, logs[sid]):
            if r["proposer"] is None:
                continue
            for uid, tally in ((r["proposer"], lines), (r["approver"], approved)):
                if _name(st, names, uid) is None:
                    continue
                tally[uid] += 1
                last[uid] = max(last.get(uid, ""), r["day"] or "")
                if h["id"] not in pages.setdefault(uid, []) and len(pages[uid]) < REFS:
                    pages[uid].append(h["id"])
    top = sorted(
        lines.keys() | approved.keys(), key=lambda u: (-(lines[u] + approved[u]), names[u])
    )[:WHO_PEOPLE]
    return {
        "people": [
            {
                "name": names[u],
                "lines": lines[u],
                "approved": approved[u],
                "last_day": last[u] or None,
                "pages": pages[u],
            }
            for u in top
        ],
        "pages": [_hit(h) for h in hits],
    }


# ---- the new-hire pack ------------------------------------------------------------------------


def _space_events(root, sid: str, cutoff: str):
    """From the space's event log: per page the latest day of a write, per page the count of
    approvals since `cutoff`, and per proposer the approved lines since `cutoff`."""
    events = list(EventLog(Vault(spaces.space_root(root, sid))).iter_events())
    by_id = {e["id"]: e for e in events}
    voided = {e.get("ref") for e in events if e.get("kind") == "void"}
    touched, writes, people = {}, Counter(), Counter()
    for e in events:
        pl = e.get("payload") if isinstance(e.get("payload"), dict) else {}
        if e["id"] in voided:
            continue
        ch = pl.get("change")
        if e.get("kind") == "change" and isinstance(ch, dict) and ch.get("id"):
            touched[ch["id"]] = max(touched.get(ch["id"], ""), e["day"])
        if (
            e.get("kind") != "log"
            or pl.get("kind") != "queue_done"
            or pl.get("result") != "approved"
            or e["day"] < cutoff
        ):
            continue
        for i in pl.get("events") or ():
            c = (by_id.get(i, {}).get("payload") or {}).get("change")
            if isinstance(c, dict) and c.get("id"):
                writes[c["id"]] += 1
        who = queue._uid(((by_id.get(pl.get("ref")) or {}).get("grader") or {}).get("client"))
        steward = set(pl.get("steward_lines") or ())
        people[who] += len(set(pl.get("lines") or ()) - steward)  # each line to one person
        people[pl.get("by")] += len(steward)
    return touched, writes, people


def _pack(request, p, view, body):
    root, st, names = request.app.state.root, store(request), {}
    cutoff = (datetime.now(UTC) - timedelta(days=WINDOW_DAYS)).date().isoformat()
    out = []
    for sp in _spaces(request, p, view, body)["spaces"]:
        sid = sp["id"]
        try:
            index, lock = indexes(root).get(view, sid)
        except VaultError:
            continue  # a space whose folder is gone is left out, not a failed pack
        with lock:
            rows = {i: (n["kind"], plain(n["title"], 120)) for i, n in index._notes.items()}
        touched, writes, people = _space_events(root, sid, cutoff)
        decisions = sorted(
            (i for i, (k, _) in rows.items() if k == "decision"),
            key=lambda i: (touched.get(i, ""), i),
            reverse=True,
        )[:LIST]
        active = sorted((i for i in writes if i in rows), key=lambda i: (-writes[i], i))[:LIST]
        crew = sorted(
            (u for u in people if people[u] and _name(st, names, u)),
            key=lambda u: (-people[u], names[u]),
        )[:PEOPLE]
        stewards = [
            _name(st, names, g["principal"])
            for g in st.grants_list(sid)
            if g["perm"] == "steward" and g["principal"] != "*"
        ]
        out.append(
            {
                "space": sid,
                "space_name": sp["name"],
                "stewards": sorted(s for s in stewards if s),
                "decisions": [
                    {"ref": f"@{sid}/{i}", "title": rows[i][1], "day": touched.get(i) or None}
                    for i in decisions
                ],
                "active": [
                    {"ref": f"@{sid}/{i}", "title": rows[i][1], "writes": writes[i]} for i in active
                ],
                "people": [names[u] for u in crew],
            }
        )
    note(root, "web.read", p.user_id, op="onboarding")
    return {"spaces": out}


def team_parts(root, cfg) -> tuple[list, list]:
    return [
        Route("/api/team/who", endpoint(_who), methods=["GET"]),
        Route("/api/team/onboarding", endpoint(_pack), methods=["GET"]),
    ], []
