"""The waiting lines of inbox.md (`## About me (unconfirmed)`) and which chats proposed each,
so the Review can order them and leave a single inference out after a while."""

from __future__ import annotations

import datetime as dt
import hashlib
import re

from keepfold import claims
from keepfold.reflect import _PROPOSED, UNCONFIRMED, UNCONFIRMED_DAYS

from . import changes, claim_rows, limits

__all__ = (
    "_page_of",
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
        p = vault.root / "me" / f"{page}.md"
        if p.is_file() and want in (
            ln.strip().casefold() for ln in p.read_bytes().decode("utf-8").splitlines()
        ):
            return page
    return "preferences"


def pending(vault, today: str) -> list[dict]:
    """The waiting lines as {key, page, section, text, since} with raw note text, one per
    (page, section, text) with its latest stamp. Left out as reflect.unconfirmed leaves them
    (stamped over UNCONFIRMED_DAYS ago), and lines with no `<section>: ` or for a private page."""
    p = vault.root / "inbox.md"
    cut = (dt.date.fromisoformat(today) - dt.timedelta(days=UNCONFIRMED_DAYS)).isoformat()
    hidden, out, on = claim_rows._private(vault), {}, False
    for ln in p.read_bytes().decode("utf-8").splitlines() if p.is_file() else []:
        if ln.startswith("#"):
            on = ln.strip() == UNCONFIRMED
            continue
        if not on or not ln.startswith("- "):
            continue
        m = _PROPOSED.search(ln)
        section, sep, text = _PROPOSED.sub("", ln)[2:].strip().partition(": ")
        section, text, since = section.strip(), text.strip(), m.group(1) if m else None
        if not (sep and section and text) or (since and since < cut):
            continue
        page = (m and m.group(2)) or _page_of(vault, section)
        if page not in limits.PAGES or page in hidden:
            continue
        key = hashlib.sha256(
            f"{page}\n{claims.norm(section)}\n{claims.norm(text)}".encode()
        ).hexdigest()[:16]
        if key not in out or (since or "") > (out[key]["since"] or ""):
            out[key] = {"key": key, "page": page, "section": section, "text": text, "since": since}
    return list(out.values())


def _proposals(events) -> dict:
    """{(page, text_hash): {sessions, producer}} of the unvoided `propose` changes that hold
    their line's hash; `producer` (RR-10) is the latest one's, `chats` when it names none."""
    events = list(events)
    voided, out = changes._voided(events), {}
    for e in events:
        c = changes._payload(e).get("change") if e.get("kind") == "change" else None
        if (
            isinstance(c, dict)
            and c.get("tool") == "propose"
            and isinstance(c.get("hash"), str)
            and e.get("id") not in voided
        ):
            x = out.setdefault((c.get("id"), c["hash"]), {"sessions": set()})
            x["sessions"].add(e.get("session"))
            x["producer"] = c.get("producer") if c.get("producer") in limits.PRODUCERS else "chats"
    return out


def sightings(events) -> dict:
    """R3-4: {(page, text_hash): sessions}: the chats (one session each) that proposed the
    same line."""
    return {k: v["sessions"] for k, v in _proposals(events).items()}


def producer_of(proposals: dict, page: str, text: str) -> str:
    """RR-10: which producer proposed a waiting line (`_proposals`); an old line: `chats`."""
    return proposals.get((page, changes.text_hash(text)), {}).get("producer", "chats")
