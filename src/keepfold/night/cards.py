"""Review cards for the unsorted chats the night's file pass does not file itself ("Suggest, I
approve"). Nothing in the vault changes until the owner clicks.

`plan` is pure. night.file.file_chats runs it after its sure band, on the vectors it loaded,
over the chats the pass left (not left alone). It makes the cards in this order:
- projects: every unfiled coding session (topics.chat_app "coding") while there is no Projects
  topic (night.file.projects_hub);
- aside: chats under TINY words, and same-title copies at SAME or more to the kept copy (the
  highest id);
- area: chats whose best hub scores REVIEW or more and whose top 3 hubs share one area (`area`:
  the hub's top hub under the topic map), one card per area;
- batch / new_topic: average-linkage clusters (cosine; merging stops at STOP) over what is left,
  of MIN_TOPIC or more chats with a mean intra cosine of TIGHT or more. A cluster whose centroid
  beats its runner-up hub by GAP is a `batch` for that hub; any other is a `new_topic`, named by
  c-TF-IDF (topics._terms) when its top term is in at least half the member titles, else
  provisionally from the top 2 terms, under the area most members' top hubs sit in. Clusters
  are made again only once what is left has grown by REGROW since the last round;
- choose: what is left with a best hub of REVIEW or more, one card per area of its top hub,
  each chat with its top 3 hubs. Chats below REVIEW stay unsorted.

`propose` logs each card as a `proposed` event (night.record.propose under PASS, keyed by its
pid: sha1 of type, slot, chats and round) and writes the shown titles to TITLES (in .keepfold/,
which git ignores, so chat titles never reach git). `pending` folds the events: per slot the
latest card made within proposals.OPEN_DAYS, not answered (a choose card stays while it has
rows), with the chats that are still unsorted; batch and new_topic cards of the latest round
only.

`answer` is the owner's click (POST /api/review/chats) through the MCP core, in one session:
a new topic's hub (vault.create_note, under the session's commit), each chat filed with a
`filed` event (night.record.file, how `proposal`, in that session, so Undo last night never
takes it), then one `change` on id CHANGE_ID holding the pid, the producer PRODUCER (the review
ledger's) and the chats it sets `aside` or leaves (`left`: Not now, None). `answers` folds
those: aside and left chats are never offered again and the file pass leaves them alone
(night.file.left_alone); set aside chats also leave the brain's Unsorted chats ring
(dashboard). Nothing is deleted: Undo (`keepfold undo <session>`, or the fold's
undo.undo_event on a filing) puts it all back."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

import numpy as np

from keepfold import render, topics
from keepfold.catalog import page_slug
from keepfold.events import local_day
from keepfold.night import record
from keepfold.secret_rules import log_where
from keepfold.textnorm import WORD_RE
from keepfold.vault import VaultError, is_private, scan_secrets

log = logging.getLogger(__name__)

PASS = "sort"  # the proposed events' key namespace
PRODUCER = "night_filing"  # a name in review.PRODUCERS
CHANGE_ID = "chats"  # the answer's change id, as proposals' is "night"
TYPES = ("projects", "aside", "area", "batch", "new_topic", "choose")
BATCH = ("area", "batch")  # the cards "File all suggested" answers: chats under a topic that exists
REVIEW = 0.74  # a best hub scoring under this stays unsorted (no area or choose card)
TINY, SAME = 50, 0.97  # words; same-title copies' cosine to the kept copy
STOP, MIN_TOPIC, TIGHT = 0.719, 8, 0.72  # the existing hubs' 25th-percentile cohesion
GAP = 0.04  # a cluster this far ahead of its runner-up hub is sure as a batch
REGROW = 100  # cluster again once the leftovers grew by this many
TITLES = ".keepfold/proposals/chat-cards.json"
TITLE_CHARS = 120
NAME_CHARS = 80
WORD = WORD_RE  # r"\w+" counted a Hindi or Malayalam word as several pieces


# ---- the plan -----------------------------------------------------------------------------


def area(t: topics.Tree, hub: str) -> str:
    """The hub's area: its top hub under the topic map (the dashboard's lobe)."""
    p = t.path(hub)
    return p[1] if p[0] == topics.ROOT and len(p) > 1 else p[0]


def average_linkage(X: np.ndarray, stop: float) -> list[list[int]]:
    """Row groups of unit vectors `X`, merging the closest pair (mean cosine) until none is
    `stop` or more."""
    n = len(X)
    S = (X @ X.T).astype(np.float64)
    np.fill_diagonal(S, -np.inf)
    size = np.ones(n)
    groups = [[k] for k in range(n)]
    while n > 1:
        a, b = divmod(int(np.argmax(S)), n)
        if S[a, b] < stop:
            break
        new = (S[a] * size[a] + S[b] * size[b]) / (size[a] + size[b])
        S[a, :], S[:, a] = new, new
        S[a, a] = -np.inf
        S[b, :], S[:, b] = -np.inf, -np.inf
        size[a] += size[b]
        groups[a] += groups[b]
        groups[b] = []
    return [g for g in groups if g]


def _name(titles: list[str], terms: list[str]) -> tuple[str, bool]:
    """(name, provisional): the top c-TF-IDF term when it is in half the titles or more."""
    words = [set(re.findall(r"[a-z]+", t.lower())) for t in titles]
    if terms and sum(terms[0] in w for w in words) * 2 >= len(titles):
        return terms[0].title(), False
    return " ".join(terms[:2]).title() or "New topic", True


def plan(
    idx,
    t: topics.Tree,
    hv: dict,
    cents,
    coding: list[str],
    rest: list,
    last_round: dict | None = None,
) -> list[dict]:
    """The cards (the module docstring), each {type, pages, and area, hub, name, provisional,
    rows or round as its type needs}. `coding`: unfiled coding sessions when there is no
    Projects topic; `rest`: (page, topics.Attach) of the other chats the sure band left;
    `last_round`: the latest clustering round {round: what was left, pages: its clusters'
    chats}, reused until what is left grew by REGROW."""
    cards: list[dict] = []
    if coding:
        cards.append({"type": "projects", "pages": sorted(coding)})
    att = dict(rest)
    aside = _aside_pages(idx, hv, att)
    if aside:
        cards.append({"type": "aside", "pages": sorted(aside)})
    by_area = _by_area(t, att, aside)
    cards += [{"type": "area", "area": x, "pages": sorted(ps)} for x, ps in sorted(by_area.items())]
    done = aside | {p for ps in by_area.values() for p in ps}
    left = sorted(p for p in att if p not in done)
    if last_round is None or len(left) >= last_round["round"] + REGROW:
        made = _clusters(idx, t, hv, cents, att=att, left=left)
        cards += made
        clustered = {p for c in made for p in c["pages"]}
    else:
        clustered = set(last_round["pages"])
    return cards + _choose_cards(t, att, left, clustered)


def _aside_pages(idx, hv: dict, att: dict) -> set[str]:
    """The chats to set aside: under TINY words, or a same-title copy that is SAME or more alike
    to the kept copy (the highest id)."""
    aside = {p for p in att if len(WORD.findall(idx._notes[p]["body"])) < TINY}
    same = defaultdict(list)
    for p in att:
        same[str(idx._notes[p]["title"]).strip().casefold()].append(p)
    for ps in same.values():
        keep = max(ps)
        aside |= {p for p in ps if p != keep and float(hv[p] @ hv[keep]) >= SAME}
    return aside


def _by_area(t: topics.Tree, att: dict, aside: set[str]) -> dict[str, list[str]]:
    """The chats whose best hub scores REVIEW or more and whose top 3 hubs share one area, by
    that area."""
    by_area = defaultdict(list)
    for p, a in att.items():
        if (
            p not in aside
            and a.score >= REVIEW
            and len(a.top) >= 1
            and len(areas := {area(t, h) for h, _ in a.top[:3]}) == 1
            and topics.ROOT not in areas
        ):
            by_area[areas.pop()].append(p)
    return by_area


def _choose_cards(t: topics.Tree, att: dict, left: list[str], clustered: set[str]) -> list[dict]:
    """One `choose` card per area of the top hub of the chats nothing else took, each chat with
    its top 3 hubs."""
    choose = defaultdict(list)
    for p in left:
        a = att[p]
        if p not in clustered and a.score >= REVIEW and a.top:
            choose[area(t, a.top[0][0])].append(p)
    return [
        {
            "type": "choose",
            "area": x,
            "pages": sorted(ps),
            "rows": {p: [h for h, _ in att[p].top[:3]] for p in sorted(ps)},
        }
        for x, ps in sorted(choose.items())
    ]


def _clusters(idx, t, hv, cents, *, att: dict, left: list[str]) -> list[dict]:
    if len(left) < MIN_TOPIC:
        return []
    X = np.stack([hv[p] for p in left])
    tight = []
    for g in average_linkage(X, STOP):
        n, s = len(g), X[g].sum(axis=0)
        if n >= MIN_TOPIC and (float(s @ s) - n) / (n * (n - 1)) >= TIGHT - 1e-9:
            tight.append(([left[k] for k in g], s / np.linalg.norm(s)))
    titles = [[str(idx._notes[p]["title"]) for p in ps] for ps, _ in tight]
    out = []
    for (ps, c), ts, terms in zip(tight, titles, topics._terms(titles), strict=True):
        top = topics.attach(c, t, cents, margin=0.0, floor=-1.0).top
        base = {"pages": sorted(ps), "round": len(left)}
        if len(top) >= 2 and top[0][1] - top[1][1] >= GAP - 1e-9:
            out.append({"type": "batch", "hub": top[0][0], **base})
            continue
        homes = Counter(
            x for p in ps if att[p].top and (x := area(t, att[p].top[0][0])) != topics.ROOT
        )
        name, prov = _name(ts, terms)
        out.append(
            {
                "type": "new_topic",
                "name": name,
                "provisional": prov,
                "area": homes.most_common(1)[0][0] if homes else topics.ROOT,
                **base,
            }
        )
    return out


# ---- the events ---------------------------------------------------------------------------


def slot(card: dict) -> str:
    """Which card a newer one replaces: one per type and area or hub; a new topic per pid."""
    if card["type"] == "new_topic":
        return f"new_topic:{card['pid']}"
    return f"{card['type']}:{card.get('area') or card.get('hub') or ''}"


def pid(card: dict) -> str:
    """The card's key; a clustering round's own (an unchanged cluster in a new round is new)."""
    return hashlib.sha1(
        json.dumps(
            [
                card["type"],
                card.get("area") or card.get("hub") or "",
                card["pages"],
                card.get("round"),
            ]
        ).encode()
    ).hexdigest()[:16]


def _voided(events) -> set:
    return {e.get("ref") for e in events if e.get("kind") == "void"}


def _proposed(events) -> list[tuple[dict, dict]]:
    """(event, payload) of the live card proposals, oldest first."""
    voided = _voided(events)
    return [
        (e, p)
        for e in events
        if e.get("kind") == "log"
        and e.get("source") == record.SOURCE
        and isinstance(p := e.get("payload"), dict)
        and p.get("kind") == "proposed"
        and p.get("producer") == PRODUCER
        and p.get("type") in TYPES
        and e.get("id") not in voided
    ]


def answers(events) -> dict:
    """The owner's answers to cards: {pids, left, aside, projects (the hub a projects card
    made, else None)}."""
    voided = _voided(events)
    out: dict = {"pids": set(), "left": set(), "aside": set(), "projects": None}
    for e in events:
        c = (e.get("payload") or {}).get("change") if e.get("kind") == "change" else None
        if (
            not isinstance(c, dict)
            or c.get("id") != CHANGE_ID
            or e.get("id") in voided
            or c.get("tool") not in ("decide", "dismiss")
        ):
            continue
        out["pids"].add(c.get("hash"))
        for k in ("left", "aside"):
            out[k] |= {str(p) for p in c.get(k) or ()}
        if c.get("op") == "projects" and c.get("tool") == "decide" and c.get("target"):
            out["projects"] = c["target"]
    return out


def last_round(events) -> dict | None:
    """The latest clustering round: {round, pages of its batch and new_topic cards}."""
    rounds: dict[int, set] = defaultdict(set)
    for _, p in _proposed(events):
        if p["type"] in ("batch", "new_topic") and isinstance(p.get("round"), int):
            rounds[p["round"]].update(p.get("pages") or ())
    if not rounds:
        return None
    r = max(rounds)
    return {"round": r, "pages": sorted(rounds[r])}


def propose(vault, idx, t: topics.Tree, cards: list[dict], now=None) -> int:
    """Log the cards not logged yet and write their shown titles (TITLES); the new ones."""
    from keepfold.events import EventLog

    log_ = EventLog(vault)
    n = 0
    for c in cards:
        c = {**c, "pid": pid(c), "producer": PRODUCER}
        if not log_.has_key(record.event_key(PASS, [c["pid"]])):
            record.propose(vault, PASS, c, now)
            n += 1
    pages = {p for c in cards for p in c["pages"]}
    hubs = {
        h
        for c in cards
        for h in (
            c.get("area"),
            c.get("hub"),
            *(h for hs in (c.get("rows") or {}).values() for h in hs),
        )
        if h
    }
    data = {
        "pages": {
            p: render.plain(str(idx._notes[p]["title"]), TITLE_CHARS)
            for p in sorted(pages)
            if p in idx._notes
        },
        "hubs": {h: render.plain(t.title.get(h) or h, TITLE_CHARS) for h in sorted(hubs)},
    }
    try:
        vault.write_text(vault.root / TITLES, json.dumps(data, ensure_ascii=False))
    except (VaultError, OSError) as e:  # the cards show ids until the next pass
        log.warning("chat card titles not saved: %s", log_where(e))
    return n


def _filed(events) -> set[str]:
    """Pages whose latest live `filed` entry put them under a hub."""
    from keepfold import undo

    voided, last = _voided(events), {}
    for e in events:
        if e.get("id") not in voided and (e.get("payload") or {}).get("kind") == "filed":
            for it in undo.items(e):
                last[it["page"]] = it
    return {p for p, it in last.items() if it.get("hubs") and it.get("how") != "undo"}


def _latest_cards(events: list) -> dict[str, dict]:
    """The latest live proposal of each slot, with its event's `id` and `day`."""
    latest: dict[str, dict] = {}
    for e, p in _proposed(events):
        latest[slot(p)] = {**p, "id": e["id"], "day": e.get("day")}
    return latest


def _still_open(c: dict, said: dict, fresh: str, round_: int | None) -> bool:
    """Is card `c` still to show: made recently, not answered (a choose card stays while it has
    rows) and, for a clustering card, of the latest round."""
    return not (
        (c.get("day") or "") <= fresh
        or (c["pid"] in said["pids"] and c["type"] != "choose")
        or (c["type"] in ("batch", "new_topic") and c.get("round") != round_)
    )


def pending(events, now: datetime | None = None) -> list[dict]:
    """The cards that wait (the module docstring): their payload with `id` and `day`, pages cut
    to the chats still unsorted, in TYPES order, choose cards smallest first."""
    from keepfold.night import proposals

    events = list(events)
    fresh = local_day((now or datetime.now(UTC)) - timedelta(days=proposals.OPEN_DAYS))
    said = answers(events)
    gone = said["left"] | said["aside"] | _filed(events)
    latest = _latest_cards(events)
    rnd = max(
        (c.get("round") or 0 for c in latest.values() if c["type"] in ("batch", "new_topic")),
        default=None,
    )
    out = []
    for c in latest.values():
        pages = [p for p in c.get("pages") or () if p not in gone]
        if not _still_open(c, said, fresh, rnd) or not pages:
            continue
        c = {**c, "pages": pages}
        if c["type"] == "choose":
            c["rows"] = {p: (c.get("rows") or {}).get(p) or [] for p in pages}
        out.append(c)
    order = {k: i for i, k in enumerate(TYPES)}
    return sorted(out, key=lambda c: (order[c["type"]], len(c["pages"]), c["pid"]))


def view(vault, events, now: datetime | None = None) -> list[dict]:
    """The shown cards: every card but choose, then the smallest choose card (one batch at a
    time); titles from TITLES as plain text, an id where none was saved."""
    cards = pending(events, now)
    first = next((c for c in cards if c["type"] == "choose"), None)
    cards = [c for c in cards if c["type"] != "choose"] + ([first] if first else [])
    try:
        names = json.loads((vault.root / TITLES).read_text(encoding="utf-8"))
    except OSError, ValueError:
        names = {}
    pt, ht = names.get("pages") or {}, names.get("hubs") or {}

    def page(p):
        return {"id": p, "title": render.plain(str(pt.get(p) or p), TITLE_CHARS)}

    def hub(h):
        return {"id": h, "title": render.plain(str(ht.get(h) or h), TITLE_CHARS)} if h else None

    out = []
    for c in cards:
        x = {
            "pid": c["pid"],
            "type": c["type"],
            "n": len(c["pages"]),
            "chats": [page(p) for p in c["pages"]],
            "area": hub(c.get("area")),
            "hub": hub(c.get("hub")),
        }
        if c["type"] == "new_topic":
            x |= {
                "name": render.plain(str(c.get("name") or ""), NAME_CHARS),
                "provisional": bool(c.get("provisional")),
            }
        if c["type"] == "choose":
            x["rows"] = [{**page(p), "hubs": [hub(h) for h in c["rows"][p]]} for p in c["pages"]]
        out.append(x)
    return out


# ---- the owner's click --------------------------------------------------------------------


def _hub(vault, title: str, parent: str, provisional: bool) -> str:
    """A new topic hub under `parent`: its id."""
    base = page_slug(title)[:70].rstrip("-.")
    cid, n = base, 2
    while any(
        (vault.root / d / f"{cid}.md").exists() for k in vault.KIND_DIRS for d in vault.dirs(k)
    ):
        cid = f"{base[:66].rstrip('-.')}-{n}"
        n += 1
    fields = {
        "title": title,
        "kind": "note",
        "note_type": "structure",
        "tags": ["topic"],
        "related": [f"[[{parent}]]"],
        "summary": "A topic you approved for your chats.",
    }
    if provisional:
        fields["names"] = "provisional"
    vault.create_note("note", cid, fields, f"# {title}\n\nA topic you approved for your chats.\n")
    return cid


def _unsorted(vault, pages) -> list[str]:
    """The pages a click may still file: readable, not private, under no hub yet."""
    out = []
    for p in pages:
        try:
            n = vault.read(topics.page_kind(vault, p), p)
        except VaultError:
            continue
        if not is_private(n) and not record.hubs_of(vault, n):
            out.append(p)
    return out


def check_name(name) -> str:
    """A renamed topic's title, one line; ValueError when it cannot be a page."""
    s = " ".join(str(name or "").split())[:NAME_CHARS]
    if not page_slug(s):
        raise ValueError("A topic name needs a letter or a digit.")
    try:
        scan_secrets(s)
    except VaultError as e:
        raise ValueError(str(e)) from e
    return s


class _Click(NamedTuple):
    """What an owner's click on a card asks for."""

    hub: str | None  # the hub the chats go under (a new one for a new topic)
    left: list[str]  # chats left alone (Not now)
    aside: list[str]  # chats set aside
    place: list[tuple[str, list[str]]]  # (chat, [hub]) to file
    yes: bool  # the stamp's `decide` (True) or `dismiss`


def _choose_click(card: dict, picks: dict | None) -> _Click:
    """A choose card: the picked chats go under the hub they picked, "none" leaves the chat."""
    picks = picks or {}
    rows = card.get("rows") or {}
    place = [(p, [h]) for p, h in picks.items() if h in (rows.get(p) or ())]
    left = [p for p, h in picks.items() if h == "none" and p in rows]
    return _Click(None, left, [], place, bool(place))


def _new_hub(core, card: dict, name: str | None) -> str:
    """Create the hub a projects or new_topic card asks for (a renamed `name` wins), noted in the
    click's session; its id."""
    kind = card["type"]
    title = (
        check_name(name)
        if name
        else ("Projects" if kind == "projects" else card.get("name") or "New topic")
    )
    parent = topics.ROOT if kind == "projects" else card.get("area") or topics.ROOT
    hub = _hub(
        core.vault,
        title,
        parent,
        kind == "new_topic" and not name and bool(card.get("provisional")),
    )
    core.sessions.note(
        "added",
        change={
            "tool": "add",
            "kind": "note",
            "id": hub,
            "op": "create",
            "note_type": "structure",
            "confirm": "clicked",
        },
    )
    return hub


def _click(core, card: dict, yes: bool, name: str | None, picks: dict | None) -> _Click:
    """The click's work out of the card: which chats are filed, set aside or left, and where."""
    kind = card["type"]
    if kind == "choose":
        return _choose_click(card, picks)
    if not yes:
        return _Click(None, list(card["pages"]), [], [], yes)
    if kind == "aside":
        return _Click(None, [], list(card["pages"]), [], yes)
    if kind in ("projects", "new_topic"):
        hub = _new_hub(core, card, name)
    else:
        hub = card.get("area") if kind == "area" else card.get("hub")
    return _Click(hub, [], [], [(p, [hub]) for p in card["pages"]], yes)


def answer(core, card: dict, yes: bool, name: str | None = None, picks: dict | None = None) -> dict:
    """The owner's click on `card` (one of `pending`'s) through `core`, an tools.keepfold.Keepfold
    with app_clicks set and a session open: Yes files, creates or sets aside; No leaves the
    chats alone. A choose card's `picks` ({page: hub or "none"}) file the picked chats and
    leave the "none" ones. Counts {filed, aside, left} and the new hub's id."""
    from keepfold.night import file as night_file

    vault, kind = core.vault, card["type"]
    sid = core.sessions.current.id
    core.sessions.stamp = {"producer": PRODUCER, "pid": card["pid"]}
    try:
        click = _click(core, card, yes, name, picks)
        ok = set(_unsorted(vault, [p for p, _ in click.place]))
        n = record.file(
            vault,
            night_file.PASS,
            [x for x in click.place if x[0] in ok],
            how="proposal",
            by={"source": "self", "session": sid},
        )
        core.sessions.note(
            "patched",
            change={
                "tool": "decide" if click.yes else "dismiss",
                "id": CHANGE_ID,
                "kind": CHANGE_ID,
                "op": kind,
                "hash": card["pid"],
                "target": click.hub,
                "left": sorted(set(click.left)),
                "aside": sorted(set(click.aside)),
                "confirm": "clicked",
            },
        )
    finally:
        core.sessions.stamp = {}
    return {
        "filed": n["done"],
        "aside": len(click.aside),
        "left": len(set(click.left)),
        "hub": click.hub,
    }
