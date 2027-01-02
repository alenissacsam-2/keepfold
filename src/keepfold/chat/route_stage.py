"""The first stage of a chat turn: which path the question takes, decided before `start` is sent.

`_route_stage` reads the question (its dates, a follow-up's borrowed context, a picked list
item), routes it (a data answer by code, a typed facts answer, or the passage search, alone or
as the two halves of a question) and finds the runner the path needs. It fills the shared turn
object `t` (see `turn.reply`) and sends the error and returns False when the search model or
a local runner is missing.
"""

from __future__ import annotations

import re
from datetime import date

from keepfold import ask, localllm, semantic
from keepfold.dates import _when

from . import day_digest, follow_ups, routing, turn_context, turn_words

__all__ = ["_route_stage"]


def _route_stage(t) -> bool:
    """Turn `t`'s path, decided before `start` is sent: a data answer by code (`codes`,
    `listed`), a typed facts answer (`route`, `fq`) or the passage search (`passages`: `query`,
    `got`, `said`, two `searches`, a routed `front` half), and the runner it needs. Sends the
    err and returns False when the search model or a local runner is missing."""
    _read_question(t)
    _route_question(t)
    _nothing_stored(t)
    if not _pick_runner(t):
        return False
    t.asked = routing._picked_named(t.text, t.item)  # the model's question
    t.off = None
    return True


def _read_question(t) -> None:
    """The question's dates, the list item it picks and what it leans on: sets `prev`, `first`,
    `item`, `leans`, `got`, `said`, `query` and `own` (the question's own dates)."""
    text, s, msgs, today = t.text, t.s, t.msgs, t.today
    t.prev = next((m["text"] for m in reversed(msgs) if m["role"] == "user"), "")
    # the last answer as the model would still see it (`history`): its list, if any, is what
    # "the second one" points at
    last = next(
        (
            m["text"]
            for m in reversed(msgs)
            if m["role"] == "assistant"
            and not m.get("unanswered")
            and not turn_context._made_with_off(m, s["sources"])
        ),
        "",
    )
    t.first = _before_day(t, text, t.prev)
    t.got, t.said = _when(text, today, t.first), text
    t.item = follow_ups.picked(text, t.got, follow_ups.list_items(last), t.prev)
    t.leans = t.item is not None or follow_ups.follow_up(text, t.got)
    if t.leans and not t.got and t.prev and (got_prev := _when(t.prev, today, t.first)):
        t.got, t.said = got_prev, t.prev  # "which of those was hardest?": the last dates still hold
    t.query = f"{text.strip()}\n{t.item or t.prev}".strip() if t.leans else text.strip()
    # a site list or a study answer is read from Keepfold's own data with no model, so it needs
    # neither the search model nor a local runner; it keeps to its own dates (a follow-up's
    # borrowed ones are for passages only), and so does its step line
    t.own = t.got if t.said is text else None


def _before_day(t, text: str, prev: str) -> date | None:
    """The first day the search can read, when the question says "before": "before July 2026"
    starts there (read only then)."""
    days = re.search(r"\bbefore\b", f"{text}\n{prev}", re.IGNORECASE) and day_digest._horizon_days(
        t.vault, t.s["sources"]
    )
    try:
        return date.fromisoformat(days[0]) if days else None
    except ValueError:  # an odd page day ("2026-13-40"): "before" is read as before the first
        return None


def _route_question(t) -> None:
    """Which data answer, if any, is decided first and cheaply; it is read after `start` and its
    step are sent, so the app shows the step (and Stop) while a heavy vault is counted. Sets
    `split`, `route`, `codes`, `front`, `searches`, `fq`, `listed`, `passages`, `searched_pages`
    and `days`."""
    split = _split_routes(t)
    # a chat's first question leans on nothing: its "it" is its own ("..., and did I reverse it?")
    route = (
        None
        if t.files or t.read or any(r for _, r in split)
        else routing._route(
            t.vault,
            t.text,
            t.own,
            t.today,
            not t.prev,
            s=t.s,
            leans=t.leans and bool(t.prev),
        )
    )
    t.split = split if route is None else []
    t.route = route
    t.codes = (
        [route]
        if route and route.fq is None
        else [r for _, r in t.split]
        if t.split and all(r for _, r in t.split)
        else []
    )
    t.front = next((r for _, r in t.split if r), None) if t.split and not t.codes else None
    if t.front:  # the other half is searched alone, with its own dates
        t.query = t.said = next(h for h, r in t.split if r is None)
        t.got = _when(t.said, t.today, t.first)
    t.searches = _two_searches(t)
    t.fq = route.fq if route else None
    t.listed = "" if t.codes else None  # a data answer: filled in after its step
    t.passages = t.listed is None and t.fq is None  # the search model and a runner are needed
    t.searched_pages = t.passages  # the answer the horizon is for; sent with its sources
    t.days = None


def _split_routes(t) -> list:
    """[(half, its route or None)] of a two-part question ("what does X use and how many times
    did I visit Y?"; not one that leans on the last turn): each half routed on its own, both by
    code, one in front of the other half's passages, or two searches. A half that routes wins
    over the whole question routing ("how many times did I visit X and how many times did I
    visit Y?"). [] for any other question."""
    if t.files or t.read or (t.leans and t.prev):
        return []

    def half(h: str):
        return routing._route(t.vault, h, _when(h, t.today, t.first), t.today, not t.prev, s=t.s)

    return [(h, half(h)) for h in routing.halves(t.text, lambda h: half(h) is not None)]


def _two_searches(t):
    """[(half, its dates, passages)] for two halves searched alone, each half the passages;
    None when the question is not a split one, or a half is answered by code."""
    if not (t.split and not t.codes and not t.front):
        return None
    passages = t.s["passages"]
    return [
        (h, _when(h, t.today, t.first), n)
        for (h, _), n in zip(t.split, ((passages + 1) // 2, passages // 2), strict=True)
    ]


def _nothing_stored(t) -> None:
    """A past range (pages are dated by when they were written: a future one keeps no page)
    that holds no page the search could return is answered at once: no model, no embedder."""
    got, today = t.got, t.today
    if not (t.passages and not t.files and not t.read and not t.split and got and got[0] <= today):
        return
    t.days = day_digest._horizon_days(t.vault, t.s["sources"])
    end = min(got[1], today)
    if (none := day_digest._nothing(got[0], end, t.days, today)) and not day_digest.claim_held(
        t.vault, got[0], end, t.s["sources"], today
    ):  # a claim true then is a page "held" in the range, though none was written in it
        span = turn_context._span(got[0], end, today)
        step = f"Searching your notes and browsing from {span}"
        t.codes, t.listed, t.passages = [routing.Route(step, lambda: none)], "", False


def _pick_runner(t) -> bool:
    """The runner the passage search needs, or why it has none: sets `blocked` (why a routed
    half's other half gets no model answer), `shown` (no local model: the search results are the
    answer, and why) and `runner`. Sends the error and returns False when the search model is
    missing and nothing answers by code."""
    blocked = shown = None
    if t.passages and not t.files and not t.read and semantic.embedder_at(t.vault.root) is None:
        if t.front is None:
            if _answer_without_topic(t):
                return True
            t.emit(
                {
                    "t": "err",
                    "code": "not_set_up",
                    "message": turn_words.NO_SEARCH_MODEL,
                    "id": t.id,
                }
            )
            return False
        blocked = turn_words.NO_SEARCH_MODEL
    if t.passages and not blocked:
        t.runner, shown, blocked = _local_runner(t)
        if shown is not None and _answer_without_topic(t):
            return True
    if blocked:  # the routed half by code, and why the rest has no answer
        t.codes, t.listed, t.passages = [t.front], "", False
    t.blocked, t.shown = blocked, shown
    return True


def _answer_without_topic(t) -> bool:
    """With no local model (or no search model), a question of only scaffold words ("what did I
    do lately?") is answered by code (`routing.scaffold_route`): there is nothing to search for,
    and the pages that hold "start" or "recently" are noise. True when it was."""
    if t.front is not None or t.files or t.read or (t.leans and t.prev):
        return False
    if (route := routing.scaffold_route(t.vault, t.text, t.today, s=t.s)) is None:
        return False
    t.codes, t.listed, t.passages, t.blocked, t.shown = [route], "", False, None, None
    return True


def _local_runner(t):
    """(runner, shown, blocked): the local runner `t.runner` stands for, or None with `shown`
    (the reason, for the search results) or `blocked` (the reason, for the half's other half)."""
    runner, shown, blocked = _called_runner(t)
    if not blocked and shown is None and not turn_context._local(runner):
        if not t.files and t.front is None:
            runner, shown = None, ""
        else:  # a file never reaches any other runner: its passages are shown instead
            runner, blocked = None, None if t.files else ask.NO_MODEL
    return runner, shown, blocked


def _called_runner(t):
    """`t.runner` as a runner: the app passes `localllm.find`, which may start LM Studio, so it
    is called only when needed. (runner, shown, blocked) as `_local_runner`; a refused
    localllm setting (a cloud model, a non-loopback url) gives no runner."""
    runner, shown, blocked = t.runner, None, None
    if callable(runner) and not isinstance(runner, localllm.Runner):
        try:
            runner = runner()
        except ValueError as e:
            if not t.files and t.front is None:
                runner, shown = None, str(e)
            else:
                runner, blocked = None, None if t.files else str(e)
    return runner, shown, blocked
