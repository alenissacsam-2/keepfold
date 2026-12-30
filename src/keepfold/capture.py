"""Quick capture: one typed line saved as the owner's own words, shared by the desktop app's
hotkey box and the terminal shell's `/add`.

//pref, //fact and //forget lines take the chat's own tag path (tags.find, tags.apply); a line
that is only an http(s) URL becomes a resource titled with its host and path (no fetch), unless
a resource in the index has that URL already; anything else is a journal line. Nothing here
fetches a page or writes a vault file itself: every write is a core tool call."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from keepfold import chats, dates, tags
from keepfold.events import local_day
from keepfold.i18n import t

CAPTURE_MAX = 1000  # quick capture: a line's characters
URL_ONLY = re.compile(r"https?://\S+", re.IGNORECASE)  # a quick-capture line that is one link
SUMMARY = "Quick capture in the Keepfold app"

# `with_core(fn, summary)`: fn(core) on an `app_clicks` tools.keepfold.Keepfold in a session that is
# closed at once (committed, `keepfold undo` takes it back), under the caller's own lock
Run = Callable[[Callable[[Any], Any], str], Any]


def _capturable(text: str) -> str:
    """`text` without its <private> parts; a ValueError when nothing is left to save."""
    clean = chats.drop_private(text).strip()
    if not clean.replace(chats.PRIVATE, "").strip():
        raise ValueError("Nothing to save: a <private> part is never saved.")
    return clean


def capture(text: object, with_core: Run) -> dict:
    """Save `text` via `with_core`. {kind: tag|link|journal, said}: `said` is the hint line's text.
    A refusal (empty or too long, a secret, an unsafe line, //off) is a ValueError with the
    core's own message, and nothing is written."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Type something first.")
    if len(text) > CAPTURE_MAX:
        raise ValueError(f"Keep it to {CAPTURE_MAX:,} characters.")
    clean = _capturable(text)
    if (found := tags.find(text)) == [("off", "")]:  # a chat's switch, not a capture
        raise ValueError("Nothing saved: //off only works in a chat.")
    if found:
        return _tags(with_core, found, tags.pasted_forgets(text))
    parts = urlsplit(clean) if URL_ONLY.fullmatch(clean) else None
    if parts is not None and parts.hostname:
        return _link(with_core, clean, parts)
    return _journal(with_core, clean)


def _tags(with_core: Run, found: list, held: frozenset) -> dict:
    def tag(core) -> tuple[list[str], list[str]]:
        refused: list[str] = []
        day = local_day(core._now())
        items = [(t, x, day) for t, x in found]
        return tags.apply(core, items, refused=refused, held=held), refused

    lines, refused = with_core(tag, SUMMARY)
    if refused:
        raise ValueError("; ".join(lines + refused))
    return {"kind": "tag", "said": "; ".join(lines) or t("Already saved today.")}


def _link(with_core: Run, clean: str, parts) -> dict:
    want = clean.removesuffix("/")
    title = (parts.hostname + parts.path.removesuffix("/"))[:200]

    def link(core) -> dict:
        core.index.refresh()
        for n in core.index._notes.values():  # the index's parsed frontmatter
            u = n["fields"].get("url")
            if (
                n["kind"] == "resource"
                and isinstance(u, str)
                and u.strip().removesuffix("/") == want
            ):
                return {"already": n["title"]}
        return core._call(
            "keepfold_add",
            core.keepfold_add,
            {"kind": "resource", "title": title, "force": True, "fields": {"url": clean}},
        )

    out = with_core(link, SUMMARY)
    if "error" in out:
        raise ValueError(out.get("message") or out["error"])
    if "already" in out:
        return {"kind": "link", "said": t("Already saved: {title}", title=out["already"])}
    return {"kind": "link", "said": t("Link saved")}


def _journal(with_core: Run, clean: str) -> dict:
    def journal(core) -> dict:
        now = core._now()
        # typed just now, so its relative dates get today's day; _log_journal pins
        # nothing itself under app_clicks (tools.framing._pin_day), so this is the one pin
        line = dates.pin(clean, date.fromisoformat(local_day(now)))
        out = core._call(
            "keepfold_log", core.keepfold_log, {"kind": "journal", "payload": {"text": line}}
        )
        return {**out, "hhmm": f"{now.astimezone():%H:%M}"}

    out = with_core(journal, SUMMARY)
    if "error" in out:
        raise ValueError(out.get("message") or out["error"])
    return {"kind": "journal", "said": t("Added to today's journal {hhmm}", hhmm=out["hhmm"])}
