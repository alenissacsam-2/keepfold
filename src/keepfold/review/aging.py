"""Confirmed lines not reconfirmed for a while (`stale`) and the guesses the fact harvest quoted
(`quoted`): the cards that ask "Still true?". At most a few a month; the goals card is outside the
cap."""

from __future__ import annotations

import datetime as dt
import re

from keepfold import claims

from . import changes, claim_rows, limits, near_copies, repeats

__all__ = (
    "_CONFIRMED",
    "quoted",
    "stale",
)


_CONFIRMED = re.compile(r"\(confirmed (\d{4}-\d\d-\d\d)\)")


def quoted(events) -> set[str]:
    """A21: the claim ids the fact harvest wrote (a change stamped with its `imports` producer
    and the `chat` it read): each line's quote is the user's own words, verbatim in a turn of
    theirs (fact_harvest.said). Not undone ones."""
    events = list(events)
    voided, out = changes._voided(events), set()
    for e in events:
        c = changes._payload(e).get("change") if e.get("kind") == "change" else None
        if (
            isinstance(c, dict)
            and e.get("id") not in voided
            and c.get("producer") == "imports"
            and c.get("chat")
            and c.get("claim")
        ):
            out.update(c["claim"] if isinstance(c["claim"], list) else [c["claim"]])
    return out


def stale(
    rows: list[dict], events: list[dict], today: str, known: dict | None = None
) -> list[dict]:
    """Live confirmed lines on the STALE_DAYS pages whose last confirm (a `(confirmed DAY)`
    marker, the confirming change event, a yes reconfirm or, R13b, the line coming back
    (`reinforced`'s last day, `known`: `known_texts`)) is older than the page's days, oldest
    first; at most STALE_PER_MONTH minus this month's Review answers (clicked
    reconfirms and retires; shortcut: an expired line retired in the Review counts too). D5:
    near-identical lines are one card, its `ids` every member's (Still true or Retire covers
    them all). A21: also each live guess the fact harvest quoted (`quoted`) written over
    QUOTED_DAYS ago, `since` its day and `guess` true (never confirmed), in place of G5b-2's
    silent retire. PLAN §13.2 1b: on me/goals only `## Now` lines count, aged from their last
    change event whatever its tier; the oldest is one card asking GOAL_ASK (`ask`), outside
    the monthly cap (Retire moves it to `## Past`)."""
    voided, said, answered = changes._voided(events), {}, 0
    for e in events:
        if e.get("id") in voided:
            continue
        pl, day = changes._payload(e), str(e.get("day") or "")
        this_month = day[:7] == today[:7]
        if e.get("kind") == "log" and pl.get("kind") == "reconfirm":
            if pl.get("verdict") == "yes":
                said[pl.get("claim")] = max(said.get(pl.get("claim"), ""), day)
            answered += this_month and pl.get("confirm") == "clicked"
        c = pl.get("change") if e.get("kind") == "change" else None
        if isinstance(c, dict) and c.get("op") == "retire" and c.get("confirm") == "clicked":
            answered += this_month
    out, back = [], repeats.reinforced(events, known)
    asked = quoted(events)
    guess_cut = (dt.date.fromisoformat(today) - dt.timedelta(days=limits.QUOTED_DAYS)).isoformat()
    for r in rows:
        days = limits.STALE_DAYS.get(r["page"])
        goal = r["page"] == "goals"
        if (
            days is None
            or claims.expired(r["text"], today)
            or (goal and r["section"].lower() != "now")
        ):
            continue
        if r["tier"] in limits.INFERRED:  # A21: a quoted guess G5b-2 no longer retires
            if r["id"] in asked and str(r["day"] or "~") < guess_cut:
                out.append(
                    {
                        "page": r["page"],
                        "id": r["id"],
                        "text": claim_rows._shown(r["text"]),
                        "since": str(r["day"]),
                        "guess": True,
                    }
                )
            continue
        if r["tier"] not in ("confirmed", "legacy", "typed"):
            continue
        last = max(
            [
                *_CONFIRMED.findall(r["text"]),
                said.get(r["id"], ""),
                str(r["day"] or "") if r["tier"] == "confirmed" or goal else "",
                back.get(r["id"], {}).get("last", ""),
            ]
        )
        if last and last < (dt.date.fromisoformat(today) - dt.timedelta(days=days)).isoformat():
            out.append(
                {
                    "page": r["page"],
                    "id": r["id"],
                    "text": claim_rows._shown(r["text"]),
                    "since": last,
                }
            )
    out.sort(key=lambda x: (x["since"], x["page"], x["id"]))
    out = [
        {**{k: v for k, v in g.items() if k != "members"}, "ids": [m["id"] for m in g["members"]]}
        for g in near_copies.collapse(out)
    ]
    goals = [{**x, "ask": limits.GOAL_ASK, "key": x["id"]} for x in out if x["page"] == "goals"][:1]
    return (
        goals
        + [x for x in out if x["page"] != "goals"][: max(0, limits.STALE_PER_MONTH - answered)]
    )
