"""The prime's character budget: the cap of each block and the helpers that fit lines inside it.

Every block of keepfold_prime is put into one budget (`PRIME_MAX`) and, besides, within its own
cap (`PRIME_CAPS`). `putter` appends a wrapped block to the parts, `fit` keeps the whole lines
that fit, and `more` names the call that reads what `fit` cut. Part of `keepfold.prime`.
"""

from __future__ import annotations

import functools
from collections.abc import Callable

from keepfold.index import _wrap

__all__ = [
    "CONTEXT_MAX",
    "PRIME_MAX",
    "PRIME_PROMPT",
    "PRIME_CAPS",
    "PRIME_RELATED_MIN",
    "PRIME_COVERAGE_KEEP",
    "putter",
    "fit",
    "fit_tails",
    "MORE",
    "more",
]

CONTEXT_MAX = 2400  # characters, about 600 tokens
# keepfold_prime: one cheap first call per chat, about 500 tokens
PRIME_MAX, PRIME_PROMPT = 2000, 2000
PRIME_RELATED_MIN = (
    560  # characters kept for Related from the start, and its cap (500 + 60 for the why tags)
)
PRIME_COVERAGE_KEEP = 200  # kept for the Coverage block until its size is known
PRIME_CAPS = {
    "profile": 300,
    "preferences": 800,
    "contract": 400,
    "related": 450,
    "mistakes": 250,
    "learned": 250,
    "intentions": 360,  # only when one is active
}


def putter(parts: list[str], left: list[int]) -> Callable[..., None]:
    """A `put(head, text, id, cap, tail)` that appends a wrapped block to `parts`, within `cap`
    and the remaining budget `left[0]`; `tail` (a `more` line) follows the wrapped text,
    outside the note, since it is Keepfold's own word."""

    def put(
        head: str, text: str, id: str | None = None, cap: int = CONTEXT_MAX, tail: str = ""
    ) -> None:
        while True:  # trim until the wrapped block fits (escaping can lengthen the text)
            block = (
                f"## {head}\n" + (_wrap(id, text) if id else text) + (f"\n{tail}" if tail else "")
            )
            over = len(block) - min(cap, left[0])
            if over <= 0:
                break
            if len(text) - over < 40:
                return
            text = text[: len(text) - over - 1].rstrip() + "…"
        parts.append(block)
        left[0] -= len(block) + 2

    return put


@functools.lru_cache(maxsize=2048)
def _wrapped_len(id: str, line: str) -> int:
    """`len(_wrap(id, line))`, kept: a prime sizes the same standing lines every call, and each
    size is a pass of every secret rule over the line."""
    return len(_wrap(id, line))


def fit(lines: list[str], id: str, cap: int, left: int, what: str = "") -> list[str]:
    """`lines` minus the last ones until their wrapped block fits `cap` and `left`. With
    `what` (a MORE key) and lines cut, room is kept for the `more` line saying so."""
    keep, room = list(lines), 0
    # `_wrap` redacts its text: the wrapped size of each line is taken once and the pops adjust a
    # sum, instead of redacting the whole joined text again after every pop (quadratic). The
    # exact `_wrap` confirms the pass that ends the loop, so the block never exceeds the room; a
    # secret or <private> span that crosses lines can only make the sum too big (a line fewer).
    base = len(_wrap(id, ""))
    sizes = [_wrapped_len(id, ln) - base for ln in keep]
    total = sum(sizes) + max(len(keep) - 1, 0)  # the joining newlines
    while keep:
        room_left = min(cap, left) - 40 - room  # 40: room for the "## <head>\n" line
        if total + base <= room_left and len(_wrap(id, "\n".join(keep))) <= room_left:
            break
        keep.pop()
        total -= sizes.pop() + (1 if keep else 0)
        if what and not room:
            room = len(more(len(lines), what)) + 1  # n has at most this many digits
    return keep


def fit_tails(lines: list[str], id: str, cap: int, left: int, what: str = "") -> list[str]:
    """`fit`, where a line may carry a `\\n  Done when…` tail: kept only when it costs no whole
    line, so a tail never pushes a page out of Related."""
    plain = [ln.split("\n", 1)[0] for ln in lines]
    base, rich = fit(plain, id, cap, left, what), fit(lines, id, cap, left, what)
    return rich if len(rich) >= len(base) else base


# the line after a block `fit` cut, naming the call that reads the rest
MORE = {
    "preference": "keepfold_context(scope='all')",
    "contract": "keepfold_read(id='me/teaching-contract')",
    "related": "keepfold_recall(query=<the message>)",
    "mistake": "keepfold_context(topic=<the topic>)",
}


def more(n: int, what: str) -> str:
    """`(+N more <what> lines: <call> reads them)`, or "" when nothing was cut."""
    return f"(+{n} more {what} lines: {MORE[what]} reads them)" if n > 0 else ""
