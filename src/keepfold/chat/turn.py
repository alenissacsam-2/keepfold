"""One chat turn end to end: `reply` runs the route, retrieve, prompt, stream and finish
stages over one shared state object, and `certainty` grades how sure the answer is."""

from __future__ import annotations

import re
import time
from datetime import date
from types import SimpleNamespace

from keepfold import ask, askfile, chat_facts, chat_study, events, localllm, semantic
from keepfold import query as qparse
from keepfold.dates import _when
from keepfold.index import _wrap
from keepfold.vault import Vault

from . import (
    chat_settings,
    day_digest,
    evidence,
    follow_ups,
    routing,
    site_lists,
    storage,
    turn_context,
)

__all__ = [
    "NO_ANSWER",
    "SEARCHED",
    "RESULTS",
    "NO_SEARCH_MODEL",
    "PARTIAL",
    "SAID_NOTHING",
    "CITE",
    "SYSTEM",
    "_EMPTY",
    "certainty",
    "_conflicts",
    "reply",
    "_route_stage",
    "_retrieve",
    "_prompt",
    "_stream",
    "_finish",
]

NO_ANSWER = "I don't know from your archive."

SEARCHED = 5  # pages listed as "searched, not cited" when the answer cites none

# CHATQ: with no local model the search results are the answer, as many as keepfold_recall
# lists; a model reads only the "passages" setting (5 by default: a 2B model's context)
RESULTS = 10

# the app's Chat only: semantic.NOT_SET_UP names a CLI command (fine for agents, not here)
NO_SEARCH_MODEL = (
    "Search by meaning is off: download the search model in Setup to find notes by meaning."
)

# SQ4: under a split question's other half, answered from its best page with no model
PARTIAL = {
    NO_SEARCH_MODEL: "Found by words only: the search model and a local model would "
    "answer this part in full (Setup).",
    ask.NO_MODEL: "A local model would answer this part in full (Setup).",
}

SAID_NOTHING = (
    "{model} gave no answer, twice. These are the pages it searched; open one to "
    "read it, or ask again in other words."
)

CITE = "\n\n(Answer from the passages above and cite each one you use as [n].)"  # 2B models forget

SYSTEM = ask.SYSTEM + (
    " Earlier messages are the conversation so far: use them to understand a "
    "follow-up question, but answer only from the passages in the latest "
    "message. Today is {today}."
)

# a data answer that found nothing: site_list, digest and `_nothing`, the study answers
_EMPTY = (
    "No sites are stored",
    "Browsing is switched off",
    "Keepfold has nothing",
    site_lists.NOTES_OFF,
    "No videos",
    "No liked songs",
    "Notes are switched off",
    chat_study.NO_STUDY,
    "No concepts yet",
)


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


def reply(
    vault: Vault,
    convo_id: str | None,
    text: str,
    runner,
    emit,
    cancel,
    settings: dict | None = None,
    today: date | None = None,
    files: list | None = None,
    pages: list | None = None,
) -> str:
    """One turn of chat `convo_id` (None: a new chat). Saves the question, retrieves, streams
    the answer through `emit`: {"t": "start", id, model}, {"t": "step", "s"} as it searches and
    as the model starts reading (the app shows each with a live count), {"t": "think"} while a
    reasoning model only thinks, {"t": "facts", facts} before any words of a typed data answer
    (`chat_facts`: count, first, last, timeline, about, compare, gaps; the model then only
    words them (a compare also reads each side's top page), or
    `chat_facts.say` does with no model; saved on the answer as `facts`), {"t": "tok", "s"}
    per piece, {"t": "src", sources: [{n, path, title, kind, at, len}] (the passages cited;
    `passage` shows one), searched (the same without n, when none is cited), coverage: {read,
    matched, more (true when a search was full: "matched" is a floor), also (names
    `relatives` added, when any)} when passages were searched (how many
    the model read of how many the search found; saved on the answer too), unquoted (quoted
    spans no cited passage holds, `ask.unquoted`; saved too) when any, certainty (`certainty`:
    exact, grounded, thin or none; saved too) unless stopped, horizon {first, last, months}
    ("YYYY-MM": `horizon`, what the search could read; saved as {first, last}) on an answer
    from the passage search, conflicts [{old, new}: {path, title, day}] when two pages it cited
    (read, when none cited) hold a recorded pair (`_conflicts`; saved too)}; {"t": "text", "s"}
    replaces the words so far (a loop cut, leaked tokens dropped, a retry). A model that says
    nothing is asked once more; still nothing, the answer is SAID_NOTHING with the pages it
    searched (saved with `unanswered`). A past date range (the question's or a follow-up's)
    that holds no page the search could read is answered at once by Keepfold (`_nothing`), with
    no search model or runner. Then {"t": "done", id, model, seconds, stopped,
    remembers (`remembers` of the chat now)}; or {"t": "err", code (not_set_up,
    no_local_model, no_answer), message}. A set `cancel` stops the stream; the partial answer
    is saved with `stopped: true`. Returns the chat id. `runner` is a local `localllm.Runner`
    or None; never a cloud one.

    `files` (C1, askfile): files attached in the app. Then every question searches them (no
    data answer): their matching chunks lead (at most askfile.LEAD) and the vault's passages
    fill the rest (none without the search model). A file is read only by a local runner: with
    none (or a refused setting) the answer is the askfile.SHOWN best passages under
    askfile.NO_MODEL (with askfile.LOCAL_ONLY first, once, when Chat's model is a cloud one),
    saved as their labels only, never the file's text.

    `pages` (UX-B): ids picked with "#", read as `picked_pages` reads them (an id Chat may not
    read now is dropped unread); they lead the passages as a file's do and, like a file,
    mean no data answer and no need of the search model."""
    if not isinstance(text, str) or not text.strip() or len(text) > storage.MAX_TEXT:
        raise ValueError(f"Type a message (up to {storage.MAX_TEXT:,} characters).")
    s = settings or chat_settings.get_settings()
    read = evidence.picked_pages(vault, pages, s["sources"]) if pages else []
    convo_id = convo_id or storage.new()
    msgs = storage.load(vault, convo_id)  # validates the id
    t0, today = time.monotonic(), today or turn_context._today()
    t = SimpleNamespace(
        vault=vault,
        id=convo_id,
        text=text,
        runner=runner,
        arg=runner,
        emit=emit,
        cancel=cancel,
        s=s,
        today=today,
        files=files,
        read=read,
        msgs=msgs,
    )
    if not _route_stage(t):
        return convo_id
    t.model = t.runner.model if t.passages and t.runner is not None else "Keepfold"
    msgs.append({"role": "user", "text": text.strip(), "ts": storage._now()})
    storage._save(vault, convo_id, msgs, s["history"])
    emit({"t": "start", "id": convo_id, "model": t.model})
    _retrieve(t)
    _prompt(t)
    _stream(t)
    _finish(t, t0)
    return convo_id


def _route_stage(t: SimpleNamespace) -> bool:
    """Turn `t`'s path, decided before `start` is sent: a data answer by code (`codes`,
    `listed`), a typed facts answer (`route`, `fq`) or the passage search (`passages`: `query`,
    `got`, `said`, two `searches`, a routed `front` half), and the runner it needs. Sends the
    err and returns False when the search model or a local runner is missing."""
    vault, text, s, msgs, today = t.vault, t.text, t.s, t.msgs, t.today
    files, read, runner, emit, convo_id = t.files, t.read, t.runner, t.emit, t.id
    prev = next((m["text"] for m in reversed(msgs) if m["role"] == "user"), "")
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
    # D20 T1: "before July 2026" starts on the first day the search can read (read only then)
    first, hd = (
        None,
        re.search(r"\bbefore\b", f"{text}\n{prev}", re.IGNORECASE)
        and day_digest._horizon_days(vault, s["sources"]),
    )
    try:
        first = date.fromisoformat(hd[0]) if hd else None
    except ValueError:  # an odd page day ("2026-13-40"): "before" is read as before T1
        pass
    got, said = _when(text, today, first), text
    item = follow_ups.picked(text, got, follow_ups.list_items(last), prev)
    leans = item is not None or follow_ups.follow_up(text, got)
    if leans and not got and prev and (got_prev := _when(prev, today, first)):
        got, said = got_prev, prev  # "which of those was hardest?": the last dates still hold
    query = f"{text.strip()}\n{item or prev}".strip() if leans else text.strip()
    # a site list or a study answer is read from Keepfold's own data with no model, so it needs
    # neither the search model nor a local runner; it keeps to its own dates (a follow-up's
    # borrowed ones are for passages only), and so does its step line
    own = got if said is text else None

    # which data answer, if any, is decided first and cheaply; it is read after `start` and its
    # step are sent, so the app shows the step (and Stop) while a heavy vault is counted
    # (an attached file is asked about: passages, never a data answer)
    # a two-part question ("what does X use and how many times did I visit Y?"; not one that
    # leans on the last turn): each half routed on its own, both by code, one in front of the
    # other half's passages, or two searches. A half that routes wins over the whole question
    # routing ("how many times did I visit X and how many times did I visit Y?")
    def half(h: str) -> routing.Route | None:
        return routing._route(vault, h, _when(h, today, first), today, not prev, s=s)

    split = (
        [(h, half(h)) for h in routing.halves(text, lambda h: half(h) is not None)]
        if not files and not read and not (leans and prev)
        else []
    )
    # a chat's first question leans on nothing: its "it" is its own ("..., and did I reverse it?")
    route = (
        None
        if files or read or any(r for _, r in split)
        else routing._route(vault, text, own, today, not prev, s=s, leans=leans and bool(prev))
    )
    split = split if route is None else []
    codes = (
        [route]
        if route and route.fq is None
        else [r for _, r in split]
        if split and all(r for _, r in split)
        else []
    )
    front = next((r for _, r in split if r), None) if split and not codes else None
    if front:  # the other half is searched alone, with its own dates
        query = said = next(h for h, r in split if r is None)
        got = _when(said, today, first)
    searches = (
        [
            (h, _when(h, today, first), n)
            for (h, _), n in zip(split, ((s["passages"] + 1) // 2, s["passages"] // 2), strict=True)
        ]
        if split and not codes and not front
        else None
    )
    fq = route.fq if route else None
    listed = "" if codes else None  # a data answer: filled in after its step
    passages = listed is None and fq is None  # the search model and a runner are needed
    searched_pages = passages  # the answer the horizon is for; sent with its sources
    days = None
    # a past range (pages are dated by when they were written: a future one keeps no page)
    # that holds no page the search could return is answered at once: no model, no embedder
    if passages and not files and not read and not split and got and got[0] <= today:
        days = day_digest._horizon_days(vault, s["sources"])
        end = min(got[1], today)
        if none := day_digest._nothing(got[0], end, days, today):
            codes, listed, passages = (
                [
                    routing.Route(
                        f"Searching your notes and browsing from {turn_context._span(got[0], end, today)}",
                        lambda: none,
                    )
                ],
                "",
                False,
            )
    blocked = None  # with a routed half: why its other half gets no model answer
    shown = None  # no local model: the search results are the answer (`ask.results`), and why
    if passages and not files and not read and semantic.embedder_at(vault.root) is None:
        if front is None:
            emit({"t": "err", "code": "not_set_up", "message": NO_SEARCH_MODEL, "id": convo_id})
            return False
        blocked = NO_SEARCH_MODEL
    if passages and not blocked and callable(runner) and not isinstance(runner, localllm.Runner):
        try:  # the app passes localllm.find: it may start LM Studio, so only when needed
            runner = runner()
        except ValueError as e:  # a refused localllm setting (cloud model, non-loopback url)
            if not files and front is None:
                runner, shown = None, str(e)
            else:
                runner, blocked = None, None if files else str(e)
    if passages and not blocked and shown is None and not turn_context._local(runner):
        if not files and front is None:
            runner, shown = None, ""
        else:  # a file never reaches any other runner: its passages are shown instead
            runner, blocked = None, None if files else ask.NO_MODEL
    if blocked:  # the routed half by code, and why the rest has no answer
        codes, listed, passages = [front], "", False
    vars(t).update(
        asked=routing._picked_named(text, item),  # the model's question (D20 P1)
        got=got,
        said=said,
        query=query,
        split=split,
        route=route,
        codes=codes,
        front=front,
        searches=searches,
        fq=fq,
        listed=listed,
        passages=passages,
        searched_pages=searched_pages,
        days=days,
        blocked=blocked,
        runner=runner,
        shown=shown,
        off=None,
    )
    return True


def _retrieve(t: SimpleNamespace) -> None:
    """Turn `t`'s data, after `start`: each code answer, sent as it is counted (`listed`,
    `parts`); a facts answer's `facts` and the pages read to word them (`word`: a model words
    them); or a routed half's `front_text` and the passages searched (`found`, with `stats`
    and `also` for the coverage line)."""
    vault, s, today, files, read, emit = t.vault, t.s, t.today, t.files, t.read, t.emit
    cancel, runner, route, fq, listed, codes = t.cancel, t.runner, t.route, t.fq, t.listed, t.codes
    blocked, front, got, said, query, split = t.blocked, t.front, t.got, t.said, t.query, t.split
    searches, model = t.searches, t.model
    found: list = []
    also: list = []  # people's names `relatives` added to the search
    stats: dict = {}  # ask._passages' match count, for the coverage line
    parts: list = []
    facts = None
    word = False  # a facts answer the model words (`_prompt`)
    max_tokens = chat_settings.LENGTH[s["length"]]
    front_text = ""  # a routed half's answer, in front of the other half's passages
    if listed is not None:
        for r in codes:
            emit({"t": "step", "s": r.step})
            listed = routing._by_code(vault, r, s["sources"], today)
            if cancel is not None and cancel.is_set():  # Stop while counting: nothing shown
                break
            if r.pages:  # its [n] follow the pages an earlier part cited
                at = len(found)
                listed = ask._CITE.sub(
                    lambda m, at=at: (
                        "[" + ", ".join(str(int(n) + at) for n in m[1].split(",")) + "]"
                    ),
                    listed,
                )
                found += r.pages
            piece = ("\n\n" if parts else "") + listed
            parts.append(piece)
            emit({"t": "tok", "s": piece})
        if blocked and parts:
            # SQ4: the other half from its best page's lead lines, cited after the routed half's
            lead = (
                ""
                if cancel is not None and cancel.is_set()
                else routing._leads(
                    top := routing._best_page(vault, said, got, s["sources"], today), len(found) + 1
                )
            )
            if lead:
                found += top
            parts.append(
                "\n\n" + (f"{lead}\n\n{PARTIAL.get(blocked, blocked)}" if lead else blocked)
            )
            emit({"t": "tok", "s": parts[-1]})
    elif fq is not None:
        emit({"t": "step", "s": route.step})
        facts = route.facts or chat_facts.facts(vault, fq, s["sources"])
        code = fq["kind"] in routing._BY_CODE and not chat_facts.empty(facts)
        if cancel is not None and cancel.is_set():
            pass
        elif (
            code
            or chat_facts.empty(facts)
            or (runner := turn_context._facts_runner(runner)) is None
        ):
            emit({"t": "facts", "facts": facts})  # before the words, for the facts box
            said = chat_facts.say(facts, today)
            if code:  # D20 §2.3 (b): the pages it is about, read to be cited
                found = routing._code_pages(vault, fq, facts, s["sources"], stats)
                if fq["kind"] == "about" and (more := routing._leads(found)):
                    said += "\n\n" + more  # D4: a line per page
            parts.append(said)
            emit({"t": "tok", "s": parts[0]})
        else:
            emit({"t": "facts", "facts": facts})
            if fq["kind"] == "compare":  # each side's top page, read from its start
                found = evidence._page_passages(
                    vault, [r["page"]["id"] for r in facts["rows"] if r["page"] and r["page"]["id"]]
                )
            model, max_tokens = runner.model, chat_settings.LENGTH["short"]  # 1 to 3 sentences
            emit(
                {
                    "t": "step",
                    "s": f"Wording the facts with {runner.model}"
                    + (f" and reading {len(found)} page{'s' * (len(found) != 1)}" if found else ""),
                }
            )
            word = True
    else:
        if front:
            emit({"t": "step", "s": front.step})
            if front.fq:
                facts = front.facts or chat_facts.facts(vault, front.fq, s["sources"])
                emit({"t": "facts", "facts": facts})
                front_text = "\n".join(chat_facts._lines(facts, today))
            else:  # its own [n] (a watch list's days) are not the passages' numbers
                front_text = ask._CITE.sub("", front.data())[: routing.FRONT_MAX]
        # pages are dated by when they were written: a future range ("tomorrow's exam") keeps
        # no page, so it does not narrow the search; a range running past today stops at today
        past = got and got[0] <= today
        names = ", ".join([*(f.name for f in files or []), *(p["title"] for p in read)])
        emit(
            {
                "t": "step",
                "s": "Searching "
                + (f"{names} and " if names else "")
                + "your notes and browsing"
                + (
                    f" from {turn_context._span(got[0], min(got[1], today), today)}" if past else ""
                ),
            }
        )
        hits = askfile.rank(files, query) if files else []
        if files and runner is None:  # no local model: the file's best passages, shown as found
            found = [askfile.passage(f, n, t) for _, _, f, n, t in hits[: askfile.SHOWN]]
        else:
            found = (
                read + [askfile.passage(f, n, t) for _, ok, f, n, t in hits if ok][: askfile.LEAD]
            )
            shown = t.shown is not None  # the results are listed, not read
            k = (RESULTS if shown else s["passages"]) - len(found)
            budget = RESULTS * ask.PASSAGE if shown else ask.BUDGET
            if k > 0 and (not (files or read) or semantic.embedder_at(vault.root) is not None):
                left = budget - sum(len(p["text"]) for p in found)
                seen = {p.get("key", p["path"]) for p in found}  # a visit: by its item
                # two halves: half the passages each, merged; a half leaning on the other
                # ("... and what course does he teach?") is searched with it
                for q, g, n in searches or [(query, got, k)]:
                    if searches and follow_ups.follow_up(q, g):
                        q = f"{q}\n{next(h for h, _ in split if h != q)}"
                    more = evidence.relatives(vault, q)  # "my sister": her name is searched too
                    also += [a for a in more if a not in also]
                    pg, st = g and g[0] <= today, {}
                    for p in ask._passages(
                        vault,
                        "\n".join([q, *more]),
                        n,
                        between=(g[0].isoformat(), min(g[1], today).isoformat()) if pg else None,
                        sources=s["sources"],
                        topic=follow_ups.topic(said if g is got else q, g[2]) if g else "",
                        stats=st,
                        reading=qparse.parse(q, today),  # its services
                        budget=budget,
                    ):
                        if p.get("key", p["path"]) in seen:
                            continue
                        if len(p["text"]) > left:  # the file's passages took their share
                            break
                        seen.add(p.get("key", p["path"]))
                        left -= len(p["text"])
                        found.append(p)
                    if "matched" in st:
                        stats["matched"] = stats.get("matched", 0) + st["matched"]
                    if st.get("more"):  # C14: a full search makes the whole count a floor
                        stats["more"] = True
            if files:
                stats["matched"] = stats.get("matched", 0) + sum(h[1] for h in hits)
    vars(t).update(
        found=found,
        also=also,
        stats=stats,
        parts=parts,
        facts=facts,
        word=word,
        max_tokens=max_tokens,
        front_text=front_text,
        model=model,
        runner=runner,
        listed=listed,
    )


def _prompt(t: SimpleNamespace) -> None:
    """Turn `t`'s `messages` for the model (facts to word, or the passages), or its answer
    when no model reads: a file's passages shown as found (saved as `kept`: their labels
    only), or NO_ANSWER."""
    vault, text, s, today, msgs, emit = t.vault, t.text, t.s, t.today, t.msgs, t.emit
    files, runner, found, parts, facts = t.files, t.runner, t.found, t.parts, t.facts
    t.messages = t.kept = None
    if t.listed is not None:
        pass
    elif t.fq is not None:
        if t.word:
            t.messages = [
                {
                    "role": "system",
                    "content": chat_facts.SYSTEM.format(today=f"{today:%A}, {today.isoformat()}"),
                },
                {"role": "user", "content": chat_facts.prompt(facts, found, text, today)},
            ]
    elif files and runner is None:
        said_once = askfile.cloud_set() and not all(f.told for f in files)
        for f in files if said_once else []:
            f.told = True
        head = [askfile.LOCAL_ONLY] * said_once + [askfile.NO_MODEL]
        parts.append(
            "\n\n".join(
                head
                + (
                    [
                        f"**{p['title']}** [{n}]\n{evidence._inert(p['text'])}"
                        for n, p in enumerate(found, 1)
                    ]
                    or [askfile.NO_MATCH]
                )
            )
        )
        emit({"t": "tok", "s": parts[0]})
        # the saved chat names the file's passages, never their text
        t.kept = "\n\n".join(
            head
            + (
                ["\n".join(f"- {p['title']} [{n}]" for n, p in enumerate(found, 1))]
                if found
                else [askfile.NO_MATCH]
            )
        )
    elif t.shown is not None:  # no local model: the search results, by code
        t.off = (
            None if t.shown else turn_context.model_off(t.arg, runner)
        )  # a refused setting: `shown` says
        parts.append(ask.results(found, text, today, t.shown, s["sources"], t.off is None))
        emit({"t": "tok", "s": parts[0]})
    elif not found and not t.front_text:
        parts.append(NO_ANSWER)
        emit({"t": "tok", "s": NO_ANSWER})
    else:
        emit(
            {
                "t": "step",
                "s": f"Reading {len(found)} page{'s' * (len(found) != 1)} with {runner.model}",
            }
        )
        me = turn_context.about(vault, s["sources"], today)
        # a routed half's answer goes first, as data the model words with the passages
        head = (
            _wrap("facts", "Facts computed by Keepfold:\n" + t.front_text) + "\n\n"
            if t.front_text
            else ""
        )
        # D20 M2: a range over before today asks what held then
        then = (
            (t.got[0].isoformat(), t.got[1].isoformat())
            if t.got and not t.searches and t.got[1] < today
            else None
        )
        t.messages = [
            {
                "role": "system",
                "content": SYSTEM.format(today=f"{today:%A}, {today.isoformat()}") + me,
            },
            *turn_context.history(msgs[:-1], s["sources"], len(me)),
            {
                "role": "user",
                "content": head + ask.prompt(found, t.asked, between=then, today=today) + CITE,
            },
        ]


def _stream(t: SimpleNamespace) -> None:
    """Streams turn `t`'s `messages` through its runner into `parts`: a loop cut to each line
    once, leaked tokens dropped, and asked once more when the model says nothing (or only
    [n], D20 M3)."""
    messages, runner, parts, emit, cancel = t.messages, t.runner, t.parts, t.emit, t.cancel
    if messages:
        thought = []

        def thinking():
            if not thought and not parts:
                thought.append(1)
                emit({"t": "think"})

        for attempt in range(2):  # a small model now and then says nothing: ask once more
            if attempt:
                if parts:  # only whitespace or leaked tokens came
                    parts.clear()
                    emit({"t": "text", "s": ""})
                emit({"t": "step", "s": f"{runner.model} said nothing; asking once more"})
            try:
                for piece in runner.stream(
                    messages,
                    temperature=t.s["temperature"],
                    max_tokens=t.max_tokens,
                    cancel=cancel,
                    on_thinking=thinking,
                ):
                    parts.append(piece)
                    emit({"t": "tok", "s": piece})
                    if "\n" in piece and turn_context._looping(
                        "".join(parts)
                    ):  # stop a loop, each line once
                        parts[:] = [turn_context._once("".join(parts))]
                        emit({"t": "text", "s": parts[0]})
                        break
            except OSError, ValueError:  # no answer, a timeout, a refused url
                pass
            said_raw = "".join(parts)
            if (said := localllm._clean(said_raw)) != said_raw.strip():  # a leaked </think>
                parts[:] = [said]
                emit({"t": "text", "s": said})
            # D20 M3: an answer of only [n] ("[3]") is no answer either
            if re.search(r"\w", ask._CITE.sub("", said)) or (
                cancel is not None and cancel.is_set()
            ):
                break


def _finish(t: SimpleNamespace, t0: float) -> None:
    """Turn `t`'s answer, its fallbacks (the facts in plain words, SAID_NOTHING) or the
    no_answer err; a model answer's [n] checked (`ask.check_cites`; changed words sent as a
    text event); then its sources, coverage, quote proof, certainty, conflicts and horizon,
    saved on the answer and sent as `src`, then `done`."""
    vault, text, s, today, msgs, emit = t.vault, t.text, t.s, t.today, t.msgs, t.emit
    cancel, convo_id, runner, found, facts = t.cancel, t.id, t.runner, t.found, t.facts
    listed, stats, also, front_text, days = t.listed, t.stats, t.also, t.front_text, t.days
    answer = "".join(t.parts).strip()
    stopped = cancel is not None and cancel.is_set()
    # only the model's words: Keepfold's own (a digest, a site list, its fallbacks) quote titles
    by_model = bool(answer) and t.messages is not None
    if not answer and not stopped and facts is not None:  # the model said nothing: plain words
        answer = chat_facts.say(facts, today)
        emit({"t": "tok", "s": answer})
    unanswered = not answer and not stopped and bool(found)
    if unanswered:  # still nothing: the pages it searched, listed below, instead of an error
        answer = SAID_NOTHING.format(model=runner.model)
        emit({"t": "tok", "s": answer})
    if not answer and not stopped:
        emit(
            {
                "t": "err",
                "code": "no_answer",
                "id": convo_id,
                "message": f"{runner.describe()} did not answer; try again.",
            }
        )
        return
    cited = ask.cites(answer)
    if not by_model and t.fq is not None and found and not cited:
        cited = set(range(1, len(found) + 1))  # D20 C2: a code page answer cites its pages
    if by_model:  # D20 C1-C3: the model's [n] checked against what it read, in code
        fixed, cited = ask.check_cites(
            answer, found, text, pages=t.fq is not None and t.fq["kind"] in chat_facts.PAGE_KINDS
        )
        if fixed != answer:
            answer = fixed
            emit({"t": "text", "s": answer})

    def pill(p):  # titles are untrusted page text: no links, images or markup
        return {
            "path": p["path"],
            "title": chat_study._title(p["title"]) or p["path"],
            "kind": p["kind"],
            "at": p.get("at", 0),
            "len": p.get("len", 0),
        }

    sources = [{"n": n, **pill(p)} for n, p in enumerate(found, 1) if n in cited]
    # a small model often cites nothing: then show what it read, marked as not cited
    searched = [] if sources else [pill(p) for p in found[:SEARCHED]]
    coverage = (
        {
            "read": len(found),
            "matched": stats["matched"],
            **({"more": True} if stats.get("more") else {}),
            **({"also": also} if also else {}),
        }
        if "matched" in stats
        else None
    )
    # quote proof: a quoted span must be in a cited passage (any read one when none is cited)
    unquoted = (
        ask.unquoted(
            answer,
            [
                text,
                *(
                    f"{p['title']}\n{p['text']}"
                    for n, p in enumerate(found, 1)
                    if n in cited or not sources
                ),
                *(chat_facts._lines(facts, today) if facts else []),
                front_text,
            ],
        )
        if by_model
        else []
    )
    sure = certainty(
        data=listed is not None or facts is not None,
        empty=listed.startswith(_EMPTY)
        if listed is not None
        else chat_facts.empty(facts)
        if facts is not None
        else not found,
        read=len(found),
        cited=len(sources),
        quoted=bool(ask.unquoted(answer, [])),  # every quote, none to match
        unquoted=bool(unquoted),
        unanswered=unanswered,
        stopped=stopped,
    )

    def side(p):
        return {"path": p["path"], "title": pill(p)["title"], "day": p.get("day") or ""}

    clash = [
        {"old": side(a), "new": side(b)}
        for a, b in _conflicts(
            vault, [p for n, p in enumerate(found, 1) if n in cited or not sources]
        )
    ]
    hz = (
        day_digest._horizon(
            days if days is not None else day_digest._horizon_days(vault, s["sources"])
        )
        if t.searched_pages
        else None
    )
    extra = {
        **({"certainty": sure} if sure else {}),
        **({"no_model": True} if t.shown is not None else {}),  # search results shown
        **({"horizon": {"first": hz["first"], "last": hz["last"]}} if hz else {}),
        **({"conflicts": clash} if clash else {}),
    }
    msgs.append(
        {
            "role": "assistant",
            "text": t.kept or answer,
            "ts": storage._now(),
            "sources": sources,
            **({"searched": searched} if searched else {}),
            **({"unquoted": unquoted} if unquoted else {}),
            **({"facts": facts} if facts is not None else {}),
            **({"coverage": coverage} if coverage else {}),
            "model": t.model,
            "switches": dict(s["sources"]),
            **({"unanswered": True} if unanswered else {}),
            **({"stopped": True} if stopped else {}),
            **extra,
        }
    )
    storage._save(vault, convo_id, msgs, s["history"])
    off = t.off  # no model wrote it: the line over it, sent only (it holds for now, not later)
    if off is None and t.messages is None and t.shown is None and not t.files and not stopped:
        off = turn_context.model_off(t.arg, t.runner)
    emit(
        {
            "t": "src",
            "sources": sources,
            "searched": searched,
            **({"unquoted": unquoted} if unquoted else {}),
            **({"coverage": coverage} if coverage else {}),
            **extra,
            **({"horizon": hz} if hz else {}),
            **({"model_off": off} if off else {}),
        }
    )
    emit(
        {
            "t": "done",
            "id": convo_id,
            "model": t.model,
            "stopped": stopped,
            "seconds": round(time.monotonic() - t0, 1),
            "remembers": turn_context.remembers(msgs, s["sources"]),
        }
    )
