"""Deck packs: a track's or topic's review cards in one shareable file, and a pack read back in.

A pack is JSON: `{"format": "keepfold-deck", "version": 1, "title", "cards": [{"front", "back"}]}`.
Export reuses `study_cards.rows`, so a card leaves as the CSV and Anki export send it (plain, one
line, never a private or hidden concept).

Import is untrusted input. A file over MAX_BYTES or a pack over MAX_CARDS is refused whole. A card
is refused, and counted with its reason, when its text has markup, links, images, scripts or
hidden characters (`render.plain` would change it), is empty or over TEXT_MAX, holds `::` or looks
like a key. Only front and back are read: a pack's scores, dates and intervals are dropped, so
imported cards start unpracticed and no event is written; the learner's own answers are the only
practice. Preview first (`preview`), then `apply`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from keepfold import study_cards
from keepfold.catalog import Catalog, page_slug, slugify
from keepfold.index import link_targets
from keepfold.planner import path_concepts
from keepfold.render import plain
from keepfold.vault import Vault, VaultError, secret_pattern

FORMAT, VERSION = "keepfold-deck", 1
MAX_BYTES, MAX_CARDS, TEXT_MAX, TITLE_MAX = 1_000_000, 500, study_cards.TEXT_MAX, 80
DOMAIN, AREA = "Shared decks", "Imported"  # where an imported deck's concept page goes
NOTE = "Cards imported from a deck file."


def _bad(msg: str) -> VaultError:
    return VaultError("invalid_argument", msg)


# ---- out ----------------------------------------------------------------------------------


def _selection(
    vault: Vault, catalog: Catalog, *, track: str | None, topic: str | None
) -> tuple[set[str], str]:
    """(the concept ids, the title) of one track (its subject and what its checklist links) or of
    one topic (a concept, area or domain, by name or id). Exactly one of the two is given."""
    if bool(track) == bool(topic):
        raise _bad("Give either a track or a topic.")
    if topic:
        key = catalog.resolve(topic, ("concept", "area", "domain"))
        return path_concepts.planned(catalog, {}, {key}), catalog.entries[key].title
    note = vault.read("track", track)
    ids = path_concepts.subject_concepts(catalog, note) | path_concepts.planned(
        catalog, {}, set(link_targets(note.body))
    )
    return ids, str(note.fields.get("title") or track)


def export_pack(vault: Vault, *, track: str | None = None, topic: str | None = None) -> dict:
    """The pack of a track's or topic's cards. Raises when there are none to share."""
    ids, title = _selection(vault, Catalog.load(vault), track=track, topic=topic)
    cards = [{"front": f, "back": b} for f, b, _ in study_cards.rows(vault, only=ids)]
    if not cards:
        raise _bad("No cards to share: none of its concepts has an inline card or a past question.")
    return {"format": FORMAT, "version": VERSION, "title": plain(title, TITLE_MAX), "cards": cards}


def dump(pack: dict) -> str:
    """The file text of a pack."""
    return json.dumps(pack, ensure_ascii=False, indent=2) + "\n"


# ---- in -----------------------------------------------------------------------------------


@dataclass
class Preview:
    """What importing a pack would do: the cards to add, how many the vault already has, and
    the refused cards as (position, reason)."""

    title: str
    new: list[tuple[str, str]] = field(default_factory=list)
    duplicates: int = 0
    refused: list[tuple[int, str]] = field(default_factory=list)


def _fold(text: str) -> str:
    return " ".join(text.casefold().split())


def _marked(*texts: str) -> bool:
    """Whether `render.plain` would change a text: it has markup, a link, an image or a hidden
    character."""
    return any(plain(t, 10**9) != " ".join(t.split()) for t in texts)


# (reason, test over a card's front and back), in the order tried: a test may assume the ones
# before it held, so the first one says both sides are text
_RULES = (
    ("front and back must be text", lambda f, b: not (isinstance(f, str) and isinstance(b, str))),
    ("it has markup, a link, an image, a script or a hidden character", _marked),
    ("the front or the back is empty", lambda f, b: not (f.strip() and b.strip())),
    (f"a side is over {TEXT_MAX} characters", lambda f, b: max(len(f), len(b)) > TEXT_MAX),
    ("it holds '::', which marks a card in a page", lambda f, b: "::" in f or "::" in b),
    (
        "it starts a code block or looks like a key",
        lambda f, b: f.lstrip().startswith(("```", "~~~")) or bool(secret_pattern(f"{f} {b}")),
    ),
)


def _refusal(front, back) -> str | None:
    """Why a pack's card is refused, or None. The text is judged as written, never fixed up."""
    return next((why for why, hit in _RULES if hit(front, back)), None)


def load(path: Path) -> dict:
    """The pack in `path`, parsed and shape-checked (its cards not yet judged)."""
    try:
        if path.stat().st_size > MAX_BYTES:
            raise _bad(f"The file is over {MAX_BYTES // 1000} KB; a deck pack is smaller.")
        pack = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise _bad(f"Cannot read {path.name} as a deck pack: {type(e).__name__}.") from e
    if not isinstance(pack, dict) or pack.get("format") != FORMAT or pack.get("version") != VERSION:
        raise _bad(f"{path.name} is not a Keepfold deck pack (format {FORMAT}, version {VERSION}).")
    cards = pack.get("cards")
    if not isinstance(cards, list) or not cards or len(cards) > MAX_CARDS:
        raise _bad(f"A deck pack holds 1 to {MAX_CARDS} cards.")
    return pack


def preview(vault: Vault, pack: dict) -> Preview:
    """What `apply` would add. A card the vault already has (same front, case and spacing aside)
    or that repeats one earlier in the pack counts as a duplicate."""
    title = plain(str(pack.get("title") or ""), TITLE_MAX) or "Imported deck"
    out, seen = Preview(title), {_fold(f) for f, _, _ in study_cards.rows(vault)}
    for i, card in enumerate(pack["cards"], 1):
        front, back = (card.get("front"), card.get("back")) if isinstance(card, dict) else (0, 0)
        if reason := _refusal(front, back):
            out.refused.append((i, reason))
        elif _fold(front) in seen:
            out.duplicates += 1
        else:
            seen.add(_fold(front))
            out.new.append((front.strip(), back.strip()))
    return out


def _drawer(catalog: Catalog) -> str:
    """The area imported decks go under, DOMAIN > AREA, made when it is not there yet."""
    did = slugify(DOMAIN)
    if getattr(catalog.entries.get(did), "kind", None) != "domain":
        did = catalog.add("domain", DOMAIN, force=True)
    aid = f"{did}.{slugify(AREA)}"
    return aid if aid in catalog.entries else catalog.add("area", AREA, did, force=True)


def apply(vault: Vault, prev: Preview) -> str:
    """Write the new cards of a preview as `Front :: Back` lines on one concept page of the
    deck's title (made under Shared decks > Imported, or found there again) and return its id.
    No event is written: the cards start unpracticed."""
    if not prev.new:
        raise _bad("Nothing new to import.")
    catalog = Catalog.load(vault)
    area, cid = _drawer(catalog), page_slug(prev.title)
    if cid not in catalog.entries:
        cid = catalog.add("concept", prev.title, area)
    elif catalog.entries[cid].parent != area:
        raise _bad(f"A concept named {prev.title!r} already exists; rename the deck and retry.")
    lines = "".join(f"{f} :: {b}\n" for f, b in prev.new)

    def add(text: str) -> str:
        head = text if NOTE in text else f"{text.rstrip()}\n\n{NOTE}\n"
        return f"{head.rstrip()}\n\n{lines}"

    vault.update_text(vault.path_for("concept", cid), add)
    return cid
