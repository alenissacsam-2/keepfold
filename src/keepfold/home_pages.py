"""The page rows the live home sends in place of note text, and what answers for the text.

A home row carries the whole note `body` (up to 20 KB). Sent for every page, on every open and
every full pull, that was most of the payload (about 19 MB of 26 on a 6,600-page folder). The live
app gets `body` swapped for a short `excerpt` (and `said`, a chat's first words, for its title);
a page's full text comes from `PageViews.page` when it is opened, and a word search over the text
comes from `PageViews.seek`. The exported snapshot keeps the bodies: it has no server to ask.

Rules it keeps: every text it makes from a note goes through `render.plain` (no link, image,
URL, tag or control character), and each page's derived text is cached while its row keeps the
same `body` string object, so an unchanged page is never worked twice. `search_text` and
`sentence_around` are the Python side of web/src/title.ts of the same names; `seek` is the old
client-side palette search (web/src/dash/search.ts), so a word finds the pages it always found.
"""

from __future__ import annotations

import re
import threading
import unicodedata
from datetime import date

from keepfold.render import plain

EXCERPT_MAX = 180  # characters of a page's opening text a row carries
EXCERPT_SCAN = 500  # characters of the body the excerpt reads (a cut body is still an opening)
SAID_MAX = 140  # a chat's first words, for its title (the page cuts it again at 70)
SEEK_MAX = 40  # pages a word search returns
SEEK_WORDS = (
    12  # words a search reads: more only costs time under the shared lock, never finds more
)
BACK_MAX = 200  # linking pages one page's reader gets a line for
SNIPPET_MAX = 110  # characters of the sentence a hit shows
BACK_LINE_MAX = 240  # characters of the line a backlink shows

_TIMELINE = re.compile(r"Timeline:[^\n]*\bSource: [^\xb7\n]+")
_HEAD_LINE = re.compile(r"(?:When|Who): .*")
_GENERIC_TITLE = re.compile(
    r".+ chat \d{4}-\d{2}-\d{2}"
)  # the importer's title when it found no first line
_SENTENCE_END = re.compile(r"[.!?]\s|\n")
NOT_PEOPLE = frozenset({"person", "rollup", "browse"})  # pages that are no sign someone matters
MENTION_BACK, MENTION_AHEAD = (
    31,
    3,
)  # days before and after today a page can still count (the tile's 30 and 2, with a day to spare)
_TAG = re.compile(
    r"<[^>]*>"
)  # render.plain's rule; it must run before `>` is dropped from the text


# ---- text the way web/src/title.ts reads it ------------------------------------------------


def _drop_chat_head(body: str) -> str:
    """`body` without the importer's Timeline, When and Who lines (title.ts splitChatHead)."""
    lines = body.split("\n")
    at = next((i for i, ln in enumerate(lines[:12]) if _TIMELINE.match(ln)), -1)
    if at < 0:
        return body
    kept = [
        ln for i, ln in enumerate(lines) if i != at and not (i < 12 and _HEAD_LINE.fullmatch(ln))
    ]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept))


def search_text(body: str) -> str:
    """The text of a page a search reads: no header lines, headings, turn marks, [[ ]], HTML tags
    or Markdown punctuation, on one line (title.ts searchText, and the tags too: a snippet
    sent to the page is plain text)."""
    text = _TAG.sub("", _drop_chat_head(body))
    if "#" in text:
        text = re.sub(r"^#{1,6}\s.*$", " ", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-+]\s+(?:\d{4}-\d{2}-\d{2}\s+)?", "", text, flags=re.MULTILINE)
    if "**" in text:
        text = re.sub(r"\*\*(?:Me|AI):\*\*", " ", text)
    if "[[" in text:
        text = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", text)
    if "chat-" in text:  # (a scan of every page's text, so the cheap tests come first)
        text = re.sub(r"\bchat-\d{4}-\d{2}-\d{2}-[\w-]+", "", text)
    return " ".join(re.sub(r"[#*_`>|]", "", text).split())


def sentence_around(text: str, words: list[str], limit: int = SNIPPET_MAX) -> str:
    """The sentence of `text` around the first match of `words` (lower case; `text` keeps its own
    case), cut at a word to `limit` characters; "" when none matches."""
    low = text.lower()
    found = [at for w in words if (at := low.find(w)) >= 0]
    if not found:
        return ""
    at, start, end = min(found), 0, len(text)
    for m in _SENTENCE_END.finditer(text):
        if m.start() >= at:
            end = m.start() + 1
            break
        start = m.end()
    sentence = text[start:end].strip()
    if len(sentence) <= limit:
        return sentence
    lead = max(0, at - start - 30)  # keep a little before the match
    cut = sentence[lead : lead + limit]
    if lead > 0:
        cut = re.sub(r"^\S*\s", "", cut, count=1)  # a part word at the front
    more = lead + limit < len(sentence)
    if more:
        cut = re.sub(r"\s\S*$", "", cut, count=1)  # and at the back
    return ("…" if lead > 0 else "") + cut + ("…" if more else "")


def first_said(body: str) -> str:
    """The first words the learner said in a chat page: the first line of its first `**Me:**` turn
    that holds a letter or digit, as plain text (chatTitle.ts firstSaid)."""
    at = body.find("**Me:**")
    if at < 0:
        return ""
    for line in body[at + 7 :].split("\n"):
        if re.match(r"\s*(#|```)", line):
            continue
        text = plain(re.sub(r"[*_`]", "", line), SAID_MAX + 1)
        if any(c.isalnum() for c in text):
            return text[:SAID_MAX]
    return ""


def back_line(body: str, page_id: str) -> str:
    """The first line of `body` that links to `page_id`, as the Backlinks list shows it."""
    marks = (f"[[{page_id}]]", f"[[{page_id}|", f"[[{page_id}#")
    for line in body.split("\n"):
        if any(k in line for k in marks):
            return re.sub(r"^[\s>#*+-]+", "", line)[
                :BACK_LINE_MAX
            ]  # the reader renders it as Markdown
    return ""


# ---- who a page names (web/src/dash/home/peopleRank.ts) -----------------------------------


def person_names(pages: list[dict]) -> dict[str, str]:
    """The names that point at each person page: the full title, and the first name when it is
    at least 3 letters and no other person's (peopleRank.ts `namesOf`)."""
    out: dict[str, str] = {}
    first: dict[str, list[str]] = {}
    for p in pages:
        if p.get("kind") != "person":
            continue
        full = str(p.get("title") or "").strip().lower()
        if full:
            out[full] = p["id"]
        head = full.split()[0] if full.split() else ""
        if head and head != full and len(head) >= 3:
            first.setdefault(head, []).append(p["id"])
    out.update({f: ids[0] for f, ids in first.items() if len(ids) == 1 and f not in out})
    return out


def _shadow(text: str) -> str:
    """`text` with each mark made a letter and each underscore a space, so Python's `\\w` is
    the page's letter, mark or digit (same length, so positions agree)."""
    if text.isascii():
        return text.replace("_", " ")
    return "".join(
        "a" if unicodedata.category(c).startswith("M") else " " if c == "_" else c for c in text
    )


def _name_pattern(names: dict[str, str]) -> re.Pattern | None:
    """One pattern for every name, longest first, that must stand alone (no letter, mark or
    digit either side): the page's `edge(...)` pattern."""
    if not names:
        return None
    alt = "|".join(re.escape(_shadow(n)) for n in sorted(names, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{alt})(?!\w)", re.IGNORECASE)


def mentioned(row: dict, pattern: re.Pattern, names: dict[str, str]) -> list[str]:
    """The person ids `row` names in its title, summary or text (any place in it), in order."""
    text = f"{row.get('title') or ''}\n{row.get('summary') or ''}\n{row.get('body') or ''}"
    found = (names.get(text[m.start() : m.end()].lower()) for m in pattern.finditer(_shadow(text)))
    return list(dict.fromkeys(i for i in found if i))


def _near(row: dict, today: date) -> bool:
    """True when the row's day is within the window of `today` the People tile counts."""
    try:
        at = date.fromisoformat(str(row.get("date") or row.get("updated") or "")[:10])
    except ValueError:
        return False
    return -MENTION_AHEAD < (today - at).days < MENTION_BACK


# ---- the views -----------------------------------------------------------------------------


class _Derived:
    """What one page's text gives, for the `body` string it was made from."""

    __slots__ = ("body", "excerpt", "said", "text", "low")

    def __init__(self, row: dict):
        self.body = body = row.get("body") or ""
        self.excerpt = plain(search_text(body[:EXCERPT_SCAN])[: 2 * EXCERPT_MAX], EXCERPT_MAX)
        title = str(row.get("title") or "")
        self.said = first_said(body) if _GENERIC_TITLE.fullmatch(title) else ""
        self.text: str | None = (
            None  # the search text as the page wrote it, made at the first search
        )
        self.low = ""  # `text` in lower case: what a search matches and scores


class PageViews:
    """Slim rows, one page's text and a word search over the pages of the home last built."""

    def __init__(self) -> None:
        self._derived: dict[str, _Derived] = {}
        self._named: dict[str, tuple] = {}  # page id -> (body, names key, person ids)
        self._lock = threading.RLock()  # the app's request threads share one cache

    def _of(self, row: dict) -> _Derived:
        got = self._derived.get(row["id"])
        if got is None or got.body is not row.get("body", ""):
            got = self._derived[row["id"]] = _Derived(row)
        return got

    def row(self, row: dict) -> dict:
        """`row` without its `body`: with `excerpt`, and `said` for a chat named only by its app."""
        with self._lock:
            got = self._of(row)
        out = {k: v for k, v in row.items() if k != "body"}
        out["excerpt"] = got.excerpt
        if got.said:
            out["said"] = got.said
        return out

    def rows(self, pages: list[dict]) -> list[dict]:
        """`row` of each page; the cache drops what it holds for a page not in `pages`."""
        with self._lock:
            out = [self.row(p) for p in pages]
            if len(self._derived) > len(pages):
                ids = {p["id"] for p in pages}
                self._derived = {i: d for i, d in self._derived.items() if i in ids}
        return out

    def mentions(self, pages: list[dict], day: str | None) -> dict[str, list[str]]:
        """{page id: the people it names} for the pages the People tile counts (not a person,
        rollup or browsing page, dated near `day`), only those that name someone. Cached per page
        while its body and the names stay the same."""
        names = person_names(pages)
        pattern = _name_pattern(names)
        try:
            today = date.fromisoformat(day or "")
        except ValueError:
            return {}
        if pattern is None:
            return {}
        key, out, seen = tuple(names.items()), {}, set()
        with self._lock:
            for p in pages:
                if p.get("kind") in NOT_PEOPLE or not _near(p, today):
                    continue
                seen.add(p["id"])
                hit = self._named.get(p["id"])
                if hit is None or hit[0] is not p.get("body") or hit[1] != key:
                    hit = self._named[p["id"]] = (p.get("body"), key, mentioned(p, pattern, names))
                if hit[2]:
                    out[p["id"]] = hit[2]
            self._named = {i: h for i, h in self._named.items() if i in seen}
        return out

    def seek(self, pages: list[dict], query: str) -> list[dict]:
        """The pages a search finds, best first: [{id, snippet}] (a title word scores 4, an alias
        3, the summary 2, the text 1; every word must be somewhere). The snippet is the sentence
        of the text that matched, else the summary; always plain text."""
        words = query.lower().split()[:SEEK_WORDS]
        if not words:
            return []
        hits = []
        with self._lock:
            for p in pages:
                got = self._of(p)
                if got.text is None:
                    got.text = search_text(got.body)
                    got.low = got.text.lower()
                score = _score(p, got.low, words)
                if score >= 0:
                    hits.append((score, str(p.get("title") or ""), p, got.text))
        hits.sort(key=lambda h: (-h[0], h[1].casefold()))
        return [
            {
                "id": p["id"],
                "snippet": plain(sentence_around(text, words) or p.get("summary") or "", 200),
            }
            for _, _, p, text in hits[:SEEK_MAX]
        ]


def _score(row: dict, text: str, words: list[str]) -> int:
    """web/src/dash/search.ts's score: -1 when a word is nowhere in the page."""
    aliases = (row.get("props") or {}).get("aliases") or []
    fields = (
        str(row.get("title") or "").lower(),
        " ".join([aliases] if isinstance(aliases, str) else aliases).lower(),
        str(row.get("summary") or "").lower(),
        text,
    )
    score = 0
    for w in words:
        got = next((4 - i for i, f in enumerate(fields) if w in f), 0)
        if not got:
            return -1
        score += got
    return score
