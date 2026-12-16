"""Finding what to forget: a page id, `<folder>/<id>`, `people/<slug>` or a claim id to the page
or claim rows it names, plus the chats a page was made from and the hashes an import must not
bring back. Raises VaultError (`unknown_id`) before anything is removed."""

from __future__ import annotations

import re
from pathlib import Path

from keepfold import seams, tombstone
from keepfold.vault import ID_RE, Vault, VaultError, invalid

__all__ = (
    "NOT_PAGES",
    "CLAIM_RE",
    "check",
    "_page",
    "_claim_rows",
    "_page_hashes",
    "_chat_ledgers",
)


NOT_PAGES = {
    "concept": "its entry lives in catalog.yaml; edit or remove it there",
    "area": "its entry lives in catalog.yaml; edit or remove it there",
    "domain": "its entry lives in catalog.yaml; edit or remove it there",
    "me": "forget one line with its id, me/<page>^c-xxxxx",
    "browse": "use `keepfold browse forget --site <domain>`",
}
CLAIM_RE = re.compile(r"^(?:me/(?P<page>[a-z-]+))?\s*#?\^?(?P<id>c-[a-z2-7]{5})$")


def check(vault: Vault, id: str) -> str:
    """What `forget(vault, id)` would forget, in words; VaultError when it cannot."""
    seams.check(vault.root, "read")
    if m := CLAIM_RE.match(id.strip()):
        rows = _claim_rows(vault, m["page"], m["id"])
        return f'the line "{rows[0]["text"]}" on me/{rows[0]["page"]}'
    kind, path = _page(vault, id)
    return f"{kind} page {path.relative_to(vault.root).as_posix()}"


def _page(vault: Vault, id: str) -> tuple[str, Path]:
    """(kind, path) of page `id`: a bare id, `<folder>/<id>` or `people/<slug>`."""
    ref = id.strip().removesuffix(".md")
    folder, _, stem = ref.rpartition("/")
    if ID_RE.fullmatch(stem):
        for kind in vault.KIND_DIRS:
            for d in vault.dirs(kind):
                if folder in ("", d) and (p := vault.root / d / f"{stem}.md").is_file():
                    if kind in NOT_PAGES:
                        raise invalid(f"{ref} is a {kind} page: {NOT_PAGES[kind]}.")
                    return kind, p
    raise VaultError(
        "unknown_id",
        f"No page '{ref}'; use its id (as keepfold_find shows it), "
        "people/<slug> or me/<page>^c-xxxxx.",
    )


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


def _page_hashes(note, chats_: list[dict]) -> set[str]:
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
