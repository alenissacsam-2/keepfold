"""The second stage of a chat turn: the data, read after `start` is sent.

`_retrieve` fills the shared turn object `t` (see `turn.reply`) with what the answer is made
of: each code answer counted and sent as it is ready, a typed facts answer (and the pages read to
word it), or the passages the search found, with the coverage line's numbers. It decides nothing
about the path: `route_stage` did.
"""

from __future__ import annotations

from keepfold import ask, askfile, chat_facts, i18n, semantic
from keepfold import query as qparse

from . import chat_settings, evidence, follow_ups, routing, turn_context, turn_words

__all__ = ["_retrieve"]


def _retrieve(t) -> None:
    """Turn `t`'s data, after `start`: each code answer, sent as it is counted (`listed`,
    `parts`); a facts answer's `facts` and the pages read to word them (`word`: a model words
    them); or a routed half's `front_text` and the passages searched (`found`, with `stats`
    and `also` for the coverage line)."""
    t.found, t.also, t.stats, t.parts = [], [], {}, []  # `also`: names `relatives` added
    t.facts, t.word, t.front_text = None, False, ""  # `word`: a facts answer the model words
    t.max_tokens = chat_settings.LENGTH[t.s["length"]]
    if t.listed is not None:
        _answer_by_code(t)
    elif t.fq is not None:
        _answer_by_facts(t)
    else:
        _search(t)


# ---- a data answer by code ----


def _answer_by_code(t) -> None:
    """Each routed answer counted, cited [n] after the pages an earlier part cited, and sent;
    then, when a half is blocked, the other half from its best page."""
    emit, cancel = t.emit, t.cancel
    for r in t.codes:
        emit({"t": "step", "s": r.step})
        t.listed = routing._by_code(t.vault, r, t.s["sources"], t.today)
        if cancel is not None and cancel.is_set():  # Stop while counting: nothing shown
            break
        if r.pages:  # its [n] follow the pages an earlier part cited
            t.listed = _shift_cites(t.listed, len(t.found))
            t.found += r.pages
        piece = ("\n\n" if t.parts else "") + t.listed
        t.parts.append(piece)
        emit({"t": "tok", "s": piece})
    if t.blocked and t.parts:
        _blocked_half(t)


def _shift_cites(text: str, offset: int) -> str:
    """`text` with each citation [n] renumbered to [n + offset]."""
    return ask._CITE.sub(
        lambda m: "[" + ", ".join(str(int(n) + offset) for n in m[1].split(",")) + "]", text
    )


def _blocked_half(t) -> None:
    """The other half of a split question from its best page's lead lines, cited after the
    routed half's, with why it has no model answer."""
    cancel = t.cancel
    lead = (
        ""
        if cancel is not None and cancel.is_set()
        else routing._leads(
            top := routing._best_page(t.vault, t.said, t.got, t.s["sources"], t.today),
            len(t.found) + 1,
        )
    )
    if lead:
        t.found += top
    why = i18n.t(turn_words.PARTIAL.get(t.blocked, t.blocked))
    t.parts.append("\n\n" + (f"{lead}\n\n{why}" if lead else i18n.t(t.blocked)))
    t.emit({"t": "tok", "s": t.parts[-1]})


# ---- a typed facts answer ----


def _answer_by_facts(t) -> None:
    """A typed facts answer (count, first, last, timeline, about, compare, gaps): by code in
    Keepfold's words, or for the local model to word."""
    vault, fq, emit, cancel = t.vault, t.fq, t.emit, t.cancel
    emit({"t": "step", "s": t.route.step})
    t.facts = t.route.facts or chat_facts.facts(vault, fq, t.s["sources"])
    code = fq["kind"] in routing._BY_CODE and not chat_facts.empty(t.facts)
    if cancel is not None and cancel.is_set():
        return
    if not code and not chat_facts.empty(t.facts):
        t.runner = turn_context._facts_runner(t.runner)
    if code or chat_facts.empty(t.facts) or t.runner is None:
        _say_facts(t, code=code)
        return
    emit({"t": "facts", "facts": t.facts})
    if fq["kind"] == "compare":  # each side's top page, read from its start
        t.found = evidence._page_passages(
            vault, [r["page"]["id"] for r in t.facts["rows"] if r["page"] and r["page"]["id"]]
        )
    t.model, t.max_tokens = t.runner.model, chat_settings.LENGTH["short"]  # 1 to 3 sentences
    pages = f" and reading {len(t.found)} page{'s' * (len(t.found) != 1)}" if t.found else ""
    emit({"t": "step", "s": f"Wording the facts with {t.runner.model}{pages}"})
    t.word = True


def _say_facts(t, *, code: bool) -> None:
    """The facts in Keepfold's own words (no model); with `code`, the pages it is about, read to
    be cited."""
    t.emit({"t": "facts", "facts": t.facts})  # before the words, for the facts box
    said = chat_facts.say(t.facts, t.today)
    if code:
        t.found = routing._code_pages(t.vault, t.fq, t.facts, t.s["sources"], t.stats)
        if t.fq["kind"] == "about" and (more := routing._leads(t.found)):
            said += "\n\n" + more  # a line per page
    t.parts.append(said)
    t.emit({"t": "tok", "s": t.parts[0]})


# ---- the passage search ----


def _search(t) -> None:
    """The passages for a question no code answers: a routed half's data in front, then the
    pages the learner picked, attached files' passages and the vault's own."""
    if t.front:
        _front_data(t)
    _search_step(t)
    hits = askfile.rank(t.files, t.query) if t.files else []
    if t.files and t.runner is None:  # no local model: the file's best passages, shown as found
        t.found = [askfile.passage(f, n, text) for _, _, f, n, text in hits[: askfile.SHOWN]]
    else:
        t.found = (
            t.read + [askfile.passage(f, n, x) for _, ok, f, n, x in hits if ok][: askfile.LEAD]
        )
        _vault_passages(t)
    if t.files:
        t.stats["matched"] = t.stats.get("matched", 0) + sum(h[1] for h in hits)


def _front_data(t) -> None:
    """A routed half's answer as data for the model: its facts lines or its data text, cited
    numbers dropped (they are not the passages' numbers)."""
    front = t.front
    t.emit({"t": "step", "s": front.step})
    if front.fq:
        t.facts = front.facts or chat_facts.facts(t.vault, front.fq, t.s["sources"])
        t.emit({"t": "facts", "facts": t.facts})
        t.front_text = "\n".join(chat_facts._lines(t.facts, t.today))
    else:  # its own [n] (a watch list's days) are not the passages' numbers
        t.front_text = ask._CITE.sub("", front.data())[: routing.FRONT_MAX]


def _search_step(t) -> None:
    """The step line: what is searched, and the dates."""
    got, today = t.got, t.today
    # pages are dated by when they were written: a future range ("tomorrow's exam") keeps no
    # page, so it does not narrow the search; a range running past today stops at today
    past = got and got[0] <= today
    names = ", ".join([*(f.name for f in t.files or []), *(p["title"] for p in t.read)])
    span = f" from {turn_context._span(got[0], min(got[1], today), today)}" if past else ""
    named = f"{names} and " if names else ""
    t.emit({"t": "step", "s": f"Searching {named}your notes and browsing{span}"})


def _vault_passages(t) -> None:
    """The vault's passages after the picked pages and the files' (`t.found`), up to the
    passage count (or the result count with no model) and the character budget."""
    shown = t.shown is not None  # the results are listed, not read
    k = (turn_words.RESULTS if shown else t.s["passages"]) - len(t.found)
    budget = turn_words.RESULTS * ask.PASSAGE if shown else ask.BUDGET
    if k > 0 and (not (t.files or t.read) or semantic.embedder_at(t.vault.root) is not None):
        search = _PassageSearch(t, budget)
        # two halves: half the passages each, merged
        for q, g, n in t.searches or [(t.query, t.got, k)]:
            search.half(q, g, n)


class _PassageSearch:
    """The vault's passages added half by half until the character budget is spent."""

    def __init__(self, t, budget: int):
        self.t, self.budget = t, budget
        self.left = budget - sum(len(p["text"]) for p in t.found)
        self.seen = {p.get("key", p["path"]) for p in t.found}  # a visit: by its item

    def half(self, q: str, g, n: int) -> None:
        """Search `q` (a half leaning on the other, "... and what course does he teach?", is
        searched with it) in dates `g` for `n` passages, past the ones already found."""
        t = self.t
        if t.searches and follow_ups.follow_up(q, g):
            q = f"{q}\n{next(h for h, _ in t.split if h != q)}"
        more = evidence.relatives(t.vault, q)  # "my sister": her name is searched too
        t.also += [a for a in more if a not in t.also]
        pg, st = g and g[0] <= t.today, {}
        for p in ask._passages(
            t.vault,
            "\n".join([q, *more]),
            n,
            between=(g[0].isoformat(), min(g[1], t.today).isoformat()) if pg else None,
            sources=t.s["sources"],
            topic=follow_ups.topic(t.said if g is t.got else q, g[2]) if g else "",
            stats=st,
            reading=qparse.parse(q, t.today),  # its services
            budget=self.budget,
        ):
            if p.get("key", p["path"]) in self.seen:
                continue
            if len(p["text"]) > self.left:  # the file's passages took their share
                break
            self.seen.add(p.get("key", p["path"]))
            self.left -= len(p["text"])
            t.found.append(p)
        if "matched" in st:
            t.stats["matched"] = t.stats.get("matched", 0) + st["matched"]
        if st.get("more"):  # a full search makes the whole count a floor
            t.stats["more"] = True
