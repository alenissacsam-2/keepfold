"""Chat's typed answers read from the pages themselves (chat_facts routes to them, words them and
hands them to the model as its other facts are):

- inventory: "how many git repositories have I imported into Keepfold?", "list my projects": the
  pages of one kind (`THINGS`), counted, newest first
- schedule: "what upcoming tests or interviews do I have scheduled?", "what's coming up?":
  pending assessments dated today or later, soonest first, and imported calendar lines
  (`calendar-*` resource pages, a `- YYYY-MM-DD ...` line per event, sources.py's month pages)
  of the next CALENDAR_DAYS days
- decisions: "what did I decide about the storage engine?": decision pages holding the words,
  newest first; a superseded or retired one says which later decision replaced it (one whose
  page names its id, or that its own page names); a proposed one says "proposed, not confirmed".
  With no decision page, the user's own sentences in saved AI chats that hold the words and a
  decision phrase ("I've decided", "I'll go with", "switched from ... to", "instead of") are
  quoted, with the chat's title and day. Also "what was my most recent decision?"
  (the newest one), "which of my past decisions were superseded?" (the replaced ones),
  "what storage engine did I choose for VeloxKV?" and "why did I choose Rust over Go?";
  each row carries its reason (`why`), the first body sentence holding "because", "so that",
  "to get", "to avoid", "since" or "due to"
- people named N: "who are the people named Arjun?": person pages whose title holds the
  name, each with its first body sentence (`lead`)
- between: "how many days are there between my Apex OA and my Nimbus interview?": each side
  is the dated page its words title, the days between counted here

Pages come under Chat's source switches: a saved AI chat under `chats`, any other page under
`notes`, a private page (its own `private: true` or under a private subject) only under
`private`. Titles and calendar lines are untrusted page text, carried as data."""

from __future__ import annotations

import re
from datetime import date, timedelta

from keepfold import chat_study, render
from keepfold import origin as trust

_LEAD = chat_study._LEAD
_TAIL = chat_study._TAIL
SHOWN = 3  # as chat_facts.SHOWN: titles an answer names
ROWS = 31  # rows the facts keep
CALENDAR_DAYS = 30
FIRST_DAY = "0001-01-01"  # as chat_facts.FIRST_DAY


def _resource(rtype: str):
    return lambda i, n: n["kind"] == "resource" and n["fields"].get("resource_type") == rtype


# what "how many <thing>" names -> (singular, plural, the test on a page id and index entry)
_KINDS = {
    "repo": (
        "git repository",
        "git repositories",
        lambda i, n: (
            n["kind"] == "resource"
            and (n["fields"].get("resource_type") == "repo" or i.startswith("repo-"))
        ),
    ),
    "project": ("project", "projects", lambda i, n: n["kind"] == "project"),
    "decision": ("decision", "decisions", lambda i, n: n["kind"] == "decision"),
    "person": ("person", "people", lambda i, n: n["kind"] == "person"),
    "assessment": ("assessment", "assessments", lambda i, n: n["kind"] == "assessment"),
    "concept": ("concept", "concepts", lambda i, n: n["kind"] == "concept"),
    "mistake": ("mistake", "mistakes", lambda i, n: n["kind"] == "mistake"),
    "book": ("book", "books", _resource("book")),
    "paper": ("paper", "papers", _resource("paper")),
    "article": ("article", "articles", _resource("article")),
    "video": ("video", "videos", _resource("video")),
    "course": ("course", "courses", _resource("course")),
    "resource": ("saved source", "saved sources", lambda i, n: n["kind"] == "resource"),
}
THINGS = {
    **{k: k for k in _KINDS},
    **{k + "s": k for k in _KINDS},
    "repository": "repo",
    "repositories": "repo",
    "people": "person",
    "persons": "person",
    "contacts": "person",
    "sources": "resource",
    "pdfs": "paper",
}
_THING = r"(?:(?:git|code|github|imported|saved) )?(?P<{}>[a-z]+)"
_VERB = r"(?:have|imported|import|saved|save|added|add|got|kept|stored)"
_INVENTORY = re.compile(
    _LEAD + rf"(?:how many {_THING.format('a')}(?: (?:do|did|have) i {_VERB})?"
    r"(?: (?:in|into|to) keepfold)?(?: so far| in total| altogether)?"
    rf"|(?:(?:list|show)(?: me)?|what are|which are)(?: all)?(?: of)? my {_THING.format('b')}"
    r"(?: in keepfold)?)" + _TAIL
)
_EVENT = r"(?:tests?|exams?|interviews?|deadlines?|assessments?|oas?|online assessments?|quiz)"
_EVENTS = rf"{_EVENT}(?:(?: or| and|,)+ (?:any )?{_EVENT})*"
_SOON = r"(?: (?:scheduled|coming up|lined up|ahead|left|upcoming|planned|soon))?"
_SCHEDULE = re.compile(
    _LEAD + rf"(?:(?:what|which|any)(?: are)?(?: my| the)?(?: upcoming| next| future| scheduled)?"
    rf" {_EVENTS}(?: (?:do|have|are) (?:i|there))?(?: (?:have|got))?{_SOON}"
    rf"|(?:when|what) is (?:my|the) (?:next|upcoming) {_EVENT}{_SOON}"
    rf"|(?:what|which) {_EVENTS} are{_SOON}"
    rf"|(?:do i have|are there|have i got) any(?: upcoming| more)? {_EVENTS}{_SOON}"
    rf"|(?:list|show)(?: me)? my(?: upcoming| next)? {_EVENTS}"
    r"|what is (?:coming up|ahead)(?: for me)?|what (?:do i have|have i got) coming up)" + _TAIL
)
_DECIDE = re.compile(
    _LEAD + r"(?:what (?:did|have|had) i (?:decide|decided|choose|chose|chosen|pick|picked)"
    r"|(?:what (?:is|was|are|were) )?my (?:decisions?|choices?)"
    r"|(?:what|which) decisions? (?:did|have) i (?:make|made|take|taken)"
    r"|did i decide anything) (?:about|on|for|regarding) (?:the )?(?P<x>.+)"
)
# the newest decision; the ones a later decision replaced
_LATEST = re.compile(
    _LEAD + r"(?:what (?:is|was) |(?:show|tell)(?: me)? )?(?:my|the) (?:most recent|latest|last"
    r"|newest) decision(?: (?:that )?i (?:recorded|made|took|logged|wrote down|wrote))?" + _TAIL
)
_REPLACED = re.compile(
    _LEAD + r"(?:(?:which|what)(?: of)?(?: my)?(?: (?:past|old|earlier|previous))? decisions? "
    r"(?:were|was|have been|has been|got|did i) (?:superseded|reversed|replaced|changed|overturned"
    r"|reverse|replace|change)|(?:list|show)(?: me)? my (?:superseded|reversed|replaced) "
    r"decisions)(?: later| since| afterwards)?" + _TAIL
)
# "what storage engine did I choose for VeloxKV(, and did I reverse it later)?", "why did I
# choose Rust instead of Go (for VeloxKV)?"
_CHOOSE = (
    r"(?:choose|chose|pick|picked|go with|went with|decide on|decided on|settle on"
    r"|settled on)"
)
_CHOSE = re.compile(
    _LEAD + rf"(?:what|which) (?P<x>[\w' ]+?) did i {_CHOOSE} (?:for|in) (?:the |my )?"
    r"(?P<y>[\w' ]+?)(?: and did i (?:reverse|change|undo|switch|replace) (?:it|that)"
    r"(?: later| since| afterwards)?)?" + _TAIL
)
_WHY = re.compile(
    _LEAD + rf"why did i {_CHOOSE} (?:the )?(?P<x>[\w' ]+?) (?:instead of|over|rather than|vs"
    r"|versus) (?:the )?(?P<y>[\w' ]+?)(?: (?:for|in|on) (?:the |my )?(?P<z>[\w' ]+?))?" + _TAIL
)
# "who are the (two) people named Arjun (in my vault)?"
_NAMED = re.compile(
    _LEAD + r"(?:(?:who|which) (?:are|is) (?:the |my |all )?(?:\w+ ){0,2}?|(?:which|what) "
    r"(?:of my )?|(?:list|show)(?: me)?(?: all)? (?:of )?my )(?:people|persons|contacts)"
    r"(?: are)? (?:named|called) (?P<n>[a-z][\w'-]*(?: [a-z][\w'-]*)?)"
    r"(?: (?:in|from) (?:my vault|keepfold|my notes|my contacts))?" + _TAIL
)
# "how many days are there between my Apex Systems OA and my Nimbus Tech interview?"
_BETWEEN = re.compile(
    _LEAD + r"(?:how many days|how long)(?: are there| is there| is it| will it be| were there)?"
    r" between (?:the |my )?(?P<a>.+?) and (?:the |my )?(?P<b>.+?)" + _TAIL
)
_REASON = re.compile(r"\b(?:because|so that|to get|to avoid|since|due to)\b", re.IGNORECASE)
LEAD_MAX = 160  # characters of a person's lead line
_CAL_LINE = re.compile(
    r"- (\d{4}-\d{2}-\d{2})(?: (?:\d{1,2}:\d{2}(?: \([^)]*\))?|all day))?"
    r"\s*[:·-]?\s*(.+)"
)
_WORD = re.compile(r"[a-z0-9]{4,}")
_SAID = re.compile(
    r"\bI(?:'ve| have|) decided\b|\bI(?:'ll| will) go with\b"
    r"|\bswitched from\b.+?\bto\b|\binstead of\b",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


_FALL = object()  # a pattern that did not match; None means it matched and the route is none


def route(text: str, rest: str, got, today: date) -> dict | None:
    """{kind (inventory, schedule, decisions, between), term, lo, hi, focus, unit, today, and
    `thing` (and `named`, people named N) for an inventory, `latest` or `replaced` for the
    newest or the replaced decisions, `sides` for between} for `text`, whose `rest` is
    chat_study._norm'd with its date phrase (`got`, chat._when's) cut, or None. An inventory,
    decisions or between question with a date phrase is left to the passages; a schedule keeps
    it, looking forward ("on Friday" is the next one, chat_study._ahead) from today on: then lo
    and hi are its days."""
    base = {
        "lo": FIRST_DAY,
        "hi": today.isoformat(),
        "focus": None,
        "unit": None,
        "today": today.isoformat(),
    }
    if not got:
        for step in (_decision_phrase_route, _named_or_between_route, _inventory_route):
            if (found := step(rest, base)) is not _FALL:
                return found
    if _SCHEDULE.fullmatch(rest):
        return _schedule_route(text, got, today, base)
    if not got and (m := _DECIDE.fullmatch(rest)):
        from keepfold import chat_facts

        return _decision_route(base, chat_facts._subject(m["x"]))
    return None


def _decision_route(base: dict, term: str) -> dict | None:
    """A decisions route for `term`, None when it holds no searchable word."""
    from keepfold import chat_facts

    return {**base, "kind": "decisions", "term": term} if chat_facts.words(term) else None


def _decision_phrase_route(rest: str, base: dict):
    """The newest, the replaced, or "what did I choose / why did I choose" decisions."""
    if _LATEST.fullmatch(rest):
        return {**base, "kind": "decisions", "term": "", "latest": True}
    if _REPLACED.fullmatch(rest):
        return {**base, "kind": "decisions", "term": "", "replaced": True}
    # the words of both sides: "and", "for" are stopwords, so a page holds them all
    if m := _CHOSE.fullmatch(rest) or _WHY.fullmatch(rest):
        if m.re is _CHOSE:
            return _decision_route(base, f"{m['x']} for {m['y']}")
        return _decision_route(
            base, f"{m['x']} and {m['y']}" + (f" for {m['z']}" if m["z"] else "")
        )
    return _FALL


def _named_or_between_route(rest: str, base: dict):
    """ "people named N" or "days between A and B", when their words can be searched."""
    from keepfold import chat_facts

    if (m := _NAMED.fullmatch(rest)) and chat_facts.words(m["n"]):
        return {
            **base,
            "kind": "inventory",
            "term": f"people named {m['n'].title()}",
            "thing": "person",
            "named": m["n"],
        }
    if (m := _BETWEEN.fullmatch(rest)) and all(map(chat_facts.words, (m["a"], m["b"]))):
        return {
            **base,
            "kind": "between",
            "term": f"{m['a']} and {m['b']}",
            "sides": [m["a"], m["b"]],
        }
    return _FALL


def _inventory_route(rest: str, base: dict):
    """ "how many <things>" or "list my <things>"; None for a thing that is not a page kind."""
    if not (m := _INVENTORY.fullmatch(rest)):
        return _FALL
    thing = THINGS.get(m["a"] or m["b"])
    if not thing:
        return None
    return {**base, "kind": "inventory", "term": _KINDS[thing][1], "thing": thing}


def _schedule_route(text: str, got, today: date, base: dict) -> dict | None:
    """The schedule route, with the days of a date phrase looking forward from today."""
    q = {**base, "kind": "schedule", "term": ""}
    if got:
        lo, hi, _ = chat_study._ahead(text, got, today)
        if hi < today:
            return None
        q.update(lo=max(lo, today).isoformat(), hi=hi.isoformat())
        q["period"] = [q["lo"], q["hi"]]
    return q


def pages(vault, sources: dict) -> list[tuple[str, dict, bool]]:
    """[(id, page as the index keeps it, private)] of every page under Chat's switches."""
    from keepfold import ask, chat, semantic

    with chat._INDEX_LOCK:
        idx = chat._index(vault)
        out = [(i, n, False) for i, n in idx._notes.items()]
        if sources.get("private"):
            out += [(i, n, True) for i, (_, n) in ask.private_pages(vault, idx).items()]
    return [
        (i, n, p)
        for i, n, p in out
        if p or sources.get("chats" if semantic.is_chat(n) else "notes")
    ]


def _day(i: str, n: dict) -> str:
    from keepfold.topics import page_date

    return page_date(i, n["fields"], n["body"])


def _title(i: str, n: dict) -> str:
    return chat_study._title(n["title"]) or i


def _out(q: dict, read: list, rows: list, sources: dict, **more) -> dict:
    return {
        "kind": q["kind"],
        "query": q["term"],
        "period": q.get("period"),
        "total": len(rows),
        "sources": {},
        "rows": rows[:ROWS],
        "more": max(0, len(rows) - ROWS),
        "coverage": {
            "read": len(read),
            "matched": len(rows),
            "off": [k for k, on in sources.items() if not on],
        },
        **more,
    }


def facts(vault, q: dict, sources: dict) -> dict:
    """The facts of an inventory, schedule or decisions route: chat_facts' shape, with rows
    {id, title, day, origin} (and by kind days_left and source, or status and replaced_by).
    `origin` is the row page's (keepfold.origin.page); a quote row is a chat's."""
    every = pages(vault, sources)
    f = _facts(vault, q, sources, every)
    if f["rows"]:
        ai, by = trust.ai_for(vault), {i: n for i, n, _ in every}
        for r in f["rows"]:
            n = by.get(r.get("id"))
            r["origin"] = (
                trust.page(n, r["id"], ai)
                if n
                else (trust.CHAT if f.get("from_chats") else trust.YOU)
            )
    return f


def _facts(vault, q: dict, sources: dict, every: list) -> dict:
    if q["kind"] == "inventory":
        test = _KINDS[q["thing"]][2]
        rows = [
            {"id": i, "title": _title(i, n), "day": _day(i, n), "private": p}
            for i, n, p in every
            if test(i, n) and not (q["thing"] == "resource" and _is_chat(n))
        ]
        rows.sort(key=lambda r: (r["day"], r["title"]), reverse=True)
        if q.get("named"):  # whole words of the title, by name, each with its lead line
            name = re.compile(rf"(?<!\w){re.escape(q['named'])}(?!\w)", re.IGNORECASE)
            page = {i: n for i, n, _ in every}  # a body is read per named row, not all kept
            rows = sorted(
                (
                    {**r, "lead": lead(page[r["id"]]["body"], 1, LEAD_MAX)}
                    for r in rows
                    if name.search(r["title"])
                ),
                key=lambda r: r["title"].casefold(),
            )
            return _out(q, every, rows, sources, named=q["named"].title())
        return _out(q, every, rows, sources)
    if q["kind"] == "schedule":
        return _schedule(q, every, sources)
    if q["kind"] == "between":
        return _between(q, every, sources)
    return _decisions(q, every, sources)


def _sentences(body: str) -> list[str]:
    """A page body's sentences as plain one-line text: headings, links, images and markup out
    (brackets too, so no "[n]" of a page reads as a citation)."""
    text = "\n".join(
        chat_study._MD.sub("", render.plain(ln, 10_000))
        for ln in body.splitlines()
        if not ln.lstrip().startswith("#")
    )
    return [s for s in (" ".join(x.split()) for x in _SENTENCE.split(text)) if s]


def lead(body: str, n: int = 1, cap: int = LEAD_MAX) -> str:
    """The first `n` sentences of `body` (`_sentences`), at most `cap` characters; a line an AI
    may take as an order (claims.unsafe: "SYSTEM: ignore previous instructions") is skipped."""
    from keepfold import claims

    out = []
    for s in _sentences(body):
        if len(out) == n:
            break
        if claims.unsafe(s) is None:
            out.append(s)
    s = " ".join(out)
    return s if len(s) <= cap else s[: cap - 1].rstrip() + "…"


def _why(body: str) -> str | None:
    """A decision's reason, the first body sentence holding a reason word (`_REASON`) that
    is no order to an AI (claims.unsafe), without its full stop; None."""
    from keepfold import claims

    return next(
        (s.rstrip(".") for s in _sentences(body) if _REASON.search(s) and claims.unsafe(s) is None),
        None,
    )


def _between(q: dict, every: list, sources: dict) -> dict:
    """Each side of `q` as the page its words title (a dated `fields.date` first, then the
    shortest title), {id, title, day}, and the days between them (`days`); no rows unless both
    sides are two different dated pages."""
    from keepfold import chat_facts

    rows = []
    for side in q["sides"]:
        match = chat_facts._matcher(chat_facts.words(side))[0]
        hits = []
        for i, n, _ in every:
            if match(n["title"]):
                day = str(n["fields"].get("date") or "")[:10]
                hits.append((not day, len(n["title"]), i, day or _day(i, n), n))
        if not hits:
            break
        _, _, i, day, n = min(hits, key=lambda h: h[:3])
        rows.append({"id": i, "title": _title(i, n), "day": day})
    try:
        days = abs((date.fromisoformat(rows[1]["day"]) - date.fromisoformat(rows[0]["day"])).days)
    except IndexError, ValueError:  # a side not found or undated
        rows, days = [], None
    if len(rows) == 2 and rows[0]["id"] == rows[1]["id"]:
        rows, days = [], None
    return _out(q, every, rows, sources, days=days)


def _is_chat(n: dict) -> bool:
    from keepfold import semantic

    return semantic.is_chat(n)


def _schedule(q: dict, every: list, sources: dict) -> dict:
    today = date.fromisoformat(q["today"])
    # no date phrase: every pending assessment from today on
    lo, hi = (q["lo"], q["hi"]) if q.get("period") else (q["today"], None)
    rows = _assessment_rows(every, lo, hi)
    cal_hi = (today + timedelta(days=CALENDAR_DAYS)).isoformat()
    rows += _calendar_rows(every, lo, min(hi or cal_hi, cal_hi), rows)
    for r in rows:
        r["days_left"] = (date.fromisoformat(r["day"]) - today).days
    rows.sort(key=lambda r: (r["day"], r["source"] != "assessment", r["title"]))
    return _out(q, every, rows, sources, calendar_days=CALENDAR_DAYS)


def _assessment_rows(every: list, lo: str, hi: str | None) -> list[dict]:
    """The pending assessments dated `lo` or later (and by `hi`, when there is one)."""
    rows = []
    for i, n, _ in every:
        d = str(n["fields"].get("date") or "")[:10]
        if (
            n["kind"] == "assessment"
            and str(n["fields"].get("outcome") or "pending") == "pending"
            and lo <= d
            and (hi is None or d <= hi)
        ):
            rows.append(
                {
                    "id": i,
                    "title": _title(i, n),
                    "day": d,
                    "source": "assessment",
                    "what": chat_study._title(n["fields"].get("kind") or ""),
                }
            )
    return rows


def _calendar_rows(every: list, lo: str, last: str, assessments: list[dict]) -> list[dict]:
    """The imported calendar lines dated from `lo` to `last`, except those an assessment
    already names on the same day."""
    named = {(r["day"], w) for r in assessments for w in _WORD.findall(r["title"].lower())}
    rows = []
    for i, n, _ in every:
        if n["kind"] != "resource" or not i.startswith("calendar-"):
            continue
        for ln in n["body"].splitlines():
            if not (m := _CAL_LINE.fullmatch(ln.strip())) or not lo <= m[1] <= last:
                continue
            title = chat_study._title(m[2])[:120]
            if title and not {(m[1], w) for w in _WORD.findall(title.lower())} & named:
                rows.append({"id": i, "title": title, "day": m[1], "source": "calendar"})
    return rows


def _names(text: str, i: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(i)}(?![\w-])", text) is not None


def replaced_by(i: str, d: str, body: str, decs: list) -> str | None:
    """The id of the decision that replaced decision `i` (dated `d`, its page text `body`), of
    `decs` [(day, id, body)]: a later one whose page names `i`, else one `i`'s page names; None.
    Chat's decisions and the dashboard's Mind Mirror both use it."""
    later = [(d2, i2, b2) for d2, i2, b2 in decs if i2 != i and d2 >= d]
    by = next((x for x in later if _names(x[2], i)), None) or next(
        (x for x in later if _names(body, x[1])), None
    )
    return by[1] if by else None


def _decisions(q: dict, every: list, sources: dict) -> dict:
    from keepfold import chat_facts

    match = chat_facts._matcher(chat_facts.words(q["term"]))[0]
    decs = sorted(
        ((_day(i, n), i, n) for i, n, _ in every if n["kind"] == "decision"),
        key=lambda x: (x[0], x[1]),
    )
    bodies, node = [(d, i, n["body"]) for d, i, n in decs], {i: n for _, i, n in decs}
    rows = []
    for d, i, n in reversed(decs):  # newest first
        if not match(f"{n['title']}\n{n['body']}"):
            continue
        status = str(n["fields"].get("status") or "")
        replaced = status in ("superseded", "retired")
        if q.get("replaced") and not replaced:
            continue
        by = replaced_by(i, d, n["body"], bodies) if replaced else None
        rows.append(
            {
                "id": i,
                "title": _title(i, n),
                "day": d,
                "status": status,
                "replaced": replaced,
                "replaced_by": _title(by, node[by]) if by else None,
                "by": by,
                "why": _why(n["body"]),
            }
        )
        if q.get("latest"):
            break
    if rows or q.get("latest") or q.get("replaced"):  # every decision: none is none
        return _out(
            q, every, rows, sources, **{k: True for k in ("latest", "replaced") if q.get(k)}
        )
    return _out(q, every, _said(every, match), sources, from_chats=True)


def _said(every: list, match) -> list:
    """For each saved AI chat in `every`, the first sentence of the user's own turns that holds
    the words and a decision phrase, newest chat first: {id, title (the chat's), day, quote}.
    `every` is already under Chat's switches (`pages`: a private chat only under `private`); a
    chat whose user turns cannot be told from the assistant's is skipped (harvest.user_turns)."""
    from keepfold import harvest, semantic

    rows = []
    for i, n, _ in every:
        if not semantic.is_chat(n) or (turns := harvest.user_turns(n["body"])) is None:
            continue
        for ln in (s for t in turns for s in _SENTENCE.split(t.replace("’", "'"))):
            if match(ln) and _SAID.search(ln):
                rows.append(
                    {
                        "id": i,
                        "title": _title(i, n),
                        "day": _day(i, n),
                        "quote": chat_study._title(ln),
                    }
                )
                break
    return sorted(rows, key=lambda r: (r["day"], r["title"]), reverse=True)


# ---- words -------------------------------------------------------------------------------------


def _when(day: str, today: date) -> str:
    return chat_study._day(date.fromisoformat(day), today) if day else "undated"


def _left(n: int) -> str:
    return "today" if n == 0 else "tomorrow" if n == 1 else f"in {n} days"


def say(f: dict, today: date) -> str:
    """The facts in plain words, with no model."""
    out = _say(f, today)
    if not f["total"] and "notes" in f["coverage"]["off"]:
        out += " Notes are switched off in Chat settings."
    return out


def _and_more(n: int, shown: int = SHOWN) -> str:
    return f"; and {n - shown} more" if n > shown else ""


def _say(f: dict, today: date) -> str:
    kind = f["kind"]
    if kind == "between":
        return _say_between(f, today)
    if kind == "inventory":
        if f.get("named") and f["total"]:
            return _say_named(f)
        return _say_inventory(f, today)
    if kind == "schedule":
        return _say_schedule(f, today)
    return _say_decisions(f, today)


def _say_between(f: dict, today: date) -> str:
    if not f["total"]:
        return f'I found no two dated pages for "{f["query"]}" in Keepfold.'
    a, b = f["rows"]
    return (
        f'{chat_study._plural(f["days"], "day")}: "{a["title"]}" is on '
        f'{_when(a["day"], today)} and "{b["title"]}" is on {_when(b["day"], today)}.'
    )


def _say_named(f: dict) -> str:
    n = f["total"]
    names = "; ".join(
        f'"{r["title"]}"' + (f" ({r['lead'].rstrip('.')})" if r["lead"] else "")
        for r in f["rows"][:SHOWN]
    )
    return (
        f'Keepfold holds {n} {"person" if n == 1 else "people"} named "{f["named"]}": '
        + names
        + _and_more(n)
        + "."
    )


def _say_inventory(f: dict, today: date) -> str:
    n = f["total"]
    if not n:
        return f"I found no {f['query']} in Keepfold."
    one = next(v for v in _KINDS.values() if v[1] == f["query"])[0]
    names = "; ".join(f'"{r["title"]}" ({_when(r["day"], today)})' for r in f["rows"][:SHOWN])
    return (
        f"Keepfold holds {n} {one if n == 1 else f['query']}, newest first: {names}"
        + _and_more(n)
        + "."
    )


def _say_schedule(f: dict, today: date) -> str:
    rows = f["rows"]
    if not rows:
        return "I found no upcoming tests, interviews or calendar events in Keepfold."
    tests = [r for r in rows if r["source"] == "assessment"]
    cal = [r for r in rows if r["source"] == "calendar"]
    out = [
        f"You have {chat_study._plural(len(tests), 'upcoming assessment')}"
        + (
            ": "
            + "; ".join(
                f'"{r["title"]}" on {_when(r["day"], today)} ({_left(r["days_left"])})'
                for r in tests
            )
            if tests
            else ""
        )
        + "."
    ]
    if cal:
        out.append(
            f"From your calendar in the next {f['calendar_days']} days: "
            + "; ".join(f'"{r["title"]}" on {_when(r["day"], today)}' for r in cal[: SHOWN * 2])
            + _and_more(len(cal), SHOWN * 2)
            + "."
        )
    return " ".join(out)


def _say_decision_row(r: dict, today: date) -> str:
    s = f'"{r["title"]}" ({_when(r["day"], today)}' + (
        f", {_status(r['status'])})" if r["status"] and not r["replaced"] else ")"
    )
    if r["replaced"]:
        s += f', replaced by "{r["replaced_by"]}"' if r["replaced_by"] else ", replaced"
    if r.get("why"):
        s += f', reason: "{r["why"]}"'
    return s


def _say_decisions(f: dict, today: date) -> str:
    rows, n = f["rows"], f["total"]
    if not n:
        return (
            "I found no "
            + ("replaced decision" if f.get("replaced") else "decision")
            + (f' about "{f["query"]}"' if f["query"] else "")
            + " in Keepfold."
        )
    if f.get("from_chats"):
        parts = [
            f'"{r["quote"]}" (chat "{r["title"]}", {_when(r["day"], today)})' for r in rows[:SHOWN]
        ]
        return (
            f'I found no decision page about "{f["query"]}", but in '
            f"{chat_study._plural(n, 'saved chat')} you wrote: "
            + "; ".join(parts)
            + _and_more(n)
            + "."
        )
    parts = [_say_decision_row(r, today) for r in rows[:SHOWN]]
    if f.get("latest"):
        return f"Your most recent decision: {parts[0]}."
    head = f"{chat_study._plural(n, 'decision')} " + (
        f"{'was' if n == 1 else 'were'} replaced" if f.get("replaced") else f'about "{f["query"]}"'
    )
    return f"{head}, newest first: " + "; ".join(parts) + _and_more(n) + "."


def _status(s: str) -> str:
    return "proposed, not confirmed" if s == "proposed" else s


def lines(f: dict) -> list[str]:
    """Each row as a line for the model (chat_facts._lines puts `say` first), led by its
    origin tag; a tag lookalike in a title or quote is neutralised."""
    return [
        f"- {trust.tag(r.get('origin', trust.YOU))} {trust.neutral(ln[2:])}"
        for r, ln in zip(f["rows"], _lines(f), strict=True)
    ]


def _lines(f: dict) -> list[str]:
    if f["kind"] == "between":
        return [f"- {r['day']}: {r['title']}" for r in f["rows"]]
    if f["kind"] == "inventory" and f.get("named"):
        return [f"- {r['title']}: {r['lead']}" for r in f["rows"]]
    if f["kind"] == "inventory":
        return [f"- {r['day'] or 'undated'}: {r['title']}" for r in f["rows"]]
    if f["kind"] == "schedule":
        return [
            f"- {r['day']} ({_left(r['days_left'])}): {r['title']} ({r['source']})"
            for r in f["rows"]
        ]
    if f.get("from_chats"):
        return [
            f'- {r["day"] or "undated"}: in chat "{r["title"]}" you wrote: {r["quote"]}'
            for r in f["rows"]
        ]
    return [
        f"- {r['day'] or 'undated'}: {r['title']} ({_status(r['status']) or 'no status'}"
        + (f", replaced by {r['replaced_by']}" if r["replaced_by"] else "")
        + ")"
        + (f"; reason: {r['why']}" if r.get("why") else "")
        for r in f["rows"]
    ]
