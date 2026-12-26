"""Why it brought this up: the reason a page was served, from facts the search and the
level fold already hold (the ranking arm, a due review, an open mistake, an X-ray pin).

A reason is a code: `pinned`, `due`, `missed:2` (a count after the colon), or the way the page
matched (`meaning`, `words`, `linked`, `said`, `date`, `near`, `lately`). Over MCP a page line gets
the compact `tag` (`[why: due, matches exam]`, the matched words are the user's own question's
words, never note text). The X-ray stores the codes only (`join`: no text, no question) and the
app shows them in full words (`spoken`). A reason changes no rank or weight; it is shown, nothing
more. Pure: no vault, no index."""

from __future__ import annotations

__all__ = ("codes", "join", "tag", "spoken", "shared")

MAX_CODES = 2  # a line says at most two reasons: the first two that hold
MAX_WORDS = 2  # matched words named in a tag
ARMS = {  # a hit's `match` -> its code
    "similar": "meaning",
    "keyword": "words",
    "linked": "linked",
    "anchor": "said",
    "dated": "date",
    "near": "near",
    "lately": "lately",
}
TAGS = {
    "pinned": "pinned",
    "due": "due",
    "meaning": "meaning",
    "words": "words",
    "linked": "linked",
    "said": "your words",
    "date": "date",
    "near": "near",
    "lately": "recent",
}
SPOKEN = {
    "pinned": "You pinned it",
    "due": "It is due for review",
    "meaning": "Close in meaning to the question",
    "words": "Shares words with the question",
    "linked": "Linked from a page above",
    "said": "Your own words on the question",
    "date": "Matches the date asked for",
    "near": "The nearest page left, under the usual bar",
    "lately": "Touched lately",
}


def codes(arm: str | None, *, pinned: bool = False, state=None, today: str = "") -> list[str]:
    """The reasons a page is served, most telling first, at most MAX_CODES: its X-ray pin, a
    review due by `today` (a concept `state`'s next_due), its open mistakes (`missed:N`), then
    the arm (a hit's `match`) it was found by."""
    due, miss = getattr(state, "next_due", None), len(getattr(state, "open_mistakes", None) or ())
    out = [
        c
        for c in (
            "pinned" if pinned else "",
            "due" if due and str(due)[:10] <= today else "",
            f"missed:{miss}" if miss else "",
            ARMS.get(arm or "", ""),
        )
        if c
    ]
    return out[:MAX_CODES]


def join(cs: list[str]) -> str:
    """The codes as the X-ray row stores them ("due,words"): no words of the question."""
    return ",".join(cs)


def shared(terms: set[str], text: str) -> list[str]:
    """Up to MAX_WORDS of the question's `terms` that `text` holds (a substring test, as the
    prime's own matching), the longest first."""
    low = text.lower()
    return sorted((t for t in terms if t in low), key=lambda t: (-len(t), t))[:MAX_WORDS]


def tag(cs: list[str], words: list[str] = ()) -> str:
    """` [why: due, matches exam]`; "" with no reason. `words` (the question's words the page
    holds) name a meaning or keyword match."""
    said = [
        (
            f"missed {c.partition(':')[2]}x"
            if c.startswith("missed:")
            else f"matches {' '.join(words)}"
            if words and c in ("meaning", "words")
            else TAGS[c]
        )
        for c in cs
    ]
    return f" [why: {', '.join(said)}]" if said else ""


def spoken(stored: str) -> str:
    """One plain sentence from the codes the X-ray row stored; "" for none or an unknown one."""
    out = [
        f"You missed it {c.partition(':')[2]} time(s) and it is still open"
        if c.startswith("missed:")
        else SPOKEN.get(c, "")
        for c in stored.split(",")
    ]
    out = [s for s in out if s]
    return "; ".join(out) + "." if out else ""
