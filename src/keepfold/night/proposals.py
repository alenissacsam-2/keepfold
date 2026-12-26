"""The night's proposals, the changes that wait for the
owner's click. Today these are TIER0's decision and project phrases (fact_harvest.tier0's
`proposals`) from chats the extract pass reads (night.extract), producer PRODUCER.

`make` logs one `proposed` event (night.record.propose: source `night`, keyed by its pid) with
the fields of a proposal plus `producer` and `date` (the chat's day). Its `pid` is sha1(type, sorted
sources, the normalised title)[:16], so a proposal is logged once and a dismissed one never
comes back. A code check gates it first: each quote occurs verbatim (whitespace and case
aside) in a user turn of every source, and no source is private; a title with an unsafe
phrase, a command or a secret is never proposed.

`pending` is what waits: live proposals made in the last OPEN_DAYS with no live decide or
dismiss click on their pid and their quotes still in their sources. `answer` is the owner's
click (POST /api/review/night): Create writes the page as keepfold_add does (a decision
accepted, dated the chat's day; a project active; both linked to their chats), every change
stamped with the pid (so "Undo last night" never takes it, undo._approved), then a `decide`
change; Not now a `dismiss` change. Both clicks have the shape of a commit-decision click
(more_sources: `tool` decide|dismiss, `confirm: clicked`) on id `night` with
`hash: <pid>` and the producer, so review.ledger and night.extract.caps count them.

A commitment (night.commitments: a deadline or a promise in the owner's own words) proposes through
`make_commitment` under its own producer COMMITMENT_PRODUCER, its pid a fingerprint of the
commitment alone (the same one said in two chats is one card, and a dismissed one never
returns): Create adds a loop with its `due` and, for "remind me at ...", its `remind_at`.

A syllabus (keepfold.syllabus) proposes through `make_syllabus` under its own producer
SYLLABUS_PRODUCER (its rejects never pause the night's, and its many cards never fill the
night's caps): a `syllabus_topic` (Create adds a concept under the course's domain and a
"Topics" area, made when missing) or a `syllabus_assessment` (Create adds a pending assessment
with the date only when the file's date was unambiguous). The quote is checked against the saved
syllabus page, a resource whose id starts `syllabus-`, never against a chat.

A concept name (safety_net.Linker.hold) proposes through `make_concept` under CONCEPT_PRODUCER: a
name an AI app or a chat only mentioned (no taught or graded event, no word of the learner's)
that no concept matches and no embedder could judge. It has no quote; its `why` says where it
came from and its sources are the chats. Create adds the concept as a taught log would; Not now
keeps it out for good, its key stays like any card's."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from keepfold import claims, harvest, loops, render, topics
from keepfold import safety_net as sn
from keepfold.events import EventLog, local_day
from keepfold.fact_harvest import QUOTE_CHARS, _norm
from keepfold.night import record
from keepfold.vault import Vault, VaultError, is_private, secret_pattern

PASS = "propose"  # its ledger rows and event keys, apart from extract's: neither's ext bump
EXT = "p0.1"  # re-offers the other's work
PRODUCER = "night_pages"  # review.PRODUCERS
TYPES = ("decision", "project")
SYLLABUS = ("syllabus_topic", "syllabus_assessment")
SYLLABUS_PRODUCER = "syllabus"  # review.PRODUCERS
COMMITMENT = ("commitment",)
COMMITMENT_PRODUCER = "commitments"  # review.PRODUCERS
TIDY = ("merge_notes", "hub_pages", "move_plan")  # night.consolidate, hubs, plans
TIDY_PRODUCER = "night_tidy"  # review.PRODUCERS
CONCEPT = ("concept_name",)  # a name an AI app or a chat only mentioned (safety_net.Linker.hold)
CONCEPT_PRODUCER = "concept_names"  # review.PRODUCERS
TITLE_CHARS = 120
OPEN_DAYS = 30  # a card unanswered this long leaves the view; its key stays
MIN_QUOTE = 8


def _not_a_project(type_: str, title) -> bool:
    """3 Dec: a sprint, study plan, test or interview is a track or an assessment, never a
    project (fact_harvest._proposal skips them; this also drops one logged before that)."""
    t = str(title or "")
    return type_ == "project" and bool(loops.PLAN_TITLE.search(t) or loops.exam_title(t))


def pid(type_: str, sources, after: str) -> str:
    return hashlib.sha1("\n".join([type_, *sorted(sources), _norm(after)]).encode()).hexdigest()[
        :16
    ]


def user_turns(note, chat) -> list[str]:
    """The owner's own turns of chat page `note` (`chat`: safety_net.chat_of's): what
    harvest.user_turns splits; on a page it cannot split (a coding summary's "In my words", an
    odd export) the `**Me:**` lines, but only when no assistant speaker line (`**<app>:**`) is
    on the page, so an AI's words are never taken for the owner's."""
    turns = harvest.user_turns(note.body)
    if turns is not None:
        return turns
    app = topics.page_source(note.body)
    return [] if app and f"**{app}:**" in note.body else chat.turns


def verbatim(
    vault: Vault, quote: str, sources, syllabus: bool = False, cache: dict | None = None
) -> bool:
    """Is `quote` in a user turn of every source, each a readable chat page that is not
    private? `syllabus`: in the text of every source, each a saved syllabus page (`cache`:
    each one's normalised text, for a caller that checks many quotes)."""
    q = _norm(quote)
    if len(q) < (3 if syllabus else MIN_QUOTE) or not sources:
        return False
    for s in sources:
        try:
            note = vault.read("resource", s)
        except VaultError:
            return False
        if syllabus:
            if not s.startswith("syllabus-") or is_private(note):
                return False
            cache = {} if cache is None else cache
            if s not in cache:
                cache[s] = _norm(note.body)
            if q not in cache[s]:
                return False
            continue
        if is_private(note) or (chat := sn.chat_of(note)) is None:
            return False
        if not any(q in _norm(t) for t in user_turns(note, chat)):
            return False
    return True


def make(
    vault: Vault,
    type_: str,
    quote: str,
    sources,
    why: str,
    date: str | None = None,
    now: datetime | None = None,
) -> dict | None:
    """Log one proposal (the module docstring): the new `proposed` event, or None when it fails
    the checks or its pid was logged before."""
    title = render.plain(quote, TITLE_CHARS).strip(" .!,;:")
    title = title[:1].upper() + title[1:]
    sources = sorted(set(sources))
    if (
        type_ not in TYPES
        or not title
        or claims.unsafe(title)
        or claims.command(title)
        or secret_pattern(title)
        or _not_a_project(type_, title)
        or not verbatim(vault, quote, sources)
    ):
        return None
    p = pid(type_, sources, title)
    if EventLog(vault).has_key(record.event_key(PASS, [p])):
        return None
    return record.propose(
        vault,
        PASS,
        {
            "pid": p,
            "type": type_,
            "title": title,
            "before": None,
            "after": title,
            "sources": sources,
            "why": why,
            "quotes": [quote[:QUOTE_CHARS]],
            "ext": EXT,
            "producer": PRODUCER,
            **({"date": date} if date else {}),
        },
        now,
    )


def make_syllabus(
    vault: Vault,
    type_: str,
    title: str,
    quote: str,
    source: str,
    *,
    course: str | None = None,
    item=None,
    now: datetime | None = None,
) -> dict | None:
    """Log one syllabus proposal (module docstring): `title` and `course` come from
    syllabus.extract (already plain text), `item` is its `Item` for an assessment, `quote` its
    line in the saved page `source`. The new `proposed` event, or None when it fails the checks
    or was logged before (a rerun of the same file adds nothing; a dismissed one never
    returns). The raw date text is always kept; `date` only when it was unambiguous."""
    if (
        type_ == "syllabus_assessment"
        and course
        and not title.casefold().startswith(course.casefold())
    ):
        title = f"{course}: {title}"[:TITLE_CHARS]
    if (
        type_ not in SYLLABUS
        or not title
        or claims.unsafe(title)
        or claims.command(title)
        or secret_pattern(title)
        or not verbatim(vault, quote, [source], True)
    ):
        return None
    p = pid(type_, [source], f"{title} {item.raw if item else ''}")
    if EventLog(vault).has_key(record.event_key(PASS, [p])):
        return None
    extra: dict = {"course": course} if course and not item else {}
    if item:
        extra = {
            "akind": item.akind,
            "raw_date": item.raw,
            "assumed_year": item.assumed,
            "unclear": item.date is None,
            **({"date": item.date} if item.date else {}),
        }
    return record.propose(
        vault,
        PASS,
        {
            "pid": p,
            "type": type_,
            "title": title,
            "before": None,
            "after": title,
            "sources": [source],
            "why": "a dated line in your syllabus" if item else "a heading in your syllabus",
            "quotes": [quote[:QUOTE_CHARS]],
            "ext": EXT,
            "producer": SYLLABUS_PRODUCER,
            **extra,
        },
        now,
    )


def make_commitment(
    vault: Vault,
    quote: str,
    source: str,
    title: str,
    why: str,
    *,
    due: str | None = None,
    remind_at: str | None = None,
    now: datetime | None = None,
) -> dict | None:
    """Log one commitment proposal (module docstring): `quote` is the owner's sentence in the
    chat page `source` (checked verbatim, as for a decision), `title` the loop's, `due` a
    `YYYY-MM-DD` and `remind_at` a `YYYY-MM-DDTHH:MM`. The new `proposed` event, or None when
    it fails the checks or the same commitment was logged before."""
    title = render.plain(title, TITLE_CHARS).strip(" .!,;:")
    title = title[:1].upper() + title[1:]
    if (
        not title
        or claims.unsafe(title)
        or claims.command(title)
        or secret_pattern(title)
        or not verbatim(vault, quote, [source])
    ):
        return None
    p = pid("commitment", [], f"{title} {due or ''}")
    if EventLog(vault).has_key(record.event_key(PASS, [p])):
        return None
    when = ", ".join(x for x in (due and f"due {due}", remind_at and f"remind {remind_at}") if x)
    return record.propose(
        vault,
        PASS,
        {
            "pid": p,
            "type": "commitment",
            "title": title,
            "before": None,
            "after": f"{title} ({when})" if when else title,
            "sources": [source],
            "why": why,
            "quotes": [quote[:QUOTE_CHARS]],
            "ext": EXT,
            "producer": COMMITMENT_PRODUCER,
            **({"due": due} if due else {}),
            **({"remind_at": remind_at} if remind_at else {}),
        },
        now,
    )


def make_concept(
    vault: Vault, name: str, why: str, sources=(), now: datetime | None = None
) -> dict | None:
    """Log one concept-name proposal (module docstring): `name` is already cleaned
    (safety_net.clean_name), `why` says where it was mentioned, `sources` the chat pages when it
    came from chats. The new `proposed` event, or None when the name is unsafe or was logged
    before (a dismissed one never returns). No quote: a mention has no sentence to check."""
    name = render.plain(name, TITLE_CHARS).strip()
    if not name or claims.unsafe(name) or claims.command(name) or secret_pattern(name):
        return None
    p = pid("concept_name", [], name)
    if EventLog(vault).has_key(record.event_key(PASS, [p])):
        return None
    return record.propose(
        vault,
        PASS,
        {
            "pid": p,
            "type": "concept_name",
            "title": name,
            "before": None,
            "after": name,
            "sources": sorted(set(sources)),
            "why": why,
            "quotes": [],
            "ext": EXT,
            "producer": CONCEPT_PRODUCER,
        },
        now,
    )


def cited(vault: Vault, quote: str, sources) -> bool:
    """Is `quote` in the title or text of one of the pages `sources` (a note, a track or a
    concept, not private)? A tidy-up cites the pages it names, never a chat."""
    q = _norm(quote)
    if len(q) < 3 or not sources:
        return False
    for s in sources:
        for kind in ("note", "track", "concept", "project"):
            try:
                note = vault.read(kind, s)
            except VaultError:
                continue
            if not is_private(note) and q in _norm(f"{note.fields.get('title') or ''} {note.body}"):
                return True
    return False


def make_tidy(
    vault: Vault,
    type_: str,
    key: list[str],
    *,
    sources: list[str],
    quotes: list[str],
    before: str,
    after: str,
    why: str,
    extra: dict,
    now: datetime | None = None,
) -> dict | None:
    """Log one tidy-up card (night.consolidate, night.hubs): `quotes` each occur in a page of
    `sources` (`cited`), `before` and `after` are what the card shows as a diff, `extra` what
    Create needs. The new `proposed` event, or None when a check fails or its pid (type and
    `key`) was logged before; a dismissed one never returns."""
    if (
        type_ not in TIDY
        or not quotes
        or not all(cited(vault, q, sources) for q in quotes)
        or any(claims.unsafe(t) or claims.command(t) or secret_pattern(t) for t in (before, after))
    ):
        return None
    p = pid(type_, key, "")
    if EventLog(vault).has_key(record.event_key(PASS, [p])):
        return None
    return record.propose(
        vault,
        PASS,
        {
            "pid": p,
            "type": type_,
            "title": type_,
            "before": before,
            "after": after,
            "sources": sources,
            "why": why,
            "quotes": [q[:QUOTE_CHARS] for q in quotes],
            "ext": EXT,
            "producer": TIDY_PRODUCER,
            **extra,
        },
        now,
    )


def _quote_holds(vault: Vault, p: dict, quote: str, cache: dict) -> bool:
    """`quote` of proposal `p` is still in its sources (a tidy-up's pages, else a chat or a
    syllabus)."""
    if p["type"] in TIDY:
        return cited(vault, quote, p.get("sources") or ())
    return verbatim(vault, quote, p.get("sources") or (), p["type"] in SYLLABUS, cache)


def pending(vault: Vault, events, now: datetime | None = None) -> list[dict]:
    """The proposals that wait (the module docstring), newest first: their payload with `id`
    (the event's) and `day`."""
    events = list(events)
    fresh = local_day((now or datetime.now(UTC)) - timedelta(days=OPEN_DAYS))
    voided = {e.get("ref") for e in events if e.get("kind") == "void"}
    answered = {
        c.get("hash")
        for e in events
        if e.get("kind") == "change"
        and e.get("id") not in voided
        and isinstance(c := (e.get("payload") or {}).get("change"), dict)
        and c.get("tool") in ("decide", "dismiss")
        and c.get("id") == "night"
    }
    out, cache = [], {}
    for e in reversed(events):
        p = e.get("payload")
        if (
            e.get("kind") == "log"
            and e.get("source") == record.SOURCE
            and isinstance(p, dict)
            and p.get("kind") == "proposed"
            and e.get("id") not in voided
            and p.get("pid") not in answered
            and (e.get("day") or "") > fresh
            and p.get("type") in (*TYPES, *SYLLABUS, *COMMITMENT, *TIDY, *CONCEPT)
            and not _not_a_project(p["type"], p.get("title"))
            and all(_quote_holds(vault, p, q, cache) for q in p.get("quotes") or ())
        ):
            out.append({**p, "id": e["id"], "day": e.get("day")})
    return out


def answer(core, item: dict, create: bool) -> dict:
    """The owner's click on `item` (one of `pending`'s) through `core`, an tools.keepfold.Keepfold
    with app_clicks set and a session open: Create's page (keepfold_add's result) or {}."""
    core.sessions.stamp = {"producer": item["producer"], "pid": item["pid"]}
    try:
        out: dict = {}
        if create and item["type"] in (*SYLLABUS, *TIDY, *CONCEPT):
            out = _create_card(core, item)
            if "error" in out:
                return out
        elif create and item["type"] in COMMITMENT:
            when = {k: item[k] for k in ("due", "remind_at") if item.get(k)}
            out = core.keepfold_add(
                "loop", item["title"], fields={"related": item["sources"], **when}, force=True
            )
        elif create:
            fields = {"status": "active", "related": item["sources"]}
            if item["type"] == "decision":
                fields = {
                    **fields,
                    "status": "accepted",
                    **({"date": item["date"]} if item.get("date") else {}),
                }
            out = core.keepfold_add(item["type"], item["title"], fields=fields, force=True)
        tool = "decide" if create else "dismiss"
        core.sessions.note(
            "patched",
            change={
                "tool": tool,
                "id": "night",
                "op": tool,
                "kind": {
                    "syllabus_topic": "concept",
                    "syllabus_assessment": "assessment",
                    "commitment": "loop",
                    "concept_name": "concept",
                    "merge_notes": "note",
                    "hub_pages": "note",
                    "move_plan": "track",
                }.get(item["type"], item["type"]),
                "target": out.get("id"),
                "hash": item["pid"],
                "confirm": "clicked",
            },
        )
    finally:
        core.sessions.stamp = {}
    return out


def _create_concept(core, item: dict) -> dict:
    """Create's page for a concept-name proposal, made as a taught log would make it (the
    existing concept when one matches by now); keepfold_add's shape, or an error."""
    from keepfold import semantic

    link = sn.Linker(core.vault, core.catalog, core.index, core._hidden(), semantic._embedder)
    what, cid = link.resolve(item["title"])
    made = False
    if what == "new":
        cid, made = link.create(item["title"], [])
    if what == "drop" or cid is None:
        return {"error": "refused", "message": "That name cannot be a concept page."}
    if made:  # as served._link_names notes a concept a log made, so Undo can take it back
        core.sessions.note(
            "added",
            cid,
            change={"tool": "add", "id": cid, "kind": "concept", "op": "create", "target": None},
        )
    return {"id": cid, **({} if made else {"existing": True})}


def _create_card(core, item: dict) -> dict:
    """Create's page for a syllabus, tidy-up or concept-name proposal (keepfold_add's result, or
    its error)."""
    from keepfold.night import tidy

    if item["type"] in CONCEPT:
        return _create_concept(core, item)
    return tidy.create(core, item) if item["type"] in TIDY else _create_syllabus(core, item)


def _create_syllabus(core, item: dict) -> dict:
    """Create's page for a syllabus proposal (keepfold_add's result, or its error)."""
    if item["type"] == "syllabus_assessment":
        note = (
            "Date unclear in the syllabus (it says " + repr(item["raw_date"]) + "); add it."
            if item.get("unclear")
            else f"From the syllabus page {item['sources'][0]}."
        )
        return core.keepfold_add(
            "assessment",
            item["title"],
            force=True,
            fields={
                "kind": "test",
                "outcome": "pending",
                "summary": f"{item['akind']}. {note}"[:200],
                **({"date": item["date"]} if item.get("date") else {}),
            },
        )
    from keepfold.catalog import Catalog, existing_id

    cat, course = Catalog.load(core.vault), item.get("course") or "Syllabus"
    dom = existing_id(course, cat.entries.__contains__)
    if (e := cat.entries.get(dom)) is None or e.kind != "domain":
        out = core.keepfold_add("domain", course, force=True)
        if "error" in out:
            return out
        dom = out["id"]
    area = f"{dom}.topics"
    if area not in cat.entries:
        out = core.keepfold_add("area", "Topics", parent=dom, force=True)
        if "error" in out:
            return out
        area = out["id"]
    try:  # a concept of that name already: no second one
        return {"id": cat.resolve(item["title"]), "existing": True}
    except VaultError:
        return core.keepfold_add("concept", item["title"], parent=area, force=True)
