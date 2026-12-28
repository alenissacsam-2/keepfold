"""The morning letter, a fold over events built when it is asked for.
Nothing is stored: every count is a fold over day D−1's live, in-effect night events
(keepfold.undo) plus the night ledger's backlog, read at call time.

Lines, in this order, each left out at zero (so at most MAX_LINES):
- filed: the night `filed` items still in effect, as chats and the hubs they went under;
- found: the night's guesses still in effect (night.extract's FACTS producer) plus its lines
  still waiting in Review (its `propose` changes), the latter "to confirm";
- stale: open `still_true` proposals (no age pass exists yet);
- pages: open decision and project proposals (night.proposals);
- backlog: chats the extract pass has not settled, or "You're all caught up." at none; only
  when something happened, and only once the ledger exists (the night has run);
- problem: the file or extract pass in warn or bad (night.health), at its first failure's time.
No line, no card (`lines` empty). Left out: "grew" (no pass makes a hub yet, and a proposed
topic's label is not a public hub title) and "Since <weekday>" (no dismissal is kept).
The backlog line ends "about N min left" once the ledger holds the extract pass's measured
seconds per chat (its last RATE_RUNS runs that read chats).

On a Sunday `week` holds the weekly line over D−7..D−1, with the id of that week's
rollup page (rollups.render_week builds it) for its link.

Privacy: counts and public hub titles only (`render.plain`, HUB_CHARS); never fact text,
chat titles or proposal titles. `note` is the notification: counts only, no title at all."""

from __future__ import annotations

import logging
from collections import Counter
from datetime import UTC, date, datetime, timedelta

from keepfold import localstate, render, review, rollups, topics, undo
from keepfold.events import EventLog, local_day, parse_ts
from keepfold.night import health, ledger, record
from keepfold.night import lint as night_lint
from keepfold.secret_rules import log_where

log = logging.getLogger(__name__)

MAX_LINES = 6
HUB_CHARS = 40
FACTS, PASS = "night_facts", "extract"  # night.extract's FACTS and PASS (its imports are heavy)
READ_EXT = ("t0.1", "tags.1")  # night.extract's EXT and EXT_TAGS: a chat the night read
SETTLED = ("done", "skip", "owner")  # status.capture_row's settled extract rows
PAGES, STALE = ("decision", "project"), ("still_true",)
SLEPT = 0.8  # "While you slept" when this share of events falls 22:00-07:00 local
MORNING = (4, 12)  # the Morning card: from the 04:00 rollover to noon
STOPPED = {"file": "Filing", "extract": "Reading chats"}


def _n(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def _hub(vault, h: str) -> str | None:
    """A public hub's title, plain and short; None for a private, gone or untitled one."""
    n = topics._hub_page(vault, h)
    return (render.plain(str(n.fields.get("title") or ""), HUB_CHARS) or None) if n else None


def _night(events: list[dict], days) -> list[dict]:
    """The live events of `days` the night wrote: source night, or its guess and propose
    changes (stamped with its FACTS producer)."""
    voided = review._voided(events)
    return [
        e
        for e in events
        if e.get("day") in days
        and e.get("kind") != "void"
        and e.get("id") not in voided
        and (e.get("source") == record.SOURCE or undo._change(e).get("producer") == FACTS)
    ]


def _open(events: list[dict], evs: list[dict]) -> Counter:
    """The night proposals among `evs` with no live decide or dismiss click, by type."""
    voided = review._voided(events)
    answered = {
        c.get("hash")
        for e in events
        if e.get("id") not in voided
        and (c := undo._change(e)).get("id") == "night"
        and c.get("tool") in ("decide", "dismiss")
    }
    return Counter(
        str(p.get("type"))
        for e in evs
        if e.get("kind") == "log"
        and (p := undo._payload(e)).get("kind") == "proposed"
        and p.get("pid") not in answered
    )


def _to_confirm(vault, evs: list[dict], today: str) -> int:
    """The night's about-me lines still waiting in Review (counted, never read out)."""
    asked = {
        (c.get("id"), c.get("hash")) for e in evs if (c := undo._change(e)).get("tool") == "propose"
    }
    if not asked:
        return 0
    waiting = {(r["page"], review.text_hash(r["text"])) for r in review.pending(vault, today)}
    return len(asked & waiting)


def _filed(fold: undo.Fold, evs: list[dict]) -> dict[str, set]:
    """hub -> the pages its in-effect night filings among `evs` put there."""
    out: dict[str, set] = {}
    for e in evs:
        if undo._payload(e).get("kind") == "filed":
            for it in fold.live_items(e):
                for h in it.get("hubs") or ():
                    out.setdefault(h, set()).add(it["page"])
    return out


def _rows(vault) -> list[dict] | None:
    """The extract pass's ledger rows; None before the night's first run (no ledger) or when
    it cannot be read. Never creates the ledger."""
    if not localstate.at(vault.root, ledger.PATH).is_file():
        return None
    try:
        led = ledger.Ledger(vault)
        try:
            return led.items(PASS)
        finally:
            led.close()
    except Exception as e:  # noqa: BLE001  (the letter goes on without its backlog)
        log.warning("letter: the night ledger is unreadable (%s)", log_where(e))
        return None


def _backlog(vault, rows: list[dict] | None) -> int | None:
    if rows is None:
        return None
    settled = {r["item"] for r in rows if r["state"] in SETTLED}
    return sum(
        ledger.key(p.stem) not in settled
        for p in vault.note_paths("resource")
        if p.stem.startswith("chat-")
    )


RATE_RUNS = 5  # the newest extract runs that read chats, which set the seconds per chat


def _eta(vault, left: int) -> str:
    """ ", about 20 min left" from the extract pass's measured seconds per chat; "" until a run
    that read chats is on record (or when nothing is left)."""
    if not left or not localstate.at(vault.root, ledger.PATH).is_file():
        return ""
    try:
        led = ledger.Ledger(vault)
        try:
            runs = [r for r in led.runs(PASS) if r["counts"].get("chats")][:RATE_RUNS]
        finally:
            led.close()
    except Exception:  # noqa: BLE001  (an unreadable ledger only drops the estimate)
        return ""
    chats = sum(r["counts"]["chats"] for r in runs)
    secs = sum(max(0.0, r["ended"] - r["started"]) for r in runs)
    if not chats or not secs:
        return ""
    mins = max(1, round(left * secs / chats / 60))
    return f", about {mins} min left" if mins < 120 else f", about {round(mins / 60)} hr left"


def _problem(vault, tz) -> str | None:
    for p in health.view(vault.root)["passes"]:
        if p["name"] in STOPPED and p["state"] in ("warn", "bad") and p["first_fail"]:
            at = datetime.fromtimestamp(p["first_fail"], UTC).astimezone(tz)
            return f"{STOPPED[p['name']]} stopped after an error at {at:%H:%M}."
    return None


def _title(evs: list[dict], tz) -> str:
    hours = [parse_ts(e["ts"]).astimezone(tz).hour for e in evs if e.get("ts")]
    slept = sum(h >= 22 or h < 7 for h in hours)
    return "While you slept" if hours and slept >= SLEPT * len(hours) else "While you were away"


def build(vault, now: datetime | None = None, tz=None, events=None) -> dict:
    """The letter for the Keepfold day of `now` {day (D−1), title, lines: [{id, text,
    n}], week, morning}. `morning`: whether the Morning card shows now."""
    now = now or datetime.now(UTC)
    today, day = local_day(now, tz), undo.last_night(now, tz)
    events = list(EventLog(vault).iter_events()) if events is None else list(events)
    fold = undo.Fold(vault, events)
    evs = _night(events, {day})
    lines: list[dict] = []

    def line(id_: str, n: int, text: str, **more) -> None:
        if n:
            lines.append({"id": id_, "text": text, "n": n, **more})

    hubs = _filed(fold, evs)
    pages = len(set().union(*hubs.values())) if hubs else 0
    line(
        "filed",
        pages,
        f"Filed {_n(pages, 'chat')}"
        + (f" into {_n(len(hubs), 'topic')}." if len(hubs) > 1 else "."),
    )
    k = _to_confirm(vault, evs, today)
    found = k + sum(undo._guess(e) and fold.in_effect(e) for e in evs)
    line(
        "found",
        found,
        f"Found {_n(found, 'thing')} about you" + (f" ({k:,} to confirm)." if k else "."),
        k=k,
    )
    opened = _open(events, evs)
    stale, waiting = sum(opened[t] for t in STALE), sum(opened[t] for t in PAGES)
    line("stale", stale, f"{_n(stale, 'fact')} may be out of date.")
    line(
        "pages",
        waiting,
        f"{_n(waiting, 'new page')} {'is' if waiting == 1 else 'are'} waiting for your yes.",
    )
    rows = _rows(vault)
    if lines and (left := _backlog(vault, rows)) is not None:
        lines.append(
            {
                "id": "backlog",
                "n": left,
                "text": "You're all caught up."
                if not left
                else f"{_n(left, 'chat')} left to read{_eta(vault, left)}.",
            }
        )
    if problem := _problem(vault, tz):
        lines.append({"id": "problem", "n": 1, "text": problem})
    # The night's lint pass, last so a full letter drops it first
    tidy = Counter(r["why"] for r in night_lint.rows(vault))
    tidy_n, again = sum(v for k, v in tidy.items() if k != "revisit"), tidy["revisit"]
    line("tidy", tidy_n, f"{_n(tidy_n, 'page')} could use tidying.")
    line("revisit", again, f"{_n(again, 'page')} worth a look again.")
    hour = now.astimezone(tz).hour
    return {
        "day": day,
        "title": _title(evs, tz) if lines else None,
        "lines": lines[:MAX_LINES],
        "week": _week(vault, fold, events, rows, now, tz),
        "morning": MORNING[0] <= hour < MORNING[1],
    }


def _week(vault, fold: undo.Fold, events, rows, now: datetime, tz) -> dict | None:
    """Sunday's weekly line over the seven Keepfold days before `now`'s; else None."""
    today = date.fromisoformat(local_day(now, tz))
    if today.weekday() != 6:
        return None
    days = {(today - timedelta(days=k)).isoformat() for k in range(1, 8)}
    evs = _night(events, days)
    read = sum(
        r["state"] == "done"
        and r["ext"] in READ_EXT
        and r["at"] is not None
        and local_day(datetime.fromtimestamp(r["at"], UTC), tz) in days
        for r in rows or ()
    )
    tiers = fold._rows()
    found = confirmed = 0
    for e in evs:
        if undo._guess(e):
            c = undo._change(e)
            got = {tiers.get((c.get("id"), cid), {}).get("tier") for cid in undo._claims(c)}
            confirmed += "confirmed" in got
            found += bool(got & {"confirmed", "agent", "exposed"})
    parts = [f"{_n(read, 'chat')} read"] if read else []
    if found:
        parts.append(
            f"{_n(found, 'thing')} about you"
            + (f" ({confirmed:,} you confirmed)" if confirmed else "")
        )
    text = f"This week in your brain: {', '.join(parts)}." if parts else ""
    grew = sorted(((len(p), h) for h, p in _filed(fold, evs).items()), reverse=True)
    if grew and (name := _hub(vault, grew[0][1])):
        text += f" {name} grew most (+{_n(grew[0][0], 'chat')})."
    if text and (left := _backlog(vault, rows)):
        text += f" {_n(left, 'chat')} left."
    week = rollups._periods((today - timedelta(days=1)).isoformat())[0][0]
    return {"text": text.strip(), "page": week} if text else None


def note(letter: dict) -> str | None:
    """The notification: the letter's counts only, since a toast shows on the lock
    screen; None when it has none."""
    say = {
        "filed": lambda n: f"{_n(n, 'chat')} filed",
        "found": lambda n: f"{_n(n, 'thing')} found about you",
        "stale": lambda n: f"{_n(n, 'fact')} may be out of date",
        "pages": lambda n: f"{_n(n, 'new page')} waiting",
    }
    parts = []
    for ln in letter.get("lines") or ():
        if ln["id"] in say:
            parts.append(say[ln["id"]](ln["n"]))
            if ln.get("k"):
                parts.append(f"{ln['k']:,} to confirm")
    return ", ".join(parts) or None
