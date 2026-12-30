"""The dashboard blob: `build_data` folds the vault into what Home and the snapshot read.

One build reads the notes and events once (`_Build`), then each section of the blob is a small
function over that. Rules this module keeps: a private note never enters the blob; note text goes
in as plain strings (`render.plain` strips links, images and tags) and is rendered as text; no
level or score is stored, each is a fold over the events. The page rows and brain lobes are in
`rows`, Home's boards in `boards`, the Mind Mirror in `mirror`. Called by `keepfold.home` and by
`keepfold dashboard`.
"""

from __future__ import annotations

import re
import statistics
import string
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

from keepfold import (
    brainmap,
    chat_pages,
    claims,
    index_ro,
    know,
    learning_eval,
    levels,
    loops,
    pending,
    planner,
    reflect,
    trust,
)
from keepfold import vault as vault_mod
from keepfold.catalog import Catalog
from keepfold.dashboard import rails
from keepfold.dashboard.boards import get_started, signals, studies
from keepfold.dashboard.guide import _help
from keepfold.dashboard.mirror import changes
from keepfold.dashboard.paths import PathInputs, path_rows
from keepfold.dashboard.rows import _imported, _open_notes, _pages, _ring, _title, _today_ids
from keepfold.events import EventLog, local_day
from keepfold.planner import remedial
from keepfold.render import plain
from keepfold.session import session_model
from keepfold.vault import Vault, is_private, page_file, read_notes

YOU = "@you"  # not a valid note id, so it never collides with one
EVIDENCE_SHOWN, WEEKS, MISTAKE_DAYS, BEFORE_DAYS = 10, 8, 30, 7
# answer time, display only (never a rating): the median of the last 10 ask-to-grade gaps, from
# 3 gaps, leaving out gaps over 15 minutes (the person left)
ANSWER_LAST, ANSWER_MIN, ANSWER_CUT = 10, 3, 15 * 60
ITEM_TYPE = {"problem_status": "problem", "self_report": "self report"}
STATE_ORDER = ("solid", "learning", "needs_refresh", "unverified", "not_started")
SUGGEST_DAYS, SUGGESTED = 60, 3  # exam suggestions: look this far ahead, offer this many

_NAME_RE = re.compile(r"\*\*Name:\*\*\s*(\S+)")
_EXAM_WORD = re.compile(rf"\b{chat_pages._EVENT}\b", re.IGNORECASE)
_DEADLINE_WORD = re.compile(r"\bdeadlines?\b", re.IGNORECASE)


# ---- small shared helpers ---------------------------------------------------------------


def _answer_secs(gaps: list[float]) -> int | None:
    """Median seconds of the last ANSWER_LAST gaps under ANSWER_CUT; None under ANSWER_MIN."""
    kept = [g for g in gaps[-ANSWER_LAST:] if 0 <= g <= ANSWER_CUT]
    return round(statistics.median(kept)) if len(kept) >= ANSWER_MIN else None


def _once(memo: dict | None, name: str, key, compute):
    """compute() once per `key` while the caller keeps `memo` (the app's home); without it,
    compute()."""
    if memo is None:
        return compute()
    hit = memo.get(name)
    if hit is None or hit[0] != key:
        hit = memo[name] = (key, compute())
    return hit[1]


def _created(memo: dict | None):
    """loops.created (a file stat each), once per note object while the caller keeps `memo`."""
    if memo is None:
        return loops.created
    previous, current = memo.get("created", {}), {}
    memo["created"] = current

    def created(note):
        hit = previous.get(note.path)
        if hit is None or hit[0] is not note:
            hit = (note, loops.created(note))
        current[note.path] = hit
        return hit[1]

    return created


class _Parsed(SimpleNamespace):
    """A read-only stand-in for the vault that serves the notes build_data already parsed."""

    def __init__(self, root: Path, notes: dict):
        super().__init__(root=root, notes=notes)

    def iter_notes(self, kind: str | None = None):
        """The parsed notes of one kind, or of every kind."""
        return iter(self.notes[kind] if kind else [n for ns in self.notes.values() for n in ns])


def _plained(row: dict, *keys: str) -> dict:
    """The row with the named text fields stripped of links, images and tags (cut to 300)."""
    return row | {k: plain(row[k], 300) for k in keys if row.get(k) is not None}


def _ord(day) -> int:
    """A day's ordinal for sorting; 0 for no day."""
    return date.fromisoformat(day).toordinal() if day else 0


def _closed(vault: Vault, catalog: Catalog, notes: dict, mstates, events) -> tuple[set, set]:
    """(private ids, hidden ids): the pages no view shows. The receipts the app's own clicks left
    (before they stopped writing them) are hidden: no AI chat happened."""
    private = {n.id for ns in notes.values() for n in ns if is_private(n)}
    hidden = planner.hidden(vault, catalog, private, notes["mistake"])
    private |= planner.hidden_mistakes(mstates, hidden)  # mistakes about private subjects
    hidden = hidden | session_model.app_receipt_ids(events, [n.id for n in notes["session"]])
    return private, hidden


# ---- one build's inputs -----------------------------------------------------------------


@dataclass
class _Build:
    """One build's inputs, read and folded once. Every section of the blob reads from here."""

    vault: Vault
    now: datetime
    memo: dict | None  # what the caller keeps between builds (the app's home)
    gen: int | None  # a generation per event log content, part of a memo key
    catalog: Catalog
    day: str  # the 04:00 Keepfold day
    today: date
    events: list
    notes: dict  # parsed notes by kind
    pc: dict  # problem id -> its concept ids (levels.problem_concepts)
    states: dict  # concept id -> its state, a fold over the events
    mstates: dict  # mistake id -> its state
    private: set
    hidden: set
    entries: list  # catalog entries no view hides
    concepts: list
    visible: set  # ids of the shown concepts
    shown: set  # ids of every shown entry
    relayout: bool
    auto_relayout: bool

    def state(self, concept_id: str) -> str:
        """A concept's state, `not_started` when no event has touched it."""
        return self.states[concept_id].state if concept_id in self.states else "not_started"

    def once(self, name: str, key, compute):
        """`_once` over this build's memo."""
        return _once(self.memo, name, key, compute)


def _open_build(
    vault: Vault, *, now: datetime, memo: dict | None, relayout: bool, auto_relayout: bool
) -> _Build:
    """Read the vault and fold its events once."""
    catalog = Catalog.load(vault)
    day = local_day(now)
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
        memo,
        "fold",
        (gen, day, pc, exam, trust.load(vault)),
        lambda: levels.fold(trust.counted(vault, events), day, pc, exam),
    )
    private, hidden = _closed(vault, catalog, notes, mstates, events)
    entries = [e for e in catalog.entries.values() if e.id not in hidden]
    concepts = [e for e in entries if e.kind == "concept"]
    return _Build(
        vault=vault,
        now=now,
        memo=memo,
        gen=gen,
        catalog=catalog,
        day=day,
        today=date.fromisoformat(day),
        events=events,
        notes=notes,
        pc=pc,
        states=states,
        mstates=mstates,
        private=private,
        hidden=hidden,
        entries=entries,
        concepts=concepts,
        visible={e.id for e in concepts},
        shown={e.id for e in entries},
        relayout=relayout,
        auto_relayout=auto_relayout,
    )


# ---- Today, plans and counts ------------------------------------------------------------


def _state_counts(b: _Build) -> dict[str, int]:
    """How many shown concepts are in each state; Practiced (Solid on AI grades alone) apart from
    Solid."""
    lazy = pending.pending_ids(b.notes["concept"], b.events)  # bare and unlearned: not counted
    tally = Counter(levels.state_name(b.states.get(e.id)) for e in b.concepts if e.id not in lazy)
    return {s: tally[s] for s in (*STATE_ORDER, "practiced")}


def _today_items(b: _Build) -> list[dict]:
    """Today's plan items, without the ones a view hides."""
    items = planner.today(b.vault, b.catalog, b.states, now=b.now, events=b.events)
    return [i for i in items if i["id"] not in b.hidden]


def _today_rows(items: list[dict]) -> list[dict]:
    """The plan items as the blob shows them: text stripped of links, images and tags."""
    return [
        {
            "kind": i["kind"],
            "id": i["id"],
            "title": plain(i["title"]),
            "state": i["state"],
            "why": plain(i["why"]),
        }
        for i in items
    ]


def _paths(b: _Build, p: _Parts, applications: list[dict]) -> list[dict]:
    """The learning paths (dashboard.paths) for someone who studies. The event fold is memoised
    per event-log generation; it runs only when a path exists."""

    def activity() -> planner.Activity:
        return b.once(
            "path_activity", (b.gen, b.pc), lambda: planner.study_activity(b.events, b.pc)
        )

    if not p.study:
        return []
    found = planner.paths(
        b.vault,
        b.catalog,
        hide=b.hidden,
        pcs=b.pc,
        today=b.today,
        activity=activity,
        created=_created(b.memo),
    )
    if not found:
        return []
    inputs = PathInputs(
        states=b.states,
        tests={r["id"]: r for r in p.rows},
        applications={r["id"]: r for r in applications},
        activity=activity(),
        trend=b.once("mock_trend", (b.gen,), lambda: planner.section_trend(b.events)),
        today=b.today,
    )
    return path_rows(found, inputs)


def _plans(plans: list[dict]) -> list[dict]:
    """Each non-private plan without dates (planner.plans): title, next undone steps, counts."""
    return [
        {
            "id": p["id"],
            "title": plain(p["title"]) or p["id"],
            "next": [plain(s["title"], 200) for s in p["steps"][: planner.STEPS_SHOWN]],
            "done": p["done"],
            "left": len(p["steps"]),
        }
        for p in plans
    ]


# ---- exams, applications and mistakes ---------------------------------------------------


def _exam_lines(note, first_day: str, last_day: str):
    """The exam or deadline rows of one imported calendar page's lines (as chat_pages reads
    them) dated from `first_day` to `last_day`."""
    for line in note.body.splitlines():
        m = chat_pages._CAL_LINE.fullmatch(line.strip())
        if not m or not first_day <= m[1] <= last_day:
            continue
        title = plain(m[2].split(" · ")[0], 120)
        if title and _EXAM_WORD.search(title):
            yield {
                "day": m[1],
                "title": title,
                "page": note.id,
                "kind": "deadline" if _DEADLINE_WORD.search(title) else "exam",
            }


def exam_suggestions(notes: dict, today: date, shut: set) -> list[dict]:
    """Up to SUGGESTED imported calendar events (`calendar-*` month pages' lines, as
    chat_pages reads them) in the next SUGGEST_DAYS days whose title looks like an exam or a
    deadline (chat_pages._EVENT) and that no assessment page holds on the same day by the same
    name (case-folded), soonest first: {day, title, kind (exam or deadline), page}. A fold over
    the pages, never stored; a page in `shut` (private, or under a private subject) is never
    read, and an added one goes because its assessment page now exists. Home's board offers to
    add one as an assessment."""
    have = {
        (str(n.fields.get("date") or "")[:10], str(n.fields.get("title") or "").casefold())
        for n in notes["assessment"]
    }
    first_day, last_day = today.isoformat(), (today + timedelta(days=SUGGEST_DAYS)).isoformat()
    found: dict = {}
    for note in notes["resource"]:
        if not note.id.startswith("calendar-") or note.id in shut or is_private(note):
            continue
        for row in _exam_lines(note, first_day, last_day):
            key = (row["day"], row["title"].casefold())
            if key not in have and key not in found:
                found[key] = row
    return sorted(found.values(), key=lambda r: (r["day"], r["title"]))[:SUGGESTED]


def _application_rows(vault: Vault, day: str) -> list[dict]:
    """The placement pipeline: applications still open, those missing a next stage first. Titles,
    reasons and eligibility text come from notes, so each is stripped before it is shown."""
    return [
        {
            **r,
            "title": plain(r["title"]) or r["id"],
            "why": plain(r["why"]) if r["why"] else None,
            "eligibility": r["eligibility"]
            and {**r["eligibility"], "why": plain(r["eligibility"]["why"], 200)},
        }
        for r in planner.applications(vault, day)
    ]


def _empty_readiness() -> dict:
    """The readiness of a plan deadline, which has no concepts to be ready in."""
    return {
        "solid": 0,
        "practiced": 0,
        "total": 0,
        "share": None,
        "weighted": None,
        "forecast": None,
        "calibrating": None,
    }


def _readiness_before(b: _Build, a: dict) -> float | None:
    """The weighted Solid share for `a` as the log stood BEFORE_DAYS ago (a fold over the events up
    to that day, never stored); None when the log held no event by then."""
    cut = (b.today - timedelta(days=BEFORE_DAYS)).isoformat()
    old = [e for e in b.events if str(e.get("day", "")) <= cut]
    if not old:
        return None
    states = b.once("fold_before", (b.gen, cut, b.pc), lambda: levels.fold(old, cut, b.pc)[0])
    return planner.readiness(b.vault, b.catalog, states, a)


def _readiness(b: _Build, a: dict, tested: list, d: date | None, calibration: tuple) -> dict:
    """How ready the person is for an assessment: the checked-Solid and Practiced counts, the
    weighted share of the checked ones, the share BEFORE_DAYS ago, and a forecast for the day (once
    calibrated; until then, how many answers it still needs)."""
    pairs, calibrated = calibration
    share = planner.readiness(b.vault, b.catalog, b.states, a)
    ahead = d is not None and d >= b.today  # a forecast only for a day still ahead
    return {
        "solid": sum(levels.state_name(b.states.get(c)) == "solid" for c in tested),
        "practiced": sum(levels.state_name(b.states.get(c)) == "practiced" for c in tested),
        "total": len(tested),
        # `weighted` names the weighted share; `share` stays for old readers
        "share": share,
        "weighted": share,
        # Study's "up from": only for a test still ahead that tests something
        "before": _readiness_before(b, a) if ahead and tested else None,
        "forecast": planner.recall_on_day(b.vault, b.catalog, b.states, a, b.now)
        if ahead and calibrated
        else None,
        "calibrating": None
        if calibrated or not ahead
        else {"n": pairs, "need": learning_eval.MIN_PAIRS},
    }


def _assessment_row(b: _Build, a: dict, scores: dict, titles: dict, calibration: tuple) -> dict:
    """One assessment as the blob shows it, with its readiness and the domains it tests."""
    d = planner._day(a["date"]) if a["date"] else None
    tested = [c for c in planner._weights(b.catalog, a["tests"]) if c in b.visible]
    domains = {b.catalog.entries[c].domain for c in tested}
    score = scores.get(a["id"])
    return {
        "id": a["id"],
        "company": plain(a["company"] or "") or None,
        "title": titles.get(a["id"]) or None,
        "kind": plain(a["kind"] or "") or None,
        "date": d.isoformat() if d else None,
        "days_left": (d - b.today).days if d else None,
        "outcome": a["outcome"] or "pending",
        "score": plain(str(score)) if score is not None else None,
        "readiness": _readiness(b, a, tested, d, calibration),
        "domains": sorted(b.catalog.entries[x].title for x in domains if x in b.catalog.entries),
    }


def _assessment_rows(b: _Build, raw: list[dict]) -> list[dict]:
    """The rows of the non-private assessments `raw`, for the history and the coming list."""
    scores = {n.id: n.fields.get("score") for n in b.notes["assessment"]}
    titles = {n.id: plain(str(n.fields.get("title") or "")) for n in b.notes["assessment"]}
    calibration = b.once(
        "calibrated", (b.gen, b.pc), lambda: learning_eval.calibrated(b.events, b.pc)
    )
    return [_assessment_row(b, a, scores, titles, calibration) for a in raw]


def _deadline_row(deadline: dict) -> dict:
    """A plan's real deadline in the shape of an assessment row (plan steps have no dates)."""
    return {
        "id": deadline["id"],
        "company": plain(deadline["title"]) or deadline["id"],
        "kind": "deadline",
        "date": deadline["date"],
        "days_left": deadline["days"],
        "outcome": "pending",
        "score": None,
        "readiness": _empty_readiness(),
        "domains": [],
    }


def _coming(b: _Build, rows: list[dict]) -> list[dict]:
    """Tests with a day still ahead, plan deadlines beside them, soonest first. Undated and
    past tests are `unsettled` instead: someone has to ask about them."""
    coming = [
        a
        for a in rows
        if a["outcome"] == "pending" and a["days_left"] is not None and a["days_left"] >= 0
    ]
    coming += [_deadline_row(d) for d in planner.deadlines(b.vault, b.today)]
    coming.sort(key=lambda a: a["days_left"])
    return coming


def _unsettled(b: _Build, raw: list[dict]) -> list[dict]:
    """Tests that need a date or a result, and plans past their deadline (planner.unsettled)."""
    overdue = planner.overdue_plans(b.vault, b.today)
    return [
        {**r, "title": plain(r["title"]) or r["id"]}
        for r in planner.unsettled(raw, b.today, overdue)
        if r["id"] not in b.private
    ]


def _mistake_rows(b: _Build) -> list[dict]:
    """Every shown mistake, open ones first, then the most recent. The first BACK_ROWS open ones
    say, as `back`, which prerequisites to go back to first (`planner.remedial`)."""
    titles = {n.id: _title(n) for n in b.notes["mistake"]}
    rows = sorted(
        (
            {
                "id": m.id,
                "title": titles.get(m.id, m.id),
                "count": m.count,
                "last_day": m.last_day,
                "status": m.status,
            }
            for m in b.mstates.values()
            if m.id not in b.private
        ),
        key=lambda m: (m["status"] != "open", -_ord(m["last_day"]), m["id"]),
    )
    for row in [r for r in rows if r["status"] == "open"][:BACK_ROWS]:
        if back := _back(b, b.mstates[row["id"]].concepts):
            row["back"] = back
    return rows


BACK_ROWS = 5  # the Study page lists this many open mistakes


def _back(b: _Build, concepts: list[str]) -> list[dict]:
    """The prerequisites to go back to ({id, title, why}) for the first of `concepts` that was
    missed and rests on a weak one; [] when none."""
    for c in concepts:
        r = remedial.route(b.catalog, b.states, b.events, c, b.visible.__contains__)
        if r:
            return [
                {"id": s.id, "title": plain(b.catalog.entries[s.id].title) or s.id, "why": s.why}
                for s in r.steps
            ]
    return []


# ---- the concept graph ------------------------------------------------------------------


def _graph_node(b: _Build, e) -> dict:
    """One catalog entry as a node of the concept graph (its degree is filled in after)."""
    st = b.states.get(e.id)
    open_mistakes = [m for m in st.open_mistakes if m not in b.private] if st else []
    node = {
        "id": e.id,
        "kind": e.kind,
        "title": plain(e.title) or e.id,
        "state": b.state(e.id) if e.kind == "concept" else None,
        "domain": e.domain,
        "area": e.parent if e.kind == "concept" else e.id if e.kind == "area" else None,
        "degree": 0,
        "open_mistakes": len(open_mistakes),
        "next_due": st.next_due if st else None,
    }
    if st and st.ai_only:  # Solid (or Needs refresh) on AI grades alone: the Study page badges it
        node["ai_only"] = True
    # the Memory lens: FSRS retrievability today (a fold over the events, never stored),
    # only for a concept with a stability
    if e.kind == "concept" and st and st.stability is not None and st.retrievability is not None:
        node["r"] = round(min(1.0, max(0.0, st.retrievability)), 2)
    return node


def _graph_links(b: _Build, e) -> list[dict]:
    """An entry's edges: to its parent (or from you, for a domain), what it requires, and the
    extra areas it sits in, which are thin non-tree links beside the parent edge."""
    domain = e.kind == "domain"
    links = [
        {"s": YOU if domain else e.parent, "t": e.id, "type": "you" if domain else "hier"},
    ]
    links += [
        {"s": e.id, "t": r, "type": "requires"} for r in e.requires if r in b.visible and r != e.id
    ]
    links += [{"s": a, "t": e.id, "type": "area"} for a in e.areas if a in b.shown]
    return links


def _graph(b: _Build) -> dict:
    """The concept graph: you, then every shown entry, with each node's degree."""
    you = {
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
    nodes, links = [you], []
    for e in b.entries:
        nodes.append(_graph_node(b, e))
        links += _graph_links(b, e)
    degree = Counter([lk["s"] for lk in links] + [lk["t"] for lk in links])
    for node in nodes:
        node["degree"] = degree[node["id"]]
    return {"nodes": nodes, "links": links}


# ---- concept details --------------------------------------------------------------------


class _Evidence(NamedTuple):
    """What the events say per concept: its graded trail, answers per day, answer seconds."""

    trail: dict
    answers: Counter
    seconds: dict


def _ask_to_grade_gap(grade: dict, ask: dict) -> float | None:
    """Seconds from an ask to its grade; None when a stamp is missing or hand-edited, which
    skips this gap and never fails the dashboard."""
    try:
        return (
            datetime.fromisoformat(grade["ts"]) - datetime.fromisoformat(ask["ts"])
        ).total_seconds()
    except KeyError, TypeError, ValueError:
        return None


def _trail_row(item, asks: dict) -> dict:
    """One graded answer in a concept's trail: the day, the verdict and what kind of item."""
    ev = item.ev
    payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
    kind = (
        ev.get("item_type")
        or asks.get(ev.get("ref"), {}).get("item_type")
        or ITEM_TYPE.get(payload.get("kind"))
    )
    return {
        "day": ev.get("day"),
        "verdict": item.verdict,
        "item_type": plain(kind) if kind else None,
        "source": plain(ev.get("source") or "") or None,
    }


def _evidence(b: _Build) -> _Evidence:
    """Fold the graded events: each shown concept's trail, the answers per day and the median
    answer time."""
    asks = {e["id"]: e for e in b.events if e.get("kind") == "ask"}
    trail: dict[str, list[dict]] = {}
    answers = Counter()
    took: dict[str, list[float]] = {}  # concept -> seconds from each ask to its grade
    for item in levels._items(b.events, b.pc):  # void and remap applied, as in the levels fold
        ev = item.ev
        if ev.get("kind") == "grade" and item.concept not in b.hidden:
            answers[ev.get("day")] += 1
            gap = None
            if item.concept in b.visible and ev.get("ref") in asks:
                gap = _ask_to_grade_gap(ev, asks[ev["ref"]])
            if gap is not None:
                took.setdefault(item.concept, []).append(gap)
        if item.concept in b.visible and item.verdict is not None:
            trail.setdefault(item.concept, []).append(_trail_row(item, asks))
    seconds = {c: n for c, xs in took.items() if (n := _answer_secs(xs)) is not None}
    return _Evidence(trail, answers, seconds)


def _leeches(b: _Build, study: bool) -> list[dict]:
    """Concepts forgotten LEECH_LAPSES+ times after they were learned, most lapses first."""
    return sorted(
        (
            {"id": e.id, "title": plain(e.title) or e.id, "lapses": b.states[e.id].lapses}
            for e in b.concepts
            if study and levels.is_leech(b.states.get(e.id))
        ),
        key=lambda r: (-r["lapses"], r["id"]),
    )


def _required_by(links: list[dict]) -> dict[str, list[str]]:
    """concept id -> the ids of the entries that require it."""
    required_by: dict[str, list[str]] = {}
    for link in links:
        if link["type"] == "requires":
            required_by.setdefault(link["t"], []).append(link["s"])
    return required_by


def _problem_rows(b: _Build) -> dict[str, list[dict]]:
    """concept id -> the non-private problems that practise it."""
    problems: dict[str, list[dict]] = {}
    for p in b.notes["problem"]:
        if p.id in b.private:
            continue
        row = {
            "id": p.id,
            "title": _title(p),
            "status": plain(p.fields.get("status") or "") or None,
        }
        for concept in dict.fromkeys(b.pc.get(p.id, [])):
            if concept in b.visible:
                problems.setdefault(concept, []).append(row)
    return problems


def _details(b: _Build, evidence: _Evidence, leech_ids: set, graph: dict) -> dict:
    """The per-concept detail the concept view opens: evidence, what it requires and what
    requires it, problems, open mistakes, and (for a leech) why. Concepts with nothing are left
    out."""
    required_by, problems = _required_by(graph["links"]), _problem_rows(b)
    details = {}
    for e in b.concepts:
        st = b.states.get(e.id)
        detail = {
            "evidence": evidence.trail.get(e.id, [])[-EVIDENCE_SHOWN:][::-1],
            "requires": [r for r in e.requires if r in b.visible and r != e.id],
            "required_by": required_by.get(e.id, []),
            "problems": problems.get(e.id, []),
            "mistakes": [m for m in st.open_mistakes if m not in b.private] if st else [],
        }
        if e.id in leech_ids:
            detail["leech"] = planner.leech_why(st)
        if e.id in evidence.seconds:
            detail["answer_secs"] = evidence.seconds[e.id]
        if any(detail.values()):
            details[e.id] = detail
    return details


# ---- history ----------------------------------------------------------------------------


def _weeks(today: date, answers: Counter) -> list[dict]:
    """The answers given in each of the last WEEKS weeks (Monday first), oldest first."""
    monday = today - timedelta(days=today.weekday())
    weeks = []
    for back in range(WEEKS - 1, -1, -1):
        start = monday - timedelta(weeks=back)
        week = {(start + timedelta(days=j)).isoformat() for j in range(7)}
        weeks.append(
            {"start": start.isoformat(), "answers": sum(n for d, n in answers.items() if d in week)}
        )
    return weeks


def _days(today: date, answers: Counter) -> list[dict]:
    """The answers given on each day of this week, Monday first (the days to come read 0)."""
    monday = today - timedelta(days=today.weekday())
    days = [(monday + timedelta(days=j)).isoformat() for j in range(7)]
    return [{"day": d, "answers": answers.get(d, 0)} for d in days]


def _moved_mistakes(b: _Build, before: dict, status: str) -> int:
    """How many mistakes are `status` now that were not when the window opened."""
    return sum(
        1
        for m in b.mstates.values()
        if m.id not in b.private
        and m.status == status
        and getattr(before.get(m.id), "status", None) != status
    )


def _history(b: _Build, answers: Counter, rows: list[dict]) -> dict:
    """Weekly answers, every assessment, and the mistakes opened and resolved in the last
    MISTAKE_DAYS days."""
    cut = (b.today - timedelta(days=MISTAKE_DAYS)).isoformat()
    before = b.once(
        "before", (b.gen, cut, b.pc), lambda: levels.mistakes_as_of(b.events, cut, b.pc)
    )
    return {
        "weeks": _weeks(b.today, answers),
        "days": _days(b.today, answers),
        "assessments": rows,
        # the learner model checked against what happened; display-only, no private subject
        "honesty": {
            "forecast": planner.forecast_check(b.events),
            "offload": learning_eval.offload_mirror(b.events, b.pc, b.hidden),
        },
        "mistakes": {
            "opened": _moved_mistakes(b, before, "open"),
            "resolved": _moved_mistakes(b, before, "resolved"),
        },
    }


# ---- pages, the owner and the loops -----------------------------------------------------


class _PageSet(NamedTuple):
    """The reader view's pages, the brain's lobes, and the Unsorted chats ring."""

    pages: list
    clusters: list
    ring: dict


def _page_set(b: _Build) -> _PageSet:
    """Build the page rows and lobes, and the ring."""
    from keepfold.night import cards  # chats a Review card set aside leave the ring

    aside = frozenset(cards.answers(b.events)["aside"])
    pages, clusters = _pages(b.vault, b.notes, b.hidden, b.catalog, b.pc, memo=b.memo, aside=aside)
    return _PageSet(pages, clusters, _ring(pages, clusters, cards.pending(b.events, b.now)))


def _remember_parts(b: _Build, items: list[dict]) -> None:
    """Hand the build's pieces to the caller's memo, for the home's own sections."""
    if b.memo is not None:
        b.memo["parts"] = {
            "notes": b.notes,
            "events": b.events,
            "states": b.states,
            "hidden": b.hidden,
            "private": b.private,
            "catalog": b.catalog,
            "items": items,
        }


def _owner_name(notes: dict) -> str:
    """The name on the me/profile page (`**Name:** ...`), stripped; empty when none."""
    profile = next((n for n in notes["me"] if n.id == "profile" and not is_private(n)), None)
    m = _NAME_RE.search(profile.body) if profile else None
    return plain(m.group(1).strip(string.punctuation)) if m else ""


def _known(b: _Build, parsed: _Parsed) -> dict:
    """What the vault knows about the person (know.report), reused while the events, the me
    notes and the claim pages are the same."""
    # it reads only the events, the me notes and the claim pages' text (even one that won't parse)
    claimed = [
        p.read_bytes() if p.is_file() else None
        for p in (page_file(b.vault.root, "me", c) for c in claims.PAGES)
    ]
    return b.once(
        "know",
        (b.gen, b.day, b.notes["me"], claimed),
        lambda: know.report(parsed, b.events, b.day),
    )


def _loop_sections(b: _Build, parsed: _Parsed, known: dict) -> dict:
    """The blob's last keys: open loops, follow-ups, what to resurface, what Keepfold knows of
    the person (with the lines they replaced), and the help text."""
    created = _created(b.memo)
    loop_notes = {n.id: n for n in b.notes["loop"]}
    return {
        "loops": [
            _plained(r, "title", "summary", "loop_type")
            | {"created": created(loop_notes[r["id"]]).isoformat()}
            for r in loops.loops(parsed)
        ],
        "follow_ups": [_plained(r, "title") for r in loops.follow_ups(parsed, b.day)],
        "resurface": [
            _plained(r, "title", "summary")
            for r in loops.resurface(parsed, b.day, limit=5, events=b.events, created_of=created)
        ],
        "you": {
            "know": known,
            "unconfirmed": reflect.unconfirmed(b.vault, b.day)[0],
            # replaced lines and decisions, a fold (nothing stored)
            "changes": changes(b.notes, b.events, b.private | b.hidden, b.day),
        },
        "help": _help(),
    }


# ---- the blob ---------------------------------------------------------------------------


class _Parts(NamedTuple):
    """The pieces of the blob that more than one key reads, or that take work to compute."""

    study: bool
    today: list
    items: list
    counts: dict
    rows: list
    coming: list
    unsettled: list
    mistakes: list
    graph: dict
    leeches: list
    details: dict
    history: dict
    page_set: _PageSet
    known: dict
    parsed: _Parsed
    evidence: _Evidence


def _parts(b: _Build) -> _Parts:
    """Compute every piece of the blob that needs more than a lookup."""
    study = studies(b.vault, b.events, b.notes)
    counts = _state_counts(b)
    items = _today_items(b)
    raw = [a for a in planner.assessments(b.vault) if a["id"] not in b.private]
    rows = _assessment_rows(b, raw)
    graph = _graph(b)
    evidence = b.once("evidence", (b.gen, b.pc, b.hidden, b.visible), lambda: _evidence(b))
    leeches = _leeches(b, study)
    page_set = _page_set(b)
    _remember_parts(b, items)
    parsed = _Parsed(b.vault.root, b.notes)  # loops and know read notes through this: parsed once
    return _Parts(
        study=study,
        today=_today_rows(items),
        items=items,
        counts=counts,
        rows=rows,
        coming=_coming(b, rows),
        unsettled=_unsettled(b, raw),
        mistakes=_mistake_rows(b),
        graph=graph,
        leeches=leeches,
        details=_details(b, evidence, {r["id"] for r in leeches}, graph),
        history=_history(b, evidence.answers, rows),
        page_set=page_set,
        known=_known(b, parsed),
        parsed=parsed,
        evidence=evidence,
    )


def _brain(b: _Build, page_set: _PageSet) -> dict:
    """The brain map for the pages and lobes; with a memo it lays new pages out in place."""
    return brainmap.build(
        b.vault,
        page_set.pages,
        page_set.clusters,
        relayout=b.relayout,
        auto_relayout=b.auto_relayout,
        memo=None if b.memo is None else b.memo.setdefault("brain", {}),
    )


def _rails(b: _Build, p: _Parts) -> dict:
    """The Brain's action rails (`rails.build`); with a memo, once per set of pages, topics, due
    days and note ids."""
    pages, known = p.page_set.pages, {n.id for ns in b.notes.values() for n in ns}
    key = (id(pages), id(p.page_set.clusters), b.gen, b.day, frozenset(known))
    return b.once(
        "rails",
        key,
        lambda: rails.build(pages, p.page_set.clusters, p.graph["nodes"], known, b.day),
    )


def _assemble(b: _Build, p: _Parts) -> dict:
    """The blob, key by key (the order is part of the snapshot's bytes)."""
    pages = p.page_set.pages
    plans = planner.plans(b.vault, b.catalog, b.hidden, b.pc)
    applications = _application_rows(b.vault, b.day)
    recent_signals: dict = {}
    return {
        "as_of": b.now.astimezone().isoformat(timespec="seconds"),
        "day": b.day,  # the 04:00 Keepfold day, which the calendar date in `as_of` is not
        "plans": _plans(plans),
        # what the learner studies at once: one row per active study plan (the Study page, Home)
        # the same study, grouped by journey: placement, personal plans, coursework
        "paths": _paths(b, p, applications),
        "counts": p.counts,
        "today": p.today,
        # an empty plan is "done" only after work today; never graded at all is a first run
        "plan_cleared": not p.today and any(e.get("day") == b.day for e in b.events),
        "first_run": not p.today and not any(e.get("kind") == "grade" for e in b.events),
        # study features (the Study tab, exams, Tomorrow) show only for someone who studies
        "studies": p.study,
        # what Home's boards are ordered by, and a new vault's Get started
        "signals": signals(pages, b.events, b.day, p.study, recent_signals),
        "recent_signals": recent_signals,  # the same, last 30 days only (Home's order by picks)
        "get_started": get_started(pages, p.known),
        # concepts forgotten LEECH_LAPSES+ times after they were learned, most lapses first
        "leeches": p.leeches,
        # any imported page yet (chats, notes, calendar, browsing), which ends the everyone
        # Start here; only someone who does not study is asked (a body scan: ~20 µs a page)
        "imported": not p.study and any(map(_imported, pages)),
        "assessments": p.coming,
        # tests that need a date or a result and plans past their deadline (planner.unsettled)
        "unsettled": p.unsettled,
        # the placement pipeline, those missing a next stage first, and where test marks went
        "applications": applications,
        "oa_errors": planner.oa_errors(b.events),
        # calendar events that look like exams, offered on Home's board to add as one
        "exam_suggestions": exam_suggestions(b.notes, b.today, b.private | b.hidden),
        "mistakes": p.mistakes,
        "graph": p.graph,
        "vault_name": b.vault.root.name,
        "pages": pages,
        "details": p.details,
        "history": p.history,
        # how often each stated confidence (1-4) was right; display-only
        "confidence": b.once(
            "mirror",
            (b.gen, b.pc, b.hidden),
            lambda: learning_eval.confidence_mirror(b.events, b.pc, b.hidden),
        ),
        "owner": {"name": name} if (name := _owner_name(b.notes)) else None,
        "clusters": p.page_set.clusters,
        "ring": p.page_set.ring,
        "brain": _brain(b, p.page_set),
        "counts_by_kind": dict(Counter(page["kind"] for page in pages)),
        # pages the owner worked on today, for the brain's Today (the feed adds the events)
        "today_ids": _today_ids(pages, b.notes["note"], b.day),
        "rails": _rails(b, p),
        **_loop_sections(b, p.parsed, p.known),
    }


def _build_data(
    vault: Vault, *, now: datetime, relayout: bool, auto_relayout: bool, memo: dict | None
) -> dict:
    """The body of `build_data`."""
    build = _open_build(vault, now=now, memo=memo, relayout=relayout, auto_relayout=auto_relayout)
    return _assemble(build, _parts(build))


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


def open_ids(vault: Vault, now: datetime) -> set[str]:
    """The ids of the pages `build_data` puts in its `pages` (so in the brain): what the night
    pass `brain` searches, so its table and a build's have the same rows."""
    catalog = Catalog.load(vault)
    day = local_day(now)
    events = list(EventLog(vault).iter_events())
    with _snapshot_parses(vault):
        notes = {k: list(read_notes(vault, k)) for k in Vault.KIND_DIRS}
    pc = levels.problem_concepts(vault)
    _, mstates = levels.fold(
        trust.counted(vault, events), day, pc, planner.exam_concepts(vault, catalog, day)
    )
    _, hidden = _closed(vault, catalog, notes, mstates, events)
    return set(_open_notes([n for ns in notes.values() for n in ns], hidden))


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
    held = len(added)
    vault_mod._SEEDS_HELD.append(held)  # the cap counts them while they are held
    try:
        yield
    finally:
        vault_mod._SEEDS_HELD.remove(held)
        for path, hit in added.items():
            if vault_mod._PARSED.get(path) is hit:
                del vault_mod._PARSED[path]


def build(vault: Vault, *, now: datetime, relayout: bool = False) -> dict:
    """build_data, reading unchanged notes from the search index store."""
    with _snapshot_parses(vault):
        return build_data(vault, now=now, relayout=relayout)
