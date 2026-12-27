"""Correct once, fixed everywhere: `find` lists every place one wrong claim lives in the
vault and the new line each could get; `propose` sends the fixes Review can hold to Review.
Nothing here writes a page. Review holds about-me lines only (review.PAGES), so a line on any
other page is listed with its new line to type in by hand, never queued."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import NamedTuple

from keepfold import claims, lesson_health, review
from keepfold.access import Audience, audience_of_note
from keepfold.events import local_day
from keepfold.vault import HEADING_RE, VaultError, invalid, read_notes
from keepfold.vault.note import Note

# Ten screens of a terminal fit about 50 hits; a claim in more places than that is a sign the
# text is too short or too common, and the owner should narrow it, not scroll.
MAX = 50
# Generated or history pages: a session, a roll-up, a browse day, a journal day and a saved
# source say what was true or said then; a correction does not rewrite them.
SKIP = ("session", "rollup", "browse", "journal", "resource")
ORDER = ("me", "goal", "lesson-rule", "lesson-evidence", "track", "page", "depends")
_SPLIT = re.compile(r"[.;!?,:]\s|\s(?:but|and|while|although)\s", re.IGNORECASE)


class Found(list):
    """The hits, capped; `left_out` counts those the cap cut."""

    left_out = 0


class _Claim(NamedTuple):
    """The wrong claim as `find` matches it: its text, the new text (None for no `--to`), its word
    bag and words in order, and the pattern for the words as typed."""

    text: str
    right: str | None
    bag: frozenset
    words: list[str]
    rx: re.Pattern[str]


def _clause(line: str, m: re.Match) -> str:
    """The part of `line` around match `m`, between sentence marks and joining words, so a "no"
    or a "used to" elsewhere in the line does not decide it."""
    start = 0
    for s in _SPLIT.finditer(line):
        if s.end() <= m.start():
            start = s.end()
        elif s.start() >= m.end():
            return line[start : s.start()]
    return line[start:]


def _same_claim(text: str, wrong: str) -> bool:
    """`text` says it in the same polarity and tense as `wrong`: "Doesn't live in Pune" and
    "Used to live in Pune" are other claims."""
    return (
        review.negated(text) == review.negated(wrong)
        and review.ended(text) == review.ended(wrong)
        and not review._past(text) - review._past(wrong)
    )


def _kind(note, section: str) -> str:
    """The kind a hit is listed under: about-me, goal, track, a lesson's rule or evidence, page."""
    if note.kind == "me":
        return "goal" if note.id == "goals" else "me"
    if note.kind == "track":
        return "track"
    if review.PLAYBOOK_TAG in lesson_health._tags(note.fields):
        return "lesson-evidence" if section.casefold() == "evidence" else "lesson-rule"
    return "page"


def _claim_text(wrong: str, right: str | None) -> tuple[str, str | None]:
    """The wrong and the new text with spaces collapsed; refuses a claim with no words and a new
    text that is the claim itself."""
    wrong = " ".join(wrong.split())
    if not review._bag(wrong):
        raise invalid('Give the wrong claim as a few words, like "Lives in Pune".')
    right = " ".join(right.split()) if right else None
    if right and right.casefold() == wrong.casefold():
        raise invalid("--to is the same as the wrong text.")
    return wrong, right


def _claim(wrong: str, right: str | None) -> _Claim:
    """The claim `find` matches, after `_claim_text` has checked it."""
    wrong, right = _claim_text(wrong, right)
    rx = re.compile(
        r"(?<!\w)" + r"\s+".join(map(re.escape, wrong.split())) + r"(?!\w)", re.IGNORECASE
    )
    return _Claim(wrong, right, review._bag(wrong), review._words(wrong), rx)


def _shares_words(line: str, claim: _Claim) -> bool:
    """Does `line` carry the claim's words in a row, or most of its content words?"""
    lw, bag = review._words(line), review._bag(line)
    n = len(claim.words)
    return any(lw[i : i + n] == claim.words for i in range(len(lw) - n + 1)) or (
        claim.bag <= bag and len(claim.bag) / len(bag) >= review.JACCARD
    )


def _line_match(line: str, claim: _Claim) -> tuple[str, str | None] | None:
    """How `line` says the claim ("exact" or "words") and its new line, or None when it does not
    say it, or says the opposite."""
    if m := claim.rx.search(line):
        how, clause = "exact", _clause(line, m)
        new = claim.rx.sub(lambda _: claim.right, line) if claim.right else None
    elif _shares_words(line, claim):
        how, clause, new = "words", line, None
    else:
        return None
    return (how, new) if _same_claim(clause, claim.text) else None


def _why(new: str | None, how: str) -> str:
    """The reason a hit is listed, in the words the owner reads in the CLI."""
    if new:
        return "has this line, word for word"
    if how == "words":
        return "says it in other words; fix it by hand"
    return "has this claim; with no --to it is stale, ask"


def _reviewable(note: Note, section: str, new: str | None) -> bool:
    """Can Review hold this hit's new line: an about-me line under a plain section of a page
    Review reads."""
    return (
        bool(new)
        and note.kind == "me"
        and note.id in review.PAGES
        and bool(section)
        and ": " not in section
    )


def _hit(
    note: Note,
    *,
    page: str,
    private: bool,
    section: str,
    no: int,
    line: str,
    how: str,
    new: str | None,
) -> dict:
    """One line that says the claim, as `find` reports it."""
    return {
        "page": page,
        "kind": _kind(note, section),
        "section": section or None,
        "line_no": no,
        "line": line,
        "new": new,
        "how": how,
        "why": _why(new, how),
        "private": private,
        "review": _reviewable(note, section, new),
    }


def _scan_note(note: Note, claim: _Claim, cites: list[dict]) -> list[dict]:
    """The lines of one page that say the claim. A `## Evidence` line with a link goes to `cites`
    for the second pass, before the claim is checked, as the pass needs every citing line."""
    page = f"me/{note.id}" if note.kind == "me" else note.id
    private = audience_of_note(note) is Audience.LOCAL
    hits: list[dict] = []
    section = ""
    for no, raw in enumerate(note.body.splitlines()):
        line = raw.strip()
        if m := HEADING_RE.match(line):
            section = m.group(2) if len(m.group(1)) == 2 else section
            continue
        if not line:
            continue
        if section.casefold() == "evidence" and (ids := lesson_health.refs(line)):
            cites.append(
                {"page": page, "private": private, "line": line, "line_no": no, "ids": ids}
            )
        if note.kind == "me" and section.casefold() in claims.RESERVED:
            continue
        if match := _line_match(line, claim):
            how, new = match
            hits.append(
                _hit(
                    note,
                    page=page,
                    private=private,
                    section=section,
                    no=no,
                    line=line,
                    how=how,
                    new=new,
                )
            )
    return hits


def _cited_hits(hits: list[dict], cites: list[dict]) -> list[dict]:
    """A "depends" hit for each page that only cites a page holding the claim: stale, no line."""
    where = {h["page"].rsplit("/", 1)[-1] for h in hits}
    done = {h["page"] for h in hits}
    out: list[dict] = []
    for c in cites:
        if c["page"] not in done and where & set(c["ids"]):
            done.add(c["page"])  # one hit per page
            out.append(
                {
                    "page": c["page"],
                    "kind": "depends",
                    "section": "Evidence",
                    "line_no": c["line_no"],
                    "line": c["line"],
                    "new": None,
                    "how": "link",
                    "why": f"cites [[{sorted(where & set(c['ids']))[0]}]], which holds the "
                    "claim: stale, ask",
                    "private": c["private"],
                    "review": False,
                }
            )
    return out


def find(vault, wrong: str, right: str | None, limit: int = MAX) -> Found:
    """The places `wrong` lives in the vault's pages, then the pages that only cite one ("depends":
    a `## Evidence` link, no new line). A hit: {page ("me/<page>" or a page id), kind, section,
    line_no, line, new (the user's line with `wrong` swapped for `right`; None for no `right`, or
    when the line says it in other words), how ("exact": the words as typed, case and spacing
    aside; "words": the same content words in a line of about the same size), why, private,
    review (Review can hold the new line)}. At most `limit` hits, places first; `left_out` counts
    the rest.
    A line that negates the claim, says it ended or is in a past tense the claim is not is no
    hit, nor is one under `## Past` or `## Not me`; a line that only shares some words is none."""
    claim = _claim(wrong, right)
    hits: list[dict] = []
    cites: list[dict] = []  # `## Evidence` lines with a link
    for note in read_notes(vault):
        if note.kind in SKIP:
            continue
        hits.extend(_scan_note(note, claim, cites))
    hits.extend(_cited_hits(hits, cites))
    hits.sort(key=lambda h: (ORDER.index(h["kind"]), h["page"], h["line_no"]))
    out = Found(hits[:limit])
    out.left_out = len(hits) - len(out)
    return out


def propose(vault, hits) -> int:
    """Send each hit Review can hold (`review`: an about-me line with a new line) to Review as a
    waiting line under its section, the way fact_harvest does; the number newly sent (a line
    already waiting, one a forgotten phrase is in, or one refused is not). No page changes: the
    owner's Approve in the app writes the line."""
    from keepfold import tombstone

    now = datetime.now(UTC)
    waiting = {
        (p["page"], claims.norm(p["section"]), claims.norm(p["text"]))
        for p in review.pending(vault, local_day(now))
    }
    tomb, todo = tombstone.read(vault), []
    for h in hits:
        if not h.get("review"):
            continue
        page, text = h["page"].removeprefix("me/"), claims.bare(h["new"]).removeprefix("- ").strip()
        if (
            text
            and (page, claims.norm(h["section"]), claims.norm(text)) not in waiting
            and not (tomb and tomb.redact(text) != text)
        ):
            todo.append((page, h["section"], text))
            waiting.add((page, claims.norm(h["section"]), claims.norm(text)))
    if not todo:
        return 0
    from keepfold.tools.keepfold import Keepfold  # only when there is something to write

    core = Keepfold(vault, build=False)  # me/ lines only: no index (as tags.apply_in)
    core._ready.set()
    core.session = core.sessions.start("reflect")
    core._reset()
    sent = 0
    try:
        for page, section, text in todo:
            try:
                core._propose(
                    f"- {section}: {text} (proposed {local_day(core._now())}, me/{page})", page=page
                )
            except VaultError:  # a secret or an instruction-like line: refused, not sent
                continue
            core.sessions.note(
                "patched",
                change={
                    "tool": "propose",
                    "id": page,
                    "kind": "me",
                    "op": "append_to_section",
                    "target": section,
                    "hash": review.text_hash(text),
                },
            )
            sent += 1
    finally:
        if core.sessions.current is not None:
            core.sessions.close(summary="Keepfold proposed fixes for a claim the owner corrected")
    return sent
