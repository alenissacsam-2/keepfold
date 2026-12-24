"""Confirmed lines not reconfirmed for a while (`stale`) and the guesses the fact harvest quoted
(`quoted`): the cards that ask "Still true?". At most a few a month; the goals card is outside the
cap."""

from __future__ import annotations

import re

from keepfold import claims
from keepfold.night import age

from . import changes, claim_rows, limits, near_copies, repeats

__all__ = (
    "_CONFIRMED",
    "quoted",
    "_reconfirmed",
    "_clicked_retires",
    "_Cards",
    "stale",
)


_CONFIRMED = re.compile(r"\(confirmed (\d{4}-\d\d-\d\d)\)")


def quoted(events) -> set[str]:
    """The claim ids the fact harvest wrote (a change stamped with its `imports` producer and
    the `chat` it read): each line's quote is the user's own words, verbatim in a turn of theirs
    (fact_harvest.said). Not undone ones."""
    out: set[str] = set()
    for _, c in changes.live_changes(list(events)):
        if c.get("producer") == "imports" and c.get("chat") and c.get("claim"):
            out.update(changes.claim_ids(c))
    return out


def _reconfirmed(events: list[dict], today: str) -> tuple[dict, int]:
    """({claim id: day of its last yes reconfirm}, how many reconfirms this month were clicked
    in the app)."""
    voided, said, clicked = changes._voided(events), {}, 0
    for e in events:
        pl = changes._payload(e)
        if e.get("id") in voided or e.get("kind") != "log" or pl.get("kind") != "reconfirm":
            continue
        day = str(e.get("day") or "")
        if pl.get("verdict") == "yes":
            said[pl.get("claim")] = max(said.get(pl.get("claim"), ""), day)
        clicked += day[:7] == today[:7] and pl.get("confirm") == "clicked"
    return said, clicked


def _clicked_retires(events: list[dict], today: str) -> int:
    """How many retires this month were clicked in the app."""
    return sum(
        1
        for e, c in changes.live_changes(events)
        if c.get("op") == "retire"
        and c.get("confirm") == "clicked"
        and str(e.get("day") or "")[:7] == today[:7]
    )


class _Cards:
    """The stale and quoted-guess cards of `stale`, one per row, from what the log says."""

    def __init__(self, today: str, said: dict, back: dict, asked: set[str]):
        self.today, self.said, self.back, self.asked = today, said, back, asked
        self.guess_cut = changes.days_before(today, limits.QUOTED_DAYS)

    def card(self, r: dict) -> dict | None:
        """The card for row `r`, or None when it is not due."""
        days = limits.STALE_DAYS.get(r["page"])
        goal = r["page"] == "goals"
        if days is None or claims.expired(r["text"], self.today):
            return None
        if goal and r["section"].lower() != "now":
            return None
        if r["tier"] in limits.INFERRED:  # a quoted guess is asked about, not retired silently
            return self._quoted_guess(r)
        if r["tier"] not in ("confirmed", "legacy", "typed"):
            return None
        gone = self._lapsed(r)
        last = max(
            [
                *_CONFIRMED.findall(r["text"]),
                self.said.get(r["id"], ""),
                str(r["day"] or "") if r["tier"] == "confirmed" or goal else "",
                self.back.get(r["id"], {}).get("last", ""),
            ]
        )
        if gone or (last and last < changes.days_before(self.today, days)):
            return self._card(r, gone or last, bool(gone))
        return None

    def _lapsed(self, r: dict) -> str | None:
        """The day a future-tense line's own date passed (night.age), unless a yes reconfirm
        came after it."""
        gone = age.lapsed(r["text"], r["day"], self.today)
        return gone if gone and self.said.get(r["id"], "") <= gone else None

    def _card(self, r: dict, since: str, dated: bool = False) -> dict:
        """The Still true card of row `r`, `since` the day it went stale; a `dated` line (one
        that names its own day) shows that year when it is over a year ago."""
        text = claim_rows._shown(r["text"])
        text = age.shown(text, since, self.today) if dated else text
        return {"page": r["page"], "id": r["id"], "text": text, "since": since}

    def _quoted_guess(self, r: dict) -> dict | None:
        if r["id"] not in self.asked or str(r["day"] or "~") >= self.guess_cut:
            return None
        return {
            "page": r["page"],
            "id": r["id"],
            "text": claim_rows._shown(r["text"]),
            "since": str(r["day"]),
            "guess": True,
        }


def stale(
    rows: list[dict],
    events: list[dict],
    today: str,
    known: dict | None = None,
    served: dict | None = None,
) -> list[dict]:
    """Live confirmed lines on the STALE_DAYS pages whose last confirm (a `(confirmed DAY)`
    marker, the confirming change event, a yes reconfirm or the line coming back (`reinforced`'s
    last day, `known`: `known_texts`)) is older than the page's days, oldest first; at most
    STALE_PER_MONTH minus this month's Review answers (clicked reconfirms and retires; shortcut:
    an expired line retired in the Review counts too). Near-identical lines are one card, its
    `ids` every member's (Still true or Retire covers them all). Also each live guess the fact
    harvest quoted (`quoted`) written over QUOTED_DAYS ago, `since` its day and `guess` true
    (never confirmed), in place of a silent retire. On me/goals only `## Now` lines count, aged
    from their last change event whatever its tier; the oldest is one card asking GOAL_ASK
    (`ask`), outside the monthly cap (Retire moves it to `## Past`)."""
    said, clicked = _reconfirmed(events, today)
    answered = clicked + _clicked_retires(events, today)
    cards = _Cards(today, said, repeats.reinforced(events, known, served), quoted(events))
    out = [card for r in rows if (card := cards.card(r))]
    out.sort(key=lambda x: (x["since"], x["page"], x["id"]))
    out = [
        near_copies.merged(g, ids=[m["id"] for m in g["members"]])
        for g in near_copies.collapse(out)
    ]
    goals = [{**x, "ask": limits.GOAL_ASK, "key": x["id"]} for x in out if x["page"] == "goals"][:1]
    others = [x for x in out if x["page"] != "goals"]
    return goals + others[: max(0, limits.STALE_PER_MONTH - answered)]
