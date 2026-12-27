"""Memory receipts, a fold over the event log.

Every write event joins one receipt: an about-me line, a page or an edit an AI app, a //tag
or the app saved, a chat an import saved, a Night shift entry, and every logged answer or note.
A receipt is one client's writes within a minute (`WINDOW`) of the receipt's first. Nothing is
stored: receipts are read from the events since a time, and Undo (`undo.undo_receipt`) only
appends, so an undone receipt reads as undone. Session bookkeeping (open, close, a `keyed`
dedupe mark, the vault's format stamp), a night proposal (a Review card: nothing changes until
the owner clicks) and Undo's own entries are on no receipt.

Shown text follows Tonight (`tonight._shown`): a line or page on a private page, a hidden
subject or a private browse page is counted, never named; a guess reads "(ask)". A night
receipt goes to the feed only; a receipt holding a change also gets the app's toast, whose Undo
lasts `UNDO_FOR`."""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta, tzinfo

from keepfold import undo
from keepfold.events import KINDS, EventLog, local_day, parse_ts
from keepfold.render import plain
from keepfold.titles import display_title
from keepfold.vault import Vault, VaultError

WINDOW = timedelta(minutes=1)
UNDO_FOR = 3600  # seconds: the toast's Undo; the feed's has no limit
LINES_MAX = 5  # shown lines per receipt; the counts hold the rest
NOTES = ("added", "patched")  # a change event that wrote (`keyed`, `format`: bookkeeping)
READS = ("access",)  # log kinds that record a read (keepfold_as_me's audit), never a write
PROPOSED = (  # no page written: night proposals, team queue, the night's typed-link history,
    "proposed",
    "queued",
    "queue_done",
    "edges",
    "contradiction",
    "derived_from",
    "derived_flag",
)  # disagreement flags, derivation links (ids only)


def _payload(e: dict) -> dict:
    p = e.get("payload")
    return p if isinstance(p, dict) else {}


def writes(e: dict) -> bool:
    """An event a receipt covers."""
    kind = e.get("kind")
    if kind not in KINDS or kind in undo.BOOK or undo.own(e):
        return False
    p = _payload(e)
    if kind == "change":
        return p.get("note") in NOTES and isinstance(p.get("change"), dict)
    return not (kind == "log" and p.get("kind") in READS + PROPOSED)


def client(e: dict, apps: dict) -> str:
    """Who saved it: the AI app (tonight.clients), the Night shift, the chat app an import
    read, else Keepfold's own (the CLI, the app, a //tag the prime hook saved)."""
    from keepfold import tonight

    if undo._night(e):
        return tonight.NIGHT
    p = _payload(e)
    if e.get("session") not in apps and p.get("kind") == "chat_saved":
        from keepfold.chat_import import LABELS

        return LABELS.get(p.get("source")) or plain(str(p.get("source")), 40)
    return tonight._source(e, apps)


def _rel(vault, path) -> str:
    return path.relative_to(vault.root).as_posix()


def pages(vault, e: dict) -> list[str]:
    """The vault files (relative) an event's write names: a change's page (inbox.md for an
    inbox line or a proposal, the hubs of a set_topics), a saved chat's pages, a night item's
    page and hubs."""
    out = [*_change_pages(vault, e), *_chat_pages(vault, e), *_undo_pages(vault, e)]
    return list(dict.fromkeys(out))


def _note_paths(vault: Vault, kind: str, nid: str) -> list[str]:
    """The path of a note of `kind` as a list of one; empty when the vault refuses the id."""
    with contextlib.suppress(VaultError, ValueError):
        return [_rel(vault, vault.path_for(kind, nid))]
    return []


def _record_paths(vault: Vault, nid: str) -> list[str]:
    """The page of a record as a list of one; empty when the vault refuses the id."""
    from keepfold.night import record

    with contextlib.suppress(VaultError, ValueError):
        return [_rel(vault, record.page_path(vault, nid))]
    return []


def _change_pages(vault: Vault, e: dict) -> list[str]:
    """A change's pages: inbox.md for an inbox line or proposal, its note, a set_topics' hubs."""
    c = _payload(e).get("change") if e.get("kind") == "change" else None
    if not isinstance(c, dict):
        return []
    out: list[str] = []
    if c.get("tool") == "propose" or c.get("note_type") == "fleeting":
        out.append("inbox.md")
    if isinstance(c.get("kind"), str) and isinstance(c.get("id"), str):
        out += _note_paths(vault, c["kind"], c["id"])
    if c.get("op") == "set_topics" and isinstance(c.get("target"), str):
        out += _topic_paths(vault, c["target"])
    return out


def _topic_paths(vault: Vault, target: str) -> list[str]:
    """The hub pages a set_topics names: its comma-separated ids, blank ones skipped."""
    out: list[str] = []
    for h in target.split(","):
        if h.strip():
            out += _record_paths(vault, h.strip())
    return out


def _chat_pages(vault: Vault, e: dict) -> list[str]:
    """The pages of a chat an import saved, one per id it names."""
    p = _payload(e)
    if p.get("kind") != "chat_saved":
        return []
    out: list[str] = []
    for nid in p.get("pages") or ():
        if isinstance(nid, str):
            out += _record_paths(vault, nid)
    return out


def _undo_pages(vault: Vault, e: dict) -> list[str]:
    """The pages an undoable write or a night item names: its page, hubs and previous hubs."""
    out: list[str] = []
    for it in undo.items(e):
        out += _record_paths(vault, it["page"])
        for h in (*(it.get("hubs") or ()), *(it.get("prev") or ())):
            if isinstance(h, str):
                out += _record_paths(vault, h)
    return out


def _chat_title(vault, p: dict) -> str | None:
    """The title of a chat an import saved, cleaned for display (`titles.display_title`); None
    for a private page (counted, never named) or one without a title."""
    from keepfold import topics
    from keepfold.vault import is_private

    pid = next((x for x in p.get("pages") or () if isinstance(x, str)), None)
    title = p.get("title")
    if not pid or not isinstance(title, str) or not title.strip() or p.get("category"):
        return None
    try:
        if is_private(vault.read(topics.page_kind(vault, pid), pid)):
            return None
    except VaultError, ValueError:
        return None
    return display_title(title) or None


def _what(parts: dict) -> str:
    """ "2 lines to your profile", "1 page", "3 records", joined."""

    def n(k, one, many=None):
        return f"{parts[k]} {one if parts[k] == 1 else many or one + 's'}"

    out = []
    if parts["lines"]:
        where = parts["where"]
        out.append(
            n("lines", "line")
            + (f" to your {where[0].replace('-', ' ')}" if len(where) == 1 else " about you")
        )
    if parts["chats"]:
        out.append(n("chats", "chat"))
    if parts["pages"]:
        out.append(n("pages", "page"))
    if parts["records"]:
        out.append(n("records", "record"))
    return " and ".join(out) if len(out) < 3 else ", ".join(out[:-1]) + " and " + out[-1]


def _groups(mine: list[dict], apps: dict) -> list[dict]:
    """The write events in time order as receipts: one client's writes within WINDOW of the
    receipt's first, each {at, client, evs}."""
    groups: list[dict] = []
    open_: dict[str, dict] = {}  # client -> its receipt still taking writes
    for e in sorted(mine, key=lambda x: (x["ts"], x["id"])):
        who, at = client(e, apps), parse_ts(e["ts"])
        g = open_.get(who)
        if g is None or at - g["at"] >= WINDOW:
            g = open_[who] = {"at": at, "client": who, "evs": []}
            groups.append(g)
        g["evs"].append(e)
    return groups


def _tally(vault, evs: list[dict], shown_with: tuple) -> tuple[dict, list[str]]:
    """(counts, shown lines) of one receipt's events; `shown_with` is `tonight._shown`'s
    (hidden subjects, private me pages, claim lines)."""
    from keepfold import tonight

    hide, me_private, lines = shown_with
    parts = {"lines": 0, "where": [], "chats": 0, "pages": 0, "records": 0}
    shown: list[str] = []
    for e in evs:
        p, c = _payload(e), undo._change(e)
        if undo._claimed(e) or undo._retire(e):
            parts["lines"] += len(undo._claims(c))
            if c.get("id") not in parts["where"]:
                parts["where"].append(c.get("id"))
        elif p.get("kind") == "chat_saved":
            parts["chats"] += 1
            if title := _chat_title(vault, p):
                shown.append(title)
        elif undo._added(e):
            parts["pages"] += 1
        elif not c:
            parts["records"] += 1
        s = (
            tonight._shown(vault, c, hide, me_private, lines)
            if c and c.get("tool") != "propose"
            else None
        )
        if s is not None:
            text = s[0] + (" (ask)" if undo._guess(e) and not s[0].endswith("(ask)") else "")
            if c.get("op") == "retire":
                text = "Retired: " + text
            shown.append(text)
    return parts, shown


def fold(vault, since: datetime, events=None, tz: tzinfo | None = None) -> list[dict]:
    """The receipts of the writes at or after `since`, newest first: {id (its first event's),
    client, time (HH:MM), ts, day, night, imported, toast, text, parts, lines, events, pages,
    undone}. Shown text only; ids of events and vault-relative paths."""
    from keepfold import claims, planner, tonight
    from keepfold.catalog import Catalog
    from keepfold.review import _private

    events = list(EventLog(vault).iter_events() if events is None else events)
    since = since.astimezone(UTC)
    # ts is fixed-width UTC, so strings sort as times (no parse of every event)
    at = since + timedelta(seconds=1) if since.microsecond else since
    at = at.strftime("%Y-%m-%dT%H:%M:%SZ")
    mine = [e for e in events if e["ts"] >= at and writes(e)]
    if not mine:
        return []
    apps = tonight.clients(events)
    f = undo.Fold(vault, events)
    hide = planner.hidden(vault, Catalog.load(vault))
    me_private = _private(vault)
    lines = {(r["page"], r["id"]): r["text"] for r in claims.rows(vault)}
    out = []
    for g in reversed(_groups(mine, apps)):
        evs = g["evs"]
        parts, shown = _tally(vault, evs, (hide, me_private, lines))
        if not any(v for k, v in parts.items() if k != "where"):
            parts["records"] = len(evs)  # edits of existing pages, say: one record each
        night = g["client"] == tonight.NIGHT
        # the app's own imports (a chat import, the safety net): the app words these as imported
        imported = not night and all(
            e.get("session") == "import" or e.get("source") in ("imported", "safety_net")
            for e in evs
        )
        out.append(
            {
                "id": evs[0]["id"],
                "client": g["client"],
                "ts": evs[0]["ts"],
                "time": g["at"].astimezone(tz).strftime("%H:%M"),
                "day": local_day(g["at"], tz),
                "night": night,
                "imported": imported,
                "toast": not night and any(e.get("kind") == "change" for e in evs),
                "text": f"{g['client']} saved {_what(parts)}.",
                "parts": parts,  # the app words the line itself, in the learner's language
                "lines": list(dict.fromkeys(shown))[:LINES_MAX],
                "events": [e["id"] for e in evs],
                "pages": list(dict.fromkeys(x for e in evs for x in pages(vault, e))),
                "undone": not any(f.in_effect(e) for e in evs),
            }
        )
    return out


def find(vault, ids: list[str], events=None) -> list[str]:
    """The ids of `ids` that are write events in the log (an Undo never takes anything else)."""
    events = list(EventLog(vault).iter_events() if events is None else events)
    want = set(ids)
    return [e["id"] for e in events if e.get("id") in want and writes(e)]


def first_asks(vault, since: str) -> list[dict]:
    """The AI apps whose first `keepfold_prime` in the X-ray ring came at or after `since` (a
    stamp): [{client (display name), ts, lines (ids served)}], oldest first. The app toasts each
    once ("Claude just asked Keepfold, got 3 lines"), so a person sees a new link work.
    shortcut: the ring holds the last 500 calls, so an app whose first call it has since dropped
    may read as new; a stored first-seen list if that ever shows."""
    from keepfold import tonight, xray

    first: dict[str, dict] = {}
    for r in xray.rows(vault):
        c = r.get("client")
        if (
            r.get("tool") == "keepfold_prime"
            and isinstance(c, str)
            and c not in tonight.OWN_CLIENTS
        ):
            first.setdefault(c, r)
    out = [
        {
            "client": plain(xray.CLIENTS.get(c, c), 60),
            "ts": r["ts"],
            "lines": len(xray.block_ids(r.get("served"))),
        }
        for c, r in first.items()
        if isinstance(r.get("ts"), str) and r["ts"] >= since
    ]
    return sorted(out, key=lambda x: x["ts"])
