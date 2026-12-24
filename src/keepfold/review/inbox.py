"""The waiting lines of inbox.md (`## About me (unconfirmed)`) and which chats proposed each,
so the Review can order them and leave a single inference out after a while."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from typing import NamedTuple

from keepfold import claims
from keepfold.unconfirmed import _PROPOSED, UNCONFIRMED, UNCONFIRMED_DAYS
from keepfold.vault import page_file

from . import changes, claim_rows, limits

__all__ = (
    "_page_of",
    "_Proposal",
    "_unconfirmed_lines",
    "_parse_proposal",
    "_proposal_key",
    "pending",
    "_proposals",
    "sightings",
    "producer_of",
)


def _page_of(vault, section: str) -> str:
    """An old line with no `me/<page>` tag: the first page with its `## section`, a YYYY-MM
    section the portrait, else preferences."""
    if re.fullmatch(r"\d{4}-\d\d", section):
        return "portrait"
    want = f"## {section}".casefold()
    for page in limits.PAGES:
        p = page_file(vault.root, "me", page)
        if p.is_file() and want in (
            ln.strip().casefold() for ln in p.read_bytes().decode("utf-8").splitlines()
        ):
            return page
    return "preferences"


class _Proposal(NamedTuple):
    """One waiting line of inbox.md, taken apart."""

    section: str
    text: str
    since: str | None  # the day the proposal was stamped
    tagged_page: str | None  # the `me/<page>` tag, when the line has one


def _unconfirmed_lines(vault) -> Iterator[str]:
    """The `- ` lines under inbox.md's `## About me (unconfirmed)` heading."""
    p = vault.root / "inbox.md"
    on = False
    for ln in p.read_bytes().decode("utf-8").splitlines() if p.is_file() else []:
        if ln.startswith("#"):
            on = ln.strip() == UNCONFIRMED
        elif on and ln.startswith("- "):
            yield ln


def _parse_proposal(ln: str) -> _Proposal | None:
    """A waiting line as `<section>: <text>` with its stamp; None when it has no such shape."""
    m = _PROPOSED.search(ln)
    section, sep, text = _PROPOSED.sub("", ln)[2:].strip().partition(": ")
    section, text = section.strip(), text.strip()
    if not (sep and section and text):
        return None
    return _Proposal(section, text, m.group(1) if m else None, m and m.group(2))


def _proposal_key(page: str, section: str, text: str) -> str:
    return hashlib.sha256(
        f"{page}\n{claims.norm(section)}\n{claims.norm(text)}".encode()
    ).hexdigest()[:16]


def pending(vault, today: str) -> list[dict]:
    """The waiting lines as {key, page, section, text, since} with raw note text, one per
    (page, section, text) with its latest stamp. Left out as reflect.unconfirmed leaves them
    (stamped over UNCONFIRMED_DAYS ago), and lines with no `<section>: ` or for a private page."""
    cut = changes.days_before(today, UNCONFIRMED_DAYS)
    hidden, out = claim_rows._private(vault), {}
    for ln in _unconfirmed_lines(vault):
        got = _parse_proposal(ln)
        if got is None or (got.since and got.since < cut):
            continue
        page = got.tagged_page or _page_of(vault, got.section)
        if page not in limits.PAGES or page in hidden:
            continue
        key = _proposal_key(page, got.section, got.text)
        if key not in out or (got.since or "") > (out[key]["since"] or ""):
            out[key] = {
                "key": key,
                "page": page,
                "section": got.section,
                "text": got.text,
                "since": got.since,
            }
    return list(out.values())


def _proposals(events) -> dict:
    """{(page, text_hash): {sessions, producer}} of the unvoided `propose` changes that hold
    their line's hash; `producer` is the latest one's, `chats` when it names none."""
    out: dict = {}
    for e, c in changes.live_changes(list(events)):
        if c.get("tool") == "propose" and isinstance(c.get("hash"), str):
            x = out.setdefault((c.get("id"), c["hash"]), {"sessions": set()})
            x["sessions"].add(e.get("session"))
            x["producer"] = c.get("producer") if c.get("producer") in limits.PRODUCERS else "chats"
    return out


def sightings(events) -> dict:
    """{(page, text_hash): sessions}: the chats (one session each) that proposed the
    same line."""
    return {k: v["sessions"] for k, v in _proposals(events).items()}


def producer_of(proposals: dict, page: str, text: str) -> str:
    """RR-10: which producer proposed a waiting line (`_proposals`); an old line: `chats`."""
    return proposals.get((page, changes.text_hash(text)), {}).get("producer", "chats")
