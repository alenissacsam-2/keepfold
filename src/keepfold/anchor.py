"""S10b: when an outside claim is served, the user's own statement on the same question is
placed directly above it. Outside text is a hit tagged `AI`, `web` or `browse` (R05), or a page
written in an exposed session. The user's own statement is a `you` page (not an imported
document, not browsing) or a line of a "My turns only" chat page (no pasted web quote), judged
from stored provenance only. Nothing is demoted, hidden or removed, and no score, weight or level
changes: the anchor is moved up, or added with the claim's own score (at most ANCHOR_MAX rows a
call), and a hit that was already above the claim stays where it is. The anchor line only says
the words are the user's; it never says they are right."""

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

    s = sentence.rstrip(" \t\"'\u201d)")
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
        if note["kind"] == "me":
            m = claims.ID_TAIL.search(ln.rstrip())
            if (m and m[1] in ai) or claims.bare(_BULLET.sub("", text))[:20] in ai:
                continue
        out.append(claims.bare(_BULLET.sub("", text)) if note["kind"] == "me" else text)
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


def place(
    hits: list[dict],
    words: set[str],
    og: Callable[[str], str],
    outside: Iterable[str],
    pool: Callable[[], dict[str, float]],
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

    def out_of(i: str) -> bool:
        return og(i) in OUTSIDE or i in outside

    flagged = [h for h in hits if out_of(h["id"])]
    if not flagged:
        return hits
    from keepfold.topics import page_date

    out, pooled = list(hits), pool()
    # rows an earlier call added count against the cap, so a second pass changes nothing
    added = sum(h.get("match") == "anchor" for h in hits)
    top = sorted(pooled, key=lambda i: (-pooled[i], i))[:ANCHOR_POOL]
    lines: dict[str, str | None] = {}

    def line_of(i: str) -> str | None:
        if i not in lines:
            n = note(i)
            lines[i] = (
                own_line(
                    {"id": i, **n, "body": n["body"]},  # **n skips a lazy row's body
                    og(i),
                    words,
                    ai_lines,
                )
                if n
                else None
            )
        return lines[i]

    def newest(i: str) -> tuple[str, float, str]:
        n = note(i) or {}
        return page_date(i, n.get("fields") or {}, n.get("body") or ""), pooled.get(i, 0.0), i

    for claim in flagged:
        cid = claim["id"]
        text = chunk(claim) if chunk else (note(cid) or {}).get("body", "")
        passing = [
            i
            for i in dict.fromkeys([h["id"] for h in out] + top)
            if i != cid and not out_of(i) and (ln := line_of(i)) and same_question(ln, text, words)
        ]
        if not passing:
            continue
        best = max(passing, key=newest)
        ci = next(k for k, h in enumerate(out) if h["id"] == cid)
        bi = next((k for k, h in enumerate(out) if h["id"] == best), None)
        if (bi is not None and bi < ci) or (bi is None and added >= ANCHOR_MAX):
            continue
        if bi is not None:
            row = out.pop(bi)
        else:
            n = note(best)
            summary = n["fields"].get("summary")
            row = {
                "id": best,
                "kind": n["kind"],
                "title": n["title"],
                "summary": " ".join(str(summary).split()) if summary else "",
                "snippet": " ".join(lines[best].split())[:SNIPPET],  # find shows the words
                **({"score": claim["score"]} if "score" in claim else {}),
                "match": "anchor",
            }
            added += 1
        out.insert(ci, {**row, "anchor_for": cid})
    return out


def held_lines(body: str, drop: Callable[[str], str]) -> set[str]:
    """The ineligible lines of a me/ page as `own_line` reads them: the claim ids and 20-character
    starts of every line `drop` (ReadTools._unheld) removes or marks AI."""
    kept = set(drop(body).splitlines())
    out: set[str] = set()
    for ln in body.splitlines():
        if ln not in kept:
            if m := claims.ID_TAIL.search(ln.rstrip()):
                out.add(m[1])
            out.add(claims.bare(_BULLET.sub("", ln.strip()))[:20])
    return out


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
    notes, mute = index._notes, quiet or {}
    base = semantic._words(topic)
    if og is None:
        ai = origin.ai_for(vault)
        og = origin.for_query(
            lambda i: origin.page(notes[i], i, ai) if i in notes else origin.YOU,
            notes,
            base,
            tokens,
        )
    if outside is None:
        outside = session.exposed_pages(evs)
    if ai_lines is None:
        rows: list[dict] = []

        def ai_lines(i: str) -> set[str]:
            if not rows:
                rows.append({})  # read the tiers once, on the first me/ candidate
                rows.extend(
                    r for r in claims.tiers(vault, evs, past=True) if origin.claim(r) == origin.AI
                )
            return {
                x
                for r in rows[1:]
                if r["page"] == i
                for x in (r["id"], claims.bare(r["text"])[:20])
            }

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

    def claim_text(h: dict) -> str:
        """What the claim says: the AI sentences a chat page kept (the rest of the page is the
        user's own turn, and would match any line), else the hit's chunk."""
        n = notes.get(h["id"])
        if n is None:
            return ""
        if og(h["id"]) == origin.AI and (lines := origin.ai_lines(n["body"])):
            return " ".join(lines)
        return semantic._chunk_text(n, h.get("at", 0))

    return place(
        hits,
        tokens(" ".join(base)),
        og,
        outside,
        lambda: semantic._keyword(index, topic),
        note,
        ai_lines,
        claim_text,
    )
