"""The generic onboarding part: a new-hire pack from the org's own pages and "who knows X". Member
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
from dataclasses import dataclass, field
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


@dataclass
class _Tally:
    """Per user id: the lines they proposed, the lines they approved, the latest day of either,
    and the first few pages those were on."""

    lines: Counter = field(default_factory=Counter)
    approved: Counter = field(default_factory=Counter)
    last: dict = field(default_factory=dict)
    pages: dict = field(default_factory=dict)


def _who(request, p, view, body):
    root, q = request.app.state.root, arg(request, "q")
    note(root, "web.read", p.user_id, op="who")
    hits = _who_hits(view, root, q)
    st, names, tally = store(request), {}, _Tally()
    logs: dict[str, tuple] = {}  # space -> (its vault, its event log), read once per request
    for h in hits:
        _tally_hit(root, st, names, tally, h, logs=logs)
    top = sorted(
        tally.lines.keys() | tally.approved.keys(),
        key=lambda u: (-(tally.lines[u] + tally.approved[u]), names[u]),
    )[:WHO_PEOPLE]
    return {
        "people": [
            {
                "name": names[u],
                "lines": tally.lines[u],
                "approved": tally.approved[u],
                "last_day": tally.last[u] or None,
                "pages": tally.pages[u],
            }
            for u in top
        ],
        "pages": [_hit(h) for h in hits],
    }


def _who_hits(view, root, q: str) -> list[dict]:
    """The shared pages the caller can read that match `q`; none for an empty query."""
    if not q.strip():
        return []
    found = federate.find(view, indexes(root), q, limit=20, connectors=False)
    return [h for h in found if spaces.parse_ref(h["id"])]


def _tally_hit(root, st, names: dict, tally: _Tally, h: dict, *, logs: dict) -> None:
    """Count, per live user, the lines on one hit that they proposed or approved."""
    sid, pid = spaces.parse_ref(h["id"])
    if sid not in logs:
        vault = Vault(spaces.space_root(root, sid))
        logs[sid] = (vault, list(EventLog(vault).iter_events()))
    vault, log = logs[sid]
    for r in queue.attribution(vault, pid, log):
        if r["proposer"] is None:
            continue
        for uid, tally_by_user in ((r["proposer"], tally.lines), (r["approver"], tally.approved)):
            if _name(st, names, uid) is None:
                continue
            tally_by_user[uid] += 1
            tally.last[uid] = max(tally.last.get(uid, ""), r["day"] or "")
            refs = tally.pages.setdefault(uid, [])
            if h["id"] not in refs and len(refs) < REFS:
                refs.append(h["id"])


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
        if _is_approval_since(e, pl, cutoff):
            _count_approval(by_id, pl, writes, people)
    return touched, writes, people


def _is_approval_since(e: dict, pl: dict, cutoff: str) -> bool:
    """Is this event the log line of an approved queue item, on or after `cutoff`?"""
    return (
        e.get("kind") == "log"
        and pl.get("kind") == "queue_done"
        and pl.get("result") == "approved"
        and e["day"] >= cutoff
    )


def _count_approval(by_id: dict, pl: dict, writes: Counter, people: Counter) -> None:
    """Add one approved queue item: a write to each page it changed, and its lines to the
    proposer (a steward's own lines count for that steward)."""
    for i in pl.get("events") or ():
        c = (by_id.get(i, {}).get("payload") or {}).get("change")
        if isinstance(c, dict) and c.get("id"):
            writes[c["id"]] += 1
    who = queue._uid(((by_id.get(pl.get("ref")) or {}).get("grader") or {}).get("client"))
    steward = set(pl.get("steward_lines") or ())
    people[who] += len(set(pl.get("lines") or ()) - steward)  # each line to one person
    people[pl.get("by")] += len(steward)


def _pack(request, p, view, body):
    root, st, names = request.app.state.root, store(request), {}
    cutoff = (datetime.now(UTC) - timedelta(days=WINDOW_DAYS)).date().isoformat()
    out = []
    for sp in _spaces(request, p, view, body)["spaces"]:
        entry = _space_entry(root, st, names, sp, view=view, cutoff=cutoff)
        if entry is not None:
            out.append(entry)
    note(root, "web.read", p.user_id, op="onboarding")
    return {"spaces": out}


def _space_rows(root, view, sid: str) -> dict | None:
    """{page id: (kind, plain title)} of a space; None when its folder is gone."""
    try:
        index, lock = indexes(root).get(view, sid)
    except VaultError:
        return None
    with lock:
        return {i: (n["kind"], plain(n["title"], 120)) for i, n in index._notes.items()}


def _space_entry(root, st, names: dict, sp: dict, *, view, cutoff: str) -> dict | None:
    """One space's part of the pack: its stewards, recent decisions, most-edited pages and the
    people who got the most approved lines in; None for a space whose folder is gone."""
    sid = sp["id"]
    rows = _space_rows(root, view, sid)
    if rows is None:
        return None  # left out, not a failed pack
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
    return {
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


def team_parts(root, cfg) -> tuple[list, list]:
    """The routes and jobs this module adds to the team server: (routes, jobs); no jobs."""
    return [
        Route("/api/team/who", endpoint(_who), methods=["GET"]),
        Route("/api/team/onboarding", endpoint(_pack), methods=["GET"]),
    ], []
