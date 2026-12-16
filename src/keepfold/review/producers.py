"""Which producer made a card, and the accept/reject ledger (`ledger`) that pauses a producer
whose cards keep being rejected. `answered_today` counts the Today's 5 cards the user answered."""

from __future__ import annotations

import datetime as dt

from keepfold.events import local_day

from . import changes, limits

__all__ = (
    "_guess",
    "ledger",
    "answered_today",
)


def _guess(c: dict) -> bool:
    """A change saving an inferred about-me line (undo.py's guess): kind me, an inferred tier,
    a claim, not a retire."""
    return (
        c.get("kind") == "me"
        and c.get("tier") in limits.INFERRED
        and c.get("op") != "retire"
        and bool(c.get("claim"))
    )


class _Votes:
    """The votes of one `ledger` fold: for each producer, its verdicts in log order, keyed so
    that one click or one night guess counts once."""

    def __init__(self, events: list[dict], now: dt.datetime | None):
        self.kept_day = local_day(
            (now or dt.datetime.now(dt.UTC)) - dt.timedelta(days=limits.KEEP_DAYS)
        )
        self.voided = changes._voided(events)
        self.said: dict[str, dict] = {p: {} for p in limits.PRODUCERS}
        self.resumed: set[str] = set()  # producers with a clicked `resume`: their legacy counts go
        self.guess_of: dict = {}  # a night guess's event id -> its producer, for a later Undo

    def feed(self, events: list[dict]) -> None:
        """Count each event that is a vote, in log order. The loop reads only the kind: most
        events are neither a void nor a change."""
        guess_of, voided, said = self.guess_of, self.voided, self.said
        for e in events:
            kind = e.get("kind")
            if kind == "void":  # Undo of a night guess: a reject
                if (p := guess_of.get(e.get("ref"))) and e.get("id") not in voided:
                    said[p][e.get("id")] = "reject"
            elif kind == "change":
                self._change(e)

    def _change(self, e: dict) -> None:
        c = changes._payload(e).get("change")
        if not isinstance(c, dict):
            return
        if c.get("producer") in limits.NIGHT and _guess(c):
            self._night_guess(e, c)
        elif e.get("id") not in self.voided and c.get("confirm") == "clicked":
            if c.get("tool") == "resume":
                self._resume(c)
            else:
                self._click(e, c)

    def _night_guess(self, e: dict, c: dict) -> None:
        """A guess a night producer saved: an accept once it is old enough and not voided."""
        self.guess_of[e.get("id")] = p = c["producer"]
        if e.get("id") not in self.voided and (e.get("day") or "9") <= self.kept_day:
            self.said[p][e.get("id")] = "accept"

    def _resume(self, c: dict) -> None:
        if c.get("producer") in limits.PRODUCERS:
            self.said[c["producer"]] = {}  # counting starts again
            self.resumed.add(c["producer"])

    def _click(self, e: dict, c: dict) -> None:
        p = c.get("producer")
        if p not in limits.PRODUCERS:  # a click from before the stamp
            p = _legacy_producer(c)
        if p is None:
            return
        no = c.get("tool") == "dismiss" or c.get("op") == "reject"
        self.said[p][e.get("session") or e.get("id")] = "reject" if no else "accept"


def _legacy_producer(c: dict) -> str | None:
    """The producer of a click made before the app stamped one: a commit decision, or a dismiss of
    corrections, decisions or forget cards."""
    if c.get("tool") == "decide":
        return "decisions"
    if c.get("tool") == "dismiss" and c.get("id") in limits.LEGACY_DISMISS:
        return c.get("id")
    return None


def _paused_by_undos(seq: list[bool]) -> bool:
    """The night producers' own rule: UNDO_RUN rejects in a row, or over REJECT_SHARE of the last
    REJECT_OVER votes."""
    return (len(seq) >= limits.UNDO_RUN and all(seq[-limits.UNDO_RUN :])) or (
        len(seq) >= limits.REJECT_OVER
        and sum(seq[-limits.REJECT_OVER :]) > limits.REJECT_SHARE * limits.REJECT_OVER
    )


def _tally(producer: str, votes: dict, legacy: dict | None) -> dict:
    """{accept, reject, paused} of one producer; `legacy` is the counts to add, if any."""
    seq = [v == "reject" for v in votes.values()]
    n = {"accept": seq.count(False), "reject": seq.count(True)}
    if isinstance(legacy, dict):
        n = {k: n[k] + max(0, int(legacy.get(k) or 0)) for k in n}
    paused = n["accept"] + n["reject"] >= limits.PAUSE_AFTER and n["reject"] > n["accept"]
    if producer in limits.NIGHT:
        paused = paused or _paused_by_undos(seq)
    return {**n, "paused": paused}


def ledger(events, legacy: dict | None = None, now: dt.datetime | None = None) -> dict:
    """One fold for every producer: {producer: {accept, reject, paused}} since its latest clicked
    `resume`. Votes, in log order:
    - a Review click on its cards: the click's changes carry the `producer` the app stamped (one
      verdict per click, its session); before that stamp, a commit decision's `decide` and a
      `dismiss` of corrections, decisions or forget still count; a dismiss or a reject is a reject;
    - (NIGHT producers) a guess it saved: a reject when Undo voided it, an accept once it is
      KEEP_DAYS old and not voided.
    `legacy` ({producer: {accept, reject}}, night.ledger.legacy: meta.legacy_rr10) adds counts to
    a producer that has not been resumed yet. Paused: PAUSE_AFTER or more decided and rejects
    exceed accepts; for a NIGHT producer also `_paused_by_undos`."""
    events = list(events)
    votes = _Votes(events, now)
    votes.feed(events)
    old = legacy or {}
    return {
        p: _tally(p, said, None if p in votes.resumed else old.get(p))
        for p, said in votes.said.items()
    }


def answered_today(events, today: str, goals: set[str] = frozenset()) -> int:
    """The Today's 5 kinds of card (TODAY_CARDS) the user answered on `today`: one per
    app click, each its own session stamped with the card's kind (app/server.py `_click`).
    1b: a Still true clicked on a `goals` claim (the Still your goal? card) counts too: its
    reconfirm is a log event, which the session's stamp does not reach."""
    voided, said = changes._voided(events), set()
    for e in events:
        if e.get("day") != today or e.get("id") in voided:
            continue
        pl = changes._payload(e)
        c = pl.get("change") if e.get("kind") == "change" else None
        if (
            (
                isinstance(c, dict) and c.get("card") in limits.TODAY_CARDS and not c.get("auto")
            )  # Not a click
            or (
                e.get("kind") == "log"
                and pl.get("kind") == "reconfirm"
                and pl.get("confirm") == "clicked"
                and pl.get("claim") in goals
            )
        ):
            said.add(e.get("session"))
    return len(said)
