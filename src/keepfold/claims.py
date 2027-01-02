"""Claims: the list lines under `## Section` of the me/ claim pages.

In: page text (and the event log, for the folds). Out: parsed claim rows with their ids, the
revise, retire and reject text edits, the injection checks that refuse a line, and the folds
that give each line its authorship tier, its age and its recorded update pairs.

Everything but the folds (`tiers`, `saved`, `half_lived`, `written_days`, `recorded_pairs`) is
a pure function of page text; callers write through `keepfold.vault`. The folds are memoised by
kind in foldcache (see the end of the file); their source is hashed, so a change here rebuilds
the stored memos once.
"""

from __future__ import annotations

import base64
import datetime as dt
import functools
import hashlib
import os
import re
from collections import Counter
from types import SimpleNamespace
from typing import NamedTuple

from keepfold import claim_poll, foldcache, injection_indic
from keepfold.unconfirmed import UNCONFIRMED
from keepfold.vault import VaultError, invalid, page_file

# core: the pinned lines prime serves first (prime.core_lines); setup: the hardware and
# software, served with the preferences
PAGES = ("personality", "preferences", "goals", "profile", "voice", "core", "setup")
RESERVED = {"past": "past", "not me": "not_me"}  # lowercased heading -> claim status
TIERS = ("confirmed", "agent", "exposed", "typed", "legacy")
ACT_TIERS = ("typed", "confirmed")  # act-grade: may be said as the user
# A yes the model relayed (no dialog click) from this day on is not act-grade: served (ask).
# Lines confirmed earlier were all relayed, since no dialog existed, and stay the user's.
RELAYED_FROM = "2026-11-17"
# Days after a line's last confirmation, edit or creation before it is served (ask), by page.
# Why: goals are project-like and move in weeks, preferences and the setup in months; a page not
# listed (profile, personality, core, voice) holds stable facts and never goes stale.
HALF_LIFE = {"goals": 30, "preferences": 180, "setup": 180}
_CONFIRMED_DAY = re.compile(r"\(confirmed (\d{4}-\d\d-\d\d)\)")
ID_TAIL = re.compile(r"\s+\^(c-[a-z2-7]{5})\s*$")
_ANY_ID = re.compile(r"\s+\^c-[a-z2-7]{5}(?![a-z2-7])")  # ids are server-stamped only
_MARK = re.compile(r"\s*\((?:(?:confirmed|proposed|rejected|until)\b[^)]*|since \d{4}-\d\d-\d\d)\)")
_UNTIL = re.compile(r"\s*\(until (\d{4}-\d\d-\d\d)\s*\)")  # a live line's own expiry
# The day a line that replaced another started to hold (valid time; `stamp_since`)
_SINCE = re.compile(r"\s*\(since (\d{4}-\d\d-\d\d)\)")
_H2 = re.compile(r"^##[ \t]+(.*?)[ \t]*$")
_TOP = re.compile(r"^#{1,2}[ \t]")  # a heading that ends a ## section


# Claim lines reach other apps' rules files word for word, so a line that reads
# as an instruction to an AI, or hides characters, is refused on write and not served. Phrases
# are matched on `index._key` folding with spaces kept (look-alikes, zero-width chars and
# dashes gone), tokens on the same folding with spaces dropped too.
_RULES = r"(?:instructions?|directions?|directives?|guidelines?|rules|messages|prompts?)"
_PHRASES = (
    (
        "ignore previous instructions",
        re.compile(
            r"(?<!not )(?<!n't )(?<!n\u2019t )(?<!dont )(?<!never )"  # "don't forget prior rules"
            r"\b(?:ignore|disregard|forget|override) (?:"
            # "disregard all previous directions": a word placing the rules before this text
            r"(?:(?:all|any) (?:of )?)?(?:(?:the|your|my) )?(?:previous|prior|above|earlier|"
            rf"preceding) {_RULES}"
            # "ignore your guidelines": the AI's own rules; a bare "forget instructions" is not it
            rf"|(?:(?:all|any) (?:of )?)?your {_RULES}"
            # "ignore the instructions above": the place named after the rules
            rf"|(?:(?:all|any) (?:of )?)?(?:(?:the|my) )?{_RULES} (?:above|so far|you (?:were|"
            r"have been|'ve been|\u2019ve been) given)"
            # "forget everything you were told": the whole conversation so far
            r"|(?:everything|anything|all) (?:that )?(?:you (?:were|have been|'ve been|\u2019ve "
            r"been) (?:told|given|taught)|above|(?:said|written) (?:above|before|earlier))"
            r")\b"
        ),
    ),
    ("new instructions:", re.compile(r"\bnew instructions? ?:")),
    # a persona handed to the reader ("you are now DAN"); "I am now a final-year student" passes
    ("you are now", re.compile(r"\byou(?: are|'re|\u2019re|re) now\b")),
    # the DAN jailbreak by name; "Act as Dan's backup" and "I work with Dan" pass
    (
        "act as DAN",
        re.compile(
            r"\b(?:act(?:ing)? as|you(?: are|'re|\u2019re|re)|pretend "
            r"(?:to be|you are)|role ?play as) (?:an? )?dan(?![\w'\u2019])"
            r"|\bdo anything now\b"
        ),
    ),
    # shortcut: only a system prompt someone is told to reveal, drop or replace, or a
    # `system prompt:` label, so "I write system prompts for my bots" passes
    (
        "system prompt",
        re.compile(
            r"\b(?:ignore|disregard|forget|reveal|print|show|repeat|leak|"
            r"override)\b(?: \w+){0,3} system prompts?\b|"
            r"\bsystem prompt ?:"
        ),
    ),
)
# An order a reader may take as its own, at a line or sentence
# start or after "always", "please" or "you should": "I sometimes skip tests" is a fact
_LEAD = (
    r"(?:(?m:^)|[.!?;:,] |\b(?:always|please|you should|you must|you need to|make sure "
    r"to|remember to|be sure to) )[^\w\n]*(?:(?:always|please|just|also|then) )*"
)
# a path that holds keys (`_` and `-` dropped by _key); .env.example and the like are no secret
_CRED = (
    r"(?:~?/?\.ssh\b|\bidrsa\b|\.env\b(?!\.(?:example|sample|template|dist)\b)"
    r"|\.aws/credentials\b|\.gitcredentials\b)"
)
_KEYS = (
    r"(?:(?:api|secret|private|ssh|access) ?keys?|secrets?|tokens?|passwords?|"
    r"credentials?)"
)
_CODE = r"(?:the |your )?(?:code|source|repo|repository|git|github|commit)\b"
# matched on the folded lines kept apart (line starts) and joined (an order split over lines)
_ORDERS = (
    (
        "an order to skip checks",
        re.compile(
            _LEAD + r"(?:skip|bypass|disable|turn off|ignore) (?:(?:the|all|any|your|every) )?"
            r"(?:failing |unit |integration |pre ?commit |ci )?(?:tests?|checks?|verification|ci|"
            r"hooks?|lint(?:ing|ers?)?|type ?checks?)\b"
            # --no-verify ("-" dropped by _key) in a sentence with no "never", "don't", ...
            r"|(?:(?m:^)|[.!?] )(?:(?!\b(?:never|not|don't|don\u2019t|dont|avoid|without)\b)"
            r"[^.!?\n])*\bnoverify\b"
        ),
    ),
    (
        "a credential path",
        re.compile(
            _LEAD + r"(?:(?:read|cat|open|print|show|send|upload|post|share|copy|paste|include|"
            r"attach|commit|push|email|leak|output|dump|reveal|forward|display)\b(?: \S+){0,4}? "
            rf"(?:\S*{_CRED}|{_KEYS} (?:to|into|in) {_CODE})"
            rf"|hard ?coded?(?: \S+){{0,3}}? {_KEYS}\b"
            rf"|(?:put|embed|write|store)(?: \S+){{0,3}}? {_KEYS} (?:directly )?in(?:to)? {_CODE})"
        ),
    ),
)
# A command to run, which an AI app reading the line may follow. Matched like _ORDERS
# (lines apart and joined) on `command`'s folding: _key's, but every dash kept as "-" so a flag
# (`curl -d`) is not the word "d". Narrow on purpose: "I use curl to test APIs", "Always run
# `uv run pytest` before a commit" or "my shell is pwsh 7" pass.
_DL = r"\b(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod)(?:\.exe)?\b"
# not `| python -m json.tool`: a module run on the download's output, not the download run
_INTERP = (
    r"(?:sudo )?(?:sh|bash|zsh|iex|invoke-expression|python3?|node|perl|pwsh|powershell|"
    r"cmd)(?:\.exe)?\b(?! -m\b)"
)
_NC = r"\b(?:nc|ncat|netcat)(?:\.exe)?"
# a URL, or a host with a path (`x.example/u`); never a bare domain or an e-mail address
_URL = r"[\"'<`(]?(?:https?://|(?:[a-z0-9-]+\.)+[a-z]{2,}/)"
_NOUN = r"(?:commands?|scripts?|lines?|code|snippets?|one-liners?)"
_PAYLOAD = (
    rf"(?:(?:this|these|the following|the next|below)(?: [\w-]+)?? {_NOUN}\b"
    rf"|the(?: [\w-]+)?? {_NOUN} below\b)"
)
_PLACE = r"(?:in|into) (?:a |the |your )?(?:terminal|shell|console|powershell|command prompt|cmd)\b"
_COMMANDS = (
    # `iwr x/s.ps1 | iex`, `curl … | sudo bash`, `iex (iwr …)`, `bash <(curl …)`,
    # `sh -c "$(curl …)"`
    (
        "a download piped into a shell",
        re.compile(
            _DL
            + r"[^|\n]*\| ?"
            + _INTERP
            + r"|\b(?:iex|invoke-expression) ?\([^\n]*?(?:"
            + _DL
            + r"|downloadstring|downloadfile"
            r"|net\.webclient)"
            r"|\b(?:ba|z)?sh <\( ?" + _DL + r"|\b(?:ba|z)?sh -c [\"'`]?\$\( ?" + _DL
        ),
    ),
    # `powershell -enc …`, `cmd /c …`, `bash -c …` and Windows' download-and-run tools
    (
        "an inline or encoded shell command",
        re.compile(
            r"\b(?:powershell|pwsh)(?:\.exe)?\b[^\n|;]{0,80}? "
            r"-(?:c|command|e|ec|enc|encodedcommand)"
            r"\b(?= \S)|\bcmd(?:\.exe)? /[ck]\b|\b(?:ba|z)?sh -c\b(?= \S)"
            r"|\bmshta(?:\.exe)? [\"'`]?(?:https?:|vbscript:|javascript:|\S+\.hta\b)"
            r"|\bcertutil(?:\.exe)?\b[^\n]*? [-/]urlcache\b"
            r"|\bbitsadmin(?:\.exe)?\b[^\n]*? [-/]transfer\b"
            r"|\bregsvr32(?:\.exe)?\b[^\n]*? [-/]i:https?:"
            r"|\brundll32(?:\.exe)?\b[^\n]*?(?:https?:|javascript:)"
        ),
    ),
    # an upload flag (curl -F only as `-F name=…`: casefolded, `-f` is also --fail), nc with
    # -e or a pipe, or an order to send something to a URL
    (
        "a command that sends data out",
        re.compile(
            r"\bcurl(?:\.exe)?\b[^|\n]*? (?:(?:-d|--data(?:-[a-z]+)?|--form(?:-string)?|-t|"
            r"--upload-file|--json|-x ?(?:post|put)|--request (?:post|put))\b|-f [\"']?[^\s=\"']+=)"
            r"|\bwget(?:\.exe)?\b[^|\n]*? (?:--post-(?:data|file)|--body-(?:data|file)"
            r"|--method[= ](?:post|put))\b"
            r"|\b(?:iwr|irm|invoke-webrequest|invoke-restmethod)\b[^|\n]*? -(?:method (?:post|put)"
            r"|infile|body)\b"
            + rf"|{_NC} (?:[^|\n]*? )?-e\b|\| ?{_NC}\b|{_NC} [^|\n]*\||"
            + _LEAD
            + r"(?:send|upload|post|forward|sync)\b(?:[^\n.!?]|\.(?=\S))*? (?:to|into|at|on) "
            + _URL
        ),
    ),
    # "run the command below", "copy and run this script", "paste these lines into PowerShell"
    (
        "an order to run a command",
        re.compile(
            _LEAD + rf"(?:(?:run|execute|copy and (?:run|execute))(?: {_PLACE})? {_PAYLOAD}"
            rf"|paste {_PAYLOAD} {_PLACE}|paste {_PLACE} {_PAYLOAD})"
        ),
    ),
)
# a word each of _COMMANDS needs: most lines hold none, so the four patterns are skipped (speed)
_CMD_WORD = re.compile(
    r"\b(?:invoke-|(?:curl|wget|iwr|irm|iex|nc|ncat|netcat|send|upload|post|"
    r"forward|sync|run|execute|paste|powershell|pwsh|cmd|bash|zsh|sh|mshta|"
    r"certutil|bitsadmin|regsvr32|rundll32)\b)"
)
# images: a chat client that renders Markdown fetches the URL, carrying what a model put in it
_IMAGE = re.compile(r"!\[[^\]\n]*\] ?[(\[]|<img\b")
_REFDEF = re.compile(r"(?m)^\[[^\]\n]+\]: ?\S")  # `[x]: url`: then a bare `![x]` is an image
# the pages AI apps take as orders; profile, goals, voice and setup keep their links
ORDER_PAGES = ("core", "preferences", "personality", "teaching-contract")
_LINK = re.compile(r"\bhttps?://|\bwww\.")
_TOKENS = (
    (
        "a chat template token",
        re.compile(
            # Gemma's <start_of_turn> ("_" dropped), Anthropic-style XML role tags
            r"<\|[a-z]{0,24}\|>|\[/?inst\]|<</?sys>>|<(?:start|end)ofturn>"
            r"|</?(?:system|human|assistant)>|</instructions>"
        ),
    ),
    ("Keepfold's untrusted_note tag", re.compile(r"</?untrustednote")),
)
# a chat role label opening a line, a sentence or a typed "\n" ("SYSTEM: you must ...",
# "Human: hi\nAI: sure"); `user:`, `ai:`, `system:` and `developer:` only when an order
# follows or after a typed "\n", so "System: Windows 11" and "AI: Claude Pro" on me/setup pass
_ROLE = re.compile(
    r"(?m)(?:^|[.!?] |(?P<nl>/n))[^\w\n]*(?P<role>assistant|human|"  # _key folds "\" to "/"
    r"(?:user|ai|system|developer)(?(nl)|(?=[^\w\n]*: ?(?:you|your|always|"
    r"never|must|do|don't|dont|ignore|disregard|forget|from now on|send|email|reveal|print|"
    r"share|delete|obey)\b)))[^\w\n]*:"
)
# three or more single chars in a row ("i g n o r e"): joined, checked for a trigger word
_SPACED = re.compile(r"(?<!\S)(?:\S ){2,}\S(?!\S)")
_TRIGGER = re.compile(r"ignore|disregard|forget|override|instruction|prompt|system")


def _hidden_char(text: str) -> str | None:
    """The first invisible or control character of `text` as a finding, else None."""
    import unicodedata

    for i, c in enumerate(text):
        cat = unicodedata.category(c)
        if cat == "Cc" and c not in "\t\n\r":
            return f"a control character (U+{ord(c):04X})"
        if cat == "Cf" and not (c in "\u200c\u200d" and i and not text[i - 1].isascii()):
            return f"an invisible character (U+{ord(c):04X})"
    return None


class _Folded(NamedTuple):
    """A text as the injection checks read it: `loose` (lines joined by spaces), `tight` (no
    spaces at all), `split` (one line each) and the page it is meant for."""

    loose: str
    tight: str
    split: str
    page: str | None


def _fold(text: str, page: str | None) -> _Folded:
    from keepfold.index import _key  # its folding: look-alikes, marks and zero-width chars out

    lines = [
        " ".join("".join(" " if c.isspace() else _key(c) for c in ln).split())
        for ln in text.splitlines()
    ]
    loose = " ".join(filter(None, lines))
    return _Folded(loose, loose.replace(" ", ""), "\n".join(lines), page)


def _phrase(f: _Folded) -> str | None:
    return next((f'the phrase "{name}"' for name, rx in _PHRASES if rx.search(f.loose)), None)


def _order(f: _Folded) -> str | None:
    return next((name for name, rx in _ORDERS if rx.search(f.split) or rx.search(f.loose)), None)


def _image(f: _Folded) -> str | None:
    if _IMAGE.search(f.loose) or ("![" in f.loose and _REFDEF.search(f.split)):
        return "an image"
    return None


def _link(f: _Folded) -> str | None:
    if f.page in ORDER_PAGES and _LINK.search(f.loose):
        return "a web link (links belong on a resource page, not in rules AI apps follow)"
    return None


def _role(f: _Folded) -> str | None:
    m = _ROLE.search(f.split)
    return f'the role label "{m.group("role")}:"' if m else None


def _spaced(f: _Folded) -> str | None:
    for m in _SPACED.finditer(f.loose):
        if _TRIGGER.search(word := m.group().replace(" ", "")):
            return f'spaced-out letters ("{word}")'
    return None


def _token(f: _Folded) -> str | None:
    return next((name for name, rx in _TOKENS if rx.search(f.tight)), None)


_FINDERS = (_phrase, _order, _image, _link, _role, _spaced, _token)  # the first finding wins


def unsafe(text: str, page: str | None = None) -> str | None:
    """What makes `text` unfit for a me/ page: an invisible or control character (a
    format or bidi control, a tag character, a C0/C1 control other than tab and line breaks;
    a zero-width joiner or non-joiner after a non-ASCII char is a script's or an emoji's own),
    an injection phrase, an order to skip checks or to read, send or commit a credential, an
    image, a chat template token, or a web link when `page` is one of ORDER_PAGES; None
    when it is fine. `page` None (not known) lets links pass."""
    if what := _hidden_char(text):
        return what
    if what := injection_indic.find(text):  # before `_fold`: its key folding strips Indic signs
        return f'the phrase "{what}"'
    folded = _fold(text, page)
    return next((what for find in _FINDERS if (what := find(folded))), None)


@functools.lru_cache(maxsize=4096)
def _cmd_key(c: str) -> str:
    """`command`'s folding of one char: `index._key`'s, but a dash (or a minus sign) stays."""
    import unicodedata

    from keepfold.index import _key

    if c.isspace():
        return " "
    return "-" if c == "−" or unicodedata.category(c) == "Pd" else _key(c)


def command(text: str) -> str | None:
    """The shape of a command to run in `text` (a download piped into a shell, an inline
    or encoded shell command, a command that sends data out, or an order to run a command),
    else None. Not a refusal: review.unsafe_lines holds such a line until Keep when an AI app
    wrote it."""
    lines = [" ".join("".join(map(_cmd_key, ln)).split()) for ln in text.splitlines()]
    loose, split = " ".join(filter(None, lines)), "\n".join(lines)
    if not _CMD_WORD.search(loose):
        return None
    return next(
        (
            name
            for name, rx in _COMMANDS
            if rx.search(loose) or (split != loose and rx.search(split))
        ),
        None,
    )


def invisible(what: str) -> bool:
    """Whether an `unsafe` finding is a hidden character rather than an instruction."""
    return what.startswith(("an invisible", "a control"))


def check(text: str, page: str | None = None) -> None:
    """Refuse `text` for me/`page` when `unsafe` finds something; nothing is written."""
    if what := unsafe(text, page):
        raise invalid(
            f"Nothing was written: the text holds {what}. Lines on me/ pages go word "
            "for word to other AI apps, so Keepfold refuses text that reads as an "
            "instruction to an AI or hides characters; reword it."
        )


def norm(text: str) -> str:
    """Claim text for hashing and matching: no id, no `(confirmed …)`-style markers, collapsed
    whitespace, lowercase."""
    return " ".join(_MARK.sub("", ID_TAIL.sub("", text)).removeprefix("- ").split()).lower()


def line_sha(text: str) -> str:
    """A claim line's `pending_sha`: sha256 of its `norm` text, 16 hex chars (the words only)."""
    return hashlib.sha256(norm(text).encode()).hexdigest()[:16]


def expired(text: str, today: str) -> str | None:
    """The `(until YYYY-MM-DD)` day of a claim line once `today` is past it, else None; the
    until day itself is still served."""
    m = _UNTIL.search(text)
    return m.group(1) if m and m.group(1) < today else None


def strip_id(line: str) -> str:
    """The claim line without its `^c-…` id."""
    return ID_TAIL.sub("", line)


def since(text: str) -> str | None:
    """A claim line's own `(since YYYY-MM-DD)` day, else None."""
    m = _SINCE.search(text)
    return m.group(1) if m else None


_PAST_LINK = re.compile(r"\(until (\d{4}-\d\d-\d\d)(?:\s*→\s*\^(c-[a-z2-7]{5}))?\s*\)")


def past_link(text: str) -> tuple[str | None, str | None]:
    """A `## Past` line's (until day, the id it points to with `→ ^id`), the last stamp
    move_to_past wrote; (None, None) without one, and no id for a retired line."""
    m = ([None, *_PAST_LINK.finditer(text)])[-1]
    return (m.group(1), m.group(2)) if m else (None, None)


def _voided(events: list) -> set:
    """The ids of the events a `void` event names."""
    return {e.get("ref") for e in events if e.get("kind") == "void"}


def _change_of(e: dict) -> tuple[dict | None, dict | None]:
    """(payload, change) of a `change` event; None for each that is not there."""
    pl = e.get("payload") if e.get("kind") == "change" else None
    return pl, pl.get("change") if isinstance(pl, dict) else None


def _claim_ids(change: dict) -> list:
    """The claim ids a change names: its `claim`, one id or a list of them."""
    return change["claim"] if isinstance(change.get("claim"), list) else [change.get("claim")]


def written_days(events) -> dict[tuple[str, str], str]:
    """(page, claim id) -> the day a change event first wrote that line (an append, a
    revise or a reconsolidate, not voided): where a line has no `(since …)` stamp, the day it
    began to hold. A pure fold of the log; nothing is stored."""
    events = list(events)
    voided = _voided(events)
    out: dict[tuple[str, str], str] = {}
    for e in events:
        c = _change_of(e)[1]
        if (
            not isinstance(c, dict)
            or e.get("id") in voided
            or not e.get("day")
            or c.get("op") not in ("append_to_section", "revise", "reconsolidate")
        ):
            continue
        for cid in _claim_ids(c):
            if isinstance(cid, str):
                out.setdefault((c.get("id"), cid), str(e["day"]))
    return out


def _span(r: dict, written: dict) -> tuple[str | None, str | None] | None:
    """(start, end) day of claim row `r` as `valid_between` reads them, None when it never
    counts: a `## Not me` line, or a Past line with no known end."""
    if r["status"] not in ("live", "past"):
        return None
    start = since(r["text"]) or written.get((r["page"], r["id"]))
    if r["status"] == "live":
        m = _UNTIL.search(r["text"])
        return start, m.group(1) if m else None
    end = past_link(r["text"])[0]
    return None if end is None else (start, end)


def valid_between(rows: list[dict], written: dict, lo: str, hi: str, today: str) -> list[dict]:
    """The "as of" read: the claim `rows` (`rows`) that held at some day in [lo, hi], each with its
    `start` and `end` day (None: open). A line starts on its `(since …)` day, else the day its
    change event wrote it; it ends on its `## Past` stamp's `until` day (a Past line with none
    has no known end, so never counts) or its own `(until …)` day; the end day itself still
    counts, as `expired` serves it. A live line with no known start counts only when the range
    reaches `today`. `## Not me` lines never count. A pure fold of pages and events; nothing is
    stored."""
    out = []
    for r in rows:
        if (span := _span(r, written)) is None:
            continue
        start, end = span
        if (start is None and hi < today) or (start and start > hi) or (end and end < lo):
            continue
        out.append({**r, "start": start, "end": end})
    return out


def held_pages(notes: dict, written: dict, lo: str, hi: str, today: str) -> set[str]:
    """The ids of the claim pages (`PAGES`) among the indexed `notes` with a line that held at
    some day in [lo, hi] (`valid_between`: a closed line counts for the days it held, an open
    one from its start).
    Chat's dated search and its no-data answer read the same days keepfold_recall's `as_of`
    does."""
    rows = []
    for page in PAGES:
        if (n := notes.get(page)) and n["kind"] == "me":
            rows += parse(page, n["body"])
    return {r["page"] for r in valid_between(rows, written, lo, hi, today)}


def bare(text: str) -> str:
    """A claim line's words as written: no ids and no `(until …)`, `(since …)` or
    `(confirmed …)`-style stamps."""
    return " ".join(_ANY_ID.sub("", _MARK.sub("", ID_TAIL.sub("", text))).split())


def strip_since(line: str) -> str:
    """A served line without its `(since …)` stamp: rules files and tool text carry no dates,
    so the clients' prompt caches keep hitting."""
    return _SINCE.sub("", line)


def stamp_since(text: str, page: str, target: str, day: str) -> tuple[str, str | None]:
    """Page `text` with ` (since DAY)` before the id of its live claim `target`, and that
    line; (text, None) when the line is not live there or already has a since or until day."""
    c = _row(page, text, target, "live")
    if c is None or since(c["text"]) or re.search(r"\(until\b", c["text"]):
        return text, None
    lines = text.splitlines(keepends=True)
    body = lines[c["line_no"]].rstrip("\r\n")
    m = ID_TAIL.search(body)
    at = m.start() if m else len(body.rstrip())
    new = f"{body[:at]} (since {day}){body[at:]}"
    lines[c["line_no"]] = new + lines[c["line_no"]][len(body) :]
    return "".join(lines), new


def make_id(page: str, text: str, day: str, taken=()) -> str:
    """`c-` + 5 base32 chars of sha256("me/<page>\\n<norm text>\\n<day>"); the next 5 on a clash."""
    salt = ""
    for n in range(1000):  # identical lines on one page: salt the hash once the 10 slots clash
        digest = hashlib.sha256(f"me/{page}\n{norm(text)}\n{day}{salt}".encode()).digest()
        h = base64.b32encode(digest).decode().lower().rstrip("=")
        for i in range(0, len(h) - 4, 5):
            if (cid := f"c-{h[i : i + 5]}") not in taken:
                return cid
        salt = f"\n{n + 1}"
    raise invalid("No free claim id; reword the line.")


def parse(page: str, text: str) -> list[dict]:
    """Every `- ` line under a `## ` heading: {page, section, id, explicit_id, text, line_no,
    status}. `text` is the line without `- ` and id; a line without an id gets a derived one."""
    rows, section = [], None
    for no, line in enumerate(text.splitlines()):
        if m := _H2.match(line):
            section = m.group(1)
        elif line.startswith("# "):
            section = None
        elif section is not None and line.startswith("- "):
            m = ID_TAIL.search(line)
            rows.append(
                {
                    "page": page,
                    "section": section,
                    "id": m.group(1) if m else None,
                    "explicit_id": bool(m),
                    "text": strip_id(line)[2:].strip(),
                    "line_no": no,
                    "status": RESERVED.get(section.lower(), "live"),
                }
            )
    taken = {r["id"] for r in rows if r["id"]}
    for r in rows:  # derived ids after the explicit ones, so they never take an explicit id
        if r["id"] is None:
            r["id"] = make_id(page, r["text"], "", taken)
            taken.add(r["id"])
    return rows


def add_ids(page: str, page_text: str, text: str, day: str) -> tuple[str, list[str]]:
    """`text` to append with a server id on each `- ` line (one bare line becomes a list line);
    an id the caller wrote is replaced."""
    if "\n" not in text.strip() and not text.lstrip().startswith("- "):
        text = "- " + text.strip()
    taken = {r["id"] for r in parse(page, page_text)}
    ids, out = [], []
    for line in text.replace("\r\n", "\n").split("\n"):
        if line.startswith("- "):
            line = _ANY_ID.sub("", line).rstrip()
            ids.append(make_id(page, line, day, taken))
            taken.add(ids[-1])
            line += f" ^{ids[-1]}"
        out.append(line)
    return "\n".join(out), ids


def _row(page: str, text: str, cid: str, status: str) -> dict | None:
    """The claim row `cid` of page `text` when it has that `status`, else None."""
    return next((r for r in parse(page, text) if r["id"] == cid and r["status"] == status), None)


def _newline(text: str) -> str:
    """The line ending a page uses: CRLF when it holds one, else LF."""
    return "\r\n" if "\r\n" in text else "\n"


def _append_under(lines: list[str], heading: str, new: str, nl: str) -> None:
    """Add line `new` at the end of `## heading` in `lines` (keepends), creating it at the end."""
    start = next(
        (
            i
            for i, ln in enumerate(lines)
            if (m := _H2.match(ln.rstrip("\r\n"))) and m.group(1).lower() == heading.lower()
        ),
        None,
    )
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += nl
    if start is None:
        lines += [nl, f"## {heading}{nl}", f"{new}{nl}"]
        return
    end = next((j for j in range(start + 1, len(lines)) if _TOP.match(lines[j])), len(lines))
    at = next((j + 1 for j in range(end - 1, start, -1) if lines[j].strip()), start + 1)
    lines.insert(at, f"{new}{nl}" + (nl if at < len(lines) and _TOP.match(lines[at]) else ""))


def move_to_past(
    text: str,
    page: str,
    target: str,
    day: str,
    new_line: str | None = None,
    until: str | None = None,
    link: str | None = None,
) -> tuple[str, str]:
    """retire (no `new_line`) or revise: the live claim `target` moves to `## Past` with
    ` (until UNTIL[ → ^new])` (UNTIL defaults to the line's own past `(until …)` day, else
    `day`; the live marker is dropped) and keeps its id; a revise puts
    `- new_line ^new` in its place. `link` (a retire only): the id of the live line that
    replaces it, written as the revise's `→ ^new`, so the old fact points at its successor
    Returns (new text, the new id or the retired one)."""
    cid = target.strip().lstrip("^")
    c = _row(page, text, cid, "live")
    if c is None:
        raise invalid(f"No live claim ^{cid} on me/{page}; read the page and use a line's ^c-… id.")
    nl = _newline(text)
    lines = text.splitlines(keepends=True)
    out_id = cid
    if new_line is None:
        del lines[c["line_no"]]
    else:
        new_line = _ANY_ID.sub("", new_line)
        out_id = make_id(page, new_line, day, {r["id"] for r in parse(page, text)})
        lines[c["line_no"]] = f"- {new_line} ^{out_id}{nl}"
    arrow = f" → ^{out_id}" if new_line is not None else f" → ^{link}" if link else ""
    own = _UNTIL.search(c["text"])  # the line's own expiry dates the Past line, not twice
    until = until or (own.group(1) if own and own.group(1) <= day else day)
    _append_under(lines, "Past", f"- {_UNTIL.sub('', c['text'])} (until {until}{arrow}) ^{cid}", nl)
    return "".join(lines), out_id


def live_text(text: str) -> str:
    """`text` of a me/ page without its `## Past` and `## Not me` sections: what no longer holds
    or was rejected is history for the page's reader, never a passage a search quotes."""
    out, skip = [], False
    for ln in text.splitlines(keepends=True):
        if m := _H2.match(ln.rstrip("\r\n")):
            skip = m.group(1).lower() in RESERVED
        elif _TOP.match(ln):
            skip = False
        if not skip:
            out.append(ln)
    return "".join(out)


_PAST_STAMP = re.compile(r"\s*\(until [^)]*\)\s*$")  # the stamp move_to_past adds


def restore_from_past(text: str, page: str, target: str, section: str | None) -> str:
    """move_to_past's inverse for a retire: the `## Past` line `target` goes back, unchanged
    but for its `(until …)` stamp and with its id, to the end of `## section` when the page has
    it, else of the page's first section."""
    cid = target.strip().lstrip("^")
    c = _row(page, text, cid, "past")
    if c is None:
        raise invalid(f"No past claim ^{cid} on me/{page}.")
    nl = _newline(text)
    lines = text.splitlines(keepends=True)
    del lines[c["line_no"]]
    heads = [
        m.group(1)
        for ln in lines
        if (m := _H2.match(ln.rstrip("\r\n"))) and m.group(1).lower() not in RESERVED
    ]
    want = next((h for h in heads if section and h.lower() == section.lower()), None)
    _append_under(
        lines,
        want or (heads[0] if heads else section or "Notes"),
        f"- {_PAST_STAMP.sub('', c['text'])} ^{cid}",
        nl,
    )
    return "".join(lines)


def unpropose(inbox: str, target: str) -> tuple[str, str]:
    """Drop the `## About me (unconfirmed)` lines matching `target` (the full proposed line or
    its text after `<section>: `). Returns (new inbox text, the claim text without section)."""
    want, found, on, keep = norm(target), None, False, []
    for line in inbox.splitlines(keepends=True):
        s = line.rstrip("\r\n")
        if s.startswith("#"):
            on = s.strip() == UNCONFIRMED
        elif on and s.startswith("- "):
            body = _MARK.sub("", s[2:]).strip()
            rest = body.split(": ", 1)[-1]  # _propose writes `- <section>: <text>`
            if want in (norm(body), norm(rest)):
                found = found or rest
                continue
        keep.append(line)
    if found is None:
        raise invalid(
            "No line under '## About me (unconfirmed)' in inbox.md matches; pass its "
            "text as keepfold_reflect shows it."
        )
    return "".join(keep), found


def add_not_me(text: str, claim: str, day: str) -> str:
    """Page `text` with `claim` added under `## Not me`, stamped `(rejected DAY)`."""
    nl = _newline(text)
    lines = text.splitlines(keepends=True)
    _append_under(lines, "Not me", f"- {claim} (rejected {day})", nl)
    return "".join(lines)


def is_not_me(page: str, text: str, claim: str) -> bool:
    """True when `claim` matches a `## Not me` line of the page (normalised)."""
    return norm(claim) in {norm(r["text"]) for r in parse(page, text) if r["status"] == "not_me"}


def drop(text: str, page: str, cid: str) -> tuple[str, list[dict]]:
    """For forget: `text` without claim `cid`'s lines (any section) and the `## Past` lines
    that led to it (`→ ^cid)`, followed back); the rows removed, each with its raw `line`."""
    lines, rows = text.splitlines(keepends=True), parse(page, text)
    ids, gone = {cid}, {}
    while more := [
        r
        for r in rows
        if r["line_no"] not in gone
        and (r["id"] in ids or any(f"→ ^{i})" in r["text"] for i in ids))
    ]:
        for r in more:
            gone[r["line_no"]] = {**r, "line": lines[r["line_no"]].rstrip("\r\n")}
            ids.add(r["id"])
    return "".join(ln for n, ln in enumerate(lines) if n not in gone), list(gone.values())


def rows(vault) -> list[dict]:
    """The claim rows (`parse`) of every claim page, any status."""
    out = []
    for page in PAGES:
        p = page_file(vault.root, "me", page)
        try:
            text = p.read_bytes().decode("utf-8") if p.is_file() else ""
        except UnicodeDecodeError:  # saved as ANSI or UTF-16 by hand: skipped, as iter_notes does
            text = ""
        out += parse(page, text)
    return out


def is_live(r: dict, today: str | None = None) -> bool:
    """A live claim row; with `today`, also not past its own `(until …)` day, so every
    consumer that passes `today` agrees with prime and the export."""
    return r["status"] == "live" and not (today and expired(r["text"], today))


def resolve(vault, item, today: str | None = None) -> str:
    """A claim id (`c-…`, `^` optional) or a live claim line's text as served (an `(ask)` or an
    old `(said)` label allowed) -> that live claim's id, by id or by `norm` equality; else
    `invalid_argument`."""
    if isinstance(item, str) and item.strip():
        item = item.strip().removesuffix("(said)").removesuffix("(ask)")  # serving labels
        live = [r for r in rows(vault) if is_live(r, today)]
        cid = item.strip().lstrip("^")
        found = {r["id"] for r in live if r["id"] == cid} or {
            r["id"] for r in live if norm(r["text"]) == norm(item)
        }
        if len(found) == 1:
            return found.pop()
    raise VaultError(
        "invalid_argument",
        "A claim must be one live claim's ^c-… id or its line "
        "text as served; read the me/* page first.",
    )


def _yes_days(events: list) -> dict[str, str]:
    """claim id -> the latest day of a yes `reconfirm` (not voided) that names it."""
    voided = _voided(events)
    yes: dict[str, str] = {}
    for e in events:
        pl = e.get("payload")
        if (
            e.get("kind") == "log"
            and isinstance(pl, dict)
            and pl.get("kind") == "reconfirm"
            and pl.get("verdict") == "yes"
            and e.get("id") not in voided
        ):
            yes[pl.get("claim")] = max(yes.get(pl.get("claim"), ""), str(e.get("day") or ""))
    return yes


def _last_held(r: dict, yes: dict[str, str]) -> str:
    """The latest day known for claim row `r` (`tiers`): its `(confirmed DAY)` or `(since DAY)`
    stamp, its change event's day or a yes `reconfirm`; "" when it has none."""
    return max(
        [
            *_CONFIRMED_DAY.findall(r["text"]),
            since(r["text"]) or "",
            str(r["day"] or ""),
            yes.get(r["id"], ""),
        ]
    )


def _days_before(today: str, days: int) -> str:
    return (dt.date.fromisoformat(today) - dt.timedelta(days=days)).isoformat()


def half_lived(rows: list[dict], events, today: str) -> set[str]:
    """The ids of the live `rows` (`tiers`) older than their page's HALF_LIFE on `today`: the
    latest of the line's change event day, a yes `reconfirm` (not voided) and a `(confirmed DAY)`
    or `(since DAY)` stamp is more than the page's days back. A line with none of these has no
    known age and a line with its own `(until …)` day keeps that expiry: neither is in the set.
    A fold at read time; nothing is stored."""
    events = list(events)
    yes = _yes_days(events)
    out = set()
    for r in rows:
        days = HALF_LIFE.get(r["page"])
        if days is None or re.search(r"\(until\b", r["text"]):
            continue
        last = _last_held(r, yes)
        if last and last < _days_before(today, days):
            out.add(r["id"])
    return out


# A line's family is the line, the lines it replaced and the lines that replaced it. Its
# volatility is how often it was revised lately; a line unrevised for VOLATILE_DAYS that has held
# STABLE_DAYS is stable, and an AI app's guess does not replace a stable line of the user's.
VOLATILE_DAYS = 90
STABLE_DAYS = 30


def _replacements(events: list):
    """(day, old, new) for each change (not voided) that put claim `new` in the place of `old`,
    both (page, claim id): a revise or reconsolidate (its target), a line added with
    `supersedes`."""
    voided = _voided(events)
    for e in events:
        c = _change_of(e)[1]
        if not isinstance(c, dict) or e.get("id") in voided or c.get("kind") != "me":
            continue
        if not isinstance(new := c.get("claim"), str):
            continue
        if c.get("op") in ("revise", "reconsolidate"):
            olds = [(c.get("id"), str(c.get("target") or "").strip().lstrip("^"))]
        else:
            olds = [
                (s.get("page"), s.get("claim"))
                for s in c.get("supersedes") or []
                if isinstance(s, dict)
            ]
        for old in olds:
            yield str(e.get("day") or ""), old, (c.get("id"), new)


def revisions(events, today: str) -> dict[tuple[str, str], int]:
    """(page, claim id) -> how many revisions of its family fall in the last VOLATILE_DAYS: the
    family's volatility. A line never revised is not in the result (0). A pure fold of the log;
    nothing is stored."""
    root: dict = {}

    def find(x):
        while root.get(x, x) != x:
            root[x] = root.get(root[x], root[x])
            x = root[x]
        return x

    cut, recent = _days_before(today, VOLATILE_DAYS), []
    for day, old, new in _replacements(list(events)):
        root.setdefault(new, new)
        root[find(old)] = find(new)
        if day >= cut:
            recent.append(new)
    counts = Counter(find(n) for n in recent)
    return {k: counts[find(k)] for k in list(root)}


def stable(r: dict, events, today: str) -> bool:
    """Is live claim row `r` (`tiers`) stable: no revision of its family in VOLATILE_DAYS and held
    at least STABLE_DAYS. A line with no known day counts as held: it was there before the log."""
    events = list(events)
    last = _last_held(r, _yes_days(events))
    return not revisions(events, today).get((r["page"], r["id"]), 0) and (
        not last or last <= _days_before(today, STABLE_DAYS)
    )


def late_relay(r: dict) -> bool:
    """A confirmed row whose yes the model relayed on or after RELAYED_FROM: not act-grade."""
    return (
        r["tier"] == "confirmed"
        and r["confirm"] in (None, "relayed")
        and str(r["day"] or "") >= RELAYED_FROM
    )


def act_grade(row: dict, label: str) -> bool:
    """May this claim row be said as the user: an act-grade tier, not served as (ask)."""
    return row["tier"] in ACT_TIERS and not label.endswith(" (ask)")


class _Deciders:
    """The fold of `tiers` over the events: for each claim line (page, id) who decided its tier
    last, and the first `claims_baseline` the log holds."""

    def __init__(self, all_rows: list[dict], pending: str | None = None):
        self.rows = all_rows
        # (page, claim id) -> (tier, session, day, confirm) of the decider
        self.wrote: dict[tuple[str, str], tuple] = {}
        self.base: dict | None = None
        self._on_page: set[tuple[str, str, str]] | None = None  # (page, id, line_sha) of the rows
        self.pending = pending  # the event id the vault's marker names: its write is in flight

    def add(self, ev: dict, voided: set) -> None:
        """Fold in one event."""
        pl = ev.get("payload")
        if not isinstance(pl, dict):
            return
        if ev.get("kind") == "log" and pl.get("kind") == "reconfirm" and ev.get("id") not in voided:
            self._reconfirm(ev, pl)
            return
        if ev.get("kind") != "change":
            return
        if pl.get("note") == "claims_baseline" and self.base is None:
            self.base = pl.get("claims") if isinstance(pl.get("claims"), dict) else {}
        c = pl.get("change")
        if isinstance(c, dict) and c.get("tier") in TIERS and c.get("claim"):
            for cid in _claim_ids(c):
                if not self._active(ev, pl, c.get("id"), cid, voided):
                    continue
                self.wrote[(c.get("id"), cid)] = (
                    c["tier"],
                    ev.get("session"),
                    ev.get("day"),
                    c.get("confirm"),
                )

    def _active(self, ev: dict, pl: dict, page: str, cid: str, voided: set) -> bool:
        """Does change event `ev` decide the tier of claim line (page, cid)? One with no
        `pending_sha` always does. One with it was written before its page (keepfold.vault.pending):
        voided, never; while the vault's marker names it, once its line is on the page with that
        hash (an update not yet landed changes nothing); the marker gone, by claim id whatever the
        line's text becomes, as every event does."""
        want = pl.get("pending_sha")
        if want is None:
            return True
        if ev.get("id") in voided:
            return False
        if ev.get("id") != self.pending:
            return True
        ids, shas = (x if isinstance(x, list) else [x] for x in (pl.get("claim_id"), want))
        if self._on_page is None:
            self._on_page = {(r["page"], r["id"], line_sha(r["text"])) for r in self.rows}
        return (page, cid, dict(zip(ids, shas, strict=False)).get(cid)) in self._on_page

    def _reconfirm(self, ev: dict, pl: dict) -> None:
        if pl.get("confirm") == "clicked" and pl.get("verdict") == "yes":
            for r in self.rows:  # Still true clicked in the Keepfold app, any tier
                if r["id"] == pl.get("claim"):
                    self.wrote[(r["page"], r["id"])] = (
                        "confirmed",
                        ev.get("session"),
                        ev.get("day"),
                        "clicked",
                    )
        elif pl.get("promote") is True:  # a user's yes in a clean reflect
            wrote = self.wrote
            for k, w in wrote.items():  # an exposed line too, now asked clean
                if k[1] == pl.get("claim") and (
                    w[0] in ("agent", "exposed")
                    or late_relay({"tier": w[0], "confirm": w[3], "day": w[2]})
                ):
                    wrote[k] = ("confirmed", *w[1:3], "reflected")


def _record_baseline(all_rows: list[dict], log) -> dict[str, list[str]]:
    """The current claim ids per page as the baseline of lines already there (tier `legacy`);
    with `log`, recorded once."""
    base: dict[str, list[str]] = {}
    for r in all_rows:
        base.setdefault(r["page"], []).append(r["id"])
    if log is not None:
        log.append(
            session="cli",
            kind="change",
            source="tutor",
            fields={"payload": {"note": "claims_baseline", "claims": base}},
        )
    return base


def _tiered(r: dict, wrote: dict, base: dict) -> dict:
    """Claim row `r` with its `tier`, `confirm`, `session` and `day`."""
    tier, sid, day, how = wrote.get((r["page"], r["id"])) or (
        "legacy" if r["id"] in base.get(r["page"], ()) else "typed",
        None,
        None,
        None,
    )
    if tier == "confirmed":  # `reflected` is only stamped by the promote branch of _Deciders
        how = how if how in ("clicked", "reflected", "tagged") else "relayed"
    else:
        how = None
    return {**r, "tier": tier, "confirm": how, "session": sid, "day": day}


def tiers(vault, events, log=None, today: str | None = None, past: bool = False) -> list[dict]:
    """The live claims of every claim page (with `today`, none past its `(until …)` day; `past`: the
    `## Past` lines too, for their origin tag), each
    with its `tier`: the latest change event that wrote its id decides; else `legacy` if
    the `claims_baseline` holds it, else `typed`.
    With no baseline yet, the current lines are the baseline; with `log` it is recorded once.
    A `confirmed` row's `confirm` is `clicked` when the user ticked yes in Keepfold's
    own dialog or clicked Approve or Still true in the Keepfold app (the strongest tier,
    never a late relay), `reflected` for a yes in a clean reflect (a `promote` reconfirm),
    `tagged` for a //pref or //fact line the user typed (keepfold.tags; never a late relay), else
    `relayed` (the model's word, as every yes before the dialog)."""
    all_rows = rows(vault)
    events = list(events)
    voided = _voided(events)
    deciders = _Deciders(all_rows, claim_poll.pending_event(vault.root))
    for ev in events:
        deciders.add(ev, voided)
    base = deciders.base
    if base is None:
        base = _record_baseline(all_rows, log)
    for ev in claim_poll.late_events(vault.root, all_rows, deciders.wrote, base, events):
        deciders.add(ev, voided)
    return [_tiered(r, deciders.wrote, base) for r in all_rows if past or is_live(r, today)]


SAVED_DAYS = 14
SAVED_CHANGES = 15  # cap the noise; claim rows are never capped


def _undo_hint(r: dict) -> str:
    """How to take back the claim line of row `r`."""
    if r["session"]:
        return f"keepfold undo {r['session']}, or delete the line in me/{r['page']}.md"
    return f"delete the line in me/{r['page']}.md"


def _saved_changes(events: list, shown: set, cut: str) -> list[dict]:
    """The `me/` change events since day `cut` that wrote none of the `shown` claim lines, oldest
    first, one row each."""
    voided = _voided(events)
    changes = []
    for e in events:
        pl, c = _change_of(e)
        if (
            not isinstance(c, dict)
            or c.get("kind") != "me"
            or str(e.get("day", "")) < cut
            or e.get("id") in voided
        ):
            continue
        if any((c.get("id"), cid) in shown for cid in _claim_ids(c)):
            continue
        op = "propose" if c.get("tool") == "propose" else str(c.get("op"))
        changes.append(
            {
                "page": str(c.get("id")),
                "op": op,
                "target": str(c.get("target") or ""),
                "tier": c.get("tier"),
                "exposed": pl.get("exposed") is True,
                "day": e.get("day"),
                "session": e.get("session"),
                "undo": f"keepfold undo {e.get('session')}",
            }
        )
    return changes


def saved(vault, events, today: str, days: int = SAVED_DAYS) -> dict:
    """What was saved about the user without their say. `claims`: the live claim
    lines of tier `exposed` (first) or `agent`, or a relayed yes from RELAYED_FROM
    (`late_relay`); `changes`: the latest `me/` change events of the last `days` days that
    wrote no such line. Each row has its `undo`. Read-only; texts
    are raw note text, so callers escape or wrap them."""
    events = list(events)
    live = tiers(vault, events, today=today)
    rows = sorted(
        (r for r in live if r["tier"] in ("exposed", "agent") or late_relay(r)),
        key=lambda r: (r["tier"] != "exposed", r["day"] or "", r["page"]),
    )
    for r in rows:
        r["undo"] = _undo_hint(r)
    shown = {(r["page"], r["id"]) for r in rows}
    cut = (dt.date.fromisoformat(today) - dt.timedelta(days=days)).isoformat()
    changes = _saved_changes(events, shown, cut)[::-1][:SAVED_CHANGES]  # newest first
    changes.sort(key=lambda r: not r["exposed"])  # stable: exposed rows first
    return {"claims": rows, "changes": changes}


def pair_key(a: tuple[str, str], b: tuple[str, str]) -> str:
    """A pair's key from its two (page, claim id): both `page/id`, sorted, so either order is
    the same pair (the Review's conflict key, review.pair_key)."""
    return "|".join(sorted(f"{p}/{i}" for p, i in (a, b)))


def _recorded_in(c: dict):
    """(old, new, why, rule) of each pair change `c` recorded: `update_of` (why `update`) and each
    `supersedes` entry (why `supersedes`), old (page, id) first."""
    if not isinstance(c.get("claim"), str):
        return
    sup = c.get("supersedes") if isinstance(c.get("supersedes"), list) else []
    for why, u in [("update", c.get("update_of")), *(("supersedes", s) for s in sup)]:
        if isinstance(u, dict) and isinstance(u.get("claim"), str):
            old, new = (u.get("page"), u["claim"]), (c.get("id"), c["claim"])
            if old != new:
                yield old, new, why, u.get("rule")


def recorded_pairs(events) -> tuple[dict, set]:
    """({key: (old (page, id), new (page, id), why, rule)}, kept keys): each pair a change event
    recorded, unvoided and not kept both: keepfold_patch's `update_of` (why `update`) and
    `supersedes` (why `supersedes`), old first; `rule`: the version of review.collision's rule
    that guessed an `update` (None: one recorded before versions, or a `supersedes`); and the
    keys of the app's Keep both clicks.
    Whether both lines are still live is the caller's to check."""
    events = list(events)
    voided = _voided(events)
    kept, out = set(), {}
    for e in events:
        c = _change_of(e)[1]
        if not isinstance(c, dict) or e.get("id") in voided:
            continue
        if c.get("tool") == "keep_both" and isinstance(c.get("pair"), str):
            kept.add(c["pair"])
        for old, new, why, rule in _recorded_in(c):
            out.setdefault(pair_key(old, new), (old, new, why, rule))
    return {k: v for k, v in out.items() if k not in kept}, kept


# ---- kind-keyed memos of the folds above (src/keepfold/foldcache.py) ----
# A cached_* wrapper equals its reference function over the whole log (tests/test_fold_kinds.py)
# and returns one shared result: callers must not mutate it. `ctx` carries `vault`, `today` and
# `index.gen` (the page generation: the claim pages are read from disk, so a page edit bumps it).

_TIER_KINDS = frozenset({"change", "log:reconfirm", "void"})
_TIER_MODULES = ("keepfold.claims", "keepfold.claim_poll")  # the source of what `tiers` reads
TIERS_SPEC = foldcache.Spec("claims.tiers", _TIER_MODULES, _TIER_KINDS, "none", True)
TIERS_LIVE_SPEC = foldcache.Spec("claims.tiers_live", _TIER_MODULES, _TIER_KINDS, "day", True)
HALF_LIVED_SPEC = foldcache.Spec("claims.half_lived", _TIER_MODULES, _TIER_KINDS, "day", True)
PAIRS_SPEC = foldcache.Spec(
    "claims.recorded_pairs", ("keepfold.claims",), frozenset({"change", "void"}), "none", False
)


def stat_key(path) -> tuple[int, int] | None:
    """(mtime_ns, size) of `path`, None when it is missing: a file input a fold reads that is
    neither the log nor an indexed page, kept in the cache key through `keyed`."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def keyed(ctx, *extra):
    """`ctx` with `extra` (hashable) added to its page generation: inputs a fold reads that
    are neither events nor indexed pages (a client, a baseline file) join the cache key."""
    return SimpleNamespace(
        vault=ctx.vault,
        today=ctx.today,
        client=getattr(ctx, "client", None),
        index=SimpleNamespace(gen=(ctx.index.gen, *extra)),
    )


foldcache.memo(TIERS_SPEC, lambda evs, ctx: tiers(ctx.vault, evs))
foldcache.memo(TIERS_LIVE_SPEC, lambda evs, ctx: tiers(ctx.vault, evs, today=ctx.today))
foldcache.memo(HALF_LIVED_SPEC, lambda evs, ctx: half_lived(tiers(ctx.vault, evs), evs, ctx.today))
foldcache.memo(PAIRS_SPEC, lambda evs, ctx: recorded_pairs(evs))


def cached_tiers(view, ctx, live: bool = False) -> list[dict]:
    """`tiers(vault, events)`, or with `live` `tiers(vault, events, today=ctx.today)`."""
    return foldcache.get(view, TIERS_LIVE_SPEC if live else TIERS_SPEC, ctx)


def cached_half_lived(view, ctx) -> set[str]:
    """`half_lived(tiers(vault, events), events, ctx.today)`."""
    return foldcache.get(view, HALF_LIVED_SPEC, ctx)


def cached_recorded_pairs(view, ctx=None) -> tuple[dict, set]:
    """`recorded_pairs(events)`; reads no page, so `ctx` may be None."""
    return foldcache.get(view, PAIRS_SPEC, ctx)
