"""The bounded running summary of one transcript (`Chat`) and the text helpers it uses."""

from __future__ import annotations

import re
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from keepfold import (
    chats,
    origin,
    render,
    tags,
    tombstone,
)
from keepfold.events import local_day

# R17: the vault's tombstone while `one` reads a transcript: `Chat.turn` replaces each forgotten
# phrase (a Claude Code transcript Keepfold cannot edit may still hold one)
_GONE: ContextVar[tombstone.Tombstone | None] = ContextVar("keepfold_gone", default=None)


TAGS = 50  # //tags kept per chat (R3-5)


# S9: the AI's answers a page keeps (Chat.reply): per reply, per page, characters a sentence, and
# the question sentences of a user turn remembered
PER_REPLY, ANSWERS, ANSWER_CHARS, ASKS = 2, 20, 300, 5


# a closing quote or bracket after the stop ends the sentence too: `aanu." weekend fees entha?`
_SPLIT = re.compile(r"(?<=[.!?])\s+|(?<=[.!?][\"'”’)»])\s+|(?<=[।。！？])\s*|\n+")


_BULLET = re.compile(r"^(?:[-*•>#]+|\d+[.)])\s+")


# R6: a model's thinking trace in a turn (a pasted DeepSeek or Qwen answer): a closed <think> or
# <thinking> block anywhere, or an unclosed one that opens the turn; never indexed or harvested
_THINK = re.compile(
    r"<(think|thinking)>.*?</\1\s*>|\A\s*<(?:think|thinking)>(?!.*</think).*",
    re.DOTALL | re.IGNORECASE,
)


# D2 L4: what a page keeps beyond the caps. A long turn keeps its last TAIL characters (where
# "Also, I'm vegetarian" sits); past PART_CHARS a turn's first-person sentences still go on the
# page, up to LATE more characters; a coding page shows OWN turns' first-person sentences (In my
# words), at most OWN_CHARS a turn. Never code: fences, inline code and indented lines are taken
# out first, and a sentence dense in code symbols is left out.
TAIL, LATE, OWN, OWN_CHARS = 300, 3_000, 30, 500


# "I" as a capital only (a lowercase `i` is a loop variable), "i'm" and kin, my, mine, myself
_I = re.compile(r"\bI\b|\bi(?=['’](?:m|ve|d|ll)\b)|\b(?i:my|mine|myself)\b")


_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


_INDENTED = re.compile(r"^(?: {4}|\t).*$", re.MULTILINE)


_SYMBOLS = set("{}();=<>$\\|&")  # not [ ]: prose and "[redacted]" use them


# what a summary keeps (the page shows fewer; the category check reads the requests)
ASKED, PATHS, SUBJECTS = 100, 1000, 200


def _own(text: str) -> str:
    """The first-person sentences of a user turn (each once, in order), code taken out, joined
    on one line and cut to OWN_CHARS; "" when there is none."""
    out = []
    for s in _SENTENCE.split(_INDENTED.sub("", chats._CODE.sub(" ", text))):
        s = " ".join(s.split())
        code = sum(ch in _SYMBOLS for ch in s) > len(s) // 12
        if len(s) >= 8 and _I.search(s) and not code and s not in out:
            out.append(s)
    own = " ".join(out)
    return own if len(own) <= OWN_CHARS else own[: OWN_CHARS - 1] + "…"


def strip_thinking(text: str) -> str:
    """`text` without its model thinking traces (`_THINK`)."""
    return _THINK.sub("", text).strip() if "<think" in text.lower() else text


@dataclass
class Chat:
    """The bounded running summary of one transcript, kept in STATE between passes."""

    n: int = 0  # user turns
    head: str = ""  # the first turn's first line: the title
    kept: list = field(default_factory=list)  # [timestamp, text] of the turns the page shows
    full: bool = False  # kept reached chats.PART_CHARS: later turns keep their _own only
    late: int = 0  # of kept, the turns past PART_CHARS (their first-person sentences)
    own: list = field(default_factory=list)  # [timestamp, _own] of up to OWN turns (coding)
    asked: list = field(default_factory=list)  # each turn's first line, up to ASKED
    n_asked: int = 0
    first: str = ""  # timestamps
    last: str = ""
    cwd: str = ""
    coding: bool = False
    files: dict = field(default_factory=dict)  # each path a tool wrote, in order, up to PATHS
    commits: dict = field(default_factory=dict)  # each commit subject, in order, up to SUBJECTS
    tags: list = field(default_factory=list)  # [tag, text, day] of the user's //tags, up to TAGS
    sub: bool = False  # a Codex sub-agent's or internal session: never a page
    off: bool = False  # A24: a user turn turned memory off (a line-start //off): never a page
    ask: list = field(default_factory=list)  # the last user turn's question sentences
    got: int = 0  # of that turn's reply, the sentences kept so far
    answers: list = field(default_factory=list)  # [timestamp, sentence] of the AI's answers kept

    def dump(self) -> dict:
        return {**asdict(self), "files": list(self.files), "commits": list(self.commits)}

    @classmethod
    def load(cls, d: dict) -> Chat:
        c = cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})
        c.files, c.commits = dict.fromkeys(c.files), dict.fromkeys(c.commits)
        return c

    def turn(self, ts: str, text: str) -> None:
        r = chats.redact(strip_thinking(text))
        if gone := _GONE.get():
            r = gone.redact(r, chat=True)
        t = r[: chats.LINE_CHARS + 1]  # redact, then cut
        w = _when(ts)
        # R3-5: the owner's own words; `one` acts on them. Only a tag that starts a line: one
        # mid-line in an old chat is usually quoted or pasted text
        typed = "\n".join(x for x in r.splitlines() if x.lstrip().startswith("//"))
        self.off = self.off or tags.off(r)  # the whole turn: a //off line in code is no tag
        for tag, x in tags.find(typed):
            if tag == "off":
                continue
            item = [tag, x, local_day(w) if w else ""]
            if len(self.tags) < TAGS and item not in self.tags:
                self.tags.append(item)
        self.n += 1
        self.first = self.first or ts
        if self.n == 1:
            self.head = _first(t)[:500]
        self.ask, self.got = [s for s in _sentences(r) if _asks(s)][:ASKS], 0
        own = _own(r)
        if own and len(self.own) < OWN:
            self.own.append([ts, own])
        size = sum(len(x) for _, x in self.kept)
        if not self.full:
            # a long turn: its start and its last TAIL characters
            t2 = (
                r
                if len(r) <= chats.LINE_CHARS
                else r[: chats.LINE_CHARS - TAIL - 3] + " … " + r[-TAIL:]
            )
            t2 = chats.redact(t2)
            t2 = t2 if len(t2) <= chats.LINE_CHARS else t2[: chats.LINE_CHARS - 1] + "…"
            if self.kept and size + len(t2) > chats.PART_CHARS:
                self.full = True
            else:
                self.kept.append([ts, t2])
        if self.full and own and size + len(own) <= chats.PART_CHARS + LATE:
            self.kept.append([ts, own])
            self.late += 1
        if r := _line(_first(t)):
            self.n_asked += 1
            if len(self.asked) < ASKED:
                self.asked.append(r)

    def reply(self, ts: str, text: str) -> None:
        """The assistant's `text` after the user's last turn: of its sentences, up to PER_REPLY
        (ANSWERS a page) that hold half of a question that turn asked, two of its content words
        at least (origin._overlap: the web paste's rule, Han by bigrams), each at most
        ANSWER_CHARS, never a question, a //tag, an instruction-like or unsafe one, redacted as
        a turn is. Never read by the tag reader, never kept in a coding session."""
        if self.coding or not self.ask or self.got >= PER_REPLY or len(self.answers) >= ANSWERS:
            return
        from keepfold import anchor, claims, poison, semantic  # lazy: semantic is large

        r = chats.redact(strip_thinking(text))
        if gone := _GONE.get():
            r = gone.redact(r, chat=True)
        asks = [semantic._words(q) for q in self.ask]
        for s in _sentences(r):
            if self.got >= PER_REPLY or len(self.answers) >= ANSWERS:
                break
            if (
                len(s) > ANSWER_CHARS
                or _asks(s)
                or tags.find(s)
                or poison.instruction_like(s)
                or claims.unsafe(s)
                or any(s == x for _, x in self.answers)
            ):
                continue
            held = anchor.tokens(s)
            if any(origin._overlap(w, held) for w in asks):
                self.answers.append([ts, s])
                self.got += 1


def _sentences(text: str) -> list[str]:
    """The sentences of `text` (also split at line ends), one line each, a list marker off and
    code taken out first (as `_own` does)."""
    out = []
    for s in _SPLIT.split(_INDENTED.sub("", chats._CODE.sub(" ", text))):
        if s := _BULLET.sub("", " ".join(s.split())):
            out.append(s)
    return out


def _asks(sentence: str) -> bool:
    return sentence.endswith(("?", "？"))


def _when(ts: str) -> datetime | None:
    try:
        t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _first(text: str) -> str:
    return next((s for s in (ln.strip().lstrip("#>*-` \t") for ln in text.splitlines()) if s), "")


def _line(text: str, n: int = 120) -> str:
    return render.plain(chats.redact(text), n)
