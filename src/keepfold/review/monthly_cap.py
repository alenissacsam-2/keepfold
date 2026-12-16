"""Cards that share one monthly cap: lines the X-ray shows cut for space (`crowded`), playbooks no
call served (`unused`) and playbooks prime no longer serves (`unhealthy`). `_spare_left` is the
cap that remains this month."""

from __future__ import annotations

import datetime as dt

from keepfold.events import local_day
from keepfold.render import plain
from keepfold.vault import is_private, read_notes

from . import changes, claim_rows, limits

__all__ = (
    "_spare_left",
    "_playbook_card",
    "_is_playbook",
    "_first_call_day",
    "_idle_playbooks",
    "crowded",
    "unused",
    "unhealthy",
)


def _spare_left(events, today: str) -> int:
    """How many crowded and unused cards this month still has: STALE_PER_MONTH minus the clicks
    this month stamped with a SPARE_CARDS card (one per click, its session)."""
    said = changes.clicked_sessions(events, today, limits.SPARE_CARDS)
    return max(0, limits.STALE_PER_MONTH - len(said))


def crowded(vault, rows: list[dict]) -> tuple[list[dict], int]:
    """(the `rows` (live, shown claim rows) the X-ray shows cut for space in most of the
    latest WINDOW primes that offered them, at least CROWD_MIN, as {page, id, text (raw), cut,
    seen} most cut first; how many primes the window holds). A pinned line (Keep pins it) or a
    muted one is left out."""
    from collections import Counter

    from keepfold import xray

    primes = [r for r in xray.rows(vault) if r.get("tool") in limits.PRIMES][-limits.WINDOW :]
    seen, cut = Counter(), Counter()
    for r in primes:
        s, t = claim_rows.xray_ids(r.get("served")), claim_rows.xray_ids(r.get("trimmed"))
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


def _playbook_card(n, root, extra: dict) -> dict:
    """The card fields every playbook card has: id, shown title and vault-relative path."""
    return {
        "id": n.id,
        "title": plain(str(n.fields.get("title") or n.id), limits.SHOWN),
        "path": n.path.relative_to(root).as_posix(),
        **extra,
    }


def _is_playbook(n) -> bool:
    tags = n.fields.get("tags")
    return limits.PLAYBOOK_TAG in (tags if isinstance(tags, list) else [tags])


def _first_call_day(calls: list[dict]) -> str | None:
    """The Keepfold day of the oldest X-ray call, None when its stamp does not parse."""
    try:
        return local_day(dt.datetime.fromisoformat(str(calls[0].get("ts"))))
    except TypeError, ValueError:
        return None


def _idle_playbooks(vault, since: str, skip: set, kept: set) -> list[dict]:
    """The playbooks (none private, none in `skip`, none whose id's hash is in `kept`) whose file
    is older than `since`, oldest first."""
    out = []
    for n in read_notes(vault, "note"):
        if not _is_playbook(n) or is_private(n) or n.id in skip or changes.text_hash(n.id) in kept:
            continue
        changed = dt.date.fromtimestamp(n.path.stat().st_mtime).isoformat()
        if changed < since:
            out.append(_playbook_card(n, vault.root, {"changed": changed}))
    out.sort(key=lambda x: (x["changed"], x["id"]))
    return out


def unused(vault, events, today: str) -> tuple[list[dict], int, str | None]:
    """(the playbooks (`note` pages tagged PLAYBOOK_TAG, none private or muted) that no X-ray
    call served and whose file is over UNUSED_DAYS old, not kept (a `dismiss` change on id
    `playbooks` holding the id's hash) in the last UNUSED_DAYS, oldest first, as {id, title, path
    (vault-relative), changed}; the X-ray calls seen; the first one's day). Nothing while the
    X-ray holds no call. A keepfold_find, keepfold_recall or keepfold_read that returned a
    playbook counts as serving it too, which only ever keeps a playbook off this list."""
    from keepfold import lesson_health, xray

    calls = xray.rows(vault)
    if not calls:
        return [], 0, None
    served = {i for r in calls for i in claim_rows.xray_ids(r.get("served"))}
    since = changes.days_before(today, limits.UNUSED_DAYS)
    kept = changes.dismissed_hashes(events, "playbooks", since)
    mute = xray.settings(vault)["mute"]
    sick = lesson_health.withheld(vault, events, today)  # its own card, `unhealthy`
    out = _idle_playbooks(vault, since, {*mute, *served, *sick}, kept)
    return out, len(calls), _first_call_day(calls)


def unhealthy(vault, events, today: str) -> list[dict]:
    """The playbooks (none private or muted) prime no longer serves (lesson_health.withheld) as
    {id, title, path (vault-relative), reason, keepable}, by id. Keep (a `dismiss` change on id
    `lessons-health`) answers only hurt outweighing helped; forgotten or undone evidence stays
    withheld until Retire. Nothing here is stored."""
    from keepfold import lesson_health, xray

    sick = lesson_health.withheld(vault, events, today)
    if not sick:
        return []
    mute = xray.settings(vault)["mute"]
    unkeepable = (lesson_health.FORGOTTEN, lesson_health.UNDONE)
    out = [
        _playbook_card(
            n, vault.root, {"reason": sick[n.id], "keepable": sick[n.id] not in unkeepable}
        )
        for n in lesson_health._playbooks(vault)
        if n.id in sick and not is_private(n) and n.id not in mute
    ]
    return sorted(out, key=lambda x: x["id"])
