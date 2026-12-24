"""The night's `commitments` pass: deadlines and promises in the owner's own words, no model.

Each tick reads the chat pages the ledger has not settled (at most BATCH, newest first) and
looks at the owner's turns only (night.proposals.user_turns: a live chat a Claude app logged with
chat_turn and an imported chat are the same kind of page; assistant text is never read). English
rules (`find`) turn a sentence into a `Commitment`: an obligation with a date ("I have to submit
the lab by Friday"), a dated exam, test or deadline ("exam on 3 Jan", "due on 5 Jan"), a promise
("I promised Riya the notes") or a reminder ("remind me at 5pm to call mum"). A question, a
hypothetical ("if I had to ...", "should I ...?"), a negation, a past tense and a sentence the
owner pasted (a long turn) give none. Each goes to night.proposals.make_commitment, which checks
that the sentence is verbatim in a user turn of an unprivate chat; at most MAX_NIGHT a day, and a
fingerprint once proposed (or dismissed) never comes back. Only a chat from the last
RECENT_DAYS is read. Create in Review adds the loop (night.proposals.answer).

Only the standard library is imported at the top: the passes module imports this one at start."""

from __future__ import annotations

import re
import time
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import NamedTuple

PASS = PRODUCER = "commitments"  # its ledger rows, and its review producer
EXT = "c0.1"  # a bump reads the chats again
MAX_NIGHT = 5  # proposals a Keepfold day
BATCH = 200  # chats read a tick
RECENT_DAYS = 14
NEXT_YEAR_DAYS = 200  # "1 Dec" said in late December is a past day, "3 Jan" is ahead
MAX_SENTENCE, MAX_TURN = 200, 1500  # a longer sentence or turn is probably pasted, not typed

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTH = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_I = re.IGNORECASE
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DMY = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}\b\.?(?:,?\s+(\d{{4}}))?", _I
)
_MDY = re.compile(rf"\b{_MONTH}\b\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?", _I)
_REL = re.compile(r"\b(today|tonight|tomorrow|day after tomorrow)\b", _I)
# "next Friday" is read two ways, so only a bare "by/on/this/before Friday" names a day
_WEEKDAY = re.compile(rf"\b(?:by|on|before|this|until|till)\s+({'|'.join(_DAYS)})\b", _I)
_TIME = re.compile(r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b|\bat\s+(\d{1,2}):(\d{2})\b", _I)

_OBLIGED = re.compile(
    r"\b(?:i|we)(?:'ve|\s+have)?\s+(?:got to|gotta|have to|need to|must|ought to)\b"
    r"|\bi(?:'m|\s+am)\s+(?:supposed|required)\s+to\b",
    _I,
)
_EVENT = re.compile(
    r"\b(?:exam|test|quiz|viva|interview|assignment|submission|deadline|presentation|demo)s?\b"
    r"|\bdue\b",
    _I,
)
_PROMISED = re.compile(
    r"\bi(?:'ve|\s+have)?\s+promised\b|\bi\s+told\s+\w+\s+(?:that\s+)?i(?:'d|\s+would|'ll|\s+will)\b",
    _I,
)
_REMIND = re.compile(r"\bremind me\b(?:\s+(?:to|about)\b)?", _I)
# a question, a hypothetical, a softened or negated duty, or the past: not a commitment now
_NOT = re.compile(
    r"\?\s*$|^\s*(?:should|can|could|do|does|did|is|are|will|would|what|when|how|why|who|which|"
    r"where)\b"
    r"|\b(?:if|unless|suppose|imagine|whether|wish|would|could|should|might|maybe|perhaps|"
    r"hypothetically|assuming)\b"
    r"|\b(?:don't|do not|doesn't|didn't|never|no need)\b"
    r"|\b(?:not|n't)\s+(?:have|need|got)\b"
    r"|\b(?:was|were|had|used to)\b",
    _I,
)
_SENTENCE = re.compile(r"(?<=[.!])\s+|\n+")
_HEAD = re.compile(r"^### (\d{4}-\d{2}-\d{2}) \d{2}:\d{2}", re.MULTILINE)


class Commitment(NamedTuple):
    quote: str  # the sentence, as typed
    title: str
    why: str  # the keyword that made it, for the card
    due: str | None  # YYYY-MM-DD
    remind_at: str | None  # YYYY-MM-DDTHH:MM


# ---- dates --------------------------------------------------------------------------------


def _year(day: int, month: int, year: str | None, said: date) -> date | None:
    """A named day: the given year, else the first such day on or after `said`, unless that is
    more than NEXT_YEAR_DAYS ahead (then it was this year's, and is past)."""
    try:
        if year:
            return date(int(year), month, day)
        d = date(said.year, month, day)
        if d >= said:
            return d
        d = date(said.year + 1, month, day)
        return d if (d - said).days <= NEXT_YEAR_DAYS else None
    except ValueError:
        return None


def _month(name: str) -> int:
    return _MONTHS.index(name.lower()[:3]) + 1


def day_in(text: str, said: date) -> date | None:
    """The day `text` names, read from the day it was `said`: an ISO day, "3 Jan", "Jan 3",
    today, tonight, tomorrow, the day after tomorrow, or "by/on/this Friday" (the first such day
    after `said`). None when it names none."""
    if m := _ISO.search(text):
        return _year(int(m[3]), int(m[2]), m[1], said)
    if m := _DMY.search(text):
        return _year(int(m[1]), _month(m[2]), m[3], said)
    if m := _MDY.search(text):
        return _year(int(m[2]), _month(m[1]), m[3], said)
    if m := _REL.search(text):
        return said + timedelta(days={"tomorrow": 1, "day after tomorrow": 2}.get(m[1].lower(), 0))
    if m := _WEEKDAY.search(text):
        return said + timedelta(days=(_DAYS.index(m[1].lower()) - said.weekday()) % 7 or 7)
    return None


def _clock(text: str) -> tuple[int, int] | None:
    """The time of day in `text` ("5pm", "5:30 pm", "at 17:30"), or None."""
    if not (m := _TIME.search(text)):
        return None
    if m[4]:
        h, mi = int(m[4]), int(m[5])
    else:
        h, mi = int(m[1]) % 12 + (12 if m[3].lower() == "pm" else 0), int(m[2] or 0)
    return (h, mi) if h < 24 and mi < 60 else None


# ---- the rules ----------------------------------------------------------------------------


def _title(text: str) -> str:
    text = " ".join(text.split()).strip(" .!,;:-")
    return text[:1].upper() + text[1:]


def _reminder(s: str, said: date, now: datetime) -> Commitment | None:
    """ "remind me at 5pm to call mum": the what, and when (the day named, else the day it was
    said) at that time; None with no time, no what, or a time already past."""
    clock = _clock(s)
    m = _REMIND.search(s)
    if not clock or not m:
        return None
    day = day_in(s, said) or said
    at = datetime(day.year, day.month, day.day, *clock)
    what = _TIME.sub(" ", s[m.end() :])
    what = _REL.sub(" ", _WEEKDAY.sub(" ", what))
    what = re.sub(r"^\s*(?:at|on|by|to|about)\b", "", what.strip(), flags=_I)
    what = re.sub(r"\b(?:at|on|by)\s*$", "", what.strip(), flags=_I)
    if not what.strip() or at <= now.replace(tzinfo=None):
        return None
    return Commitment(s, _title(what), "remind me", None, at.strftime("%Y-%m-%dT%H:%M"))


def _obliged(s: str, due: str | None) -> Commitment | None:
    """ "I have to submit the lab by Friday": a duty, which needs its day."""
    m = _OBLIGED.search(s)
    return Commitment(s, _title(s[m.end() :]), "have to", due, None) if m and due else None


def _promised(s: str, due: str | None) -> Commitment | None:
    """ "I promised Riya the notes": a promise, with a day or without."""
    if not (m := _PROMISED.search(s)):
        return None
    who = re.sub(r"^i(?:'ve| have)?\s+", "", s[m.start() :], flags=_I)
    return Commitment(s, _title(who), "promised", due, None)


def _dated(s: str, due: str | None) -> Commitment | None:
    """ "Exam on 3 Jan", "due on 5 Jan": an exam, test or deadline with its day."""
    return Commitment(s, _title(s), "deadline", due, None) if due and _EVENT.search(s) else None


def find(sentence: str, said: date, now: datetime) -> Commitment | None:
    """The commitment in one sentence of the owner's, said on `said` (a local day); `now` is the
    local time, so a day or a time already past gives none (module docstring)."""
    s = " ".join(sentence.split())
    if not 12 <= len(s) <= MAX_SENTENCE or _NOT.search(s):
        return None
    if _REMIND.search(s):
        return _reminder(s, said, now)
    when = day_in(s, said)
    if when is not None and when < now.date():
        return None  # already past: nothing to keep
    due = when.isoformat() if when else None
    return _obliged(s, due) or _promised(s, due) or _dated(s, due)


def sentences(turn: str) -> list[str]:
    """The sentences of one typed turn (none when it is long enough to be pasted text)."""
    return [x for x in _SENTENCE.split(turn) if x.strip()] if len(turn) <= MAX_TURN else []


def said_day(body: str, turn: str, default: date) -> date:
    """The day of the `### YYYY-MM-DD HH:MM` heading above `turn` in the chat page `body`
    (`default` when there is none, or it is no date)."""
    at = body.find(turn.split("\n", 1)[0])
    heads = list(_HEAD.finditer(body, 0, max(at, 0)))
    try:
        return date.fromisoformat(heads[-1][1]) if heads else default
    except ValueError:
        return default


# ---- the pass -----------------------------------------------------------------------------


def _settled(row: dict | None, sig: str) -> bool:
    return bool(
        row and row["sig"] == sig and row["ext"] == EXT and row["state"] in ("done", "skip")
    )


def tick(app, until: float) -> Counter:
    """The app's tick (night.passes `fn(app, until)`): `run` on its vault under its Review lock."""
    from keepfold.vault import Vault

    return run(Vault(app.root), until=until, guard=app.reviewing)


def run(vault, *, now: datetime | None = None, until: float | None = None, guard=None) -> Counter:
    """One tick of the pass (module docstring). Counts: chats, skipped_<why>, found, proposed,
    left (chats not read this tick). `now`: aware, default the clock; `until`: a time.monotonic()
    deadline; `guard`: the lock held while a proposal is logged."""
    from keepfold.night.ledger import Ledger

    led = Ledger(vault)
    try:
        job = _Job(vault, led, now or datetime.now(UTC), until, guard)
        for path, sig in job.todo():
            job.take(path, sig)
        return job.out
    finally:
        led.close()


class _Job:
    """One tick: `todo` lists the chat pages to read, `take` reads one and proposes what it
    holds, within what the day's cap leaves."""

    def __init__(self, vault, led, now: datetime, until: float | None, guard):
        from keepfold import chat_import, planner
        from keepfold import safety_net as sn
        from keepfold.catalog import Catalog
        from keepfold.events import EventLog
        from keepfold.night import extract
        from keepfold.night.ledger import legacy

        self.vault, self.led, self.now, self.until, self.guard = vault, led, now, until, guard
        self.local = now.astimezone().replace(tzinfo=None)
        self.out: Counter = Counter()
        c = extract.caps(PRODUCER, list(EventLog(vault).iter_events()), vault, now, legacy(led))
        self.left = (
            0 if c["paused"] else max(0, min(MAX_NIGHT - c["proposals"], c["open_max"] - c["open"]))
        )
        cat = Catalog.load(vault)
        self.ctx = chat_import.Ctx(vault)
        self.hidden = sn.hidden_pattern(cat, planner.hidden(vault, cat))

    def todo(self) -> list[tuple]:
        """(path, sig) of each chat page not settled, newest first. Only a file touched within
        RECENT_DAYS is a candidate: an older chat page is not read at all."""
        rows = {r["item"]: r for r in self.led.items(PASS)}
        cut = (self.now - timedelta(days=RECENT_DAYS)).timestamp()
        found = []
        for path in self.vault.note_paths("resource"):
            try:
                st = path.stat()
            except OSError:
                continue
            sig = f"{st.st_mtime_ns}:{st.st_size}"
            if st.st_mtime >= cut and not _settled(rows.get(path.stem), sig):
                found.append((st.st_mtime, path, sig))
        return [(p, s) for _, p, s in sorted(found, key=lambda x: x[0], reverse=True)]

    def take(self, path, sig: str) -> None:
        """Read one chat page (unless the cap, the batch or the deadline is spent), propose its
        commitments and settle its ledger row; a chat cut short by the cap stays unsettled."""
        from keepfold import safety_net as sn
        from keepfold.vault import VaultError

        out = self.out
        if (
            self.left <= 0
            or out["chats"] >= BATCH
            or (self.until and time.monotonic() >= self.until)
        ):
            out["left"] += 1
            return
        try:
            note = self.vault.read("resource", path.stem)
        except VaultError:
            return
        out["chats"] += 1
        chat = sn.chat_of(note)
        why = (
            "not_chat"
            if chat is None
            else sn.skip_reason(note, chat, self.ctx, self.hidden, self.now)
        )
        at = self.now.timestamp()
        if why:
            self.led.put(PASS, note.id, "skip", sig=sig, why=why, ext=EXT, at=at)
            out[f"skipped_{why}"] += 1
        elif self._propose(note, chat):
            self.led.put(PASS, note.id, "done", sig=sig, tier=0, ext=EXT, at=at)

    def _propose(self, note, chat) -> bool:
        """Propose the commitments in the owner's turns of `note`; False when the cap cut it
        short."""
        from contextlib import nullcontext

        from keepfold.night import proposals

        try:
            first = date.fromisoformat(chat.day)
        except ValueError:
            first = self.local.date()
        complete = True
        for turn in proposals.user_turns(note, chat):
            said = said_day(note.body, turn, first)
            for c in (x for s in sentences(turn) if (x := find(s, said, self.local))):
                self.out["found"] += 1
                if self.left <= 0:
                    complete = False
                    continue
                with self.guard or nullcontext():
                    made = proposals.make_commitment(
                        self.vault,
                        c.quote,
                        note.id,
                        c.title,
                        c.why,
                        due=c.due,
                        remind_at=c.remind_at,
                        now=self.now,
                    )
                self.left -= made is not None
                self.out["proposed"] += made is not None
        return complete
