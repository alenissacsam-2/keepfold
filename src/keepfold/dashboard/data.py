"""The dashboard blob: `build_data` folds the vault into what Home and the snapshot read."""

from __future__ import annotations

import re
import statistics
import string
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from keepfold import (
    brainmap,
    chat_pages,
    claims,
    index_ro,
    know,
    learning_eval,
    levels,
    loops,
    planner,
    reflect,
)
from keepfold import vault as vault_mod
from keepfold.catalog import Catalog
from keepfold.dashboard.boards import get_started, signals, studies
from keepfold.dashboard.guide import _help
from keepfold.dashboard.mirror import changes
from keepfold.dashboard.rows import _imported, _open_notes, _pages, _ring, _title, _today_ids
from keepfold.events import EventLog, local_day
from keepfold.render import plain
from keepfold.vault import Vault, is_private, read_notes

YOU = "@you"  # not a valid note id, so it never collides with one
EVIDENCE_SHOWN, WEEKS, MISTAKE_DAYS = 10, 8, 30
# answer time, display only (never a rating): the median of the last 10 ask-to-grade gaps, from
# 3 gaps, leaving out gaps over 15 minutes (the person left)
ANSWER_LAST, ANSWER_MIN, ANSWER_CUT = 10, 3, 15 * 60
ITEM_TYPE = {"problem_status": "problem", "self_report": "self report"}

_NAME_RE = re.compile(r"\*\*Name:\*\*\s*(\S+)")


def _plans(vault, catalog, hidden, pc) -> list[dict]:
    """Each non-private plan without dates (v8): its title, next undone steps and counts."""
    return [
        {
            "id": p["id"],
            "title": plain(p["title"]) or p["id"],
            "next": [plain(s["title"], 200) for s in p["steps"][: planner.STEPS_SHOWN]],
            "done": p["done"],
            "left": len(p["steps"]),
        }
        for p in planner.plans(vault, catalog, hidden, pc)
    ]


SUGGEST_DAYS, SUGGESTED = 60, 3
_EXAM_WORD = re.compile(rf"\b{chat_pages._EVENT}\b", re.IGNORECASE)
_DEADLINE_WORD = re.compile(r"\bdeadlines?\b", re.IGNORECASE)


def exam_suggestions(notes: dict, today: date, shut: set) -> list[dict]:
    """R31: up to SUGGESTED imported calendar events (`calendar-*` month pages' lines, as
    chat_pages reads them) in the next SUGGEST_DAYS days whose title looks like an exam or a
    deadline (chat_pages._EVENT) and that no assessment page holds on the same day by the same
    name (case-folded), soonest first: {day, title, kind (exam or deadline), page}. A fold over
    the pages, never stored; a page in `shut` (private, or under a private subject) is never
    read, and an added one goes because its assessment page now exists."""
    have = {
        (str(n.fields.get("date") or "")[:10], str(n.fields.get("title") or "").casefold())
        for n in notes["assessment"]
    }
    lo, hi, out = today.isoformat(), (today + timedelta(days=SUGGEST_DAYS)).isoformat(), {}
    for n in notes["resource"]:
        if not n.id.startswith("calendar-") or n.id in shut or is_private(n):
            continue
        for ln in n.body.splitlines():
            if not (m := chat_pages._CAL_LINE.fullmatch(ln.strip())) or not lo <= m[1] <= hi:
                continue
            title = plain(m[2].split(" · ")[0], 120)
            key = (m[1], title.casefold())
            if title and _EXAM_WORD.search(title) and key not in have and key not in out:
                out[key] = {
                    "day": m[1],
                    "title": title,
                    "page": n.id,
                    "kind": "deadline" if _DEADLINE_WORD.search(title) else "exam",
                }
    return sorted(out.values(), key=lambda r: (r["day"], r["title"]))[:SUGGESTED]


def _closed(vault: Vault, catalog: Catalog, notes: dict, mstates) -> tuple[set, set]:
    """(private ids, hidden ids): the pages no view shows."""
    private = {n.id for ns in notes.values() for n in ns if is_private(n)}
    hidden = planner.hidden(vault, catalog, private, notes["mistake"])
    private |= planner.hidden_mistakes(mstates, hidden)  # OQ-22: mistakes about private subjects
    return private, hidden


def open_ids(vault: Vault, now: datetime) -> set[str]:
    """The ids of the pages `build_data` puts in its `pages` (so in the brain): what the night
    pass `brain` searches, so its table and a build's have the same rows."""
    catalog = Catalog.load(vault)
    day = local_day(now)
    events = list(EventLog(vault).iter_events())
    with _snapshot_parses(vault):
        notes = {k: list(read_notes(vault, k)) for k in Vault.KIND_DIRS}
    pc = levels.problem_concepts(vault)
    _, mstates = levels.fold(events, day, pc, planner.exam_concepts(vault, catalog, day))
    _, hidden = _closed(vault, catalog, notes, mstates)
    return set(_open_notes([n for ns in notes.values() for n in ns], hidden))


def build_data(
    vault: Vault,
    *,
    now: datetime,
    relayout: bool = False,
    auto_relayout: bool = True,
    memo: dict | None = None,
) -> dict:
    """The dashboard blob; private notes never enter it. The events are resolved once for every
    pass over them (levels.sharing).
    `relayout` lays the brain out from scratch (brainmap); `auto_relayout=False` never does it
    by itself. `memo`, a dict the caller keeps between builds (the app's home), reuses the pages
    and the brain while their notes are the same objects, and receives the build's pieces
    under "parts" for the home's own sections."""
    with levels.sharing():
        return _build_data(
            vault, now=now, relayout=relayout, auto_relayout=auto_relayout, memo=memo
        )


def _build_data(
    vault: Vault, *, now: datetime, relayout: bool, auto_relayout: bool, memo: dict | None
) -> dict:
    """The body of `build_data`."""
    catalog = Catalog.load(vault)
    day = local_day(now)
    today_d = date.fromisoformat(day)
    events = list(EventLog(vault).iter_events())
    # read_notes: an unchanged page comes from the index store. Seeding `_PARSED` with them
    # (`_snapshot_parses`) was not enough: its cap (5,000) evicted the seeds the walk had not
    # reached, and those pages were YAML-parsed after all (most of a 10k build, 79 of 143 s)
    notes = {k: list(read_notes(vault, k)) for k in Vault.KIND_DIRS}  # parsing dominates; once
    pc = levels.problem_concepts(vault)
    if memo is not None and memo.get("events") != events:  # a generation per event log content
        memo["events"], memo["gen"] = events, memo.get("gen", 0) + 1
    gen = memo["gen"] if memo is not None else None
    exam = planner.exam_concepts(vault, catalog, day)
    states, mstates = _once(
        memo, "fold", (gen, day, pc, exam), lambda: levels.fold(events, day, pc, exam)
    )
    private, hidden = _closed(vault, catalog, notes, mstates)
    entries = [e for e in catalog.entries.values() if e.id not in hidden]
    concepts = [e for e in entries if e.kind == "concept"]
    visible = {e.id for e in concepts}
    shown = {e.id for e in entries}

    def state(c):
        return states[c].state if c in states else "not_started"

    tally = Counter(state(e.id) for e in concepts)
    counts = {
        s: tally[s] for s in ("solid", "learning", "needs_refresh", "unverified", "not_started")
    }

    items = [
        i
        for i in planner.today(vault, catalog, states, now=now, events=events)
        if i["id"] not in hidden
    ]
    today = [
        {
            "kind": i["kind"],
            "id": i["id"],
            "title": plain(i["title"]),
            "state": i["state"],
            "why": plain(i["why"]),
        }
        for i in items
    ]

    scores = {n.id: n.fields.get("score") for n in notes["assessment"]}
    titles = {n.id: plain(str(n.fields.get("title") or "")) for n in notes["assessment"]}
    pairs, calibrated = _once(
        memo, "calibrated", (gen, pc), lambda: learning_eval.calibrated(events, pc)
    )

    def assessment(a):
        d = planner._day(a["date"]) if a["date"] else None
        tested = [c for c in planner._weights(catalog, a["tests"]) if c in visible]
        doms = {catalog.entries[c].domain for c in tested}
        score = scores.get(a["id"])
        share = planner.readiness(vault, catalog, states, a)
        return {
            "id": a["id"],
            "company": plain(a["company"] or "") or None,
            "title": titles.get(a["id"]) or None,
            "kind": plain(a["kind"] or "") or None,
            "date": d.isoformat() if d else None,
            "days_left": (d - today_d).days if d else None,
            "outcome": a["outcome"] or "pending",
            "score": plain(str(score)) if score is not None else None,
            "readiness": {
                "solid": sum(state(c) == "solid" for c in tested),
                "total": len(tested),
                # `weighted` names the weighted share; `share` stays for
                # old readers
                "share": share,
                "weighted": share,
                # a forecast beside the Solid share, only for a day still ahead
                # and once calibrated, as on the home card; until then, why not
                "forecast": planner.recall_on_day(vault, catalog, states, a, now)
                if d and d >= today_d and calibrated
                else None,
                "calibrating": None
                if calibrated or not d or d < today_d
                else {"n": pairs, "need": learning_eval.MIN_PAIRS},
            },
            "domains": sorted(catalog.entries[x].title for x in doms if x in catalog.entries),
        }

    raw = [a for a in planner.assessments(vault) if a["id"] not in private]
    rows = [assessment(a) for a in raw]
    # only tests with a day still ahead; undated and past ones are `unsettled`, asked about
    coming = [
        a
        for a in rows
        if a["outcome"] == "pending" and a["days_left"] is not None and a["days_left"] >= 0
    ]
    unsettled = [
        {**r, "title": plain(r["title"]) or r["id"]}
        for r in planner.unsettled(raw, today_d, planner.overdue_plans(vault, today_d))
        if r["id"] not in private
    ]
    # a plan's real deadline sits beside the exams (plan steps themselves have no dates)
    coming += [
        {
            "id": d["id"],
            "company": plain(d["title"]) or d["id"],
            "kind": "deadline",
            "date": d["date"],
            "days_left": d["days"],
            "outcome": "pending",
            "score": None,
            "readiness": {
                "solid": 0,
                "total": 0,
                "share": None,
                "weighted": None,
                "forecast": None,
                "calibrating": None,
            },
            "domains": [],
        }
        for d in planner.deadlines(vault, today_d)
    ]
    coming.sort(key=lambda a: a["days_left"])

    mtitle = {n.id: _title(n) for n in notes["mistake"]}
    mistakes = sorted(
        (
            {
                "id": m.id,
                "title": mtitle.get(m.id, m.id),
                "count": m.count,
                "last_day": m.last_day,
                "status": m.status,
            }
            for m in mstates.values()
            if m.id not in private
        ),
        key=lambda m: (m["status"] != "open", -_ord(m["last_day"]), m["id"]),
    )

    # graph
    nodes = [
        {
            "id": YOU,
            "kind": "you",
            "title": "You",
            "state": None,
            "domain": None,
            "area": None,
            "degree": 0,
            "open_mistakes": 0,
            "next_due": None,
        }
    ]
    links = []
    for e in entries:
        st = states.get(e.id)
        nodes.append(
            {
                "id": e.id,
                "kind": e.kind,
                "title": plain(e.title) or e.id,
                "state": state(e.id) if e.kind == "concept" else None,
                "domain": e.domain,
                "area": e.parent if e.kind == "concept" else e.id if e.kind == "area" else None,
                "degree": 0,
                "open_mistakes": len([m for m in st.open_mistakes if m not in private])
                if st
                else 0,
                "next_due": st.next_due if st else None,
            }
        )
        links.append(
            {
                "s": YOU if e.kind == "domain" else e.parent,
                "t": e.id,
                "type": "you" if e.kind == "domain" else "hier",
            }
        )
        links += [
            {"s": e.id, "t": r, "type": "requires"}
            for r in e.requires
            if r in visible and r != e.id
        ]
        # extra areas are thin non-tree links; the parent edge above stays the tree
        links += [{"s": a, "t": e.id, "type": "area"} for a in e.areas if a in shown]
    degree = Counter([lk["s"] for lk in links] + [lk["t"] for lk in links])
    for n in nodes:
        n["degree"] = degree[n["id"]]

    # concept details
    def evidence():
        asks = {e["id"]: e for e in events if e.get("kind") == "ask"}
        trail: dict[str, list[dict]] = {}
        answers = Counter()
        took: dict[str, list[float]] = {}  # concept -> seconds from each ask to its grade
        for it in levels._items(events, pc):  # void and remap applied, as in the levels fold
            ev = it.ev
            if ev.get("kind") == "grade" and it.concept not in hidden:
                answers[ev.get("day")] += 1
                if it.concept in visible and ev.get("ref") in asks:
                    try:  # a hand-edited stamp skips this gap, never the dashboard
                        took.setdefault(it.concept, []).append(
                            (
                                datetime.fromisoformat(ev["ts"])
                                - datetime.fromisoformat(asks[ev["ref"]]["ts"])
                            ).total_seconds()
                        )
                    except KeyError, TypeError, ValueError:
                        pass
            if it.concept in visible and it.verdict is not None:
                payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
                kind = (
                    ev.get("item_type")
                    or asks.get(ev.get("ref"), {}).get("item_type")
                    or ITEM_TYPE.get(payload.get("kind"))
                )
                trail.setdefault(it.concept, []).append(
                    {
                        "day": ev.get("day"),
                        "verdict": it.verdict,
                        "item_type": plain(kind) if kind else None,
                        "source": plain(ev.get("source") or "") or None,
                    }
                )
        return (
            trail,
            answers,
            {c: n for c, xs in took.items() if (n := _answer_secs(xs)) is not None},
        )

    trail, answers, answer_secs = _once(memo, "evidence", (gen, pc, hidden, visible), evidence)
    study = studies(vault, events, notes)
    leeches = sorted(
        (
            {"id": e.id, "title": plain(e.title) or e.id, "lapses": states[e.id].lapses}
            for e in concepts
            if study and levels.is_leech(states.get(e.id))
        ),
        key=lambda r: (-r["lapses"], r["id"]),
    )
    leech_ids = {r["id"] for r in leeches}
    required_by: dict[str, list[str]] = {}
    for lk in links:
        if lk["type"] == "requires":
            required_by.setdefault(lk["t"], []).append(lk["s"])
    problems: dict[str, list[dict]] = {}
    for p in notes["problem"]:
        if p.id in private:
            continue
        row = {
            "id": p.id,
            "title": _title(p),
            "status": plain(p.fields.get("status") or "") or None,
        }
        for c in dict.fromkeys(pc.get(p.id, [])):
            if c in visible:
                problems.setdefault(c, []).append(row)
    details = {}
    for e in concepts:
        st = states.get(e.id)
        d = {
            "evidence": trail.get(e.id, [])[-EVIDENCE_SHOWN:][::-1],
            "requires": [r for r in e.requires if r in visible and r != e.id],
            "required_by": required_by.get(e.id, []),
            "problems": problems.get(e.id, []),
            "mistakes": [m for m in st.open_mistakes if m not in private] if st else [],
        }
        if e.id in leech_ids:
            d["leech"] = planner.leech_why(st)
        if e.id in answer_secs:
            d["answer_secs"] = answer_secs[e.id]
        if any(d.values()):
            details[e.id] = d

    # history
    monday = today_d - timedelta(days=today_d.weekday())
    weeks = []
    for i in range(WEEKS - 1, -1, -1):
        start = monday - timedelta(weeks=i)
        week = {(start + timedelta(days=j)).isoformat() for j in range(7)}
        weeks.append(
            {"start": start.isoformat(), "answers": sum(n for d, n in answers.items() if d in week)}
        )
    cut = (today_d - timedelta(days=MISTAKE_DAYS)).isoformat()
    before = _once(memo, "before", (gen, cut, pc), lambda: levels.mistakes_as_of(events, cut, pc))

    def moved(status):
        return sum(
            1
            for m in mstates.values()
            if m.id not in private
            and m.status == status
            and getattr(before.get(m.id), "status", None) != status
        )

    from keepfold.night import cards  # chats a Review card set aside leave the ring

    pages, clusters = _pages(
        vault, notes, hidden, catalog, pc, memo, frozenset(cards.answers(events)["aside"])
    )
    ring = _ring(pages, clusters, cards.pending(events, now))
    if memo is not None:
        memo["parts"] = {
            "notes": notes,
            "events": events,
            "states": states,
            "hidden": hidden,
            "private": private,
            "catalog": catalog,
            "items": items,
        }
    parsed = _Parsed(vault.root, notes)  # loops and know read notes through this: parsed once
    created = _created(memo)
    loop_notes = {n.id: n for n in notes["loop"]}
    # it reads only the events, the me notes and the claim pages' text (even one that won't parse)
    claimed = [
        p.read_bytes() if p.is_file() else None
        for p in (vault.root / "me" / f"{c}.md" for c in claims.PAGES)
    ]
    known = _once(
        memo, "know", (gen, day, notes["me"], claimed), lambda: know.report(parsed, events, day)
    )
    profile = next((n for n in notes["me"] if n.id == "profile" and not is_private(n)), None)
    m = _NAME_RE.search(profile.body) if profile else None
    name = plain(m.group(1).strip(string.punctuation)) if m else ""

    return {
        "as_of": now.astimezone().isoformat(timespec="seconds"),
        "day": day,  # the 04:00 Keepfold day, which the calendar date in `as_of` is not
        "plans": _plans(vault, catalog, hidden, pc),
        "counts": counts,
        "today": today,
        # an empty plan is "done" only after work today; never graded at all is a first run
        "plan_cleared": not today and any(e.get("day") == day for e in events),
        "first_run": not today and not any(e.get("kind") == "grade" for e in events),
        # study features (the Study tab, exams, Tomorrow) show only for someone who studies
        "studies": study,
        # UX-E: what Home's boards are ordered by, and a new vault's Get started
        "signals": signals(pages, events, day, study, recent_signals := {}),
        "recent_signals": recent_signals,  # the same, last 30 days only (Home's order by picks)
        "get_started": get_started(pages, known),
        # concepts forgotten LEECH_LAPSES+ times after they were learned, most lapses first
        "leeches": leeches,
        # any imported page yet (chats, notes, calendar, browsing), which ends the everyone
        # Start here; only someone who does not study is asked (a body scan: ~20 µs a page)
        "imported": not study and any(map(_imported, pages)),
        "assessments": coming,
        # tests that need a date or a result and plans past their deadline (planner.unsettled)
        "unsettled": unsettled,
        # W1: the placement pipeline, those missing a next stage first, and where test marks went
        "applications": [
            {
                **r,
                "title": plain(r["title"]) or r["id"],
                "why": plain(r["why"]) if r["why"] else None,
                "eligibility": r["eligibility"]
                and {**r["eligibility"], "why": plain(r["eligibility"]["why"], 200)},
            }
            for r in planner.applications(vault, day)
        ],
        "oa_errors": planner.oa_errors(events),
        # R31: calendar events that look like exams, offered on Home's board to add as one
        "exam_suggestions": exam_suggestions(notes, today_d, private | hidden),
        "mistakes": mistakes,
        "graph": {"nodes": nodes, "links": links},
        "vault_name": vault.root.name,
        "pages": pages,
        "details": details,
        "history": {
            "weeks": weeks,
            "assessments": rows,
            "mistakes": {"opened": moved("open"), "resolved": moved("resolved")},
        },
        # how often each stated confidence (1-4) was right; display-only
        "confidence": _once(
            memo,
            "mirror",
            (gen, pc, hidden),
            lambda: learning_eval.confidence_mirror(events, pc, hidden),
        ),
        "owner": {"name": name} if name else None,
        "clusters": clusters,
        "ring": ring,
        "brain": brainmap.build(
            vault,
            pages,
            clusters,
            relayout=relayout,
            auto_relayout=auto_relayout,
            memo=None if memo is None else memo.setdefault("brain", {}),
        ),
        "counts_by_kind": dict(Counter(p["kind"] for p in pages)),
        # pages the owner worked on today, for the brain's Today (the feed adds the events)
        "today_ids": _today_ids(pages, notes["note"], day),
        "loops": [
            _plained(r, "title", "summary", "loop_type")
            | {"created": created(loop_notes[r["id"]]).isoformat()}
            for r in loops.loops(parsed)
        ],
        "follow_ups": [_plained(r, "title") for r in loops.follow_ups(parsed, day)],
        "resurface": [
            _plained(r, "title", "summary")
            for r in loops.resurface(parsed, day, limit=5, events=events, created_of=created)
        ],
        "you": {
            "know": known,
            "unconfirmed": reflect.unconfirmed(vault, day)[0],
            # R27a Mind Mirror: replaced lines and decisions, a fold (nothing stored)
            "changes": changes(notes, events, private | hidden, day),
        },
        "help": _help(),
    }


def _answer_secs(gaps: list[float]) -> int | None:
    """Median seconds of the last ANSWER_LAST gaps under ANSWER_CUT; None under ANSWER_MIN."""
    kept = [g for g in gaps[-ANSWER_LAST:] if 0 <= g <= ANSWER_CUT]
    return round(statistics.median(kept)) if len(kept) >= ANSWER_MIN else None


def _once(memo: dict | None, name: str, key, fn):
    """fn() once per `key` while the caller keeps `memo` (the app's home); without it, fn()."""
    if memo is None:
        return fn()
    hit = memo.get(name)
    if hit is None or hit[0] != key:
        hit = memo[name] = (key, fn())
    return hit[1]


def _created(memo: dict | None):
    """loops.created (a file stat each), once per note object while the caller keeps `memo`."""
    if memo is None:
        return loops.created
    old, new = memo.get("created", {}), {}
    memo["created"] = new

    def created(n):
        hit = old.get(n.path)
        new[n.path] = hit = hit if hit is not None and hit[0] is n else (n, loops.created(n))
        return hit[1]

    return created


class _Parsed(SimpleNamespace):
    """A read-only stand-in for the vault that serves the notes build_data already parsed."""

    def __init__(self, root: Path, notes: dict):
        super().__init__(root=root, notes=notes)

    def iter_notes(self, kind: str | None = None):
        return iter(self.notes[kind] if kind else [n for ns in self.notes.values() for n in ns])


def _plained(row: dict, *keys: str) -> dict:
    return row | {k: plain(row[k], 300) for k in keys if row.get(k) is not None}


def _ord(day) -> int:
    return date.fromisoformat(day).toordinal() if day else 0


@contextmanager
def _snapshot_parses(vault: Vault):
    """Serve notes whose (mtime, size) still match the index store's rows from it (a read-only
    open, `index_ro`), instead of opening and YAML-parsing every file again (most of a big
    vault's build time). Scoped: the entries leave the parse cache afterwards, so a later write
    in this process reads the file itself. Stored values are JSON (a date is its ISO string);
    the build reads them as text. Private pages have no fields in the store and are parsed as
    usual."""
    added = {}
    for r in index_ro.pages(vault.root):
        if r.kind not in Vault.KIND_DIRS or r.kind == "browse":
            continue
        path = vault.root / r.rel
        if path not in vault_mod._PARSED:
            added[path] = vault_mod._PARSED[path] = ((r.mtime_ns, r.size), r.fields, r.body)
    try:
        yield
    finally:
        for path, hit in added.items():
            if vault_mod._PARSED.get(path) is hit:
                del vault_mod._PARSED[path]


def build(vault: Vault, *, now: datetime, relayout: bool = False) -> dict:
    """build_data, reading unchanged notes from the search index store."""
    with _snapshot_parses(vault):
        return build_data(vault, now=now, relayout=relayout)
