"""R06: a served line that carries a number, money amount, date or quoted span gets one short
verbatim excerpt: the sentence of the source text that holds it. It is note text, so the caller
serves it inside the same `<untrusted_note>` frame as the line, and it is made plain here: links,
images and wikilinks become their text, a tag lookalike is rewritten (`origin.neutral`). It
raises no trust: the caller labels it with the page's origin (an `[AI]`-suffixed line stays AI)."""

from __future__ import annotations

import functools
import re

from keepfold import origin

CAP = 160  # characters of excerpt text; with the label and lead-in one excerpt adds under 190


@functools.cache
def _anchor() -> re.Pattern:
    """Built on first use, so `keepfold mcp`'s start skips keepfold.dates (test_budgets)."""
    from keepfold.dates import _DATE

    return re.compile(
        rf"\"[^\"\n]{{3,120}}\"|“[^”\n]{{3,120}}”|{_DATE}"
        r"|[$€£₹]\s?\d[\d,.]*|\d[\d,.:%/]*",
        re.IGNORECASE,
    )


_SENT = re.compile(r"(?<=[.!?])\s+")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)|\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]")
_TAIL = re.compile(r"\s*(?:\^[\w-]+|\[(?:you|AI|chat|browse|web)\])\s*$")


def _plain(s: str) -> str:
    s = _LINK.sub(lambda m: m[1] or m[2] or "", s)
    return " ".join(origin.neutral(s).replace("**", "").replace("`", "").split())


def _cut(s: str) -> str:
    if len(s) <= CAP:
        return s
    return s[: CAP + 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def of(body: str, line: str) -> tuple[str, bool] | None:
    """(excerpt, ai) for `line`'s first number, date or quote: the sentence of `body` holding
    it, cut to CAP at a word boundary; `ai` is True when its source line ends ` [AI]` (a me/ page
    claim by an AI app). None when `line` has none, the body does not hold it, or `line` already
    shows that sentence."""
    shown = _plain(line).lower()
    for m in _anchor().finditer(line):
        a = m[0].strip(" .,:;").lstrip("$€£₹ ")  # a symbol the page may write as a word
        # a whole token: "3" is not the 3 in "2023" or "3.5", nor "Dec 9" the start of "Dec 19"
        tok = re.compile(
            (r"(?<![\w.,/:])" if a[:1].isalnum() else "")
            + re.escape(a)
            + (r"(?![\w]|[.,:/]\d)" if a[-1:].isalnum() else "")
        )
        for ln in body.splitlines():
            if not tok.search(ln):
                continue
            ai = ln.rstrip().endswith(origin.tag(origin.AI))
            for sent in _SENT.split(_TAIL.sub("", ln)):
                if tok.search(sent):
                    text = _plain(sent.lstrip("#>-*• \t"))
                    if len(text) > 3 and text.lower() not in shown:
                        return _cut(text), ai
                    break
            break
    return None
