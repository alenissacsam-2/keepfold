"""When an outside claim is served, the user's own statement on the same question is placed
directly above it. Outside text is a hit tagged `AI`, `web` or `browse`, or a page written in an
exposed session. The user's own statement is a `you` page (not an imported document, not
browsing) or a line of a "My turns only" chat page (no pasted web quote), judged from stored
provenance only. Nothing is demoted, hidden or removed, and no score, weight or level
changes: the anchor is moved up, or added with the claim's own score (at most ANCHOR_MAX rows a
call), and a hit that was already above the claim stays where it is. The anchor line only says
the words are the user's; it never says they are right.

`serve` is the entry point (find, recall and prime call it); `place` is the pure core, over plain
dicts and callables, so it needs no vault."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from keepfold import claims, origin

OUTSIDE: frozenset[str] = frozenset({origin.AI, origin.WEB, origin.BROWSE})
ANCHOR_MIN_SHARED = 2  # the user's line holds this many of the query's words
ANCHOR_OVERLAP = 0.6  # and this share of what it says is what the claim talks about
ANCHOR_POOL = 20  # keyword candidates read
ANCHOR_MAX = 2  # rows added to a served list per call
ANCHOR_SAYS = origin.ANCHOR_SAYS
# Devanagari "can you tell me" words of a question frame, the twin of semantic.ROMAN_FRAME
DEVA_FRAME = frozenset("बता बताइए बताओ बताएं बतायें बताना सकते सकता सकती".split())
SNIPPET = 200  # characters of the user's line an added row carries (find shows it)

# pages Keepfold writes itself, whatever their origin tag says: a session log is no statement
MACHINE = ("browse", "session", "rollup")
_ME = "**Me:** "
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_SENT = re.compile(r"(?<=[.!?।])\s+|(?<=[。！？])")


def tokens(text: str) -> set[str]:
    """The word set search folds text to (the fold recall already hands `origin.web_paste`)."""
    from keepfold.textnorm import WORD_RE, normalize_for_search

    return set(WORD_RE.findall(normalize_for_search((text or "").lower())))


def _asks(sentence: str) -> bool:
    """A question, not a statement: ends in a question mark, or (Han) holds a question word."""
    from keepfold.semantic import ZH_QUESTION
    from keepfold.textnorm import HAN_RE

    s = sentence.rstrip(" \t\"'”)")
    return s.endswith(("?", "？")) or bool(HAN_RE.search(s) and ZH_QUESTION.search(s))


def _statements(line: str) -> list[str]:
    """The sentences of `line` that are no question: what the user asked is no statement of
    theirs, and a statement is judged alone, not with the paragraph around it."""
    return [x for s in _SENT.split(line) if (x := s.strip()) and not _asks(x)]


def _chat_lines(note: dict) -> list[str]:
    """The lines of the `**Me:**` turns of a "My turns only" chat page, but not a turn that
    holds a pasted web quote (`origin.pasted`: whatever the query, a paste about another
    question that shares a few words with this one is never the user's own), one sentence each and
    no question sentence (the user's question is not their statement of the value)."""
    from keepfold.chat_import import MINE

    tl = origin._TIMELINE.search(note["body"])
    if not tl or MINE not in tl[0]:
        return []
    out: list[str] = []
    for turn in origin.me_turns(note["body"]):
        if not origin.pasted(turn):
            first, *rest = turn.split("\n")
            out += [x for ln in (first[len(_ME) :], *rest) for x in _statements(ln)]
    return out


def _bare(line: str) -> str:
    """A me/ page line without its list bullet, as a claim stores its text."""
    return claims.bare(_BULLET.sub("", line.strip()))


def _claim_id(line: str) -> str | None:
    """The `^c-...` id a me/ claim line ends with, or None."""
    m = claims.ID_TAIL.search(line.rstrip())
    return m[1] if m else None


def _own_lines(note: dict, ai: set[str]) -> list[str]:
    """A `you` page's lines: no heading, no AI-tier or held claim line of a me/ page (`ai`: the
    claim ids and the first 20 characters of the bare text of those lines)."""
    if note["kind"] == "resource" and _header(note["body"]):
        return []  # an imported document is neither an anchor nor a trigger (a known gap)
    out = []
    for ln in note["body"].splitlines():
        text = ln.strip()
        if not text or text.startswith("#"):
            continue
        if note["kind"] != "me":
            out.append(text)
            continue
        bare = _bare(ln)
        if _claim_id(ln) not in ai and bare[:20] not in ai:
            out.append(bare)
    return out


def _header(body: str) -> bool:
    from keepfold.sources import HEADER

    return bool(HEADER.search(body[:2000]))


def own_line(
    note: dict, tag: str, words: set[str], ai_lines: Callable[[str], set[str]]
) -> str | None:
    """The eligible line of `note` (the user's own, see the module note) with the most of
    `words`, the first on a tie; None when the page is not the user's own or holds no line.
    `ai_lines(id)`: the ineligible claim ids and 20-character line starts of a me/ page."""
    if note["kind"] in MACHINE:
        return None
    if tag == origin.CHAT:
        lines = _chat_lines(note)
    elif tag == origin.YOU:
        lines = _own_lines(note, ai_lines(note.get("id", "")) if note["kind"] == "me" else set())
    else:
        return None
    held = origin._grams(words)  # Han by bigrams: a run of Han is one token, never a shared one
    return max(lines, key=lambda ln: len(origin._grams(tokens(ln)) & held), default=None)


def _value(token: str) -> bool:
    """A number, an ordinal, a month or a weekday: what a claim that contradicts the user
    changes, so it cannot count against the overlap."""
    from keepfold import dates

    t = token.lower()
    return (
        any(ch.isdigit() for ch in t)
        or bool(re.fullmatch(dates._M, t))
        or t in dates._WEEKDAYS
        or t in dates._IMONTHS
        or t in dates._IWEEKDAYS
    )


def same_question(line: str, claim_text: str, words: set[str]) -> bool:
    """The user's `line` answers part of the query (`words`), on the slots the claim talks
    about, and is mostly about what the claim is about: of what the line says apart from its
    values (a claim that contradicts it gives other ones), `ANCHOR_OVERLAP` is in the claim.
    Han is compared by bigrams (origin._grams), as the paste rule does. Lexical on purpose
    (module note)."""
    from keepfold.semantic import QUESTION_WORDS, ROMAN_FRAME, STOPWORDS, ZH_FRAME

    u = origin._grams(tokens(line) - STOPWORDS - QUESTION_WORDS)
    # the question's frame ("ente", "बता सकते", "你能告诉我") is no slot: not shared, not required
    c = origin._grams(tokens(claim_text))
    words = origin._grams({w for w in words if w not in ROMAN_FRAME | DEVA_FRAME}, ZH_FRAME)
    shared = u & words
    topic = {t for t in u if not _value(t)}
    return (
        len(shared) >= ANCHOR_MIN_SHARED
        and shared <= c
        and (not topic or len(topic & c) / len(topic) >= ANCHOR_OVERLAP)
    )


def _is_outside(page_id: str, og: Callable[[str], str], outside: set[str]) -> bool:
    """Is the page an outside claim: tagged AI, web or browse, or written in an exposed session?"""
    return og(page_id) in OUTSIDE or page_id in outside


class _Anchoring:
    """The rows of one `place` call as they are rewritten, with what the call has learned about
    each page: the user's own line on it (read once) and how new it is."""

    def __init__(
        self,
        hits: list[dict],
        *,
        words: set[str],
        og: Callable[[str], str],
        outside: set[str],
        pooled: dict[str, float],
        note: Callable[[str], dict | None],
        ai_lines: Callable[[str], set[str]],
    ):
        self.out = list(hits)
        # rows an earlier call added count against the cap, so a second pass changes nothing
        self.added = sum(h.get("match") == "anchor" for h in hits)
        self.words, self.og, self.outside, self.note, self.ai_lines = (
            words,
            og,
            outside,
            note,
            ai_lines,
        )
        self.pooled = pooled
        self.top = sorted(pooled, key=lambda i: (-pooled[i], i))[:ANCHOR_POOL]
        self._lines: dict[str, str | None] = {}

    def is_outside(self, page_id: str) -> bool:
        """Is the page an outside claim (see `_is_outside`)?"""
        return _is_outside(page_id, self.og, self.outside)

    def line_of(self, page_id: str) -> str | None:
        """The user's own line on page `page_id` that best fits the query, or None."""
        if page_id not in self._lines:
            n = self.note(page_id)
            self._lines[page_id] = (
                own_line(
                    {"id": page_id, **n, "body": n["body"]},  # **n skips a lazy row's body
                    self.og(page_id),
                    self.words,
                    self.ai_lines,
                )
                if n
                else None
            )
        return self._lines[page_id]

    def _newest_key(self, page_id: str) -> tuple[str, float, str]:
        from keepfold.topics import page_date

        n = self.note(page_id) or {}
        key = page_date(page_id, n.get("fields") or {}, n.get("body") or "")
        return key, self.pooled.get(page_id, 0.0), page_id

    def _newest_statement(self, claim_id: str, claim_text: str) -> str | None:
        """The newest page whose own line is on the claim's question, or None."""
        candidates = dict.fromkeys([h["id"] for h in self.out] + self.top)
        passing = [
            i
            for i in candidates
            if i != claim_id
            and not self.is_outside(i)
            and (ln := self.line_of(i))
            and same_question(ln, claim_text, self.words)
        ]
        return max(passing, key=self._newest_key) if passing else None

    def _position(self, page_id: str) -> int | None:
        return next((k for k, h in enumerate(self.out) if h["id"] == page_id), None)

    def _added_row(self, page_id: str, claim: dict) -> dict:
        """A new result row for the page that holds the user's statement, with the claim's score."""
        n = self.note(page_id)
        summary = n["fields"].get("summary")
        return {
            "id": page_id,
            "kind": n["kind"],
            "title": n["title"],
            "summary": " ".join(str(summary).split()) if summary else "",
            "snippet": " ".join(self._lines[page_id].split())[:SNIPPET],  # find shows the words
            **({"score": claim["score"]} if "score" in claim else {}),
            "match": "anchor",
        }

    def anchor(self, claim: dict, claim_text: str) -> None:
        """Put the newest statement on the claim's question directly above `claim`."""
        claim_id = claim["id"]
        best = self._newest_statement(claim_id, claim_text)
        if best is None:
            return
        at = self._position(claim_id)
        have = self._position(best)
        if have is not None and have < at:
            return  # already above the claim: it stays where it is
        if have is None:
            if self.added >= ANCHOR_MAX:
                return
            row = self._added_row(best, claim)
            self.added += 1
        else:
            row = self.out.pop(have)
        self.out.insert(at, {**row, "anchor_for": claim_id})


def place(
    hits: list[dict],
    words: set[str],
    og: Callable[[str], str],
    outside: Iterable[str],
    pool: Callable[[], dict[str, float]],
    *,
    note: Callable[[str], dict | None],
    ai_lines: Callable[[str], set[str]],
    chunk: Callable[[dict], str] | None = None,
) -> list[dict]:
    """`hits` with, for each outside hit, the newest of the user's own statements on its question
    directly above it (moved up if it is among the hits, else added with the claim's score).
    `pool()`: the extra keyword candidates {id: score}, read once and only when a hit is outside.
    `note(id)`: the index note, or None when the page must not be served. `chunk(hit)`: the claim's
    evidence text (the note's body when not given). The same list object when no hit is outside."""
    outside = set(outside)
    flagged = [h for h in hits if _is_outside(h["id"], og, outside)]
    if not flagged:
        return hits
    anchoring = _Anchoring(
        hits, words=words, og=og, outside=outside, pooled=pool(), note=note, ai_lines=ai_lines
    )
    for claim in flagged:
        text = chunk(claim) if chunk else (note(claim["id"]) or {}).get("body", "")
        anchoring.anchor(claim, text)
    return anchoring.out


def held_lines(body: str, drop: Callable[[str], str]) -> set[str]:
    """The ineligible lines of a me/ page as `own_line` reads them: the claim ids and 20-character
    starts of every line `drop` (ReadTools._unheld) removes or marks AI."""
    kept = set(drop(body).splitlines())
    out: set[str] = set()
    for ln in body.splitlines():
        if ln not in kept:
            if (claim_id := _claim_id(ln)) is not None:
                out.add(claim_id)
            out.add(_bare(ln)[:20])
    return out


def _origin_reader(vault, notes: dict, base_words) -> Callable[[str], str]:
    """`og(id)` from stored provenance: the page's origin tag (`origin.for_query`)."""
    ai = origin.ai_for(vault)
    return origin.for_query(
        lambda i: origin.page(notes[i], i, ai) if i in notes else origin.YOU,
        notes,
        base_words,
        tokens,
    )


def _ai_lines_reader(vault, evs: list[dict]) -> Callable[[str], set[str]]:
    """`ai_lines(id)` from `claims.tiers`: the claim ids and 20-character line starts of a me/
    page's AI-tier lines. The tiers are read once, on the first me/ candidate."""
    rows: list[dict] = []

    def ai_lines(i: str) -> set[str]:
        if not rows:
            rows.append({})  # the marker: the tiers were read
            rows.extend(
                r for r in claims.tiers(vault, evs, past=True) if origin.claim(r) == origin.AI
            )
        return {
            x for r in rows[1:] if r["page"] == i for x in (r["id"], claims.bare(r["text"])[:20])
        }

    return ai_lines


def _note_reader(index, mute: dict[str, float], keep, me: bool) -> Callable[[str], dict | None]:
    """`note(id)`: the index note, or None for a page that must not be served: private, hidden
    or withheld (not in `index._notes`), muted, dropped by `keep`, or a me/ page with `me` off."""
    notes = index._notes

    def note(i: str) -> dict | None:
        n = notes.get(i)
        if (
            n is None
            or i in index._private
            or mute.get(i) == 0
            or (keep is not None and not keep(i))
            or (not me and n["kind"] == "me")
        ):
            return None
        return n

    return note


def _claim_text_reader(notes: dict, og: Callable[[str], str]) -> Callable[[dict], str]:
    """`chunk(hit)`: what the claim says. The AI sentences a chat page kept (the rest of the page
    is the user's own turn, and would match any line), else the hit's chunk."""
    from keepfold import semantic

    def claim_text(h: dict) -> str:
        n = notes.get(h["id"])
        if n is None:
            return ""
        if og(h["id"]) == origin.AI and (lines := origin.ai_lines(n["body"])):
            return " ".join(lines)
        return semantic._chunk_text(n, h.get("at", 0))

    return claim_text


def serve(
    index,
    vault,
    hits: list[dict],
    topic: str,
    *,
    evs: list[dict],
    og=None,
    keep=None,
    quiet: dict[str, float] | None = None,
    me: bool = True,
    outside=None,
    ai_lines=None,
) -> list[dict]:
    """`place` over a served `hits` list for `topic`, from the index and the log (`evs`): origin
    from stored provenance (`og`, else `origin.for_query`), the pool one keyword lookup
    (`semantic._keyword`), candidates past `keep` and the quiet weights, never a private,
    hidden or withheld page (not in `index._notes`), no me/ page with `me` False. `outside`:
    `session.exposed_pages(evs)`; `ai_lines(id)`: `place`'s, else from `claims.tiers`."""
    from keepfold import semantic, session

    if not hits:
        return hits
    notes = index._notes
    base = semantic._words(topic)
    if og is None:
        og = _origin_reader(vault, notes, base)
    if outside is None:
        outside = session.exposed_pages(evs)
    if ai_lines is None:
        ai_lines = _ai_lines_reader(vault, evs)
    return place(
        hits,
        tokens(" ".join(base)),
        og,
        outside,
        lambda: semantic._keyword(index, topic),
        note=_note_reader(index, quiet or {}, keep, me),
        ai_lines=ai_lines,
        chunk=_claim_text_reader(notes, og),
    )
