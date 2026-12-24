"""Sure band only: the night's `file` pass, embeddings first.

An unfiled, non-private chat page (`topics.chat_app`, the rule the brain's "Unsorted chats"
ring uses too) is filed when its chunk-0 vector sits at the model's floor or above to a hub's
member centroid (`topics.filing`: per embedding model): under the lowest common ancestor of
every hub within the model's margin of the best (`topics.attach`'s LCA back-off), never the
root. A coding-agent session (its `Source:` is a coding agent) goes under the Projects topic
when the vault has a hub titled Projects, or the hub a Projects card made; the pass never
creates one (a new hub needs a card). Each filing goes through `night.record.file`: a keyed
`filed` event holding `prev`, then topics.place's writes, then the ledger row.

Left out: the unsure band (UNSURE up to the floor, or an LCA at the root) and the chats below it
stay in the ring and become Review cards (night.cards), which change nothing until the owner
answers; a page the owner unfiled or undid, or a card set aside or left alone, is never filed
again (`left_alone`). Private pages are not in the index, and record refuses them. The gate
an embedder already in memory, or the PC idle for titles.IDLE_S and plugged in, when
the pass loads one itself as background work (`semantic.background`), never a download; else
the tick waits and says why (WAIT_IDLE, WAIT_MODEL). A tick files at most CAP chats, the ones
most needed first (work_order), and stops between batches at its deadline."""

from __future__ import annotations

import time
from collections import Counter
from datetime import UTC, datetime

from keepfold import topics, undo, work_order
from keepfold.catalog import Catalog
from keepfold.events import EventLog, local_day
from keepfold.index import Index
from keepfold.night import cards, record
from keepfold.night.ledger import Ledger
from keepfold.vault import Vault, VaultError

PASS = "file"
LABEL = "File into topics"  # the Status row
UNSURE = 0.71  # the unsure band runs from here to the model's floor
CAP = 200  # chats filed per tick
# A failed filing: record.settle keeps a VaultError from the write as its type name only, and a
# missing hub or page records "VaultError" as do the vault lock's timeout and _mutate's "keeps
# changing" (both code vault_locked). So it is tried again once its logged hubs all still
# exist, at most once a RETRY_S (the row's `at` is its last failure). A hub gone stays settled:
# record would redo that same logged item, failing, on every tick.
PASSING = ("VaultError",)
RETRY_S = 24 * 3600
WAIT_IDLE = "wait_idle"  # a waiting tick's reason: no model in memory, the PC busy or on battery
WAIT_MODEL = "wait_model"  # the search model is not downloaded
PROJECTS = "projects"  # the Projects topic: a hub with this title, any case
MIN_WORDS = 3  # words the owner said in a chat for it to be filed (a one-word chat stays unsure)


def band(a: topics.Attach) -> tuple[str, str | None]:
    """("sure", hub) when `attach` placed it (at its floor, the LCA within its margin, not the
    root); else ("unsure", None) from UNSURE up, ("below", None) under it."""
    if a.hub is not None:
        return "sure", a.hub
    return ("unsure" if a.score >= UNSURE else "below"), None


def thin(vault: Vault, page: str, kind: str) -> bool:
    """Did the owner say fewer than MIN_WORDS words in this chat page? A page that is no chat
    (a synthetic or imported note with no turns to split) is never thin."""
    from keepfold import safety_net as sn
    from keepfold.night import proposals
    from keepfold.textnorm import WORD_RE

    try:
        note = vault.read(kind, page)
    except VaultError:
        return False
    chat = sn.chat_of(note)
    if chat is None:
        return False
    turns = proposals.user_turns(note, chat)
    return bool(turns) and sum(len(WORD_RE.findall(t)) for t in turns) < MIN_WORDS


def left_alone(events, ledger: Ledger, hubs, now: float | None = None) -> set[str]:
    """Pages the night does not file now the latest live `filed` entry is by
    hand or an Undo, a filing of it was voided, or its ledger row is past todo (done: filed
    once, so an unfiled page now was unfiled by the owner), save a failed row `retry` allows;
    and chats a Review card set aside or left alone (night.cards.answers). `hubs`: the hub ids
    that exist now."""
    said = cards.answers(events)
    voided = {e.get("ref") for e in events if e.get("kind") == "void"}
    last: dict[str, object] = {}
    logged: dict[str, dict] = {}  # page -> its latest live filing item
    out: set[str] = said["left"] | said["aside"]
    for e in events:
        for it in undo.items(e):
            if e["payload"]["kind"] != "filed":
                continue
            if e.get("id") in voided:
                out.add(it["page"])
                continue
            last[it["page"]] = it.get("how")
            if it.get("how") not in ("hand", "undo"):
                logged[it["page"]] = it
    out |= {p for p, how in last.items() if how in ("hand", "undo")}
    now = time.time() if now is None else now
    return out | {
        r["item"]
        for r in ledger.items(PASS)
        if r["state"] != "todo" and not retry(r, logged.get(r["item"]), hubs, now)
    }


def retry(row: dict, item: dict | None, hubs, now: float) -> bool:
    """A failed row from a passing error: its logged hubs all exist and RETRY_S has gone by."""
    return (
        row["state"] == "failed"
        and row.get("why") in PASSING
        and all(h in hubs for h in (item or {}).get("hubs") or ())
        and now - (row.get("at") or 0) >= RETRY_S
    )


def projects_hub(t: topics.Tree, events=()) -> str | None:
    """The hub titled Projects, else the one a Projects card made (renamed, maybe)."""
    made = cards.answers(events)["projects"] if events else None
    return next(
        (h for h in sorted(t.parent) if str(t.title.get(h) or "").strip().casefold() == PROJECTS),
        made if made in t.parent else None,
    )


def _by_need(vault: Vault, idx, events, sure: list) -> list:
    """The sure band by need (work_order), page id breaking a tie: the CAP a tick takes goes to
    the chats most likely needed next."""
    need = work_order.load(vault, idx.catalog, events, local_day(datetime.now(UTC)))
    return need.order(sorted(sure, key=lambda s: s[0]), of=lambda s: s[0])


def file_chats(
    vault: Vault, embed, *, until: float | None = None, ledger: Ledger | None = None, now=None
) -> Counter:
    """One tick of the pass. `until`: a time.monotonic() deadline (None: no deadline, for
    tests). Counts record's done and changed items, and unsure, below, unread (no vector yet),
    coding (no Projects hub) and left (the backlog after this tick)."""
    from keepfold import semantic

    idx = Index(vault, Catalog.load(vault))
    t = topics.tree(idx)
    dim = len(semantic._embed(embed, ["topic"])[0])
    heads = None if until is None else max(0.0, until - time.monotonic())
    stack = semantic.vectors(idx, embed, dim, budget=0.0, heads=heads)
    cents, hv = topics.centroids(idx, t, stack), topics.heads(stack)
    floor, margin = topics.filing(embed)
    events = list(EventLog(vault).iter_events())
    projects = projects_hub(t, events)
    own = ledger is None
    ledger = ledger or Ledger(vault)
    out: Counter = Counter()
    try:
        skip = left_alone(events, ledger, t.parent)
        sure, coding, rest = [], [], []
        for p in topics.unfiled(idx, t):
            n = idx._notes[p]
            what = topics.chat_app(n["kind"], n["body"])
            if p in skip or what is None:
                continue
            if what == "coding":
                if projects is None:
                    out["coding"] += 1
                    coding.append(p)
                else:
                    sure.append((p, [projects]))
                continue
            if p not in hv:
                out["unread"] += 1
                continue
            a = topics.attach(hv[p], t, cents, margin=margin, floor=floor)
            what, hub = band(a)
            what, hub = ("unsure", None) if hub and thin(vault, p, n["kind"]) else (what, hub)
            if hub is None:
                out[what] += 1
                rest.append((p, a))
            else:
                sure.append((p, [hub]))
        todo = _by_need(vault, idx, events, sure)[:CAP]
        for i in range(0, len(todo), record.BATCH):
            if until is not None and time.monotonic() >= until:
                break
            out += record.file(
                vault, PASS, todo[i : i + record.BATCH], how="sure", ledger=ledger, now=now
            )
        out["left"] = (
            len(sure) - out["done"] - out["changed"] - out["failed"] + out["unsure"] + out["unread"]
        )
        # (b) cards for what the sure band left (night.cards); a write waits for the click
        cards.propose(
            vault,
            idx,
            t,
            cards.plan(idx, t, hv, cents, coding, rest, cards.last_round(events)),
            now=now,
        )
    finally:
        if own:
            ledger.close()
    return +out


def run(app, until: float, *, now: bool = False) -> Counter:
    """The registered pass (night.passes). With no embedder in memory it loads one as
    background work only while the PC is idle and plugged in; `now` (the owner's `keepfold
    night run`) loads it in the foreground at once. A waiting tick is {waiting, its reason}."""
    from keepfold import semantic
    from keepfold.browse import titles

    if (embed := semantic.loaded_embedder()) is not None:  # never a load
        return file_chats(Vault(app.root), embed, until=until)
    if now:
        embed = semantic.embedder_at(app.root)
        if embed is None:
            return Counter(waiting=1, **{WAIT_MODEL: 1})
        return file_chats(Vault(app.root), embed, until=until)
    if not (titles.idle() and titles.plugged_in()):
        return Counter(waiting=1, **{WAIT_IDLE: 1})
    with semantic.background():  # the capped copy, dropped when the tick ends
        if (embed := semantic.embedder_at(app.root)) is None:  # never a download
            return Counter(waiting=1, **{WAIT_MODEL: 1})
        return file_chats(Vault(app.root), embed, until=until)
