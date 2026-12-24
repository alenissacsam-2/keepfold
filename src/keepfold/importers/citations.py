"""Citation links between imported papers: two pages that cite the same arXiv id or DOI are
related. Regex only: an arXiv id is read after "arXiv:" or in an arxiv.org address, a DOI as
`10.NNNN/suffix`; nothing is fetched. `link_citations` runs after an import of documents or a Zotero
library, adds `related` edges between the pages that share an id and never removes one. A
shared id makes one edge for a pair (from the page that sorts first, or from the private page
when only one is private, so a public page never links a private one); among many pages that
cite one id each links to the first.
"""

from __future__ import annotations

import re
from collections import defaultdict

from keepfold import sources
from keepfold.vault import Vault, VaultError, is_private

__all__ = ["PAPER_LABELS", "cited_ids", "link_citations"]

PAPER_LABELS = ("Documents", "Zotero")  # the `Source:` labels of pages that hold papers
_NEW = r"\d{4}\.\d{4,5}"
_OLD = r"[a-z-]+(?:\.[a-z]{2})?/\d{7}"
_ARXIV = re.compile(
    rf"(?<![\w])(?:arxiv\s*[:.]?\s*|arxiv\.org/(?:abs|pdf)/)((?:{_NEW}|{_OLD}))(?:v\d+)?(?![\w])",
    re.IGNORECASE,
)
_DOI = re.compile(
    r"\b(?:doi\s*[:.]?\s*|doi\.org/)?(10\.\d{4,9}/[^\s\"'<>\[\]{}|\\^`]+)", re.IGNORECASE
)
_TAIL = ".,;:)]}'\""


def cited_ids(text: str) -> set[str]:
    """The ids a text cites: "arxiv:<id>" (no version) and "doi:<doi>", lower case."""
    found = {f"arxiv:{m.group(1).lower()}" for m in _ARXIV.finditer(text)}
    found |= {f"doi:{m.group(1).rstrip(_TAIL).lower()}" for m in _DOI.finditer(text)}
    return found


def _stub(label: str) -> sources.Source:
    return sources.Source("citations", label, "file", tuple)  # `source_pages`' label only


def _cited(vault: Vault) -> dict[str, list]:
    """id -> the pages (notes) that cite it, for every paper page."""
    by_id: dict[str, list] = defaultdict(list)
    for label in PAPER_LABELS:
        for p in sources.source_pages(vault, _stub(label)):
            try:
                n = vault.read_path(p)
            except VaultError:
                continue
            for cid in cited_ids(n.body):
                by_id[cid].append(n)
    return by_id


def _pairs(by_id: dict[str, list]) -> list[tuple]:
    """(from page, to page) once per pair: for each id, the first page (by id) with each of the
    others, the edge running from the private page when only one of the two is private."""
    pairs: dict[frozenset, tuple] = {}
    for notes in by_id.values():
        first, *rest = sorted({n.id: n for n in notes}.values(), key=lambda n: n.id)
        for other in rest:
            pairs.setdefault(frozenset((first.id, other.id)), (first, other))
    return [(b, a) if is_private(b) and not is_private(a) else (a, b) for a, b in pairs.values()]


def link_citations(vault: Vault) -> int:
    """Add the `related` edges; how many pages changed."""
    from keepfold.index import _edge_targets

    adds: dict[str, list[str]] = defaultdict(list)
    notes = {}
    for frm, to in _pairs(_cited(vault)):
        notes[frm.id] = frm
        have = _edge_targets(_as_list(frm.fields.get("related")))
        back = _edge_targets(_as_list(to.fields.get("related")))
        if to.id not in have and frm.id not in back and to.id not in adds[frm.id]:
            adds[frm.id].append(to.id)
    for pid, targets in adds.items():
        have = _as_list(notes[pid].fields.get("related"))
        vault._edit_fields("resource", pid, {"related": [*have, *(f"[[{t}]]" for t in targets)]})
    return len(adds)


def _as_list(value) -> list:
    return [value] if isinstance(value, str) else list(value or [])
