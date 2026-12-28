"""Finding what to forget: a page id, `<folder>/<id>`, `people/<slug>` or a claim id to the page
or claim rows it names, plus the chats a page was made from and the hashes an import must not
bring back. Raises VaultError (`unknown_id`) before anything is removed."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from keepfold import seams, tombstone
from keepfold.vault import ID_RE, Vault, VaultError, invalid

__all__ = (
    "Forgotten",
    "NOT_PAGES",
    "CLAIM_RE",
    "check",
    "_pages_named",
    "_page",
    "_claim_rows",
    "_page_hashes",
    "_chat_ledgers",
)


@dataclass
class Forgotten:
    """What one forget is about, for its sweep and its receipt: `what` the receipt names, the
    `paths` it forgot, the `texts` to sweep, the page's `raws` (raw files it was made from) and
    `chats`, the `refs` ({`<folder>/<id>`: kind}) never swept as substrings, the `names` of people,
    the `more` text whose name phrases are swept, the `known` names, the `hashes` the ledger
    keeps, the `extra` lines for the receipt's `left` and the `flagged` derived items (ids)."""

    what: str = ""
    paths: list[str] = field(default_factory=list)
    texts: set[str] = field(default_factory=set)
    raws: list[str] = field(default_factory=list)
    chats: dict = field(default_factory=dict)
    refs: dict[str, str] = field(default_factory=dict)
    names: set[str] = field(default_factory=set)
    more: list[str] = field(default_factory=list)
    known: set[str] = field(default_factory=set)
    hashes: set = field(default_factory=set)
    extra: list[str] = field(default_factory=list)
    flagged: list[str] = field(default_factory=list)


NOT_PAGES = {
    "concept": "its entry lives in catalog.yaml; edit or remove it there",
    "area": "its entry lives in catalog.yaml; edit or remove it there",
    "domain": "its entry lives in catalog.yaml; edit or remove it there",
    "me": "forget one line with its id, me/<page>^c-xxxxx",
    "browse": "use `keepfold browse forget --site <domain>`",
}
CLAIM_RE = re.compile(r"^(?:me/(?P<page>[a-z-]+))?\s*#?\^?(?P<id>c-[a-z2-7]{5})$")


def check(vault: Vault, id: str) -> str:
    """What `forget(vault, id)` would forget, in words, and the derived items it would flag (the
    dry run: `keepfold.derived.orphans`); VaultError when it cannot."""
    from keepfold import derived

    seams.check(vault.root, "read")
    if m := CLAIM_RE.match(id.strip()):
        rows = _claim_rows(vault, m["page"], m["id"])
        what = f'the line "{rows[0]["text"]}" on me/{rows[0]["page"]}'
        gone = {f"me/{rows[0]['page']}^{rows[0]['id']}"}
    else:
        kind, path = _page(vault, id)
        what = f"{kind} page {path.relative_to(vault.root).as_posix()}"
        gone = {vault.read_path(path).id}
    if flagged := derived.orphans(vault, gone):
        what += f" ({len(flagged)} derived items rest on it and will be flagged)"
    return what


def _pages_named(vault: Vault, folder: str, stem: str) -> Iterator[tuple[str, Path]]:
    """(kind, path) of each page file `<stem>.md` in `folder` (any folder when empty)."""
    for kind in vault.KIND_DIRS:
        for d in vault.dirs(kind):
            if folder in ("", d) and (p := vault.root / d / f"{stem}.md").is_file():
                yield kind, p


def _page(vault: Vault, id: str) -> tuple[str, Path]:
    """(kind, path) of page `id`: a bare id, `<folder>/<id>` or `people/<slug>`."""
    ref = id.strip().removesuffix(".md")
    folder, _, stem = ref.rpartition("/")
    found = next(_pages_named(vault, folder, stem), None) if ID_RE.fullmatch(stem) else None
    if found is None:
        raise VaultError(
            "unknown_id",
            f"No page '{ref}'; use its id (as keepfold_find shows it), "
            "people/<slug> or me/<page>^c-xxxxx.",
        )
    kind, path = found
    if kind in NOT_PAGES:
        raise invalid(f"{ref} is a {kind} page: {NOT_PAGES[kind]}.")
    return kind, path


def _claim_rows(vault: Vault, page_: str | None, cid: str) -> list[dict]:
    from keepfold import claims

    rows = [r for r in claims.rows(vault) if r["id"] == cid and page_ in (None, r["page"])]
    if not rows:
        raise VaultError(
            "unknown_id",
            f"No claim line ^{cid}"
            + (f" on me/{page_}" if page_ else "")
            + "; read the me/ page and use a line's ^c-xxxxx id.",
        )
    return rows


def _page_hashes(note, chats_: list[dict]) -> set[tuple[str, bytes]]:
    """What an import must not bring back of a page that goes whole (hashes, `tombstone`): its
    chats, the sha and origin an imported page's header carries, and its list lines (a month
    page's events)."""
    from keepfold import sources

    out = {tombstone.chat_entry(str(c.get("source")), str(c.get("chat_id"))) for c in chats_}
    out |= {tombstone.sha_entry(h) for h in sources._HASH.findall(note.body)}
    if (m := sources.HEADER.search(note.body)) and m[3]:
        out |= tombstone.lines([m[3]])
    return out | tombstone.lines(
        ln for ln in note.body.splitlines() if ln.startswith("- ") and len(tombstone.words(ln)) >= 3
    )


def _chat_ledgers(vault: Vault, pids: set[str]) -> dict[str, list[dict]]:
    """The chat_saved payloads (any, voided too) that list each page of `pids`: its chats, from
    one pass over the log however many pages ask."""
    from keepfold.events import EventLog

    out: dict[str, list[dict]] = {p: [] for p in pids}
    for e in EventLog(vault).iter_events():
        if (
            e.get("kind") == "log"
            and isinstance(p := e.get("payload"), dict)
            and p.get("kind") == "chat_saved"
        ):
            for pid in pids.intersection(x for x in p.get("pages") or [] if isinstance(x, str)):
                out[pid].append(p)
    return out
