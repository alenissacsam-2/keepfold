"""Answers to "which songs did I like": the Spotify import's liked songs page, by code, no model."""

from __future__ import annotations

import re

from keepfold import ask, chat_study
from keepfold import query as qparse
from keepfold.vault import Vault

from . import day_digest, evidence, follow_ups, watch_answers

__all__ = [
    "_SONG",
    "_LIKED",
    "_LIKE_WORDS",
    "LIKED_SHOWN",
    "NO_LIKES",
    "_LIKED_LINE",
    "_OTHER_MUSIC",
    "asks_likes",
    "liked_songs",
]

_SONG = re.compile(
    r"\b(?:songs?|tracks?|music|gaane|gaana|paattu\w*|pattukal\w*)\b|गाने|गाना"
    r"|गीत|പാട്ട്\S*",
    re.IGNORECASE,
)

_LIKED = re.compile(
    r"\b(?:liked?|loved?|saved|favou?rites?|hearted|pasand)\b|पसंद|ഇഷ്ട\S*"
    r"|\bishta\w*",
    re.IGNORECASE,
)

# words a plain "which songs did I like" holds; any other is a topic ("songs like Tum Hi Ho")
_LIKE_WORDS = watch_answers._WATCH_WORDS | frozenset(
    "song songs track tracks music like liked likes love loved saved favourite favorite "
    "favourites favorites hearted spotify gaane gaana pasand hai hain kaunse kaun kiye "
    "paattu paattukal pattukal cheytha cheythath ishtapetta ishtappetta ishtamulla "
    "गाने गाना गीत पसंद है हैं किए किये പാട്ട് പാട്ടുകൾ ഇഷ്ടപ്പെട്ട ലൈക്ക് ചെയ്ത".split()
)

LIKED_SHOWN = 40

NO_LIKES = (
    "No liked songs are imported in Keepfold. Add your Spotify account data in Setup "
    "(its YourLibrary.json holds the songs you liked); YouTube Music likes are not "
    "imported yet."
)

_LIKED_LINE = re.compile(r"^- (.+?) — (.+)$", re.MULTILINE)  # life_sources' liked songs page

# a music service whose likes are never imported: its question is not answered from Spotify's
_OTHER_MUSIC = re.compile(
    r"(you\s*tube(?:\s+music)?|\byt(?:\s+music)?\b|apple\s+music"
    r"|jio\s*saavn|\bsaavn\b|wynk|amazon\s+music|soundcloud|deezer|tidal)",
    re.IGNORECASE,
)


def asks_likes(text: str) -> bool:
    """Whether `text` asks for the person's own liked songs ("what all songs did I like?", "my
    liked songs on Spotify", "maine kaunse gaane like kiye"): no topic, no advice."""
    if (
        not (_SONG.search(text) and _LIKED.search(text))
        or watch_answers._WATCH_ADVICE.search(text)
        or re.search(r"\bwould\b", text, re.IGNORECASE)
        or not (watch_answers._WATCH_ME.search(text) or qparse.ME_IN.search(text))
    ):
        return False
    return not {w for w in follow_ups.topic(text, (0, 0)).split() if not w.isdigit()} - _LIKE_WORDS


def liked_songs(vault: Vault, text: str, sources: dict, cite: list | None = None) -> str:
    """The songs the Spotify import's liked songs page lists (`life_sources.LIKED`), as its
    export orders them (it has no dates), at most LIKED_SHOWN, its page cited [1]; NO_LIKES
    when no such page is there, and a plain no when `text` asks about another service's likes.
    Under Chat's `notes` switch (a private page: `private`)."""
    from keepfold import life_sources

    if (other := _OTHER_MUSIC.search(text)) and not re.search(r"spotify", text, re.IGNORECASE):
        return (
            f"No liked songs from {' '.join(other[1].split())} are imported in Keepfold: "
            "only Spotify's liked songs can be imported."
        )
    if not (sources.get("notes") or sources.get("private")):
        return "Notes are switched off in Chat settings, so I can't read your liked songs."
    with day_digest._INDEX_LOCK:
        idx = day_digest._index(vault)
        pages = [(i, n) for i, n in idx._notes.items() if sources.get("notes")]
        if sources.get("private"):
            pages += [(i, n) for i, (_, n) in ask.private_pages(vault, idx).items()]
    mine = [
        (i, n)
        for i, n in pages
        if n["kind"] == "resource"
        and n["title"] == life_sources.LIKED
        and (m := ask._SOURCE_LINE.search(n["body"][:600]))
        and m[1].strip() == "Spotify"
    ]
    songs = [
        (chat_study._title(t), chat_study._title(a))
        for _, n in mine[:1]
        for t, a in _LIKED_LINE.findall(n["body"])
    ]
    if not songs:
        return NO_LIKES
    if cite is not None:
        cite += evidence._page_passages(vault, [mine[0][0]])
    mark = " [1]" if cite else ""
    n = len(songs)
    return "\n".join(
        [
            f"**{n} liked song{'s' * (n != 1)}** on Spotify{mark}, in the order its "
            "export lists them (it holds no dates):",
            "",
            *[f"- **{t}** · {a}" for t, a in songs[:LIKED_SHOWN]],
            *([f"- and {n - LIKED_SHOWN} more"] if n > LIKED_SHOWN else []),
        ]
    )
