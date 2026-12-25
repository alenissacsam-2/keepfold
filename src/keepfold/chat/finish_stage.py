"""The last stage of a chat turn: the answer's checks, what is saved and what is sent.

`_finish` takes the streamed (or coded) answer of the shared turn object `t` (see `turn.reply`):
its fallbacks (the facts in plain words, `SAID_NOTHING`, the `no_answer` error), the model's [n]
checked against what it read, then the sources, coverage, quote proof, certainty, conflicts and
horizon; it saves the answer and sends `src`, then `done`. `certainty` grades how sure an answer
is from what is already known, with no model call.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

from keepfold import ask, chat_facts, chat_study, events, i18n
from keepfold.vault import Vault

from . import day_digest, storage, turn_context, turn_words

__all__ = ["certainty", "_conflicts", "_finish"]


def certainty(
    *,
    data: bool = False,
    empty: bool = False,
    read: int = 0,
    cited: int = 0,
    quoted: bool = False,
    unquoted: bool = False,
    unanswered: bool = False,
    stopped: bool = False,
) -> str | None:
    """How far an answer can be trusted, from what `reply` already knows (no model call):

    | answer                                                         | certainty  |
    |----------------------------------------------------------------|------------|
    | stopped                                                        | None       |
    | nothing found, an empty data/facts answer, a switch off        | "none"     |
    | a data or facts answer counted by code, with a result          | "exact"    |
    | model: unanswered, cites nothing, or a quote no passage holds  | "thin"     |
    | model: cites, quotes at least one span, every quote found      | "exact"    |
    | model: cites, no quote, read 2+ passages                       | "grounded" |
    | model: cites, no quote, read 1 passage                         | "thin"     |

    `data`: counted by code (site list, digest, study answer, chat_facts); `empty`: it (or the
    search) found nothing; `read`/`cited`: passages; `quoted`/`unquoted`: any quoted span /
    any one no passage holds (`ask.unquoted`)."""
    if stopped:
        return None
    if empty:
        return "none"
    if data:
        return "exact"
    if unanswered or not cited or unquoted:
        return "thin"
    if quoted:
        return "exact"
    return "grounded" if read >= 2 else "thin"


def _conflicts(vault: Vault, ps: list[dict]) -> list[tuple[dict, dict]]:
    """[(old passage, new passage)] for each two of `ps` whose me/ pages hold a recorded pair
    (claims.recorded_pairs: `update_of`, `supersedes`), once per two pages: the newer is the
    later day, a tie the recorded direction."""
    from pathlib import PurePosixPath

    me = {PurePosixPath(p["path"]).stem: p for p in ps if p["path"].startswith("me/")}
    if len(me) < 2:  # the event log is read only when a pair could be there
        return []
    from keepfold import claims

    pairs, _ = claims.recorded_pairs(events.EventLog(vault).iter_events())
    out, seen = [], set()
    for old, new, *_ in pairs.values():
        a, b = me.get(old[0]), me.get(new[0])
        if a is None or b is None or a is b or (two := frozenset((a["path"], b["path"]))) in seen:
            continue
        seen.add(two)
        out.append((b, a) if (a.get("day") or "") > (b.get("day") or "") else (a, b))
    return out


def _finish(t, t0: float) -> None:
    """Turn `t`'s answer, its fallbacks (the facts in plain words, SAID_NOTHING) or the
    no_answer err; a model answer's [n] checked (`ask.check_cites`; changed words sent as a
    text event); then its sources, coverage, quote proof, certainty, conflicts and horizon,
    saved on the answer and sent as `src`, then `done`."""
    f = _final_answer(t)
    if f is None:
        return
    f.sources, f.searched = _sources(t, f)
    f.coverage = _coverage(t)
    f.unquoted = _unquoted(t, f)
    f.sure = _certainty(t, f)
    f.clash = _clashes(t, f)
    f.horizon = _horizon(t)
    f.extra = _extra(t, f)
    _save_answer(t, f)
    _send_end(t, f, t0)


def _final_answer(t) -> SimpleNamespace | None:
    """The answer text and how it came: `answer`, `stopped`, `by_model` (only the model's words:
    Keepfold's own, a digest, a site list or a fallback, quote titles), `unanswered` and `cited`
    (the [n] it cites). None, after the `no_answer` err, when there is nothing to show."""
    answer = "".join(t.parts).strip()
    stopped = t.cancel is not None and t.cancel.is_set()
    by_model = bool(answer) and t.messages is not None
    if not answer and not stopped and t.facts is not None:  # the model said nothing: plain words
        answer = chat_facts.say(t.facts, t.today)
        t.emit({"t": "tok", "s": answer})
    unanswered = not answer and not stopped and bool(t.found)
    if unanswered:  # still nothing: the passages it read, shown as found, not an error
        answer = _passages_instead(t)
        t.emit({"t": "tok", "s": answer})
    if not answer and not stopped:
        t.emit(
            {
                "t": "err",
                "code": "no_answer",
                "id": t.id,
                "message": f"{t.runner.describe()} did not answer; try again.",
            }
        )
        return None
    cited = ask.cites(answer)
    if not by_model and t.fq is not None and t.found and not cited:
        cited = set(range(1, len(t.found) + 1))  # a code page answer cites its pages
    if by_model:  # the model's [n] checked against what it read, in code
        kinds = t.fq is not None and t.fq["kind"] in chat_facts.PAGE_KINDS
        fixed, cited = ask.check_cites(answer, t.found, t.text, pages=kinds)
        if fixed != answer:
            answer = fixed
            t.emit({"t": "text", "s": answer})
    return SimpleNamespace(
        answer=answer, stopped=stopped, by_model=by_model, unanswered=unanswered, cited=cited
    )


def _passages_instead(t) -> str:
    """The model said nothing twice: why, then the passages it read as a result list (cited
    [n], so they show as sources)."""
    said = i18n.t(turn_words.SAID_NOTHING).format(model=t.runner.model)
    shown = ask.results(t.found, t.text, t.today, "", t.s["sources"], False, i18n.t)
    return f"{said}\n\n{shown}" if t.found else said  # results() drops noise from found


def _pill(p: dict) -> dict:
    """A passage as the app lists it; titles are untrusted page text: no links, images or
    markup."""
    return {
        "path": p["path"],
        "title": chat_study._title(p["title"]) or p["path"],
        "kind": p["kind"],
        "at": p.get("at", 0),
        "len": p.get("len", 0),
    }


def _sources(t, f) -> tuple[list[dict], list[dict]]:
    """(the cited passages with their [n], the passages read when none is cited)."""
    sources = [{"n": n, **_pill(p)} for n, p in enumerate(t.found, 1) if n in f.cited]
    # a small model often cites nothing: then show what it read, marked as not cited
    searched = [] if sources else [_pill(p) for p in t.found[: turn_words.SEARCHED]]
    return sources, searched


def _coverage(t) -> dict | None:
    """How many passages the model read of how many matched (`more`: the search was full, so
    the count is a floor), and the names `relatives` added."""
    if "matched" not in t.stats:
        return None
    return {
        "read": len(t.found),
        "matched": t.stats["matched"],
        **({"more": True} if t.stats.get("more") else {}),
        **({"also": t.also} if t.also else {}),
    }


def _unquoted(t, f) -> list:
    """The quoted spans of a model's answer that no cited passage holds (any read one when none
    is cited)."""
    if not f.by_model:
        return []
    return ask.unquoted(
        f.answer,
        [
            t.text,
            *(
                f"{p['title']}\n{p['text']}"
                for n, p in enumerate(t.found, 1)
                if n in f.cited or not f.sources
            ),
            *(chat_facts._lines(t.facts, t.today) if t.facts else []),
            t.front_text,
        ],
    )


def _certainty(t, f) -> str | None:
    """`certainty` of this answer."""
    if t.listed is not None:
        empty = t.listed.startswith(turn_words._EMPTY)
    elif t.facts is not None:
        empty = chat_facts.empty(t.facts)
    else:
        empty = not t.found
    return certainty(
        data=t.listed is not None or t.facts is not None,
        empty=empty,
        read=len(t.found),
        cited=len(f.sources),
        quoted=bool(ask.unquoted(f.answer, [])),  # every quote, none to match
        unquoted=bool(f.unquoted),
        unanswered=f.unanswered,
        stopped=f.stopped,
    )


def _clashes(t, f) -> list[dict]:
    """[{old, new}] for two cited pages (read, when none cited) that hold a recorded pair."""

    def side(p):
        return {"path": p["path"], "title": _pill(p)["title"], "day": p.get("day") or ""}

    read = [p for n, p in enumerate(t.found, 1) if n in f.cited or not f.sources]
    return [{"old": side(a), "new": side(b)} for a, b in _conflicts(t.vault, read)]


def _horizon(t) -> dict | None:
    """What the search could read ({first, last, months}), for an answer from the passage
    search."""
    if not t.searched_pages:
        return None
    days = t.days if t.days is not None else day_digest._horizon_days(t.vault, t.s["sources"])
    return day_digest._horizon(days)


def _extra(t, f) -> dict:
    """The answer's certainty, no-model flag, horizon and conflicts, as saved and as sent."""
    hz = f.horizon
    return {
        **({"certainty": f.sure} if f.sure else {}),
        **({"no_model": True} if t.shown is not None else {}),  # search results shown
        **({"horizon": {"first": hz["first"], "last": hz["last"]}} if hz else {}),
        **({"conflicts": f.clash} if f.clash else {}),
    }


def _save_answer(t, f) -> None:
    """Add the answer to the chat and save it."""
    t.msgs.append(
        {
            "role": "assistant",
            "text": t.kept or f.answer,
            "ts": storage._now(),
            "sources": f.sources,
            **({"searched": f.searched} if f.searched else {}),
            **({"unquoted": f.unquoted} if f.unquoted else {}),
            **({"facts": t.facts} if t.facts is not None else {}),
            **({"coverage": f.coverage} if f.coverage else {}),
            "model": t.model,
            "switches": dict(t.s["sources"]),
            **({"unanswered": True} if f.unanswered else {}),
            **({"stopped": True} if f.stopped else {}),
            **({"saved": t.saved} if getattr(t, "saved", None) else {}),
            **f.extra,
        }
    )
    storage._save(t.vault, t.id, t.msgs, t.s["history"])


def _send_end(t, f, t0: float) -> None:
    """The `src` event (sources, coverage, quote proof, certainty, horizon, and the line over an
    answer no model wrote), then `done`."""
    off = t.off  # no model wrote it: the line over it, sent only (it holds for now, not later)
    if off is None and t.messages is None and t.shown is None and not t.files and not f.stopped:
        off = turn_context.model_off(t.arg, t.runner)
    t.emit(
        {
            "t": "src",
            "sources": f.sources,
            "searched": f.searched,
            **({"unquoted": f.unquoted} if f.unquoted else {}),
            **({"coverage": f.coverage} if f.coverage else {}),
            **f.extra,
            **({"horizon": f.horizon} if f.horizon else {}),
            **({"model_off": off} if off else {}),
        }
    )
    t.emit(
        {
            "t": "done",
            "id": t.id,
            "model": t.model,
            "stopped": f.stopped,
            "seconds": round(time.monotonic() - t0, 1),
            "remembers": turn_context.remembers(t.msgs, t.s["sources"]),
        }
    )
