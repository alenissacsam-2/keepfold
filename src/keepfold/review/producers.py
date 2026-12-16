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


def ledger(events, legacy: dict | None = None, now: dt.datetime | None = None) -> dict:
    """RR-10, one fold for every producer: {producer: {accept, reject, paused}} since its
    latest clicked `resume`. Votes, in log order:
    - a Review click on its cards: the click's changes carry the `producer` the app stamped
      (one verdict per click, its session); before that stamp, a commit decision's `decide`
      and a `dismiss` of corrections, decisions or forget still count; a dismiss or a reject
      is a reject;
    - (NIGHT producers) a guess it saved: a reject when Undo voided it, an accept once it is
      KEEP_DAYS old and not voided (D8 §6.4).
    `legacy` ({producer: {accept, reject}}, night.ledger.legacy: meta.legacy_rr10) adds counts
    to a producer that has not been resumed yet. Paused: PAUSE_AFTER or more decided and
    rejects exceed accepts; for a NIGHT producer also PLAN §11's L1 rule (UNDO_RUN rejects in
    a row, or over REJECT_SHARE of the last REJECT_OVER)."""
    events = list(events)
    kept_day = local_day((now or dt.datetime.now(dt.UTC)) - dt.timedelta(days=limits.KEEP_DAYS))
    voided, said = changes._voided(events), {p: {} for p in limits.PRODUCERS}
    resumed, guess_of = set(), {}
    for e in events:
        if e.get("kind") == "void":
            if (p := guess_of.get(e.get("ref"))) and e.get("id") not in voided:
                said[p][e.get("id")] = "reject"  # Undo of a night guess
            continue
        c = changes._payload(e).get("change") if e.get("kind") == "change" else None
        if not isinstance(c, dict):
            continue
        if c.get("producer") in limits.NIGHT and _guess(c):
            guess_of[e.get("id")] = p = c["producer"]
            if e.get("id") not in voided and (e.get("day") or "9") <= kept_day:
                said[p][e.get("id")] = "accept"
            continue
        if e.get("id") in voided or c.get("confirm") != "clicked":
            continue
        if c.get("tool") == "resume":
            if c.get("producer") in limits.PRODUCERS:
                said[c["producer"]] = {}  # counting starts again
                resumed.add(c["producer"])
            continue
        p = c.get("producer")
        if p not in limits.PRODUCERS:  # a click from before the stamp
            p = (
                "decisions"
                if c.get("tool") == "decide"
                else c.get("id")
                if c.get("tool") == "dismiss" and c.get("id") in limits.LEGACY_DISMISS
                else None
            )
        if p is None:
            continue
        no = c.get("tool") == "dismiss" or c.get("op") == "reject"
        said[p][e.get("session") or e.get("id")] = "reject" if no else "accept"
    out = {}
    for p, votes in said.items():
        seq = [v == "reject" for v in votes.values()]
        n = {"accept": seq.count(False), "reject": seq.count(True)}
        if p not in resumed and isinstance(old := (legacy or {}).get(p), dict):
            n = {k: n[k] + max(0, int(old.get(k) or 0)) for k in n}
        paused = n["accept"] + n["reject"] >= limits.PAUSE_AFTER and n["reject"] > n["accept"]
        if p in limits.NIGHT:
            paused = (
                paused
                or (len(seq) >= limits.UNDO_RUN and all(seq[-limits.UNDO_RUN :]))
                or (
                    len(seq) >= limits.REJECT_OVER
                    and sum(seq[-limits.REJECT_OVER :]) > limits.REJECT_SHARE * limits.REJECT_OVER
                )
            )
        out[p] = {**n, "paused": paused}
    return out


def answered_today(events, today: str, goals: set[str] = frozenset()) -> int:
    """R3-4: the Today's 5 kinds of card (TODAY_CARDS) the user answered on `today`: one per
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
            )  # D1/D2: not a click
            or (
                e.get("kind") == "log"
                and pl.get("kind") == "reconfirm"
                and pl.get("confirm") == "clicked"
                and pl.get("claim") in goals
            )
        ):
            said.add(e.get("session"))
    return len(said)
