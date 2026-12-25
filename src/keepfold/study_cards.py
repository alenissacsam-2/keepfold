"""Flashcards out of the vault for other tools: CSV (front, back, tags) and an Anki-importable
TSV. A card is an inline card on a concept page (inline_cards), or, for a concept with none, its
latest past question with its answer (study_review.asks). Private and hidden concepts never
leave, text is plain (links, images and markup stripped) and one line, and the file is written
outside the vault by the caller (`export_context.check_target`). Reads only.
"""

from __future__ import annotations

import csv
import io

from keepfold import planner, study_review
from keepfold.catalog import Catalog
from keepfold.inline_cards import parse
from keepfold.render import plain
from keepfold.vault import Vault, VaultError, is_private

FORMATS = ("csv", "anki")
TEXT_MAX = 400
TAG = "keepfold"
_FORMULA = ("=", "+", "-", "@")  # a spreadsheet would run a cell that starts so


def rows(vault: Vault, only: set[str] | None = None) -> list[tuple[str, str, str]]:
    """(front, back, tags) of every card of a shown concept, in catalog order; with `only`, of
    those concept ids alone."""
    catalog = Catalog.load(vault)
    hidden = planner.hidden(vault, catalog)
    asked = study_review.asks(vault)
    out = []
    for cid, entry in catalog.entries.items():
        if entry.kind != "concept" or cid in hidden or (only is not None and cid not in only):
            continue
        try:
            note = vault.read("concept", cid)
        except VaultError:
            continue
        if is_private(note):
            continue
        pairs = [(c.question, c.answer) for c in parse(cid, note.body)]
        if not pairs and cid in asked:
            key = str(asked[cid].get("answer_key") or "")
            pairs = [(str(asked[cid]["question"]), key or study_review._page_lines(vault, cid))]
        out += [(plain(q, TEXT_MAX), plain(a, TEXT_MAX), f"{TAG} {cid}") for q, a in pairs]
    return [r for r in out if r[0] and r[1]]


def _cell(text: str) -> str:
    return "'" + text if text.startswith(_FORMULA) else text


def render(cards: list[tuple[str, str, str]], fmt: str) -> str:
    """The file text: `csv` has a header row; `anki` has Anki's own header lines (tab separator,
    tags in column 3) and no header row."""
    if fmt not in FORMATS:
        raise VaultError("invalid_argument", f"Format must be one of {', '.join(FORMATS)}.")
    buf = io.StringIO()
    if fmt == "csv":
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(("front", "back", "tags"))
        w.writerows((_cell(f), _cell(b), t) for f, b, t in cards)
    else:
        buf.write("#separator:tab\n#html:false\n#tags column:3\n")
        buf.writelines(f"{f}\t{b}\t{t}\n" for f, b, t in cards)
    return buf.getvalue()
