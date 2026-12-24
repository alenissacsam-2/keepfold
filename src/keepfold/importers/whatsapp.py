"""A WhatsApp chat export (.txt, Android or iOS) with other people in it, read as the owner's own
words: `--me "Name"` says which sender is the owner, and only that sender's messages are kept,
one line each on a private month page; everyone else's text is never read into a page. A chat
with one sender is the owner's notes to self and needs no name (`life_sources.selfchat_source`
reads those too). First-person sentences of the owner's messages ("I am ...", "my ...") are not
saved as facts: they wait in Review as about-me proposals (`stage`), and nothing changes until
the owner's click.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from keepfold import sources
from keepfold.vault import Vault, VaultError

from .files import _files

__all__ = [
    "STAGE_MAX",
    "ChatSource",
    "is_whatsapp",
    "whatsapp_source",
    "stage",
]

STAGE_MAX = 20  # sentences sent to Review per import
SENTENCE_MAX = 200
WA_SKIPS = ("a system line", "deleted", "empty", "malformed file", "over 200 MB")
_FIRST = re.compile(r"(?:i|i'm|i’m|i am|i've|i’ve|i'll|my)\s", re.IGNORECASE)
_SPLIT = re.compile(r"(?<=[.!])\s+|\s*/\s+")


@dataclass
class ChatSource(sources.Source):
    """A Source that also keeps the first-person sentences it read, for `stage`."""

    staged: list[str] = field(default_factory=list)


def is_whatsapp(name: str, head: bytes) -> bool:
    """Whether a .txt file starts with a WhatsApp export's dated line."""
    from keepfold import life_sources

    first = head.decode("utf-8-sig", "replace").lstrip("\ufeff").split("\n", 1)[0]
    return name.lower().endswith(".txt") and bool(life_sources._WA.match(first))


def _first_person(said: str) -> list[str]:
    """The sentences of one message that speak about the owner: a statement of 5 to 40 words."""
    out = []
    for s in _SPLIT.split(said):
        s = s.strip()
        if (
            _FIRST.match(s)
            and "?" not in s
            and 5 <= len(s.split()) <= 40
            and len(s) <= SENTENCE_MAX
        ):
            out.append(s)
    return out


def _pick_sender(senders: Counter, me: str | None, name: str) -> str | None:
    """The owner's name as the chat writes it (None for a chat with one sender: all of it)."""
    if len(senders) <= 1 and not me:
        return None
    mine = {s.casefold(): s for s in senders}
    if me and me.strip().casefold() in mine:
        return mine[me.strip().casefold()]
    names = ", ".join(sorted(senders)[:10])
    raise VaultError(
        "invalid_argument",
        f"{name} has {len(senders)} people in it ({names}); add --me with your own name "
        "exactly as the chat shows it.",
    )


def _lines(text: str, me: str | None, name: str, staged: list[str]):
    """Items (or skip reasons) for the owner's messages in one chat's text."""
    from keepfold import life_sources as ls

    rows = ls._wa_rows(text)
    if not rows:
        yield "malformed file"
        return
    month_first = ls._is_month_first(rows)
    msgs = [(ls._wa_message(g, rest, month_first)) for g, rest in rows]
    senders = Counter(s for s, _ in msgs if s is not None)
    mine = _pick_sender(senders, me, name)
    for sender, entry in msgs:
        if isinstance(entry, str):
            yield entry
        elif mine is None or sender == mine:
            item = ls._wa_item(*entry)
            if isinstance(item, sources.Item):
                staged.extend(_first_person(ls.wa_media(entry[2].strip())))
            yield item


def whatsapp_source(path: Path, me: str | None = None, files: list | None = None) -> ChatSource:
    """The owner's lines of every WhatsApp .txt under `path`, on private month pages."""
    from keepfold import importers, life_sources

    path = Path(path)
    found = [
        f for f in (files if files is not None else _files(path)) if is_whatsapp(f[0], f[3](512))
    ]
    if not found:
        raise VaultError("invalid_argument", f"Found no WhatsApp chat (.txt) in {path.name}.")
    staged: list[str] = []

    def items():
        for name, _size, _mtime, read in found:
            try:
                raw = read(cap=importers.MAX_ENTRY)
            except VaultError:
                yield "over 200 MB"
                continue
            yield from _lines(raw.decode("utf-8-sig", "replace"), me, name, staged)

    return ChatSource(
        "whatsapp",
        "WhatsApp",
        "file",
        items,
        default_tier=life_sources.LOCAL,
        page="month",
        noun="messages",
        skips=WA_SKIPS,
        staged=staged,
    )


def stage(vault: Vault, lines: list[str]) -> int:
    """Leave the first-person `lines` (up to STAGE_MAX, each once) waiting in Review as about-me
    proposals; how many went in. One that holds a secret, an instruction or a phrase the owner
    forgot is left out, as for every proposal."""
    from keepfold.fact_harvest import saving

    unique = list(dict.fromkeys(lines))[:STAGE_MAX]
    counts, _ = saving._save(vault, [("whatsapp", "preferences", x, True) for x in unique])
    return counts["review"]
