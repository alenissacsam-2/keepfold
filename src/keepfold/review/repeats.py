"""Lines that came back: `reinforce` records a repeat at write time, `reinforced` folds the
sightings (sessions, AI apps, days) and `use` counts how often a line was served or reconfirmed.
Stale lines and prime's tie-break read them."""

from __future__ import annotations

import contextlib
import datetime as dt
import os
import time
from collections.abc import Iterator

from keepfold import claims
from keepfold.events import local_day
from keepfold.vault import VaultError

from . import changes, claim_rows, facts, limits

__all__ = (
    "reinforce",
    "reinforced",
    "served_first",
    "use",
    "_same_facts_in",
    "_merge",
    "_retires_a_copy",
    "_Sightings",
    "_served_days",
    "_yes_reconfirms",
)


def reinforce(
    log, session: str, page: str, claim: str, client: str | None = None, *, chat: str | None = None
) -> None:
    """A new line repeated live line `claim` of me/<page> (a near-copy dropped at write
    time): a `change` event {note: reinforce, page, claim, client, chat} in `session`. `client` is
    the AI app as the server knows it (the MCP handshake), `chat` its live chat (None: not
    known), never tool input; id, day and
    session are stamped by the log. History only (`reinforced` folds it); best effort."""
    # a sighting is never worth failing the write it rides on
    with contextlib.suppress(VaultError):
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
                    **({"chat": chat[:100]} if chat else {}),
                }
            },
        )


_FOLDED_KINDS = ("open", "change")  # the events `reinforced` reads: an app's open, a change


def _merge(x: dict, y: dict) -> None:
    """Fold sighting `y` of a retired copy into sighting `x` of the line that stays."""
    x["sessions"] |= y["sessions"]
    for s, d in y["days"].items():
        x["days"][s] = min(d, x["days"].get(s, d))
    x["apps"] |= y["apps"]
    x["last"] = max(x["last"], y["last"])


def _retires_a_copy(c: dict, known: dict | None) -> bool:
    """Is this change an automatic retire of a near-copy of a line that stays (why `duplicate`,
    or `update` when `known` shows the two lines say the same facts)?"""
    if not (c.get("auto") and isinstance(k := c.get("kept"), dict)):
        return False
    return c.get("why") == "duplicate" or (
        c.get("why") == "update"
        and _same_facts_in(known, (c.get("id"), c.get("claim")), (k.get("page"), k.get("claim")))
    )


class _Sightings:
    """The fold of `reinforced`: each claim's sightings, the AI app each session opened with and
    the (session, day) that wrote each line."""

    def __init__(self, served: dict | None = None) -> None:
        self.out: dict[str, dict] = {}
        self.apps: dict = {}
        self.wrote: dict = {}
        self.served = served or {}  # served_first: (app, claim id) -> {chat: first served}

    def saw(self, cid, by) -> dict | None:
        """Record that session `by[0]` said line `cid` again on day `by[1]` at `by[3]`, via app
        `by[2]`. Not an independent sighting (None) when that app was served the line first: it
        is Keepfold's own voice coming back."""
        if not isinstance(cid, str) or by is None or not by[1]:
            return None
        sid, day, app, ts, chat = by
        app = app or self.apps.get(sid)
        if ts and self._echo(app, cid, chat, ts):
            return None
        x = self.out.setdefault(cid, {"sessions": set(), "apps": set(), "last": "", "days": {}})
        x["sessions"].add(sid)
        x["days"][sid] = min(day, x["days"].get(sid, day))
        if app:
            x["apps"].add(app)
        x["last"] = max(x["last"], day)
        return x

    def _echo(self, app, cid: str, chat, ts: str) -> bool:
        """Was `cid` served to `app` before `ts`: in this `chat` (or to no chat in particular)
        when the sighting knows its chat, in any chat of the app when it does not?"""
        firsts = self.served.get((app, cid)) or {}
        stamps = firsts.values() if chat is None else (firsts.get(chat), firsts.get(""))
        return any(t and t <= ts for t in stamps)

    def take(self, e: dict, known: dict | None) -> None:
        """Fold one `open` or `change` event that Undo has not voided."""
        pl, sid, day = changes._payload(e), e.get("session"), str(e.get("day") or "")
        if e.get("kind") == "open" and isinstance(pl.get("client"), str):
            self.apps[sid] = pl["client"]
        if e.get("kind") != "change":
            return
        if pl.get("note") == limits.REINFORCE:
            self.saw(pl.get("claim"), (sid, day, pl.get("client"), e.get("ts"), pl.get("chat")))
        if isinstance(c := pl.get("change"), dict):
            self._change(c, (sid, day, None, e.get("ts"), None), known)

    def _change(self, c: dict, by: tuple, known: dict | None) -> None:
        if c.get("tier") and c.get("claim"):
            for cid in changes.claim_ids(c):
                self.wrote[cid] = by
        if _retires_a_copy(c, known):
            self._hand_over(c)

    def _hand_over(self, c: dict) -> None:
        """The kept line takes over the sightings of the copy that was retired."""
        copy = c.get("claim")
        x = self.saw(
            c["kept"].get("claim"), self.wrote.get(copy) if isinstance(copy, str) else None
        )
        if x is not None and (y := self.out.pop(copy, None)) is not None:
            _merge(x, y)

    def finish(self) -> dict[str, dict]:
        """Once a line has a sighting, its own write counts too."""
        for cid in list(self.out):
            self.saw(cid, self.wrote.get(cid))
        return self.out


def served_first(vault) -> dict[tuple[str, str], dict[str, str]]:
    """{(AI app, claim id): {chat: stamp of the first X-ray call that served it there}}: what
    `reinforced` takes as `served`, so a line an app repeats after Keepfold showed it is no
    sighting. A row's chat is its `chat` key ("" when it has none: an app-wide serve). shortcut:
    only keepfold_prime rows name a chat (the hook's rows and a sighting from Claude Code do
    not), so those stay app-wide; stamp the hook's rows with its session id to narrow them."""
    from keepfold import xray

    out: dict[tuple[str, str], dict[str, str]] = {}
    for c in xray.calls(vault):
        if c.stamp and c.claims:
            app, chat = str(c.row.get("client") or "unknown"), str(c.row.get("chat") or "")
            for i in c.claims:
                firsts = out.setdefault((app, i), {})
                if firsts.get(chat, "~") > c.stamp:
                    firsts[chat] = c.stamp
    return out


def reinforced(events, known: dict | None = None, served: dict | None = None) -> dict[str, dict]:
    """{claim id: {sessions, apps, last}} for each line that came back: a `reinforce` change
    names it, or Keepfold retired a near-copy of it (an `auto` retire whose `kept` it is: why
    `duplicate`, or why `update` when `known` (`known_texts`) shows the two lines say the same
    facts, as a repeat at write time is recorded; not a swapped comparative). A sighting is the
    session that said the line again (for a retired copy, the session that wrote the copy; a copy
    no change wrote is not counted), its AI app (the event's `client`, else its session's `open`
    one) and its day. A kept line takes over its retired copy's sightings, so a line said again
    and again keeps adding up; once a line has one, its own write counts too. `len(sessions)` is
    its proofs, `len(apps)` its apps, `days` {session: its first day} (for `use`). `served`
    (`served_first`): a sighting by an app after Keepfold served it the line is an echo, not
    counted (echo cancellation)."""
    events = list(events)
    voided, sightings = changes._voided(events), _Sightings(served)
    take = sightings.take
    for e in events:  # most events are neither: skipped before any call
        if e.get("kind") in _FOLDED_KINDS and e.get("id") not in voided:
            take(e, known)
    return sightings.finish()


_DAYS: dict[str, str | None] = {}  # a row's ts -> its local day (None: not a stamp)
_DAYS_ZONE: tuple = ()


def _day_of(ts: str) -> str | None:
    """The local day of a ring row's `ts`, kept per stamp (a call's ring has 500 of them, most
    unchanged from the last call); `_served_days` first drops the cache if the zone changed."""
    if ts not in _DAYS:
        try:
            _DAYS[ts] = local_day(dt.datetime.fromisoformat(ts))
        except TypeError, ValueError:
            _DAYS[ts] = None
    return _DAYS[ts]


def _zone_days() -> None:
    """The days depend on the time zone: drop `_DAYS` when the zone (TZ, the C runtime's offsets)
    or `local_day` itself is not the one it was built for."""
    global _DAYS_ZONE
    zone = (local_day, os.environ.get("TZ"), time.timezone, time.altzone, time.tzname)
    if zone != _DAYS_ZONE:
        _DAYS.clear()
        _DAYS_ZONE = zone


def _served_days(vault) -> Iterator[tuple[str, str]]:
    """(claim id, day) for each claim line an X-ray call served to an AI app (the ring's rows)."""
    from keepfold import xray

    _zone_days()
    for c in xray.calls(vault):
        if c.claims and (day := _day_of(str(c.row.get("ts")))) is not None:
            for i in c.claims:
                yield i, day


def _yes_reconfirms(events: list[dict]) -> Iterator[tuple[str, str]]:
    """(claim id, day) for each yes reconfirm Undo has not voided."""
    voided = changes._voided(events)
    for e in events:
        pl = changes._payload(e)
        if (
            e.get("kind") == "log"
            and pl.get("kind") == "reconfirm"
            and pl.get("verdict") == "yes"
            and e.get("id") not in voided
        ):
            yield pl.get("claim"), str(e.get("day") or "")


def use(
    vault, events, before: str | None = None, known: dict | None = None, back: dict | None = None
) -> dict[str, dict]:
    """{claim id: {n, last}}: how often a claim line was used and the last day it was: each X-ray
    call that served it to an AI app, each yes reconfirm and each time it came back (`back`:
    `reinforced` over `events`, folded here when not given; `known`: `known_texts`, read when not
    given). With `before` (an ISO day) only days before it, so prime's order from it stays the
    same all day. A fold over the X-ray ring and the events; nothing stored.
    shortcut: the ring keeps xray.CAP calls, and a tidy's retire hands a copy's past sightings
    to the kept line, so either during the day can move a line across a bucket edge
    (prime.use_order); snapshot the fold per day if caches miss."""
    events = list(events)
    if back is None:
        back = reinforced(
            events, claim_rows.known_texts(vault) if known is None else known, served_first(vault)
        )
    out: dict[str, dict] = {}

    def add(cid, day: str) -> None:
        if isinstance(cid, str) and day and (before is None or day < before):
            x = out.setdefault(cid, {"n": 0, "last": ""})
            x["n"] += 1
            x["last"] = max(x["last"], day)

    for cid, day in _served_days(vault):
        add(cid, day)
    events = [e for e in events if before is None or str(e.get("day") or "") < before]
    for cid, day in _yes_reconfirms(events):
        add(cid, day)
    for cid, x in back.items():
        for day in x["days"].values():
            add(cid, day)
    return out


def _same_facts_in(known: dict | None, a: tuple, b: tuple) -> bool:
    """Do lines `a` and `b` ((page, id) in `known`) say the same facts, markers aside (a
    retired line carries its `(until …)`)?"""
    x, y = (known or {}).get(a), (known or {}).get(b)
    return (
        x is not None
        and y is not None
        and facts.same_facts(claims._MARK.sub("", x), claims._MARK.sub("", y))
    )
