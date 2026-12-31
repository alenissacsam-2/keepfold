"""The teacher: which of four moments a message is, and the card and script that go with it.

An AI app in the Student edition teaches in four moments: the student asks to be taught, says
they are lost, says to skip a topic or that they are not sure of it, or just talks. `moment` tells
them apart with a small regex table and says UNKNOWN rather than guess (a mixed or unmatched
message gets no script, only the card). The card is what Keepfold knows about the concept the
message names, and the topics the student left unsure; the script is what to do next. All pure:
`keepfold.tools.prime_teacher` gathers the facts from the vault. Part of `keepfold.prime`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from keepfold.index import _wrap
from keepfold.textnorm import WORD_RE

__all__ = [
    "TEACH",
    "CLARIFY",
    "TALK",
    "SKIP",
    "UNKNOWN",
    "CARD_MAX",
    "ONE_LINE_MAX",
    "TOTAL_MAX",
    "RULES",
    "moment",
    "script",
    "next_calls",
    "Facts",
    "card",
    "taught_facts",
    "style_slots",
    "STYLE_SLOTS",
]

TEACH, CLARIFY, TALK, SKIP, UNKNOWN = "teach", "clarify", "talk", "skip", "unknown"
CARD_MAX = 500  # the Teacher block, heading and wrapper included
TOTAL_MAX = 950  # the card and the script together
ONE_LINE_MAX = 160  # the card's one line in a talk or unknown moment
LOOK = 400  # characters of the message the rules read


def _any(*alts: str) -> re.Pattern:
    return re.compile("|".join(alts), re.IGNORECASE)


# One row a moment. A row may match anywhere (`search`) or only at the start (`match`): a task
# word opens an ordinary request, but "teach me ... " is teaching wherever it stands. A user-
# approved rule is one more alternative here. English, then romanised Hindi (hi), then Malayalam
# (ml): that is how students type them.
RULES: tuple[tuple[str, re.Pattern, bool], ...] = (
    (
        TEACH,
        _any(
            r"\bteach me\b",
            r"\bcan you teach\b",
            r"\bwalk me through\b",
            r"\bhelp me (?:to )?(?:learn|understand|revise|study)\b",
            r"\bi (?:want|need|would like|wanna) to (?:learn|study|revise)\b",
            r"\b(?:quiz|test) me\b",
            r"\bsamjh?a(?:o|na)\b|\bsamjh?a do\b",  # hi
            r"\b(?:sikh?|seekh?)(?:a|ha)?o\b|\b(?:sikh?|seekh?)a do\b",  # hi
            r"\bpadh?ao\b|\bpadha do\b",  # hi
            r"\b(?:sikhna|seekhna) hai\b",  # hi
            r"\bpadi(?:pp?i(?:kk|ch)\w*|kk(?:anam|an)\b)",  # ml
        ),
        False,
    ),
    (
        CLARIFY,
        _any(
            r"\b(?:do not|don'?t|dont|didn'?t|did not|can'?t|cannot) (?:really )?"
            r"(?:get|understand|follow)\b",
            r"\bconfus(?:ed|ing|ion)\b",
            r"\bmakes? no sense\b|\bdoes(?:n'?t| not) make sense\b",
            r"\blost me\b",
            r"\bi'?m (?:lost|stuck)\b|\bstuck (?:on|with|at)\b",
            r"\bwhat do you mean\b",
            r"\bnot clear\b|\bunclear\b",
            r"\bsam(?:a)?jh\w* (?:nahi|nhi|nahin)\b",  # hi
            r"\bconfuse ho\b|\bclear (?:nahi|nhi)\b",  # hi
            r"\bmanass?ilaa?y?i?ll?a\b|\bmanass?ilaakunnilla\b",  # ml
        ),
        False,
    ),
    (
        SKIP,
        _any(
            r"\bskip (?:this|it|that)\b|\blet'?s skip\b|\bskip (?:for now|the rest)\b",
            r"\bnot (?:really |too )?sure (?:about|of|on)\b|\bi'?m unsure\b",
            r"\bskip (?:kar|karo|karna)\b|\b(?:chhod|chod)(?:o| do)\b|\bpakka nahi\b",  # hi
            r"\bskip (?:cheyy\w*|aakk\w*)\b|\burappilla\b",  # ml
        ),
        False,
    ),
    (
        TALK,
        _any(
            r"(?:hi+|hello+|hey+|hiya|yo|sup|thanks?(?: you)?|thx|ty|ok(?:ay)?|cool|nice"
            r"|good (?:morning|night|evening|afternoon)|how are you|what'?s up"
            r"|namaste|namaskaram)(?: there)?\W*$",
            r"(?:please )?(?:can you )?(?:write|draft|compose|translate|proofread)\b",
            r"tell me a (?:joke|story)\b",
            r"(?:recommend|suggest)\b",
            r"what should i (?:eat|watch|wear|cook)\b",
        ),
        True,
    ),
)


def moment(prompt: str) -> str:
    """TEACH, CLARIFY or TALK when exactly one row matches the message; UNKNOWN for none or for
    a mix (it never guesses between two)."""
    text = prompt.strip()[:LOOK].replace("\u2019", "'")
    found = {m for m, rx, at_start in RULES if (rx.match if at_start else rx.search)(text)}
    return found.pop() if len(found) == 1 else UNKNOWN


# The scripts, at most three lines each: the "all" wording and the "five" wording (an app with
# the five-tool profile has no study tools, so a check is a self_report).
_TAUGHT = "keepfold_log(kind='taught', payload={'concept': <it>, 'summary': <one line>})"
_SELF = (
    "keepfold_log(kind='self_report', "
    "payload={'concept': <it>, 'verdict': <correct|partial|wrong>})"
)
SCRIPTS: dict[str, tuple[str, str]] = {
    TEACH: (
        "Teacher: ask one closed-book question on it first (keepfold_ask, how sure 1-4), then "
        "teach only the gap in small steps; never lecture unasked.\n"
        f"End with one more question (keepfold_grade), then {_TAUGHT}.",
        "Teacher: ask one closed-book question on it first (how sure 1-4), then teach only the "
        "gap in small steps; never lecture unasked.\n"
        f"End with one more question, record the answer: {_SELF}, then {_TAUGHT}.",
    ),
    CLARIFY: (
        "Teacher: do not repeat yourself. Ask which step lost them, then explain that one step "
        "another way.\n"
        "Log it: keepfold_log(kind='stuck', payload={'concept': <it>, 'why': <one line>}).\n"
        "Then check with one question (keepfold_ask, then keepfold_grade).",
        "Teacher: do not repeat yourself. Ask which step lost them, then explain that one step "
        "another way.\n"
        "Log it: keepfold_log(kind='stuck', payload={'concept': <it>, 'why': <one line>}).\n"
        f"Then check with one question and record it: {_SELF}.",
    ),
    SKIP: (
        "Teacher: they set this aside, so do not push or re-explain it.\n"
        "Log it: keepfold_log(kind='unsure', payload={'concept': <it>, 'reason': "
        "'skipped' or 'unsure'}).\n"
        "Say 'Added to your unsure list' and offer Undo (the reply's `undo`), then move on.",
    )
    * 2,
    TALK: (
        "Teacher: just answer what they asked.\n"
        f"If you teach something or they show they know it, log it once: {_TAUGHT}.",
    )
    * 2,
}
CALLS: dict[str, tuple[list[str], list[str]]] = {
    TEACH: (
        ["keepfold_ask", "keepfold_grade", "keepfold_log(kind='taught')"],
        ["keepfold_log(kind='self_report')", "keepfold_log(kind='taught')"],
    ),
    CLARIFY: (
        ["keepfold_log(kind='stuck')", "keepfold_ask", "keepfold_grade"],
        ["keepfold_log(kind='stuck')", "keepfold_log(kind='self_report')"],
    ),
    SKIP: (["keepfold_log(kind='unsure')"],) * 2,
    TALK: (["keepfold_log(kind='taught')"],) * 2,
}


def script(moment_: str, five: bool = False) -> str:
    """The lines for `next` in this moment; "" for UNKNOWN (no script, only the card)."""
    return SCRIPTS[moment_][five] if moment_ in SCRIPTS else ""


def next_calls(moment_: str, five: bool = False) -> list[str]:
    """The calls the script may lead to, for the structured `teach` field."""
    return list(CALLS[moment_][five]) if moment_ in CALLS else []


@dataclass
class Facts:
    """What the card says about one concept; every text is already neutralised and framed."""

    id: str
    title: str
    state: str  # the state's label: "Learning"
    checked: int | None = None  # days since the last check
    forgotten: bool = False  # retrievability under 0.5
    needs: list[str] = field(default_factory=list)  # "Heap top-k (Not started)"
    back: str = ""  # "Go back to Heap top-k first: ..." (`planner.remedial.says`)
    watch: str = ""  # one open mistake: its Pattern and Fix
    taught: tuple[str, str] | None = None  # (day, summary) of the last taught event
    times: int = 0  # taught events since the last check
    checked_ever: bool = True
    style: str = ""  # the way the student likes to be taught
    unsure: str = ""  # the open unsure/skipped topics (`unsure_line`), already safe


def _ago(days: int) -> str:
    return "today" if days <= 0 else f"{days} day{'s' * (days != 1)} ago"


def card_lines(f: Facts) -> list[str]:
    """The card's lines, most useful first, so the last ones are cut first."""
    head = f"[[{f.id}]] {f.title}: {f.state}"
    head += f", last checked {_ago(f.checked)}" if f.checked is not None else ", not checked yet"
    head += ", likely forgotten" if f.forgotten else ""
    out = [head[:ONE_LINE_MAX]]
    if f.back:  # the same prerequisites as `needs`, with the reason: it replaces that line
        out.append(f.back)
    elif f.needs:
        out.append("Needs first: " + ", ".join(f.needs))
    if f.watch:
        out.append(f"Watch: {f.watch}")
    if f.taught:
        when = f"Taught {f.taught[0]}"
        if f.times:
            kind = "not checked since" if f.checked_ever else "never checked"
            when += f" (taught {f.times} time{'s' * (f.times != 1)}, {kind})"
        out.append(f"{when}: {f.taught[1]}")
    if f.unsure:
        out.append(f.unsure)
    if f.style:
        out.append(f"Style: {f.style}")
    return out


UNSURE_SHOWN = 3  # topics the unsure line names before "+n more"


def unsure_line(titles: list[str]) -> str:
    """The one line naming the topics the student left unsure or skipped, so the AI app comes
    back to them ("" for none). `titles` are already safe."""
    if not titles:
        return ""
    more = len(titles) - UNSURE_SHOWN
    names = ", ".join(titles[:UNSURE_SHOWN]) + (f" (+{more} more)" if more > 0 else "")
    return f"Left unsure or skipped, offer a return: {names}"


def card(f: Facts, full: bool, room: int = CARD_MAX) -> str:
    """The card's text (to be put as the Teacher block), whole lines only and within `room`
    characters of block; one line when not `full`; "" when not even that fits."""
    lines = card_lines(f)
    if not full:  # the one line, and the unsure line: it is not about the concept asked
        lines = lines[:1] + ([f.unsure] if f.unsure else [])
    while lines and _block_size(lines) > min(room, CARD_MAX):
        lines.pop()
    return "\n".join(lines)


def unsure_block(line: str, room: int = CARD_MAX) -> str:
    """`line` alone as the Teacher block's text (a message that names no concept); "" when the
    block would not fit in `room`."""
    return line if line and _block_size([line]) <= min(room, CARD_MAX) else ""


def _block_size(lines: list[str]) -> int:
    """The characters the Teacher block takes with these lines: heading and wrapper included."""
    return len(f"## Teacher\n{_wrap('teacher', chr(10).join(lines))}")


def _is_taught(ev: dict) -> bool:
    p = ev.get("payload")
    return ev.get("kind") == "taught" or (
        ev.get("kind") == "log" and isinstance(p, dict) and p.get("kind") == "taught"
    )


def _is_check(ev: dict) -> bool:
    p = ev.get("payload")
    return ev.get("kind") == "grade" or (
        ev.get("kind") == "log" and isinstance(p, dict) and p.get("kind") == "self_report"
    )


def taught_facts(events: list[dict], concept: str) -> tuple[tuple[str, str] | None, int]:
    """((day, summary) of the last taught event on `concept`, taught events since its last
    check). shortcut: a voided or remapped event counts as it is written; the fold's `unchecked`
    decides whether the card says it at all."""
    obj = f"concept:{concept}"
    mine = [ev for ev in reversed(events) if ev.get("object") == obj]  # newest first
    last = next((ev for ev in mine if _is_taught(ev)), None)
    since_check = []
    for ev in mine:
        if _is_check(ev):
            break
        since_check.append(ev)
    times = sum(_is_taught(ev) for ev in since_check)
    if last is None:
        return None, times
    payload = last.get("payload") if isinstance(last.get("payload"), dict) else {}
    return (str(last.get("day") or ""), str(payload.get("summary") or "")), times


STYLE_SECTION = re.compile(r"learn|study|teach|explain", re.IGNORECASE)


STYLE_SLOTS = 2  # style lines a card carries
OVER_LIMIT = "dropped: over slot limit"
OLDER_DUPLICATE = "dropped: older duplicate"
NOT_YOURS = "dropped: not confirmed by you"


def _style_candidates(rows: list[dict], is_yours) -> tuple[dict[str, dict], list]:
    """(newest line of each text, [(row, drop reason)] for AI guesses and older copies)."""
    cands = [
        r
        for r in rows
        if r["page"] == "preferences"
        and r["status"] == "live"
        and STYLE_SECTION.search(r["section"])
    ]
    drops = [(r, NOT_YOURS) for r in cands if not is_yours(r)]
    best: dict[str, dict] = {}
    for r in (r for r in cands if is_yours(r)):
        key = " ".join(r["text"].lower().split())
        old = best.get(key)
        if old is not None:
            drops.append(
                (old if (r.get("day") or "") >= (old.get("day") or "") else r, OLDER_DUPLICATE)
            )
        if old is None or (r.get("day") or "") >= (old.get("day") or ""):
            best[key] = r
    return best, drops


def style_slots(rows: list[dict], is_yours, prompt: str = ""):
    """(the claim rows that take the STYLE_SLOTS style slots, [(row, drop reason)] for the rest).
    Candidates: live preference lines in a learning-ish section. A line that is not `is_yours(row)`
    (an AI app's guess) never takes a slot; of equal lines the newest stays; the rest rank by the
    prompt words they hold, then a confirmed tier over a typed one, then the newest day."""
    best, drops = _style_candidates(rows, is_yours)
    words = {w.lower() for w in WORD_RE.findall(prompt) if len(w) > 3}
    live = sorted(best.values(), key=lambda r: r.get("day") or "", reverse=True)
    live.sort(key=lambda r: (-sum(w in r["text"].lower() for w in words), r["tier"] != "confirmed"))
    drops += [(r, OVER_LIMIT) for r in live[STYLE_SLOTS:]]
    return live[:STYLE_SLOTS], drops
