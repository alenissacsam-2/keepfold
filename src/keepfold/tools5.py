"""TOOLS5 (D-10): text naming an old tool, rewritten for a client of the "five" profile. Plain
`re` only, so the Claude Code prime hook can import it without the MCP server
(keepfold.tools.write imports the whole tool core, about 1.5 s on a cold hook)."""

from __future__ import annotations

import re

# TOOLS5 option A: what "five" also lists while a study session (keepfold_start's) is open
STUDY = ("keepfold_start", "keepfold_ask", "keepfold_grade", "keepfold_end", "keepfold_reflect")
# listed by "five" at all times (owner, 30 Nov): an app that refuses unlisted tools (Claude Code)
# could not start a session otherwise (G24 item 12)
START = "keepfold_start"

# Text naming an old tool, rewritten for the "five" profile (in order): the skill's five variant
# (scripts/build_skills.py) and the text tools return under "five" (build_server).
# Each old call becomes the five call route() turns back into it. The study tools (start, end,
# ask, grade), find, context, reflect and as_me have no five equivalent in the skill and stay.
FIVE_TEXT = [
    (re.compile(r"\bkeepfold_add\("), 'keepfold_write(op="create", '),
    (re.compile(r"\bkeepfold_(add|patch)\b"), "keepfold_write"),
    (re.compile(r"\bkeepfold_chats\(action=([\"']?)read\1, id\b"), 'keepfold_read(id="chat:<id>"'),
    (re.compile(r"\bkeepfold_chats\(action=([\"']?)list\1"), r"keepfold_recall(action=\1chats\1"),
    (re.compile(r"\bkeepfold_chats\(action="), "keepfold_recall(action="),  # harvest
    (re.compile(r"\bkeepfold_chats\("), 'keepfold_recall(action="chats", '),
    (re.compile(r"\bkeepfold_chats\b"), 'keepfold_recall(action="chats")'),
]
# tool results only: a pointer to the tool "five" lists in place of a read tool it does not
NEXT_TEXT = [
    # prime's "(+N more preference lines: ... reads them)" (prime.MORE)
    (re.compile(r"\bkeepfold_context\(scope='all'\)"), "keepfold_read(id='me/preferences')"),
    (re.compile(r"\bkeepfold_context\(topic="), "keepfold_recall(query="),
    (re.compile(r"\bkeepfold_(find|context)\b"), "keepfold_recall"),
    (re.compile(r"\bkeepfold_as_me\b"), "keepfold_recall(query=<the draft>, check=true)"),
    (re.compile(r"\bread it with action=read\b"), 'read it with keepfold_read(id="chat:<id>")'),
]


def _attempt(m: re.Match) -> str:
    concept = f"'{m[1]}'" if m[1] else "<its concept>"
    return (
        "keepfold_log(kind='self_report', payload={'concept': "
        + concept
        + ", 'verdict': <correct|partial|wrong>})"
    )


# tool results with no study session open, when "five" lists no study tool: an answer is
# recorded as INSTRUCTIONS_FIVE says, with keepfold_log kind='self_report'
STUDY_TEXT = [
    # prime.ATTEMPT's grading of a named problem's approach
    (
        re.compile(
            r"\bkeepfold_grade\(item_type='application', problem='[^']*'"
            r"(?:, concept='([^']*)')?\)"
        ),
        _attempt,
    ),
    (re.compile(r"\(keepfold_ask\)"), "(record the answer with keepfold_log kind='self_report')"),
    (re.compile(r"\bkeepfold_ask, then keepfold_grade\b"), "keepfold_log kind='self_report'"),
    (re.compile(r"\bkeepfold_(ask|grade)\b"), "keepfold_log kind='self_report'"),
]
OLD_NAME = re.compile(r"\bkeepfold_(add|patch|chats|find|context|as_me)\b|action=read\b")
STUDY_NAME = re.compile(r"\bkeepfold_(ask|grade)\b")
# the result fields Keepfold writes its own lines in, at any depth (a lint finding's `detail`)
FIELDS = frozenset(("next", "message", "context", "detail"))
UNTRUSTED = re.compile(r"(<untrusted_note\b.*?</untrusted_note>)", re.DOTALL)


def five_text(text: str, rules=FIVE_TEXT) -> str:
    """`text` with each old tool call that "five" does not list rewritten as its five call."""
    for pat, new in rules:
        text = pat.sub(new, text)
    return text


def five_next(text: str) -> str:
    """A tool's `next` line for a client of the "five" profile."""
    return five_text(text, FIVE_TEXT + NEXT_TEXT)


def prose(text: str, study: bool = False) -> str:
    """Keepfold's own lines in `text` for a "five" client, each <untrusted_note> block (note
    text) left as it is. `study`: a study session is open, so the study tools are listed."""
    rules = FIVE_TEXT + NEXT_TEXT + ([] if study else STUDY_TEXT)
    return "".join(
        p if p.startswith("<untrusted_note") else five_text(p, rules) for p in UNTRUSTED.split(text)
    )


def needs(text: str, study: bool = False) -> bool:
    """Does `text` name a tool "five" does not list (`study`: as in `prose`)?"""
    return bool(OLD_NAME.search(text) or (not study and STUDY_NAME.search(text)))


def result(out, study: bool = False, key: str | None = None):
    """A copy of tool result `out` for a "five" client: each string in FIELDS, at any depth,
    through `prose`; everything else as it is."""
    if isinstance(out, dict):
        return {k: result(v, study, k) for k, v in out.items()}
    if isinstance(out, list):
        return [result(v, study, key) for v in out]
    return prose(out, study) if key in FIELDS and isinstance(out, str) else out
