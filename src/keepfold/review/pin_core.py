"""The monthly "Pin it to Core?" card: a preferences line that kept coming back or that prime
served near the top, offered once a month at most."""

from __future__ import annotations

from keepfold import claims

from . import changes, claim_rows, limits, repeats

__all__ = (
    "_served_near_top",
    "_eligible",
    "promote",
)


def _served_near_top(xray_rows: list[dict]) -> dict[str, int]:
    """How often prime served each claim in its top PROMOTE_TOP preferences lines."""
    top: dict[str, int] = {}
    for r in xray_rows:
        got = r.get("served")
        prefs = got.get("preferences") if isinstance(got, dict) else None
        if r.get("tool") in limits.PRIMES and isinstance(prefs, list):
            for i in prefs[: limits.PROMOTE_TOP]:
                top[i] = top.get(i, 0) + 1
    return top


def _eligible(r: dict, core: set[str], mute: set[str], put_off: set) -> bool:
    """Is `r` a line the card may offer: the owner's own preferences line, not already on
    me/core, not X-ray muted, not put off with Not now (its id's hash in `put_off`)?"""
    from keepfold import xray

    return (
        r["page"] == "preferences"
        and r.get("tier") in ("confirmed", "legacy", "typed")
        and claims.norm(r["text"]) not in core
        and xray.claim(r["id"]) not in mute
        and changes.text_hash(r["id"]) not in put_off
    )


def promote(vault, rows: list[dict], events, today: str) -> list[dict]:
    """The "Pin it to Core?" card, at most one a calendar month (none once a click this month
    was stamped PROMOTE): the owner's live preferences line (confirmed, typed or legacy; not on
    me/core, not X-ray muted, not put off with Not now in the last PROMOTE_QUIET days: a `dismiss`
    change on id PROMOTE holding its id's hash) that came back in PROMOTE_PROOFS sessions from
    PROMOTE_APPS AI apps (`reinforced`), or that prime served in its top PROMOTE_TOP Preferences
    lines PROMOTE_SERVED times (the X-ray's rows). Most proofs first, then most served. As
    [{page, id, text (raw), proofs, apps, served}]."""
    from keepfold import xray

    events = list(events)
    if changes.clicked_sessions(events, today, (limits.PROMOTE,)):
        return []
    quiet_since = changes.days_before(today, limits.PROMOTE_QUIET)
    put_off = changes.dismissed_hashes(events, limits.PROMOTE, quiet_since)
    core = {claims.norm(r["text"]) for r in rows if r["page"] == "core"}
    top = _served_near_top(xray.rows(vault))
    back = repeats.reinforced(events, claim_rows.known_texts(vault), repeats.served_first(vault))
    mute = xray.settings(vault)["mute"]
    out = []
    for r in rows:
        x = back.get(r["id"], {})
        proofs, apps = len(x.get("sessions", ())), len(x.get("apps", ()))
        served = top.get(xray.claim(r["id"]), 0)
        came_back = proofs >= limits.PROMOTE_PROOFS and apps >= limits.PROMOTE_APPS
        if _eligible(r, core, mute, put_off) and (came_back or served >= limits.PROMOTE_SERVED):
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
