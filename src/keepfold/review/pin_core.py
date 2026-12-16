"""The monthly "Pin it to Core?" card: a preferences line that kept coming back or that prime
served near the top, offered once a month at most."""

from __future__ import annotations

import datetime as dt

from keepfold import claims

from . import changes, claim_rows, limits, repeats

__all__ = (
    "_clicked_this_month",
    "promote",
)


def _clicked_this_month(events, card: str, today: str) -> bool:
    """A click this calendar month whose change the app stamped with `card`."""
    voided = changes._voided(events)
    return any(
        isinstance(c := changes._payload(e).get("change"), dict)
        and c.get("card") == card
        and e.get("kind") == "change"
        and e.get("id") not in voided
        and str(e.get("day") or "")[:7] == today[:7]
        for e in events
    )


def promote(vault, rows: list[dict], events, today: str) -> list[dict]:
    """R28a: the "Pin it to Core?" card, at most one a calendar month (none once a click this
    month was stamped PROMOTE): the owner's live preferences line (confirmed, typed or legacy;
    not on me/core, not X-ray muted, not put off with Not now in the last PROMOTE_QUIET days: a
    `dismiss` change on id PROMOTE holding its id's hash) that came back in PROMOTE_PROOFS
    sessions from PROMOTE_APPS AI apps (`reinforced`), or that prime served in its top
    PROMOTE_TOP Preferences lines PROMOTE_SERVED times (the X-ray's rows). Most proofs first,
    then most served. As [{page, id, text (raw), proofs, apps, served}]."""
    from keepfold import xray

    events = list(events)
    if _clicked_this_month(events, limits.PROMOTE, today):
        return []
    since = (dt.date.fromisoformat(today) - dt.timedelta(days=limits.PROMOTE_QUIET)).isoformat()
    voided, later = changes._voided(events), set()
    for e in events:
        c = changes._payload(e).get("change") if e.get("kind") == "change" else None
        if (
            isinstance(c, dict)
            and c.get("tool") == "dismiss"
            and c.get("id") == limits.PROMOTE
            and e.get("id") not in voided
            and str(e.get("day") or "") > since
        ):
            later.add(c.get("hash"))
    core = {claims.norm(r["text"]) for r in rows if r["page"] == "core"}
    top: dict[str, int] = {}
    for r in xray.rows(vault):
        got = r.get("served")
        prefs = got.get("preferences") if isinstance(got, dict) else None
        if r.get("tool") in limits.PRIMES and isinstance(prefs, list):
            for i in prefs[: limits.PROMOTE_TOP]:
                top[i] = top.get(i, 0) + 1
    back, mute = (
        repeats.reinforced(events, claim_rows.known_texts(vault)),
        xray.settings(vault)["mute"],
    )
    out = []
    for r in rows:
        x = back.get(r["id"], {})
        proofs, apps, served = (
            len(x.get("sessions", ())),
            len(x.get("apps", ())),
            top.get(xray.claim(r["id"]), 0),
        )
        if (
            r["page"] == "preferences"
            and r.get("tier") in ("confirmed", "legacy", "typed")
            and claims.norm(r["text"]) not in core
            and xray.claim(r["id"]) not in mute
            and changes.text_hash(r["id"]) not in later
            and (
                (proofs >= limits.PROMOTE_PROOFS and apps >= limits.PROMOTE_APPS)
                or served >= limits.PROMOTE_SERVED
            )
        ):
            out.append(
                {
                    "page": r["page"],
                    "id": r["id"],
                    "text": r["text"],
                    "proofs": proofs,
                    "apps": apps,
                    "served": served,
                }
            )
    out.sort(key=lambda x: (-x["proofs"], -x["served"], x["id"]))
    return out[:1]
