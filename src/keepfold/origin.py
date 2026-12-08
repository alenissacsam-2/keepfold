"""R05: where a served line came from, as one of five tags: `you` (the user wrote or confirmed
it), `AI` (an AI app added or inferred it), `chat` (imported AI-chat text), `browse` (browsing
history) and `web` (a clipped web page).

The tag comes from stored provenance only: the page's kind, the change events (`ai_pages`), the
importer's `Source:` header line (written by `sources.run`, never by a tool call's input) and a
claim's tier (`claims.tiers`). Never from the text being served: `neutral` rewrites a tag
lookalike in note text, so a note that says "[you]" or "the user said" stays what it is.
A label changes no weight, rank or level; it is shown, nothing more."""
from __future__ import annotations

import re
import time

from keepfold import claims, foldcache
from keepfold.events import live

YOU, AI, CHAT, BROWSE, WEB = "you", "AI", "chat", "browse", "web"
TAGS = (YOU, AI, CHAT, BROWSE, WEB)
# tools whose change event on a page is an AI app's write (a user's own edit leaves no event);
# `me/` pages are judged per line by their claims' tier instead
AI_TOOLS = ("add", "patch", "propose", "journal")
# topics.page_source's rule, kept here because topics imports numpy and the hook must stay light
# (tests/test_origin.py checks the two agree)
_TIMELINE = re.compile(r"^Timeline: [^\r\n]*", re.M)
_CHAT_SRC = re.compile(r"Source: ([^·\r\n]+?)\s*(?:·|$)")
_WEB = re.compile(r"^Source: Web\s*(?:·|$)", re.M)
_LOOKALIKE = re.compile(r"\[\s*(you|ai|chat|browse|web)\s*\]", re.I)


def tag(origin: str) -> str:
    return f"[{origin}]"


def neutral(text: str) -> str:
    """`text` with each `[you]`-style lookalike as `(you)`: served tags are the only brackets."""
    return _LOOKALIKE.sub(lambda m: f"({m[1]})", text)


def ai_pages(events) -> set[str]:
    """Ids of pages whose latest `change` event is an AI app's write (AI_TOOLS), by events only
    (as `session.exposed_pages`); a later tool outside AI_TOOLS clears it. iter_events keeps a
    voided event, so `live` drops each one a `void` names first: a voided write clears the mark."""
    latest: dict[str, bool] = {}
    for e in live(events):
        pl = e.get("payload") if e.get("kind") == "change" else None
        c = pl.get("change") if isinstance(pl, dict) else None
        # a journal line names its day in `page` (R70), every other write its page in `id`
        pid = c.get("page") if isinstance(c, dict) and c.get("tool") == "journal" else (
            c.get("id") if isinstance(c, dict) else None)
        if isinstance(pid, str):
            latest[pid] = c.get("tool") in AI_TOOLS and c.get("kind") != "me"
    return {i for i, ai in latest.items() if ai}


# R72: the kind-keyed memo. `ai_pages` reads change events and the voids that name them, nothing
# else (no page, no day), so the key is the log's change and void digests alone.
AI_SPEC = foldcache.Spec("origin.ai_pages", ("keepfold.origin",), frozenset({"change", "void"}),
                         "none", False)
foldcache.memo(AI_SPEC, lambda evs, ctx: frozenset(ai_pages(evs)))


def cached_ai_pages(view, ctx=None) -> frozenset[str]:
    """`ai_pages(events)` over `view`, one shared result; `ctx` is unused (may be None)."""
    return foldcache.get(view, AI_SPEC, ctx)


_MEMO: dict = {}
KIND_TAG = {"browse": BROWSE, "chat": CHAT}  # an ask passage that carries no tag of its own


def ai_for(vault) -> frozenset[str]:
    """`ai_pages` of `vault`'s event log, for a caller that tags many pages in one pass (ask,
    chat facts). Kept for a second, so a pass pays one fold. shortcut: a write in the same
    second is tagged on the next call; EventLog's own view cache makes the fold itself cheap."""
    from keepfold.events import EventLog

    now = time.monotonic()
    hit = _MEMO.get(vault.root)
    if hit is None or now - hit[0] > 1.0:
        hit = _MEMO[vault.root] = (now, frozenset(ai_pages(EventLog(vault).iter_events())))
    return hit[1]


def page(n: dict, id: str = "", ai: frozenset[str] | set[str] = frozenset()) -> str:
    """The origin of an index note `n` (its `kind` and `body`): browsing pages are `browse`; a
    page an AI app wrote (`ai`: `ai_pages`) is `AI`; a resource under an import's header is
    `chat` (a Timeline line names the chat app) or `web` (a clip); everything else is `you`.
    A `me/` page is `you` here: its AI lines carry their own tag (`claim`)."""
    if n["kind"] == "browse":
        return BROWSE
    if id in ai:
        return AI
    if n["kind"] == "resource":
        head = n["body"][:600]
        if (t := _TIMELINE.search(n["body"])) and _CHAT_SRC.search(t[0]):
            return CHAT
        if _WEB.search(head):
            return WEB
    return YOU


def claim(row: dict) -> str:
    """A claim row's origin from its tier: `AI` for an agent or exposed line, or a yes the model
    relayed (`claims.late_relay`, not act-grade); else `you` (typed, legacy, confirmed)."""
    return AI if claims.late_relay(row) or row["tier"] in ("agent", "exposed") else YOU
