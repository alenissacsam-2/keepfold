"""B2-036 / B5-041, "Then and now": the you of a past day against the you of today.

`then(vault, day)` folds the pages and the event log once and cuts the fold at `day`: the about-you
lines that held then and are gone now (and what replaced them), the lines added since, the concepts
whose level moved, the projects and tracks begun since, and that day's journal lines. A pure
read: nothing is stored, no level is kept in a note, and a later void, remap or regrade is not yet
written in the cut, as `levels.mistakes_as_of` reads the log. Private pages (a note flagged
private, a private subject's concepts) are never named, whichever surface asks."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime

from keepfold import claims, levels
from keepfold.catalog import Catalog
from keepfold.events import EventLog, local_day
from keepfold.planner import states, visibility
from keepfold.planner.assessments import exam_concepts
from keepfold.vault import Vault, VaultError, invalid, is_private

MAX = 20  # entries a list keeps; `more` counts the rest
ADDED = ("project", "track")  # the kinds of page "started since" names
_LOG_LINE = re.compile(r"^- (?:\d\d:\d\d )?(.+)$")


def _cap(out: dict, name: str, rows: list) -> None:
    """`out[name]` = the first MAX of `rows`; what is left over goes to `out["more"][name]`."""
    out[name] = rows[:MAX]
    if len(rows) > MAX:
        out.setdefault("more", {})[name] = len(rows) - MAX


def _lines(rows: list[dict], written: dict, day: str, today: str) -> tuple[list, list]:
    """(gone, added) about-you lines: held on `day` and not now (retired, replaced or past their
    own `(until …)`); live now and begun after `day`. A replaced line carries the line that
    replaced it as `now`."""
    live = {r["id"]: claims.bare(r["text"]) for r in rows if claims.is_live(r, today)}
    gone, added, replacing = [], [], set()
    for r in claims.valid_between(rows, written, day, today, today):
        if r["start"] is None:  # a line with no known start: when it began is not known
            continue
        text = claims.bare(r["text"])
        if r["status"] == "past" or claims.expired(r["text"], today):
            if r["start"] <= day:  # valid_between already kept those that ended on or after `day`
                gone.append({"page": r["page"], "id": r["id"], "text": text, "until": r["end"]})
                if (nxt := claims.past_link(r["text"])[1]) in live:
                    replacing.add(nxt)
                    gone[-1]["now"] = live[nxt]
        elif r["start"] > day:
            added.append({"page": r["page"], "id": r["id"], "text": text, "since": r["start"]})
    # a line that replaced a gone one is shown as that line's `now`, not a second time
    added = [a for a in added if a["id"] not in replacing]
    return sorted(gone, key=lambda g: (g["until"], g["page"])), sorted(
        added, key=lambda a: (a["since"], a["page"])
    )


def _moved(vault: Vault, events: list[dict], day: str, today: str, given: bool) -> list[dict]:
    """The concepts whose level differs between the fold cut at `day` and the fold of now, by
    title. A concept with no evidence on `day` was "not_started" then."""
    catalog = Catalog.load(vault)
    old = [e for e in events if str(e.get("day", "")) <= day]
    before, _ = levels.replay(
        vault, today=day, events=old, high_retention=exam_concepts(vault, catalog, day)
    )
    now, _ = states.current_states(vault, today, catalog, events=events if given else None)
    hide = visibility.hidden(vault, catalog)
    out = []
    for cid, st in now.items():
        was, is_now = levels.state_name(before.get(cid)), levels.state_name(st)
        if was != is_now and cid in catalog.entries and cid not in hide:
            out.append({"id": cid, "title": catalog.entries[cid].title, "then": was, "now": is_now})
    return sorted(out, key=lambda m: (m["title"].casefold(), m["id"]))


def _started(vault: Vault, events: list[dict], day: str) -> list[dict]:
    """The projects and tracks added after `day`, oldest first. Found by their `add` change
    events (a page written by hand outside Keepfold has none); a voided add or a page that is
    private or gone is left out."""
    voided = {e.get("ref") for e in events if e.get("kind") == "void"}
    out = {}
    for e in events:
        c = (e.get("payload") or {}).get("change") if e.get("kind") == "change" else None
        if not isinstance(c, dict) or c.get("tool") != "add" or c.get("kind") not in ADDED:
            continue
        if e["id"] in voided or str(e.get("day", "")) <= day or c.get("id") in out:
            continue
        try:
            note = vault.read(c["kind"], c["id"])
        except VaultError:
            continue
        if not is_private(note):
            out[c["id"]] = {
                "kind": note.kind,
                "id": note.id,
                "title": str(note.fields.get("title") or note.id),
                "day": e["day"],
            }
    return list(out.values())


def _journal(vault: Vault, day: str) -> list[str]:
    """The lines of `day`'s journal page (time stamp off), none for a private or missing one."""
    try:
        note = vault.read("journal", day)
    except VaultError:
        return []
    if is_private(note):
        return []
    body = note.body.split("## Log", 1)[-1]
    return [m[1] for ln in body.splitlines() if (m := _LOG_LINE.match(ln.strip()))]


def then(
    vault: Vault, day: str, today: str | None = None, events: list[dict] | None = None
) -> dict:
    """What changed in you since `day` ("YYYY-MM-DD", not after today): {day, today, first, gone,
    added, moved, started, journal, more?}. `first` is the day of the log's first event (None for
    an empty log), so a caller can tell "nothing changed" from "nothing was known yet". Lists
    hold at most MAX entries each; `more` counts what a longer list left out. `events`: the log,
    for a caller that holds it already."""
    today = today or local_day(datetime.now(UTC))
    try:
        date.fromisoformat(day)
    except ValueError:
        raise invalid("day must be a day like 2026-09-01.") from None
    if day > today:
        raise invalid("That day has not come yet; ask about a day up to today.")
    given = events is not None  # a caller's log is folded as given; else the vault's kept fold
    events = list(EventLog(vault).iter_events()) if events is None else events
    gone, added = _lines(claims.rows(vault), claims.written_days(events), day, today)
    out = {
        "day": day,
        "today": today,
        "first": next((e["day"] for e in events if e.get("day")), None),
    }
    for name, rows in (
        ("gone", gone),
        ("added", added),
        ("moved", _moved(vault, events, day, today, given)),
        ("started", _started(vault, events, day)),
    ):
        _cap(out, name, rows)
    out["journal"] = _journal(vault, day)[:MAX]
    return out


def parse_day(text: str, today: str) -> str:
    """The day a phrase names: "2026-09-01", "1 September", "last month" (any phrase
    `dates.when` reads, in English, Hindi, Malayalam or Chinese). A range means its last day,
    so "last month" is the you of that month's end, and a day after today is cut to today."""
    from keepfold import dates  # its rules take ~0.1 s to compile: only for a phrase, not a day

    text = text.strip()
    if re.fullmatch(r"\d{4}-\d\d-\d\d", text):
        return text
    found = dates.when(text, date.fromisoformat(today))
    if found is None:
        raise invalid(
            'Could not read that as a day; try "2026-09-01", "1 September" or "last month".'
        )
    return min(found[1].isoformat(), today)
