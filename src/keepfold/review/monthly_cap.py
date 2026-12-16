"""Cards that share one monthly cap: lines the X-ray shows cut for space (`crowded`), playbooks no
call served (`unused`) and playbooks prime no longer serves (`unhealthy`). `_spare_left` is the
cap that remains this month."""

from __future__ import annotations

import datetime as dt

from keepfold.render import plain
from keepfold.vault import is_private, read_notes

from . import changes, claim_rows, limits

__all__ = (
    "_spare_left",
    "crowded",
    "unused",
    "unhealthy",
)


def _spare_left(events, today: str) -> int:
    """G7: how many crowded and unused cards this month still has: STALE_PER_MONTH minus the
    clicks this month stamped with a SPARE_CARDS card (one per click, its session)."""
    voided, said = changes._voided(events), set()
    for e in events:
        c = changes._payload(e).get("change") if e.get("kind") == "change" else None
        if (
            isinstance(c, dict)
            and c.get("card") in limits.SPARE_CARDS
            and e.get("id") not in voided
            and str(e.get("day") or "")[:7] == today[:7]
        ):
            said.add(e.get("session"))
    return max(0, limits.STALE_PER_MONTH - len(said))


def crowded(vault, rows: list[dict]) -> tuple[list[dict], int]:
    """G7: (the `rows` (live, shown claim rows) the X-ray shows cut for space in most of the
    latest WINDOW primes that offered them, at least CROWD_MIN, as {page, id, text (raw), cut,
    seen} most cut first; how many primes the window holds). A pinned line (Keep pins it) or a
    muted one is left out."""
    from collections import Counter

    from keepfold import xray

    primes = [r for r in xray.rows(vault) if r.get("tool") in limits.PRIMES][-limits.WINDOW :]
    seen, cut = Counter(), Counter()
    for r in primes:
        s, t = claim_rows._ids(r.get("served")), claim_rows._ids(r.get("trimmed"))
        seen.update(s | t)
        cut.update(t - s)
    xs = xray.settings(vault)
    flagged = xs["pin"] | xs["mute"]
    out = [
        {"page": r["page"], "id": r["id"], "text": r["text"], "cut": cut[c], "seen": seen[c]}
        for r in rows
        if (c := xray.claim(r["id"])) not in flagged
        and seen[c] >= limits.CROWD_MIN
        and 2 * cut[c] > seen[c]
    ]
    out.sort(key=lambda x: (-x["cut"] / x["seen"], x["page"], x["id"]))
    return out, len(primes)


def unused(vault, events, today: str) -> tuple[list[dict], int, str | None]:
    """G7: (the playbooks (`note` pages tagged PLAYBOOK_TAG, none private or muted) that no
    X-ray call served and whose file is over UNUSED_DAYS old, not kept (a `dismiss` change on
    id `playbooks` holding the id's hash) in the last UNUSED_DAYS, oldest first, as {id, title,
    path (vault-relative), changed}; the X-ray calls seen; the first one's day). Nothing while
    the X-ray holds no call. R27b: a keepfold_find, keepfold_recall or keepfold_read that returned a
    playbook counts as serving it too, which only ever keeps a playbook off this list."""
    from keepfold import xray

    calls = xray.rows(vault)
    if not calls:
        return [], 0, None
    served = {i for r in calls for i in claim_rows._ids(r.get("served"))}
    since = (dt.date.fromisoformat(today) - dt.timedelta(days=limits.UNUSED_DAYS)).isoformat()
    voided, kept = changes._voided(events), set()
    for e in events:
        c = changes._payload(e).get("change") if e.get("kind") == "change" else None
        if (
            isinstance(c, dict)
            and c.get("tool") == "dismiss"
            and c.get("id") == "playbooks"
            and e.get("id") not in voided
            and str(e.get("day") or "") > since
        ):
            kept.add(c.get("hash"))
    mute = xray.settings(vault)["mute"]
    from keepfold import lesson_health

    sick = lesson_health.withheld(vault, events, today)  # R82 L4: its own card, `unhealthy`
    out = []
    for n in read_notes(vault, "note"):
        tags = n.fields.get("tags")
        if (
            limits.PLAYBOOK_TAG not in (tags if isinstance(tags, list) else [tags])
            or is_private(n)
            or n.id in mute
            or n.id in served
            or n.id in sick
            or changes.text_hash(n.id) in kept
        ):
            continue
        changed = dt.date.fromtimestamp(n.path.stat().st_mtime).isoformat()
        if changed < since:
            out.append(
                {
                    "id": n.id,
                    "title": plain(str(n.fields.get("title") or n.id), limits.SHOWN),
                    "path": n.path.relative_to(vault.root).as_posix(),
                    "changed": changed,
                }
            )
    out.sort(key=lambda x: (x["changed"], x["id"]))
    try:  # the oldest call's Keepfold day
        from keepfold.events import local_day

        first = local_day(dt.datetime.fromisoformat(str(calls[0].get("ts"))))
    except TypeError, ValueError:
        first = None
    return out, len(calls), first


def unhealthy(vault, events, today: str) -> list[dict]:
    """R82 L4: the playbooks (none private or muted) prime no longer serves
    (lesson_health.withheld) as {id, title, path (vault-relative), reason, keepable}, by id.
    Keep (a `dismiss` change on id `lessons-health`) answers only hurt outweighing helped;
    forgotten or undone evidence stays withheld until Retire. Nothing here is stored."""
    from keepfold import lesson_health, xray

    sick = lesson_health.withheld(vault, events, today)
    if not sick:
        return []
    mute = xray.settings(vault)["mute"]
    out = [
        {
            "id": n.id,
            "title": plain(str(n.fields.get("title") or n.id), limits.SHOWN),
            "path": n.path.relative_to(vault.root).as_posix(),
            "reason": sick[n.id],
            "keepable": sick[n.id] not in (lesson_health.FORGOTTEN, lesson_health.UNDONE),
        }
        for n in lesson_health._playbooks(vault)
        if n.id in sick and not is_private(n) and n.id not in mute
    ]
    return sorted(out, key=lambda x: x["id"])
