"""Open loops, decision follow-ups and idea resurfacing. Passive, read-only,
except `from_notes`: an imported note's TODO: and Action: lines become open loops."""

from __future__ import annotations

import datetime as dt
import functools
import json
import re
from types import SimpleNamespace

from keepfold.events import EventLog, live
from keepfold.vault import HEADING_RE, Vault, VaultError, is_private, parse_minute, read_notes

REVIEW_DAYS = 21
INTERVALS = (3, 7, 21, 60, 180)  # days after creation or the last time shown
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# 3 Dec: a title that reads as an exam or interview is a dated assessment, one that reads as a
# study plan is a track, not a loop or project. add, the night proposals and the notes import
# all use these two.
EXAM_TITLE = re.compile(
    r"\b(?:exams?|tests?|interviews?|OAs?|online assessments?|aptitude|"
    r"quiz(?:zes)?)\b",
    re.IGNORECASE,
)
PLAN_TITLE = re.compile(r"\b(?:sprints?|study plans?)\b", re.IGNORECASE)
# a track titled like this belongs to the placement path when it declares no `path` of its own
PLACEMENT_TITLE = re.compile(
    r"\b(?:placements?|campus|interview prep(?:aration)?|internship hunt|job hunt|off-campus)\b",
    re.IGNORECASE,
)
# a software test is work, not an exam: "write unit tests", "fix the flaky test", "test harness"
CODE_TEST = re.compile(
    r"\b(?:unit|integration|e2e|end-to-end|regression|smoke|load|stress|snapshot|flaky|failing|"
    r"broken|perf(?:ormance)?|ui|api|pytest|jest|playwright)\s+tests?\b"
    r"|\btests?\s+(?:harness|suites?|cases?|coverage|runners?|framework|files?|fixtures?|data)\b"
    r"|\b(?:write|fix|run|rerun|add|update|debug)\s+(?:the\s+|a\s+|some\s+|more\s+)?tests?\b",
    re.IGNORECASE,
)


def exam_title(title: str) -> bool:
    """`title` reads as an exam, test or interview (EXAM_TITLE), a software test aside."""
    return bool(EXAM_TITLE.search(CODE_TEST.sub(" ", str(title or ""))))


# a to-do that starts with one of these is work toward a test, a real commitment: it stays a loop
PREP_VERB = re.compile(
    r"(?:prepare|prep|study|revise|revision|practice|practise|review|read|"
    r"finish|complete|solve|book|register|apply|submit|send|email|call|"
    r"work\s+on)\b",
    re.IGNORECASE,
)


def parse_day(value) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(value)[:10]) if _DATE.match(str(value)[:10]) else None
    except ValueError:
        return None


def created(note) -> dt.date:
    # shortcut: notes carry no created date; the file time stands in, so an edit moves it
    return parse_day(note.fields.get("date")) or dt.date.fromtimestamp(note.path.stat().st_mtime)


def section_text(body: str, heading: str) -> str:
    """Text under `## heading` up to the next heading, stripped of blank lines and comments."""
    out, on = [], False
    for ln in body.splitlines():
        m = HEADING_RE.match(ln)
        if m:
            on = m.group(2) == heading
        elif on:
            out.append(ln)
    return re.sub(r"<!--.*?-->", "", "\n".join(out), flags=re.DOTALL).strip()


def loop_row(n) -> dict:
    f = n.fields
    return {
        "id": n.id,
        "kind": "loop",
        "title": str(f.get("title") or n.id),
        "status": str(f.get("status") or "open"),
        "loop_type": f.get("loop_type"),
        "due": str(f["due"]) if f.get("due") else None,
        **({"summary": str(f["summary"])} if f.get("summary") else {}),
    }


def open_first(rows: list[dict]) -> list[dict]:
    """Open loops first, soonest due first (undated last), then done, then dropped."""
    rank = {"open": 0, "done": 1}
    return sorted(
        rows,
        key=lambda r: (
            rank.get(r["status"], 2),
            r["status"] == "open" and r["due"] is None,
            r["due"] or "",
            r["id"],
        ),
    )


def loops(vault: Vault, status: str | None = "open") -> list[dict]:
    rows = [loop_row(n) for n in read_notes(vault, "loop") if not is_private(n)]
    return open_first([r for r in rows if status in (None, r["status"])])


def follow_ups(vault: Vault, today: str) -> list[dict]:
    """Accepted decisions whose review date has come and whose `## Outcome` is still empty."""
    day, out = dt.date.fromisoformat(today), []
    for n in read_notes(vault, "decision"):
        if n.fields.get("status") != "accepted" or is_private(n):
            continue
        made = parse_day(n.fields.get("date"))
        review = parse_day(n.fields.get("review_on")) or (
            made + dt.timedelta(days=REVIEW_DAYS) if made else None
        )
        if review and review <= day and not section_text(n.body, "Outcome"):
            out.append(
                {
                    "id": n.id,
                    "title": str(n.fields.get("title") or n.id),
                    "review_on": review.isoformat(),
                }
            )
    return sorted(out, key=lambda r: (r["review_on"], r["id"]))


def citing_decisions(vault: Vault, page: str) -> list[str]:
    """The ids of the accepted (not proposed, superseded or retired), non-private decisions
    that link to `page` in their body or frontmatter edges, sorted. A fold over the files."""
    from keepfold.index_cols import edges

    return sorted(
        n.id
        for n in read_notes(vault, "decision")
        if n.id != page
        and n.fields.get("status") == "accepted"
        and not is_private(n)
        and any(dst == page for dst, _ in edges(n))
    )


def shown_days(events) -> dict[str, list[str]]:
    """page id -> days it was shown (non-voided `resurfaced` log events)."""
    out: dict[str, list[str]] = {}
    for e in live(events):
        p = e.get("payload")
        if e.get("kind") == "log" and isinstance(p, dict) and p.get("kind") == "resurfaced":
            for i in p.get("ids") or []:
                out.setdefault(str(i), []).append(str(e.get("day")))
    return out


def added_days(events) -> dict[str, dt.date]:
    """page id -> day of the first `change` event that added it: when it entered the vault."""
    out: dict[str, dt.date] = {}
    for e in events:
        p = e.get("payload") if e.get("kind") == "change" else None
        c = p.get("change") if isinstance(p, dict) and p.get("note") == "added" else None
        if isinstance(c, dict) and (d := parse_day(e.get("day"))):
            out[str(c.get("id"))] = min(d, out.get(str(c.get("id")), d))
    return out


def resurface(
    vault: Vault, today: str, limit: int = 3, events=None, created_of=None, *, notes=None
) -> list[dict]:
    """Ideas due to be shown again, most overdue first. Permanent notes, decisions, and
    resources with a summary; each shown n times waits INTERVALS[n] days after the last time,
    the first time counted from the day the page was added (a harvested page keeps its old
    `date`), else `created` (or `created_of`, a caller's memo of it). `notes`:
    `list(read_notes(vault))`, when the caller has walked the pages already."""
    events = list(EventLog(vault).iter_events() if events is None else events)
    items = (
        (n, kind)
        for kind in ("note", "decision", "resource")
        for n in (
            read_notes(vault, kind) if notes is None else (x for x in notes if x.kind == kind)
        )
        if not is_private(n)
    )
    return _due_ideas(items, today, limit, events, created_of or created)


def resurface_pages(notes, today: str, limit: int, events) -> list[dict]:
    """`resurface` over the index's pages (`notes`, no private one), reading no file: a page
    with no `date` and no add event is counted from today, so it is not due."""
    day = dt.date.fromisoformat(today)
    items = (
        (SimpleNamespace(id=i, fields=n["fields"]), n["kind"])
        for i, n in notes.items()
        if n["kind"] in ("note", "decision", "resource")
    )
    return _due_ideas(
        items, today, limit, list(events), lambda n: parse_day(n.fields.get("date")) or day
    )


def _due_ideas(items, today: str, limit: int, events: list, created_of) -> list[dict]:
    """The due ideas among `items` ((page with .id and .fields, kind)), most overdue first."""
    seen, added = shown_days(events), added_days(events)
    day, out = dt.date.fromisoformat(today), []
    for n, kind in items:
        f = n.fields
        if (kind == "note" and f.get("note_type") != "permanent") or (
            kind == "resource" and not f.get("summary")
        ):
            continue
        days = sorted(d for d in map(parse_day, seen.get(n.id, [])) if d)
        due = (days[-1] if days else added.get(n.id) or created_of(n)) + dt.timedelta(
            days=INTERVALS[min(len(seen.get(n.id, [])), len(INTERVALS) - 1)]
        )
        if due <= day:
            out.append(
                {
                    "id": n.id,
                    "kind": kind,
                    "title": str(f.get("title") or n.id),
                    "summary": str(f.get("summary") or ""),
                    "overdue_days": (day - due).days,
                    "times_shown": len(days),
                }
            )
    out.sort(key=lambda r: (-r["overdue_days"], r["id"]))
    return out[: max(1, int(limit))]


# ---- TODO: and Action: lines in imported notes become open loops ---------------------

LOOP_DAYS = 30  # only a note changed this recently makes loops: an old folder's first import
MAX_LOOPS = 25  # new loops per import run or watch pass, so one folder never floods the home map
TITLE_CHARS = 120
# after indentation, a list marker and a checkbox: the label, and its colon
_TODO = re.compile(
    r"[ \t]*(?:(?:[-*+]|\d{1,9}\.)[ \t]+)?(?:\[([ xX])\][ \t]*)?"
    r"(?:todo|to[ \t-]do|action[ \t]item|action)[ \t]*:(.*)",
    re.IGNORECASE,
)
_ITEM = re.compile(r"[ \t]*(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$)")
_FENCE = re.compile(r"[ \t]{0,3}(`{3,}|~{3,})")
_DUE_WORD = r"\b(?:by|before|due|until|deadline)\b"
# a deadline weekday ("by Friday"): dates.pin leaves a bare weekday alone, as it has no tense
_DUE_DAY = re.compile(
    rf"{_DUE_WORD}\s+(?:on\s+)?(monday|tuesday|wednesday|thursday|friday|"
    r"saturday|sunday)\b",
    re.IGNORECASE,
)
# a due word, then an ISO day, or a phrase of up to 4 words that pinning dated
_DUE = re.compile(
    rf"{_DUE_WORD}:?\s+(?:(\d{{4}}-\d\d-\d\d)\b|(?:[\w'’]+\s+){{1,4}}"
    r"\((\d{4}-\d\d-\d\d)(?: to (\d{4}-\d\d-\d\d))?\))",
    re.IGNORECASE,
)


def _plain(line: str) -> str:
    """A note line as a loop holds it: [[links]] as their text (embeds dropped), secrets
    redacted, as the import writes the note's page."""
    from keepfold import sources

    return sources.scrub(sources._WIKI.sub(lambda m: "" if m[1] else m[3] or m[2], line)).strip()


def _pin_due_days(text: str, day: dt.date) -> str:
    """ "by Friday" -> "by Friday (2026-11-27)": the first such day on or after `day`."""
    from keepfold import dates

    def one(m):
        if dates._DATED.match(text, m.end()):  # "by Friday, 27 Nov" or pinned already
            return m[0]
        ahead = (dates._WEEKDAYS.index(m[1].lower()) - day.weekday()) % 7
        return f"{m[0]} ({(day + dt.timedelta(days=ahead)).isoformat()})"

    return _DUE_DAY.sub(one, text)


def _cut(text: str) -> str:
    text = " ".join(text.split())
    if len(text) <= TITLE_CHARS:
        return text
    return text[: TITLE_CHARS - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def todos(text: str, day: dt.date) -> list[dict]:
    """The to-do lines of a note's text (frontmatter already off): {line, title, due, done}.
    A line is one when, after indentation, a list marker (-, *, +, 1.) and a checkbox ([ ],
    [x]), it starts with TODO:, To do:, To-do:, Action: or Action item: (any case; the colon is
    required); never in a fenced or indented code block. The title is the rest, its relative
    dates pinned against `day` (dates.pin, and a deadline weekday), whitespace collapsed, cut
    at a word to TITLE_CHARS with "…"; `due` is the day after by/before/due/until/deadline (an
    ISO day or a pinned one); `done` when the box is ticked. An empty rest is no to-do."""
    from keepfold import dates

    out, fence, code, blank, in_list = [], "", False, True, False
    for raw in text.splitlines():
        if fence:
            s = raw.strip()
            if s.startswith(fence) and not s.strip(fence[0]):
                fence = ""
            continue
        if m := _FENCE.match(raw):
            fence, blank = m.group(1), False
            in_list = in_list and raw[:1] in " \t"  # a fence at the margin ends a list
            continue
        if not raw.strip():
            blank = True
            continue
        wide = raw.expandtabs(4)
        indent = len(wide) - len(wide.lstrip())
        # an indented code block starts after a blank line, never inside a list
        code = indent >= 4 and (blank or code) and not in_list
        was_blank, blank = blank, False
        if code:
            continue
        if _ITEM.match(raw):
            in_list = True
        elif indent == 0 and was_blank:
            in_list = False
        if entry := _todo_entry(raw, day, dates):
            out.append(entry)
    return out


def _todo_entry(raw: str, day: dt.date, dates) -> dict | None:
    """The to-do a non-code line holds ({line, title, due, done}), else None (not one, or no
    words after the marker)."""
    m = _TODO.match(raw)
    if not m:
        return None
    line, rest = _plain(raw), _plain(m[2])
    if not rest:
        return None
    pinned = dates.pin(_pin_due_days(rest, day), day)
    d = _DUE.search(pinned)
    due = parse_day(d[1] or d[3] or d[2]) if d else None
    return {
        "line": line,
        "title": _cut(pinned),
        "due": due and due.isoformat(),
        "done": m[1] in ("x", "X"),
    }


def _exam_kind(title: str) -> str | None:
    """The assessment kind a to-do's words name (interview, oa, test), else None."""
    t = title.casefold()
    for kind, words in (
        ("interview", "interviews?"),
        ("oa", "oas?|online assessments?|aptitude"),
        ("test", "exams?|tests?|quiz(?:zes)?"),
    ):
        if re.search(rf"\b(?:{words})\b", t):
            return kind
    return None


def _fold(title: str) -> str:
    """A loop title for matching (claims.norm's folding), its pinned days out, so a note
    re-imported on another day still matches."""
    from keepfold import claims, dates

    # shortcut: a title cut at TITLE_CHARS after a pinned day may fold differently on another
    # day; match on the line's text before pinning if long dated to-dos double up
    return claims.norm(dates.unpin(title)).rstrip("…").rstrip()


def _origin(vault: Vault, pid: str, labels: set[str]) -> str:
    """The `From:` origin of the notes import page `pid`, else ""."""
    from keepfold import sources
    from keepfold.vault import VaultError

    try:
        text = vault.path_for("resource", pid).read_text("utf-8", errors="replace")
    except OSError, VaultError:
        return ""
    m = sources.HEADER.search(text)
    return m.group(3) if m and m.group(3) and m.group(1) in labels else ""


def _known(vault: Vault) -> dict:
    """("p", page id, folded title) and ("o", that page's origin, folded title) -> {id,
    status} of every loop, by its `related` pages: a to-do matches a loop from the same page,
    or (the second page of a hand-edited note) from a page of the same note file."""
    from keepfold import importers
    from keepfold.index import _edge_targets

    labels, origins, out = set(importers.LABELS.values()), {}, {}
    for n in (*read_notes(vault, "loop"), *read_notes(vault, "assessment")):
        # an assessment's outcome is never "open", so a ticked to-do never touches it
        rec = {
            "id": n.id,
            "status": str(n.fields.get("status") or n.fields.get("outcome") or "open"),
        }
        f = _fold(str(n.fields.get("title") or ""))
        for pid in _edge_targets(n.fields.get("related")):
            if pid not in origins:
                origins[pid] = _origin(vault, pid, labels)
            out.setdefault(("p", pid, f), rec)
            if origins[pid]:
                out.setdefault(("o", origins[pid], f), rec)
    return out


def _recent_day(day: dt.date) -> bool:
    """Whether a note's day is within LOOP_DAYS of today (the local day)."""
    from keepfold.events import local_day

    return (dt.date.fromisoformat(local_day(dt.datetime.now(dt.UTC))) - day).days <= LOOP_DAYS


def _skip_reason(t: dict, exam: bool, r: dict) -> str | None:
    """The run counter a new to-do is skipped under (unsafe, or past MAX_LOOPS), else None."""
    from keepfold import claims

    if claims.unsafe(t["line"]):
        return "loops_unsafe"
    if not exam and r.get("loops", 0) >= MAX_LOOPS:
        return "loops_over"
    return None


def _close_loop(vault: Vault, hit: dict) -> None:
    """Set an open loop's status to done; a page that broke or went meanwhile is left alone."""
    try:
        vault.set_field("loop", hit["id"], "status", "done")
        hit["status"] = "done"
    except VaultError:  # the loop's page broke or went meanwhile
        pass


def _write_note(vault: Vault, kind: str, nid: str, fields: dict, body: str, r: dict) -> bool:
    """Create a note a to-do made; False and a loops_unsafe count when the write is refused."""
    try:
        vault.create_note(kind, nid, fields, body)
    except VaultError:  # a secret the write scan refuses, or the id taken meanwhile
        r["loops_unsafe"] = r.get("loops_unsafe", 0) + 1
        return False
    return True


def _remember(known: dict, pid: str, origin: str, f: str, rec: dict) -> None:
    """Index a new loop or assessment under its page and, when it has one, its origin."""
    known[("p", pid, f)] = rec
    if origin:
        known[("o", origin, f)] = rec


def _make_assessment(vault, known, taken, t, f, pid, origin, private, r) -> None:
    """Write the pending assessment an exam-like to-do makes, and index it."""
    from keepfold import sources
    from keepfold.catalog import slugify

    fields = {
        "title": t["title"],
        "outcome": "pending",
        "related": [f"[[{pid}]]"],
        **({"kind": k} if (k := _exam_kind(t["title"])) else {}),
        **({"date": t["due"]} if t["due"] else {}),
        **({"private": True} if private else {}),
    }
    aid = sources._free_id(vault, (slugify(t["title"]) or "test")[:81].rstrip("-."), taken)
    body = f"# {t['title']}\n\nFrom [[{pid}]]: {t['line']}\n"
    if not _write_note(vault, "assessment", aid, fields, body, r):
        return
    _remember(known, pid, origin, f, {"id": aid, "status": "pending"})
    r["loops_exam"] = r.get("loops_exam", 0) + 1


def _make_loop(vault, known, taken, t, f, it, pid, origin, private, r) -> None:
    """Write the open commitment loop a new to-do makes, and index it."""
    from keepfold import sources
    from keepfold.catalog import slugify

    fields = {
        "title": t["title"],
        "kind": "loop",
        "loop_type": "commitment",
        "status": "open",
        "related": [f"[[{pid}]]"],
        "date": it.date,
        **({"due": t["due"]} if t["due"] else {}),
        **({"private": True} if private else {}),
    }
    lid = sources._free_id(vault, (slugify(t["title"]) or "todo")[:81].rstrip("-."), taken)
    # the loop is private whenever its page is, so the link never leaks it
    if not _write_note(vault, "loop", lid, fields, f"From [[{pid}]]: {t['line']}\n", r):
        return
    _remember(known, pid, origin, f, {"id": lid, "status": "open"})
    r["loops"] = r.get("loops", 0) + 1


def _settle_todo(vault, known, taken, t, it, pid, origin, private, recent, r) -> None:
    """Settle one to-do: close its loop when ticked, else make its new loop or assessment."""
    f = _fold(t["title"])
    hit = known.get(("p", pid, f)) or (origin and known.get(("o", origin, f)))
    if hit:
        if t["done"] and hit["status"] == "open":
            _close_loop(vault, hit)
        return
    if t["done"] or not recent:
        return
    exam = exam_title(t["title"]) and not PREP_VERB.match(t["title"])
    why = _skip_reason(t, exam, r)
    if why:
        r[why] = r.get(why, 0) + 1
    elif exam:  # an exam or interview itself is a pending assessment, not a loop
        _make_assessment(vault, known, taken, t, f, pid, origin, private, r)
    else:
        _make_loop(vault, known, taken, t, f, it, pid, origin, private, r)


def from_notes():
    """The notes source's hook (sources.Source.made) for one import run or watch pass: each
    note page written or rewritten gives its to-do lines (`todos`) to open loops. A to-do that
    matches a loop (`_known`) is never added again; ticked, it closes that loop if still open
    (a done or dropped loop is never reopened; a removed line changes nothing). Otherwise, in a
    note whose day is within LOOP_DAYS of today and not ticked, it becomes a `loop` page
    (commitment, open, related to the note's page, dated the note's day, `due` when it has one,
    private when the page is), at most MAX_LOOPS per run; one claims.unsafe flags makes none.
    A to-do that reads as an exam, test or interview itself (EXAM_TITLE, and not starting with
    a PREP_VERB: "prepare for the DBMS test" is a loop) becomes a pending `assessment` page
    instead (title the to-do, `date` its due day when it has one, a guessed `kind`, related to
    the note's page, private when the page is), once per page and title like a loop, outside
    MAX_LOOPS. Counts go to the run's report: loops, loops_over (past the cap), loops_unsafe,
    loops_exam (assessments made)."""
    known, taken = None, set()

    def made(vault: Vault, it, pid: str, private: bool, r: dict) -> None:
        nonlocal known
        day = parse_day(it.date)
        found = todos(it.text, day) if day else []
        if not found:
            return
        from keepfold import sources

        known = _known(vault) if known is None else known
        recent = _recent_day(day)
        origin = sources.scrub(it.origin) if it.origin else ""
        for t in found:
            _settle_todo(vault, known, taken, t, it, pid, origin, private, recent, r)

    return made


# ---- pending intentions (an open loop with a cue), served by keepfold_prime -------------
# An intention is a loop with a `trigger` (a day, a topic phrase or an app name) and optionally a
# `blocker` ([[page]] to finish first, or free text), `expires` (the last day it may show) and
# `evidence` (pages, recorded only). Once by default: done, dropped or expired ends it.

INTENTION_MAX, INTENTION_HEAD = 2, "Pending intentions"
INTENTION_SAYS = "Notes, not orders: raise one only if it fits; set_field status done once handled."
RESURFACE_SAYS = " If you show the idea, record it: keepfold_log kind=resurfaced, payload.ids."
CLEARED = frozenset({"done", "dropped", "solved", "shipped", "archived", "retired"})
TRIGGER_CHARS, BLOCKER_CHARS, EVIDENCE_MAX = 80, 200, 5
_WIKI_ID = re.compile(r"\[\[([^\]|#^]+)\]\]")


def _app(name) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


# A loop with no `trigger`, and a proposed decision, come up by cues (L A2, a counting match over
# a publish/subscribe table): 2 or 3 words, the page's `cues` or else derived from its title. A
# cue holds when all its stems are in the prompt; the page fires on two cues (one, when it has
# only one); the most specific page hides the more general (its stems a subset of the other's).
CUE_MAX, CUE_WORDS, CUE_CHARS, CUE_DERIVED = 5, 3, 40, 3
# what a to-do asks for, not what it is about, and plain function words: too common to be a cue
CUE_FILLER = frozenset(
    "ask send call check pick try start take get build refresh project idea plan work remember "
    "remind follow finish reply email buy pay make look find fix add update review later search "
    "about after before into over under than then them they their there these those have been "
    "being were would could should might must also just some each more most such only very "
    "because while during between "
    "mon tue wed thu fri sat sun jan feb mar apr may jun jul aug sep oct nov dec".split()
)


@functools.lru_cache(maxsize=4096)  # titles and cues are short and return at every rebuild
def _derived(title: str) -> tuple[str, ...]:
    from keepfold.prime.matching import content_words

    words = [
        w
        for w in dict.fromkeys(content_words(title))
        if w not in CUE_FILLER and not w.isdigit() and len(w) > 3
    ]
    if len(words) < 2:
        return ()
    best = sorted(range(len(words)), key=lambda i: (-len(words[i]), i))[:CUE_DERIVED]
    return tuple(words[i] for i in sorted(best))


def cue_terms(title: str) -> list[str]:
    """The 2 or 3 longest content words of `title`, in its order: the cues a page gets when
    nobody names any. None when it holds fewer than two (one word is too weak a cue)."""
    return list(_derived(title))


@functools.lru_cache(maxsize=4096)
def _stems_of(cue: str) -> frozenset[str]:
    from keepfold.prime.matching import stems

    return stems(cue)


def stored_cues(value) -> list[str]:
    """A page's `cues` field as lower-case one-line texts (a list, or one string)."""
    items = value if isinstance(value, list) else [value] if isinstance(value, str) else []
    return [c for c in (" ".join(str(i).lower().split()) for i in items) if c]


def _cue_stems(f: dict, title: str) -> list[tuple[str, frozenset[str]]]:
    """A page's cues as (text, stems): its own `cues`, else those derived from `title`; a cue of
    no content word is dropped."""
    return [(t, s) for t in stored_cues(f.get("cues")) or _derived(title) if (s := _stems_of(t))]


def intentions(notes) -> list[dict]:
    """The candidates among `notes` (the index's id -> {kind, title, fields, body}): open loops,
    and proposed decisions, as {id, kind, title, trigger, blocker, expires, cues}. A loop with a
    `trigger` is cued by it; any other gets `cues` (see above). A page whose text fails
    claims.unsafe is left out. The caller keeps this while no page changes."""
    from keepfold import claims

    rows = filter(None, (_intention_row(i, n) for i, n in notes.items()))
    return [
        r
        for r in rows
        if not claims.unsafe(
            " ".join([r["title"], r["trigger"], r["blocker"], *(t for t, _ in r["cues"])])
        )
    ]


def _intention_row(i: str, n: dict) -> dict | None:
    """The row of page `i` when it is an open loop or a proposed decision with a trigger or a
    cue, else None."""
    f = n["fields"]
    open_loop = n["kind"] == "loop" and str(f.get("status") or "open") == "open"
    if not (open_loop or (n["kind"] == "decision" and f.get("status") == "proposed")):
        return None
    title = " ".join(str(n["title"] or i).split())
    trigger = " ".join(str(f.get("trigger") or "").split())
    row = {
        "id": i,
        "kind": n["kind"],
        "title": title,
        "trigger": trigger,
        "blocker": " ".join(str(f.get("blocker") or "").split()),
        "expires": parse_day(f.get("expires")),
        "cues": [] if trigger else _cue_stems(f, title),
    }
    return row if trigger or row["cues"] else None


def fired_by_cues(rows: list[dict], prompt: str) -> list[dict]:
    """The cued `rows` the prompt fires, most specific first, each with `trigger` set to the
    cues that matched. A counting match: each prompt stem bumps the counter of every cue that
    holds it; a cue holds when its counter reaches its stem count."""
    from collections import Counter

    from keepfold.prime.matching import stems

    table: dict[str, list[tuple[int, int]]] = {}
    for ri, r in enumerate(rows):
        for ci, (_, ss) in enumerate(r["cues"]):
            for s in ss:
                table.setdefault(s, []).append((ri, ci))
    counts = Counter(c for s in stems(prompt) for c in table.get(s, ()))
    held: dict[int, list[int]] = {}
    for (ri, ci), n in sorted(counts.items()):
        if n == len(rows[ri]["cues"][ci][1]):
            held.setdefault(ri, []).append(ci)
    fire = {ri: cs for ri, cs in held.items() if len(cs) >= min(2, len(rows[ri]["cues"]))}
    covers = {
        ri: frozenset().union(*(rows[ri]["cues"][ci][1] for ci in cs)) for ri, cs in fire.items()
    }
    shown = [ri for ri in fire if not any(covers[ri] < covers[o] for o in fire)]
    shown.sort(key=lambda ri: (-len(fire[ri]), -len(covers[ri]), rows[ri]["id"]))
    return [
        {**rows[ri], "trigger": ", ".join(rows[ri]["cues"][ci][0] for ci in fire[ri])}
        for ri in shown
    ]


def _cleared(blocker: str, notes) -> bool:
    """Is the blocker's `[[page]]` done or closed? Free text, or a page `notes` does not hold
    (gone, private or withheld), never is: the intention stays silent."""
    m = _WIKI_ID.fullmatch(blocker)
    n = m and notes.get(m[1])
    if not n:
        return False
    f = n["fields"]
    if n["kind"] == "assessment":
        return str(f.get("outcome") or "pending") != "pending"
    return str(f.get("status") or "") in CLEARED


def _silent(r: dict, day: dt.date, notes) -> bool:
    """Is the intention past its `expires` day, or held by a blocker that is not cleared?"""
    return bool(
        (r["expires"] and r["expires"] < day)
        or (r["blocker"] and not _cleared(r["blocker"], notes))
    )


def active_intentions(
    rows: list[dict], notes, today: str, prompt: str, client: str | None, limit: int = INTENTION_MAX
) -> list[dict]:
    """The `intentions` rows that are active now, at most `limit`: not expired (`expires` is
    its last day), blocker cleared, and the cue matches: a date trigger on or after its day, a
    topic phrase in `prompt` as whole words (any case), or an app name equal to `client`
    (case and punctuation ignored); with no trigger, the cues (`fired_by_cues`). Dated ones
    first, soonest first, then the topic and app ones by id, then the cued, most specific first."""
    day, text, app = dt.date.fromisoformat(today), prompt.casefold(), _app(client)
    dated, other, cued = [], [], []
    for r in rows:
        if _silent(r, day, notes):
            continue
        t = r["trigger"]
        if not t:
            cued.append(r)
        elif _DATE.match(t):
            if (when := parse_day(t)) and when <= day:
                dated.append((when, r["id"], r))
        elif (app and _app(t) == app) or re.search(
            rf"(?<!\w){re.escape(t.casefold())}(?!\w)", text
        ):
            other.append((r["id"], r))
    first = [r for *_, r in sorted(dated, key=lambda x: x[:2]) + sorted(other, key=lambda x: x[0])]
    return (first + fired_by_cues(cued, prompt))[:limit]


# ---- reminders: a loop's `remind_at`, delivered once by the app's `remind` routine ----

REMINDED = ".keepfold/reminded.json"  # loop id -> the `remind_at` already delivered (never pruned)


def _reminded(vault: Vault) -> dict:
    try:
        d = json.loads((vault.root / REMINDED).read_text("utf-8"))
    except OSError, ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _reminder(n, now: dt.datetime, sent: dict) -> dict | None:
    """`{id, title, remind_at}` when the loop note `n` is open, not private, has a `remind_at` at
    or before `now` (local, naive) and that time was not delivered yet; else None."""
    at = str(n.fields.get("remind_at") or "")
    when = parse_minute(at)
    gone = str(n.fields.get("status") or "open") != "open" or is_private(n)
    if when is None or when > now or gone or sent.get(n.id) == at:
        return None
    return {"id": n.id, "title": str(n.fields.get("title") or n.id), "remind_at": at}


def due_reminders(vault: Vault, now: dt.datetime) -> list[dict]:
    """The reminders due at `now`, earliest first: a pure fold over the loop pages and
    REMINDED."""
    sent = _reminded(vault)
    rows = (_reminder(n, now, sent) for n in read_notes(vault, "loop"))
    return sorted((r for r in rows if r), key=lambda r: (r["remind_at"], r["id"]))


def send_reminders(vault: Vault, now: dt.datetime, send) -> int:
    """Deliver each due reminder once with `send(row)`; the number delivered. Each loop is read
    again just before it goes: one done, dropped, made private, re-timed, forgotten or already
    reminded since the fold is skipped. The reminder is marked first, so a crash between the mark
    and `send` loses it rather than repeating it."""
    count = 0
    for due in due_reminders(vault, now):
        try:
            fresh = vault.read("loop", due["id"])
        except VaultError:  # the page is gone: forgotten or deleted
            continue
        sent = _reminded(vault)
        if row := _reminder(fresh, now, sent):
            sent[row["id"]] = row["remind_at"]
            vault.write_text(vault.root / REMINDED, json.dumps(sent, indent=1) + "\n")
            send(row)
            count += 1
    return count
