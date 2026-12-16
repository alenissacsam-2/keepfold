"""Lines that came back: `reinforce` records a repeat at write time, `reinforced` folds the
sightings (sessions, AI apps, days) and `use` counts how often a line was served or reconfirmed.
Stale lines and prime's tie-break read them."""

from __future__ import annotations

import datetime as dt

from keepfold import claims
from keepfold.events import local_day
from keepfold.vault import VaultError

from . import changes, claim_rows, facts, limits

__all__ = (
    "reinforce",
    "reinforced",
    "use",
    "_same",
)


def reinforce(log, session: str, page: str, claim: str, client: str | None = None) -> None:
    """R13b: a new line repeated live line `claim` of me/<page> (a near-copy dropped at write
    time): a `change` event {note: reinforce, page, claim, client} in `session`. `client` is
    the AI app as the server knows it (the MCP handshake), never tool input; id, day and
    session are stamped by the log. History only (`reinforced` folds it); best effort."""
    try:
        log.append(
            session=session,
            kind="change",
            source="tutor",
            fields={
                "payload": {
                    "note": limits.REINFORCE,
                    "page": page,
                    "claim": claim,
                    **({"client": client[:100]} if client else {}),
                }
            },
        )
    except VaultError:
        pass  # a sighting is never worth failing the write it rides on


def reinforced(events, known: dict | None = None) -> dict[str, dict]:
    """R13b: {claim id: {sessions, apps, last}} for each line that came back: a `reinforce`
    change names it, or Keepfold retired a near-copy of it (an `auto` retire whose `kept` it is:
    why `duplicate`, or why `update` when `known` (`known_texts`) shows the two lines say the
    same facts, as a repeat at write time is recorded; not a swapped comparative). A sighting
    is the session that said the line again (for a retired copy, the session that wrote the
    copy; a copy no change wrote is not counted), its AI app (the event's `client`, else its
    session's `open` one) and its day. A kept line takes over its retired copy's sightings, so
    a line said again and again keeps adding up; once a line has one, its own write counts
    too. `len(sessions)` is its proofs, `len(apps)` its apps, `days` {session: its first day}
    (for `use`)."""
    events = list(events)
    voided, apps, wrote, out = changes._voided(events), {}, {}, {}

    def saw(cid, by) -> dict | None:
        if not isinstance(cid, str) or by is None or not by[1]:
            return None
        x = out.setdefault(cid, {"sessions": set(), "apps": set(), "last": "", "days": {}})
        sid, day, app = by
        x["sessions"].add(sid)
        x["days"][sid] = min(day, x["days"].get(sid, day))
        if app := app or apps.get(sid):
            x["apps"].add(app)
        x["last"] = max(x["last"], day)
        return x

    for e in events:
        if e.get("id") in voided:
            continue
        pl, sid, day = changes._payload(e), e.get("session"), str(e.get("day") or "")
        if e.get("kind") == "open" and isinstance(pl.get("client"), str):
            apps[sid] = pl["client"]
        if e.get("kind") != "change":
            continue
        if pl.get("note") == limits.REINFORCE:
            saw(pl.get("claim"), (sid, day, pl.get("client")))
        c = pl.get("change")
        if not isinstance(c, dict):
            continue
        if c.get("tier") and c.get("claim"):
            for cid in c["claim"] if isinstance(c["claim"], list) else [c["claim"]]:
                wrote[cid] = (sid, day, None)
        if (
            c.get("auto")
            and isinstance(k := c.get("kept"), dict)
            and (
                c.get("why") == "duplicate"
                or c.get("why") == "update"
                and _same(known, (c.get("id"), c.get("claim")), (k.get("page"), k.get("claim")))
            )
        ):
            copy = c.get("claim")
            x = saw(c["kept"].get("claim"), wrote.get(copy) if isinstance(copy, str) else None)
            if x is not None and (y := out.pop(copy, None)) is not None:
                x["sessions"] |= y["sessions"]
                for s, d in y["days"].items():
                    x["days"][s] = min(d, x["days"].get(s, d))
                x["apps"] |= y["apps"]
                x["last"] = max(x["last"], y["last"])
    for cid in list(out):
        saw(cid, wrote.get(cid))
    return out


def use(
    vault, events, before: str | None = None, known: dict | None = None, back: dict | None = None
) -> dict[str, dict]:
    """G5b-4: {claim id: {n, last}}: how often a claim line was used and the last day it was:
    each X-ray call that served it to an AI app, each yes reconfirm and each time it came back
    (`back`: `reinforced` over `events`, folded here when not given; `known`: `known_texts`,
    read when not given). With `before` (an ISO day) only days before it, so prime's order from
    it stays the same all day. A fold over the X-ray ring and the events; nothing stored.
    shortcut: the ring keeps xray.CAP calls, and a tidy's retire hands a copy's past sightings
    to the kept line, so either during the day can move a line across a bucket edge
    (prime.use_order); snapshot the fold per day if caches miss."""
    from keepfold import xray

    out: dict[str, dict] = {}
    events = list(events)
    if back is None:
        back = reinforced(events, claim_rows.known_texts(vault) if known is None else known)

    def add(cid, day: str) -> None:
        if isinstance(cid, str) and day and (before is None or day < before):
            x = out.setdefault(cid, {"n": 0, "last": ""})
            x["n"] += 1
            x["last"] = max(x["last"], day)

    for r in xray.rows(vault):
        try:
            day = local_day(dt.datetime.fromisoformat(str(r.get("ts"))))
        except TypeError, ValueError:
            continue
        for i in claim_rows._ids(r.get("served")):
            if i.startswith("^"):
                add(i[1:], day)
    events = [e for e in events if before is None or str(e.get("day") or "") < before]
    voided = changes._voided(events)
    for e in events:
        pl = changes._payload(e)
        if (
            e.get("kind") == "log"
            and pl.get("kind") == "reconfirm"
            and pl.get("verdict") == "yes"
            and e.get("id") not in voided
        ):
            add(pl.get("claim"), str(e.get("day") or ""))
    for cid, x in back.items():
        for day in x["days"].values():
            add(cid, day)
    return out


def _same(known: dict | None, a: tuple, b: tuple) -> bool:
    """Do lines `a` and `b` ((page, id) in `known`) say the same facts, markers aside (a
    retired line carries its `(until …)`)?"""
    x, y = (known or {}).get(a), (known or {}).get(b)
    return (
        x is not None
        and y is not None
        and facts.same_facts(claims._MARK.sub("", x), claims._MARK.sub("", y))
    )
