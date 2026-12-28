"""The bounded running summary of one transcript (`Chat`) and the text helpers it uses.

A reader (`keepfold.chat_import.readers`) feeds a transcript's turns and replies to a `Chat`, which
keeps only what a chat page may show: the user's own turns, redacted and capped, the first-person
sentences of the later ones, the tags the user typed, and a few answer sentences of the assistant.
`State` stores a `Chat` between passes, so it stays small however long the transcript grows.
"""

from __future__ import annotations

import re
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from keepfold import chats, origin, render, tags, tombstone
from keepfold.events import local_day

# The vault's tombstone while one transcript is read: `Chat.turn` replaces each forgotten phrase
# (a Claude Code transcript Keepfold cannot edit may still hold one).
_GONE: ContextVar[tombstone.Tombstone | None] = ContextVar("keepfold_gone", default=None)

TAGS = 50  # //tags kept per chat
# The assistant's answers a page keeps (`Chat.reply`): per reply, per page, characters a sentence,
# and the question sentences of a user turn remembered.
PER_REPLY, ANSWERS, ANSWER_CHARS, ASKS = 2, 20, 300, 5
# a closing quote or bracket after the stop ends the sentence too: `aanu." weekend fees entha?`
_SPLIT = re.compile(r"(?<=[.!?])\s+|(?<=[.!?][\"'”’)»])\s+|(?<=[।。！？])\s*|\n+")
_BULLET = re.compile(r"^(?:[-*•>#]+|\d+[.)])\s+")
# A model's thinking trace in a turn (a pasted DeepSeek or Qwen answer): a closed <think> or
# <thinking> block anywhere, or an unclosed one that opens the turn; never indexed or harvested.
_THINK = re.compile(
    r"<(think|thinking)>.*?</\1\s*>|\A\s*<(?:think|thinking)>(?!.*</think).*",
    re.DOTALL | re.IGNORECASE,
)
# What a page keeps beyond the caps. A long turn keeps its last TAIL characters (where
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
USED = 12  # skill_use names kept per chat (skill_use.USED_MAX)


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


def _redacted(text: str) -> str:
    """`text` without thinking traces, secrets and (while a transcript is read) the phrases the
    owner asked to forget."""
    redacted = chats.redact(strip_thinking(text))
    if gone := _GONE.get():
        redacted = gone.redact(redacted, chat=True)
    return redacted


def _when(ts: str) -> datetime | None:
    """A transcript timestamp as an aware datetime (UTC when it names no zone); None if not one."""
    try:
        t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _first(text: str) -> str:
    """The first line of `text` with markdown markers off, or ""."""
    return next((s for s in (ln.strip().lstrip("#>*-` \t") for ln in text.splitlines()) if s), "")


def _line(text: str, n: int = 120) -> str:
    """`text` redacted and cut to a one-line `n` characters, safe to show."""
    return render.plain(chats.redact(text), n)


def _sentences(text: str) -> list[str]:
    """The sentences of `text` (also split at line ends), one line each, a list marker off and
    code taken out first (as `_own` does)."""
    out = []
    for s in _SPLIT.split(_INDENTED.sub("", chats._CODE.sub(" ", text))):
        if s := _BULLET.sub("", " ".join(s.split())):
            out.append(s)
    return out


def _asks(sentence: str) -> bool:
    """Whether a sentence is a question."""
    return sentence.endswith(("?", "？"))


def _cut_long(turn: str) -> str:
    """A turn as the page shows it: whole up to chats.LINE_CHARS, else its start and its last
    TAIL characters, redacted again after the join."""
    limit = chats.LINE_CHARS
    cut = turn if len(turn) <= limit else turn[: limit - TAIL - 3] + " … " + turn[-TAIL:]
    cut = chats.redact(cut)
    return cut if len(cut) <= limit else cut[: limit - 1] + "…"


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
    used: list = field(default_factory=list)  # skill:, agent:, mcp: names a coding chat used
    sub: bool = False  # a Codex sub-agent's or internal session: never a page
    off: bool = False  # a user turn turned memory off (a line-start //off): never a page
    ask: list = field(default_factory=list)  # the last user turn's question sentences
    got: int = 0  # of that turn's reply, the sentences kept so far
    answers: list = field(default_factory=list)  # [timestamp, sentence] of the AI's answers kept

    def dump(self) -> dict:
        """The summary as the JSON record STATE stores."""
        return {**asdict(self), "files": list(self.files), "commits": list(self.commits)}

    @classmethod
    def load(cls, d: dict) -> Chat:
        """A summary from `dump`'s record; fields it lacks keep their defaults."""
        c = cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})
        c.files, c.commits = dict.fromkeys(c.files), dict.fromkeys(c.commits)
        return c

    def turn(self, ts: str, text: str) -> None:
        """Add one user turn: its //tags, its question sentences, its first-person sentences,
        and the page text it keeps (`_keep`). Keepfold's own prime text in the turn is cut first
        (`chats.strip_own`), and a turn of nothing else is no turn."""
        if text.strip() and not (text := chats.strip_own(text)):
            return
        turn = _redacted(text)
        shown = turn[: chats.LINE_CHARS + 1]  # redact, then cut
        self._note_tags(ts, turn)
        self.n += 1
        self.first = self.first or ts
        if self.n == 1:
            self.head = _first(shown)[:500]
        self.ask, self.got = [s for s in _sentences(turn) if _asks(s)][:ASKS], 0
        own = _own(turn)
        if own and len(self.own) < OWN:
            self.own.append([ts, own])
        self._keep(ts, turn, own)
        if request := _line(_first(shown)):
            self.n_asked += 1
            if len(self.asked) < ASKED:
                self.asked.append(request)

    def use(self, name: str) -> None:
        """Note a skill, agent or MCP server the chat used (names only, once each)."""
        if len(self.used) < USED and name not in self.used:
            self.used.append(name)

    def _note_tags(self, ts: str, turn: str) -> None:
        """The owner's own words, which `one` acts on: only a tag that starts a line, since one
        mid-line in an old chat is usually quoted or pasted text. `//off` turns memory off for
        the chat and is no tag."""
        written = _when(ts)
        typed = "\n".join(x for x in turn.splitlines() if x.lstrip().startswith("//"))
        self.off = self.off or tags.off(turn)  # the whole turn: a //off line in code is no tag
        for tag, text in tags.find(typed):
            if tag == "off":
                continue
            item = [tag, text, local_day(written) if written else ""]
            if len(self.tags) < TAGS and item not in self.tags:
                self.tags.append(item)

    def _keep(self, ts: str, turn: str, own: str) -> None:
        """Keep the turn for the page until chats.PART_CHARS, then only its first-person
        sentences, up to LATE more characters."""
        size = sum(len(x) for _, x in self.kept)
        if not self.full:
            shown = _cut_long(turn)
            if self.kept and size + len(shown) > chats.PART_CHARS:
                self.full = True
            else:
                self.kept.append([ts, shown])
        if self.full and own and size + len(own) <= chats.PART_CHARS + LATE:
            self.kept.append([ts, own])
            self.late += 1

    def reply(self, ts: str, text: str) -> None:
        """The assistant's `text` after the user's last turn: of its sentences, up to PER_REPLY
        (ANSWERS a page) that hold half of a question that turn asked, two of its content words
        at least (origin._overlap: the web paste's rule, Han by bigrams), each at most
        ANSWER_CHARS, never a question, a //tag, an instruction-like or unsafe one, redacted as
        a turn is. Never read by the tag reader, never kept in a coding session."""
        if self.coding or not self.ask or self.got >= PER_REPLY or len(self.answers) >= ANSWERS:
            return
        from keepfold import anchor, claims, poison, semantic  # lazy: semantic is large

        asks = [semantic._words(q) for q in self.ask]
        for s in _sentences(_redacted(text)):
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
