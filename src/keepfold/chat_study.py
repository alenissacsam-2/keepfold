"""Chat's study questions ("what should I study today?", "what's due?", "where am I weak?",
"what did I study yesterday?", "how am I doing?") answered from Keepfold's own learner model,
never from a few retrieved passages and never by a model. Each answer reuses the planner and
the levels fold, hides what the planner hides (private domains, areas, concepts, tracks and
mistake notes) unless Chat's `private` switch is on (the local model may read them; today's
plan still hides them, as planner.today does) and shows state words, never internal numbers.
Anything else is None, so the passages and the local model answer it."""

from __future__ import annotations

import calendar
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from keepfold import chat_paths, levels, planner, render, trust
from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.textnorm import WORD_RE, normalize_for_search
from keepfold.vault import Vault

_MD = re.compile(r"[*_`\[\]<>#|]")  # Chat renders **bold**, `code` and [n]: titles stay text
SHOWN = 15
_STATES: dict = {}  # vault root -> (the fold's inputs, its states): callers never change them

_LEAD = r"(?:(?:so|ok|okay|hey|hi|keepfold|please|and|then|now|alright)\s+)*"
_TAIL = r"(?:\s+(?:please|then|now|right now|today|for today|so far|overall|again))*"
_STUDY = r"(?:study|learn|work on|practi[cs]e|focus on)"
_ASKS = {
    "plan": [
        rf"what should i {_STUDY}(?: next| first)?",
        rf"what (?:do|can) i {_STUDY}(?: next)?",
        r"what is (?:my|the) (?:study )?plan",
        r"(?:show|give|tell)(?: me)? (?:my|the) (?:study )?plan",
        r"(?:my |the )?(?:study )?plan|today'?s (?:study )?plan",
        r"what is on (?:my|the) plan",
    ],
    "due": [
        r"what is due(?: for (?:review|revision))?",
        r"(?:is )?anything due(?: for (?:review|revision))?",
        r"what (?:should|do|must) i (?:review|revise)",
        r"what do i (?:need|have) to (?:review|revise)",
        r"what needs (?:review|reviewing|revision|revising|a refresh|refreshing)",
        r"what (?:reviews|concepts|topics) are due",
        r"what are my (?:reviews|due reviews|due concepts|due topics)",
    ],
    "weak": [
        r"what are my weak(?:est)? (?:topics|areas|concepts|spots|points|subjects)",
        r"(?:which|what) (?:topics|areas|concepts|subjects) am i weak(?:est)? (?:at|in|on)"
        r"(?: or (?:need|have) to (?:refresh|review|revise))?",
        r"where am i weak(?:est)?|what am i weak(?:est)? (?:at|in|on)",
        r"what are my weak(?:ness|nesse)s|what am i bad at|what do i struggle with",
        r"what mistakes do i keep making|what do i keep getting wrong",
        r"what (?:are|were) my (?:(?:common|recurring|repeated|frequent|open|recent|usual) )?"
        r"mistakes",
        r"what (?:open )?mistakes do i (?:still )?(?:need|have) to fix",
    ],
    # "which concepts are solid?": the concepts the fold puts in one state (_STATE_WORD)
    "state": [
        r"(?:which|what) (?:topics|concepts|subjects) (?:are|am i) (?:solid|learning|unverified"
        r"|not started|due for a refresh|in need of a refresh)",
    ],
    "progress": [
        r"how am i (?:doing|progressing)(?: (?:with|in|on) (?:my )?(?:studies|studying|learning"
        r"|prep|preparation))?",
        r"how is my (?:progress|studying|learning|prep|preparation)(?: going)?",
        r"how are my studies going|what is my progress|my progress|progress report",
        r"(?:show|give|tell)(?: me)? my progress|how far (?:have i got|am i)",
    ],
}
_ASKS = {k: re.compile(_LEAD + "(?:" + "|".join(v) + ")" + _TAIL) for k, v in _ASKS.items()}
# the question with its date phrase cut out; a topic left over ("what did I study about
# graphs yesterday?") does not match, so the passages answer it
_RANGE = re.compile(
    _LEAD + r"(?:(?:what|which (?:topics|concepts)) (?:did|have) i (?:study"
    r"|studied|practi[cs]ed?|revised?|reviewed|review|worked on|work on)"
    r"|what was i (?:studying|practi[cs]ing|revising|reviewing)"
    # "what skills did I learn today?": what was learnt, not the whole day
    r"|(?:what|which) (?:skills?|topics?|concepts?|subjects?) (?:did|have) i "
    r"(?:learn|learned|learnt|pick up|picked up|study|studied|practi[cs]ed?"
    r"|revised?|reviewed|review))"
)
# "what did I do yesterday?", "summarize my week", "recap last week", "what have I been up to?":
# the question with its date phrase cut out, as _RANGE. Without a date phrase, "my day" is today,
# and "my week" or "what have I been up to" this week; any other leftover word ("what did I do
# on reddit yesterday?", "summarize this article") does not match.
_DIGEST = re.compile(
    _LEAD + r"(?:(?P<upto>what (?:have|had) i been (?:up to|doing)|what was i (?:up to|doing))"
    r"|what did i do|what (?:have|had) i done|what happened|did i do anything"
    r"|(?:tell me |show me |list )?(?:what|everything|anything|all) (?:that )?i (?:did|have done"
    r"|had done|was doing|have been doing|was up to)"
    r"|what (?:did|have|had) i (?:learn|learned|learnt)"  # studied and browsed: the digest
    r"|(?:can you |could you )?(?:summari[sz]e|recap|sum up)(?: for me)?"
    r"(?: what i (?:worked on|did|studied|was doing))?"
    r"|(?:give|show|tell)(?: me)? (?:a |my )?(?:quick |short |brief )?(?:summary|recap|rundown"
    r"|digest)|(?:a |my )?(?:quick |short |brief )?(?:summary|recap|digest))"
    r"(?: (?:of|in|on|over|during|for|from|across|with))?(?: (?:my|the))?(?: (?P<unit>day|week))?"
    + _TAIL
)
# "what's next?" opens a chat with the plan; mid-chat it asks about the last answer
_NEXT = re.compile(_LEAD + r"what (?:is )?next" + _TAIL)
_RECENT = timedelta(days=366)  # a digest ends within the last year; older is history
NO_STUDY = "Keepfold has no study recorded"
NO_PATH = "Keepfold has no study path"
NO_TOPIC = (
    "I can't tell what you want to look up from those words, and no local model is on to read "
    "your notes. Without one I can answer what you started or are studying, what is due, your "
    "weak spots and what you did on a day. The closest is what you started lately:"
)
STEP = {
    "plan": "Reading your study plan",
    "due": "Reading your due reviews",
    "weak": "Reading your weak spots and mistakes",
    "range": "Reading what you studied",
    "progress": "Reading your progress",
    "state": "Reading your learning states",
    "paths": "Reading your study paths",
    "path": "Reading your study paths",
}
_STATE_WORD = {
    "solid": "solid",
    "learning": "learning",
    "unverified": "unverified",
    "not started": "not_started",
    "refresh": "needs_refresh",
}


def _norm(text: str) -> str:
    s = text.lower().replace("’", "'")
    s = re.sub(r"[^\w' ]+", " ", s)
    for short, long in (
        (r"what'?s", "what is"),
        (r"how'?s", "how is"),
        (r"i'?m", "i am"),
        (r"(what|which) all", r"\1"),
    ):  # Indian English "what all": a filler
        s = re.sub(rf"\b{short}\b", long, s)
    return " ".join(s.split())


# "aaj maine kya kiya", "innu njan enthokke cheythu", "आज मैंने क्या किया", "ഇന്ന് ഞാൻ എന്ത്
# ചെയ്തു": what was done (or learnt, read) on some days, in Hindi or Malayalam, romanised or in
# script. Every word left beside the date phrase is one of _DID_IN, and one is a _DID_VERB
_DID_IN = frozenset(
    normalize_for_search(w)
    for w in (
        "maine mainne main mai humne hamne mujhe kya sab kuch saara sara poora pura din bhi "
        "मैंने मैं हमने मुझे क्या सब कुछ सारा पूरा दिन भी "
        "njan njaan nan enthokke enthu entha enthanu ellam divasam "
        "ഞാൻ എന്തൊക്കെ എന്ത് എന്താണ് എല്ലാം ദിവസം"
    ).split()
)
_DID_VERB = frozenset(
    normalize_for_search(w)
    for w in (
        "kiya kiye kie kara seekha sikha seekhi padha padhi "
        "किया किये किए करा सीखा सीखी पढ़ा पढ़ी "
        "cheythu cheythath cheythathu chaithu padichu padichath padichathu "
        "ചെയ്തു ചെയ്തത് പഠിച്ചു പഠിച്ചത്"
    ).split()
)


def _did_in(rest: str) -> bool:
    words = set(WORD_RE.findall(normalize_for_search(rest.lower())))
    return bool(words & _DID_VERB) and not words - _DID_IN - _DID_VERB


def _digest(text: str, got):
    """The _DIGEST match of `text` when it names its days (a date phrase, "my day", "my week",
    "what have I been up to"), True for a dated Hindi or Malayalam one (`_did_in`), else None."""
    rest = _cut(text, got)
    if got and _did_in(rest):
        return True  # digest_days reads only `got` then
    m = _DIGEST.fullmatch(_norm(rest))
    return m if m and (got or m["unit"] or m["upto"]) else None


def digest_days(text: str, got, today: date) -> tuple[date, date, str] | None:
    """(first day, last day, "day", "week" or "days") a digest question asks about, or None
    for any other question."""
    if not (m := _digest(text, got)):
        return None
    if got:  # "last week", "past week": a week; "two weeks ago", "last 3 days": days
        week = re.search(r"\bweek\b(?!\s+ago)", text[got[2][0] : got[2][1]], re.IGNORECASE)
        return got[0], got[1], "week" if week else "day" if got[0] == got[1] else "days"
    if m["unit"] == "day":
        return today, today, "day"
    return today - timedelta(today.weekday()), today, "week"


def _due_by(text: str, got) -> date:
    """The last day of a due question's range: "this week" runs to Sunday."""
    phrase = text[got[2][0] : got[2][1]]
    return got[0] + timedelta(6) if re.fullmatch(r"this\s+week", phrase, re.IGNORECASE) else got[1]


_BACK = re.compile(r"\b(?:last|past|previous|ago|yesterday|night|since)\b|\d{4}", re.IGNORECASE)
_DAYNAME = re.compile(r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b", re.IGNORECASE)


def _next_year_range(lo: date, hi: date) -> tuple[date, date] | None:
    """The same day or month range a year on (29 Feb: the next 29 Feb), None when it has none."""
    if lo == hi:  # a day: next year's; 29 Feb the next 29 Feb
        for y in range(lo.year + 1, lo.year + 5):
            if (lo.month, lo.day) != (2, 29) or calendar.isleap(y):
                return lo.replace(year=y), lo.replace(year=y)
        return None
    y = lo.year + 1
    if (
        lo.day == 1
        and (lo.year, lo.month) == (hi.year, hi.month)
        and hi.day == calendar.monthrange(hi.year, hi.month)[1]
    ):  # a whole month
        return lo.replace(year=y), hi.replace(year=y, day=calendar.monthrange(y, hi.month)[1])
    try:
        return lo.replace(year=y), hi.replace(year=hi.year + 1)
    except ValueError:  # a range ending 29 Feb into a common year
        return None


def _ahead(text: str, got, today: date):
    """A due question looks forward: a weekday, weekend, month or day with no year that chat's
    dates resolved to the past ("on Friday", "this weekend", "on 25 Nov", "in December") is the
    next one. "last Friday", "3 days ago" and a stated year stay as said."""
    phrase = text[got[2][0] : got[2][1]]
    if _BACK.search(phrase):
        return got
    lo, hi = got[:2]
    if re.search(r"weekend", phrase, re.IGNORECASE):
        lo = today + timedelta((5 - today.weekday()) % 7 if today.weekday() != 6 else -1)
        return lo, lo + timedelta(1), got[2]  # this Saturday to Sunday, the due-by day
    if hi >= today:
        return got
    if _DAYNAME.search(phrase):
        return lo + timedelta(7), hi + timedelta(7), got[2]
    # a day or month with no year: this year's, which _day/_month put a year back
    moved = _next_year_range(lo, hi)
    return (*moved, got[2]) if moved else got


def kind(text: str, got=None, today: date | None = None, first: bool = True) -> str | None:
    """Which study question `text` is (plan, due, weak, range, progress, paths), "digest"
    for a question about everything done on some days within the last year (chat.digest answers
    it), or None. "paths" asks which study paths were started, are going or exist. One path
    ("when did I start History?") is "path" only to `path_kind`, which knows the vault. `got` is
    chat._when's (first, last, span) for its own date phrase; a range question needs one, but
    "what topics did I study lately?" is a range with none. `first`: the chat's first question
    ("what's next?" is the plan only then)."""
    rest = _norm(_cut(text, got)) if got else ""
    if got and _RANGE.fullmatch(rest):
        return "range"
    if got and _ASKS["due"].fullmatch(rest):
        return "due"
    if _digest(text, got) and not (got and today and got[1] < today - _RECENT):
        return "digest"  # "what happened on 11 September 2001?" is history: the model's
    s = _norm(text)
    if _NEXT.fullmatch(s):
        return "plan" if first else None
    return next((k for k, rx in _ASKS.items() if rx.fullmatch(s)), None) or _paths_kind(text, got)


def _paths_kind(text: str, got) -> str | None:
    """ "paths" or "range" when `text` asks about the study paths as a whole (chat_paths)."""
    ask = chat_paths.parse(_cut(text, got), dated=bool(got))
    if ask is None or ask.subject:
        return None
    return "range" if ask.concepts and not got else "paths"


def _cut(text: str, got) -> str:
    """`text` without the date phrase `got` (chat._when) found in it."""
    return text[: got[2][0]] + " " + text[got[2][1] :] if got else text


def _title(t) -> str:
    return _MD.sub("", render.plain(str(t or ""))).strip()


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' * (n != 1)}"


def _day(d: date, today: date) -> str:
    """'17 Nov', or '11 Sep 2001' in a year other than `today`'s (chat._span uses it too)."""
    return f"{d.day} {d:%b}" + (f" {d.year}" if d.year != today.year else "")


def _state(st) -> str:
    s = st.state if st else "not_started"
    return f"{levels.GLYPH[s]} {levels.label(st)}"


def study_answer(
    vault: Vault, text: str, got, today: date, first: bool = True, private: bool = False
) -> str | None:
    """The answer to a study question about the learner's own plan, due reviews, weak spots,
    a date range's study, or progress; None for any other question."""
    k = kind(text, got, today, first) or path_kind(vault, text, got, today)
    if k == "range" and not got:  # "what topics did I study lately?"
        got = (today - timedelta(chat_paths.RECENT_DAYS - 1), today, (0, 0))
    if k == "due" and got:
        got = _ahead(text, got, today)
        got = (got[0], _due_by(text, got), got[2])
    return None if k in (None, "digest") else answer(vault, k, got, today, private, text=text)


@dataclass
class _Day:
    """What one study answer reads: the vault's catalog, events and folded states as of `today`,
    the ids hidden from this reader (`hide`) and the question that came with them."""

    vault: Vault
    catalog: Catalog
    events: list
    pc: dict
    states: dict
    mistakes: dict
    hide: set
    private: bool
    today: date
    got: tuple | None
    text: str


def _event_file_stamps(log: EventLog) -> tuple:
    """(path, mtime, size) of every event file, the key for the memoised fold."""
    stamps = []
    for path in sorted(log._dir().glob("*/*/*.jsonl")):  # iter_events' files
        try:
            st = path.stat()
        except OSError:
            continue
        stamps.append((str(path), st.st_mtime_ns, st.st_size))
    return tuple(stamps)


def _fold_states(vault: Vault, catalog: Catalog, day: str) -> tuple[list, dict, dict, dict]:
    """(events, problem concepts, states, mistakes) as of `day`."""
    log = EventLog(vault)
    stamps = _event_file_stamps(log)  # before the read: a change after it misses the memo
    events = list(log.iter_events())
    pc = levels.problem_concepts(vault)
    # planner.current_states, kept while its inputs are the same: the fold of a heavy user's
    # events took over a second of every answer
    high = planner.exam_concepts(vault, catalog, day)
    key = (day, stamps, repr(sorted(pc.items())), tuple(sorted(high)), trust.load(vault))
    hit = _STATES.get(vault.root)
    if hit is None or hit[0] != key:
        hit = _STATES[vault.root] = (key, levels.fold(trust.counted(vault, events), day, pc, high))
    states, mistakes = hit[1]
    return events, pc, states, mistakes


def _name(d: _Day, concept_id: str) -> str:
    entry = d.catalog.entries.get(concept_id)
    return _title(entry.title if entry else concept_id) or concept_id


def _more(lines: list[str], total: int) -> list[str]:
    """`lines` with the "and N more" line when `total` is over what is shown."""
    return lines + [f"- and {total - SHOWN} more"] if total > SHOWN else lines


def _plan_answer(d: _Day) -> str:
    now = datetime.combine(d.today, time(12)).astimezone()  # the planner's local `today`
    items = [
        i
        for i in planner.today(d.vault, d.catalog, d.states, now=now, events=d.events)
        if i["id"] not in d.hide
    ]
    if not items:
        return "Nothing is planned for today: nothing is due and nothing new is ready."
    lines = [f"**Today's plan** ({_plural(len(items), 'item')}):", ""]
    for i in items[:SHOWN]:
        head = f"{levels.GLYPH[i['state']]} " if i["state"] else ""
        label = f" ({levels.LABEL[i['state']]})" if i["state"] else ""
        why = _title(i["why"])
        lines.append(f"- {head}**{_title(i['title'])}**{label}" + (f" · {why}" if why else ""))
    if len(items) > SHOWN:
        lines.append(f"- and {len(items) - SHOWN} more in Today.md")
    return "\n".join(lines)


def _due_answer(d: _Day) -> str:
    """Concepts due by today, or by the last day of the question's range."""
    by = d.got[1] if d.got else d.today
    when = "today" if by == d.today else f"by {_day(by, d.today)}"
    due = sorted(
        (
            (c, st)
            for c, st in d.states.items()
            if c not in d.hide and planner.is_due(st, by.isoformat())
        ),  # as home card
        key=lambda kv: (kv[1].state != "needs_refresh", str(kv[1].next_due or ""), kv[0]),
    )
    if not due:
        later = min(
            (
                str(st.next_due)[:10]
                for c, st in d.states.items()
                if c not in d.hide and st.next_due
            ),
            default=None,
        )
        return f"Nothing is due for review {when}." + (
            f" The next review is due on {later}." if later else ""
        )
    lines = [f"**{_plural(len(due), 'concept')} due for review** {when}:", ""]
    lines += [f"- {_state(st)}: **{_name(d, c)}**" for c, st in due[:SHOWN]]
    return "\n".join(_more(lines, len(due)))


# Practiced (Solid on AI grades alone) is counted apart from Solid, which means checked
_STATE_ORDER = ("solid", "practiced", "learning", "needs_refresh", "unverified", "not_started")


def _glyph(state: str) -> str:
    return levels.GLYPH.get(state, levels.GLYPH["solid"])


def _label(state: str) -> str:
    return levels.LABEL.get(state, state.capitalize())


def _concept_state(d: _Day, concept_id: str) -> str:
    return levels.state_name(d.states.get(concept_id))


def _shown_concept_ids(d: _Day) -> list[str]:
    """Ids of the concepts the answers count: every concept this reader may see."""
    return [e.id for e in d.catalog.entries.values() if e.kind == "concept" and e.id not in d.hide]


def _state_answer(d: _Day) -> str:
    wanted = next(v for w, v in _STATE_WORD.items() if w in _norm(d.text))
    names = sorted(_name(d, c) for c in _shown_concept_ids(d) if _concept_state(d, c) == wanted)
    if not names:
        return f"No concepts are {levels.LABEL[wanted]} right now."
    head = f"**{_plural(len(names), 'concept')}** {levels.GLYPH[wanted]} {levels.LABEL[wanted]}:"
    return "\n".join(_more([head, "", *[f"- **{n}**" for n in names[:SHOWN]]], len(names)))


def _open_mistakes(d: _Day, hush: set) -> list:
    """Open mistakes, most often first, as the start card lists them."""
    return sorted(
        (m for m in d.mistakes.values() if m.status == "open" and m.id not in hush),
        key=lambda m: (-m.count, m.id),
    )


def _hushed_mistakes(d: _Day) -> set:
    # private mistakes and those about a private subject, unless `private`
    return set() if d.private else planner.hidden_mistakes(d.mistakes, d.hide)


def _weak_concepts(d: _Day, hush: set) -> list:
    """(no confident miss, -open mistakes, id, state, reasons) per weak concept."""
    weak = []
    for c, st in sorted(d.states.items()):
        if c in d.hide:
            continue
        why = [f"a confident miss on {st.confident_miss}"] if st.confident_miss else []
        n = len([m for m in st.open_mistakes if m not in hush])
        if n:
            why.append(_plural(n, "open mistake"))
        if st.state == "needs_refresh":
            why.append("needs a refresh")
        if why:
            weak.append((not st.confident_miss, -n, c, st, why))
    return weak


def _weak_answer(d: _Day) -> str:
    hush = _hushed_mistakes(d)
    open_m = _open_mistakes(d, hush)
    weak = _weak_concepts(d, hush)
    if not weak and not open_m:
        return "No weak spots yet: no confident misses, open mistakes or concepts to refresh."
    lines = []
    if weak:
        lines += [f"**{_plural(len(weak), 'weak concept')}**, most urgent first:", ""]
        lines += [
            f"- {_state(st)}: **{_name(d, c)}** · {', '.join(why)}"
            for *_, c, st, why in sorted(weak, key=lambda w: w[:3])[:SHOWN]
        ]
    if open_m:
        titles = {
            n.id: _title(n.fields.get("title") or n.id) for n in d.vault.iter_notes("mistake")
        }
        lines += [
            *([""] if lines else []),
            f"**{_plural(len(open_m), 'open mistake')}**, most often first:",
            "",
        ]
        lines += [
            f"- ⚑ {titles.get(m.id, _title(m.id))} · seen {m.count}×"
            + (f", last on {m.last_day}" if m.last_day else "")
            for m in open_m[:SHOWN]
        ]
    return "\n".join(lines)


def _studied_tally(d: _Day, lo: str, hi: str) -> dict[str, Counter]:
    """Per concept, what was done between the days `lo` and `hi`."""
    did: dict[str, Counter] = {}
    for it in levels._items(d.events, d.pc):  # void, regrade and remap applied, as the fold
        c, day = it.concept, str(it.ev.get("day") or "")
        if c is None or c in d.hide or not lo <= day <= hi:
            continue
        tally = did.setdefault(c, Counter())
        if it.taught:
            tally["taught"] += 1
        if it.ev.get("kind") == "ask":
            tally["asked"] += 1
        if it.verdict is not None:
            tally[it.verdict] += 1
    return did


def _done_phrase(t: Counter) -> str:
    """ "taught; asked 2 questions; 3 answers graded (2 correct, 1 wrong)" for one concept."""
    graded = t["correct"] + t["partial"] + t["wrong"]
    parts = (["taught"] if t["taught"] else []) + (
        [f"asked {_plural(t['asked'], 'question')}"] if t["asked"] else []
    )
    if graded:
        verdicts = ", ".join(f"{t[v]} {v}" for v in ("correct", "partial", "wrong") if t[v])
        parts.append(_plural(graded, "answer") + " graded (" + verdicts + ")")
    return "; ".join(parts)


def _range_answer(d: _Day) -> str:
    first, last = d.got[0], d.got[1]
    lo, hi = first.isoformat(), last.isoformat()
    when = (
        f"on {_day(first, d.today)}"
        if lo == hi
        else f"from {_day(first, d.today)} to {_day(last, d.today)}"
    )
    did = _studied_tally(d, lo, hi)
    if not did:
        return f"{NO_STUDY} {when}."
    lines = [f"**{_plural(len(did), 'concept')}** studied {when}:", ""]
    for c in sorted(did, key=lambda c: (-sum(did[c].values()), c))[:SHOWN]:
        lines.append(f"- {_state(d.states.get(c))}: **{_name(d, c)}** · {_done_phrase(did[c])}")
    return "\n".join(_more(lines, len(did)))


def _progress_answer(d: _Day) -> str:
    """The dashboard's counts over the concepts it shows."""
    tally = Counter(_concept_state(d, c) for c in _shown_concept_ids(d))
    if not tally:
        return "No concepts yet: add a subject or import your notes to start."
    lines = [f"**{_plural(sum(tally.values()), 'concept')}** in Keepfold:", ""]
    lines += [f"- {_glyph(s)} {_label(s)}: {tally[s]}" for s in _STATE_ORDER if tally[s]]
    day = d.today.isoformat()
    due = sum(1 for c, st in d.states.items() if c not in d.hide and planner.is_due(st, day))
    open_m = _open_mistakes(d, _hushed_mistakes(d))
    lines += [
        "",
        f"{_plural(due, 'concept')} due for review today, {_plural(len(open_m), 'open mistake')}.",
    ]
    return "\n".join(lines)


# ---- study paths: what was started, what is going, one path -----------------------------------


def _started(path) -> str | None:
    """The day a path's first track was made, None for a path with no track."""
    return min((ph.started for ph in path.phases), default=None)


def _paths_of(d: _Day) -> list:
    """The learning paths this reader may see (planner.paths, as the Study page folds them),
    without a path that holds only an exam (the Study page's bare Coursework)."""
    activity = planner.study_activity(d.events, d.pc)
    found = planner.paths(
        d.vault, d.catalog, hide=d.hide, pcs=d.pc, today=d.today, activity=lambda: activity
    )
    return [p for p in found if p.phases or p.concepts or p.companies]


def _same_words(text: str) -> list[str]:
    return WORD_RE.findall(normalize_for_search(text.lower()))


def _find_path(paths: list, subject: str):
    """The path whose title, a phase's title or id holds every word of `subject`, else None."""
    want = set(_same_words(subject))
    for path in paths:
        names = [path.title, path.id, *(ph.title for ph in path.phases)]
        if want and any(want <= set(_same_words(n)) for n in names):
            return path
    return None


def path_kind(vault: Vault, text: str, got, today: date) -> str | None:
    """ "path" when `text` is a "when did I start X?" or "how am I doing in X?" question about
    one of the learner's study paths, else None (a topic, which another answer reads)."""
    return "path" if names_path(vault, text, got, today) else None


def names_path(vault: Vault, text: str, got, today: date) -> bool:
    """Whether the "when did I start X?" or "how am I doing in X?" question `text` names one of
    the learner's study paths."""
    ask = chat_paths.parse(_cut(text, got), dated=bool(got))
    if ask is None or not ask.subject:
        return False
    paths = {p.id: p for p, _ in planner.phase_paths(vault, Catalog.load(vault), today).values()}
    return _find_path(list(paths.values()), ask.subject) is not None


def _window(d: _Day) -> tuple[date, date]:
    """The days a "started" question looks at: its date phrase, else the last RECENT_DAYS."""
    if d.got:
        return d.got[0], d.got[1]
    return d.today - timedelta(chat_paths.RECENT_DAYS - 1), d.today


def _when_phrase(d: _Day, lo: date, hi: date) -> str:
    """The window in words: "in the last 30 days", "on 4 Dec" or "from 1 Mar to 31 Mar"."""
    if not d.got:
        return f"in the last {chat_paths.RECENT_DAYS} days"
    if lo == hi:
        return f"on {_day(lo, d.today)}"
    return f"from {_day(lo, d.today)} to {_day(hi, d.today)}"


def _state_counts(d: _Day, concepts: list[str]) -> str:
    """ "◐ Learning 2, ◌ Unverified 1" for the concepts of a path, the states words not numbers of
    their own: a count of concepts in each."""
    tally = Counter(_concept_state(d, c) for c in concepts)
    return ", ".join(f"{_glyph(s)} {_label(s)} {tally[s]}" for s in _STATE_ORDER if tally[s])


def _path_line(d: _Day, path) -> str:
    """One path: its title, when it began, its steps and the states of its concepts."""
    done = sum(ph.done for ph in path.phases)
    total = done + sum(ph.left for ph in path.phases)
    began = _started(path)
    status = {"done": "finished", "dropped": "dropped"}.get(path.status)
    parts = [
        f"**{_title(path.title) or path.id}**",
        *([status] if status else []),
        *([f"started {_day(date.fromisoformat(began), d.today)}"] if began else []),
        *([f"{done} of {total} steps done"] if total else []),
        _state_counts(d, path.concepts),
    ]
    return "- " + " · ".join(p for p in parts if p)


def _first_taught(d: _Day) -> dict[str, str]:
    """Concept id -> the day it was first taught, from the events (void and regrade applied)."""
    first: dict[str, str] = {}
    for it in levels._items(d.events, d.pc):
        day = str(it.ev.get("day") or "")
        if it.taught and it.concept and it.concept not in d.hide and day:
            first[it.concept] = min(day, first.get(it.concept, day))
    return first


def _taught_lines(d: _Day, lo: date, hi: date) -> list[str]:
    """The concepts first taught from `lo` to `hi`, newest first, as a section."""
    new = sorted(
        (
            (day, c)
            for c, day in _first_taught(d).items()
            if lo.isoformat() <= day <= hi.isoformat()
        ),
        key=lambda x: (x[0], x[1]),
        reverse=True,
    )
    if not new:
        return []
    lines = [f"**{_plural(len(new), 'concept')}** first taught in that time:", ""]
    lines += [
        f"- {_state(d.states.get(c))}: **{_name(d, c)}** · "
        f"taught {_day(date.fromisoformat(day), d.today)}"
        for day, c in new[:SHOWN]
    ]
    return _more(lines, len(new))


def _newest_first(paths: list) -> list:
    """Paths by when they began, the latest first; one with no start last."""
    return sorted(paths, key=lambda p: (_started(p) or "", p.title), reverse=True)


def _started_answer(d: _Day, ask) -> str:
    lo, hi = _window(d)
    found = _newest_first(
        [p for p in _paths_of(d) if (b := _started(p)) and lo.isoformat() <= b <= hi.isoformat()]
    )
    when = _when_phrase(d, lo, hi)
    taught = _taught_lines(d, lo, hi)
    if not found and not taught:
        return f"{NO_PATH} started {when}."
    lines = []
    if found:
        lines = [f"**{_plural(len(found), 'study path')}** started {when}, newest first:", ""]
        lines += [_path_line(d, p) for p in found[:SHOWN]]
        lines = _more(lines, len(found))
    return "\n".join([*lines, *([""] if lines and taught else []), *taught])


def _current_answer(d: _Day, ask) -> str:
    going = _newest_first([p for p in _paths_of(d) if p.status == "active" and _started(p)])
    if not going:
        return f"{NO_PATH} going right now."
    lines = [f"**{_plural(len(going), 'study path')}** going, newest first:", ""]
    lines += [_path_line(d, p) + _last_studied(d, p) for p in going[:SHOWN]]
    return "\n".join(_more(lines, len(going)))


def _last_studied(d: _Day, path) -> str:
    return (
        f" · last studied {_day(date.fromisoformat(path.last_day), d.today)}"
        if path.last_day
        else ""
    )


def _all_answer(d: _Day, ask) -> str:
    paths = _paths_of(d)
    if not paths:
        return f"{NO_PATH} yet: add a subject or a study plan to start one."
    active = [p for p in paths if p.status == "active"]
    rest = [p for p in paths if p.status != "active"]
    lines = [f"**{_plural(len(paths), 'study path')}**, going ones first:", ""]
    lines += [_path_line(d, p) for p in [*_newest_first(active), *_newest_first(rest)][:SHOWN]]
    return "\n".join(_more(lines, len(paths)))


def _paths_answer(d: _Day) -> str:
    """The study paths started, going or all, by when they began."""
    ask = chat_paths.parse(_cut(d.text, d.got), dated=bool(d.got))
    # a question the grammar cannot read, routed here by meaning: what is going now
    return {"started": _started_answer, "all": _all_answer}.get(
        ask.mode if ask else "", _current_answer
    )(d, ask)


def _path_answer(d: _Day) -> str:
    """When one path began ("when did I start History?") or how it is going."""
    ask = chat_paths.parse(_cut(d.text, d.got), dated=bool(d.got))
    path = _find_path(_paths_of(d), ask.subject) if ask else None
    if path is None:
        return f"{NO_PATH} with that name."
    title = _title(path.title) or path.id
    began = _started(path)
    if ask.mode == "when":
        say = (
            f"You started **{title}** on {_day(date.fromisoformat(began), d.today)}."
            if began
            else (f"**{title}** has no start day recorded.")
        )
        return f"{say}\n\n{_path_line(d, path)}"
    nxt = next((ph for ph in path.phases if ph.status == "active" and ph.step), None)
    lines = [_path_line(d, path), ""]
    lines += [f"- {_state(d.states.get(c))}: **{_name(d, c)}**" for c in path.concepts[:SHOWN]]
    if nxt:
        lines += ["", f"Next step: **{_name(d, nxt.step)}**"]
    return "\n".join(lines)


def closest_answer(vault: Vault, today: date, private: bool = False) -> str:
    """The answer to a question with no topic of its own ("what did I do lately?"): why Keepfold
    cannot search for it with no model, and the closest study answer, what was started lately."""
    paths = answer(vault, "paths", None, today, private, text="what did I start recently")
    return f"{NO_TOPIC}\n\n{paths}"


_ANSWERS = {
    "plan": _plan_answer,
    "due": _due_answer,
    "state": _state_answer,
    "weak": _weak_answer,
    "range": _range_answer,
    "paths": _paths_answer,
    "path": _path_answer,
}


def answer(vault: Vault, k: str, got, today: date, private: bool = False, *, text: str = "") -> str:
    """The answer for study question kind `k` (see `kind`) as of local day `today`. `private`
    (Chat's switch, for the local model only) names private subjects and mistakes too. `text`:
    the question, which names the state a "state" question asks about. Any other `k` gets the
    progress answer."""
    catalog = Catalog.load(vault)
    events, pc, states, mistakes = _fold_states(vault, catalog, today.isoformat())
    hide = set() if private else planner.hidden(vault, catalog)
    day = _Day(vault, catalog, events, pc, states, mistakes, hide, private, today, got, text)
    return _ANSWERS.get(k, _progress_answer)(day)
