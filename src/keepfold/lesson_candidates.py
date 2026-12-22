"""Lesson candidates for `keepfold_reflect(action="lessons")`. A pure fold over events:
no I/O, no write, no model. The AI proposes each candidate as a playbook (the lessons.py shape)
and the owner approves it in Review; nothing here confirms or serves a lesson.

Four sources, in this order (the cap of 5 drops the last first):
- an owner correction in this session: a `spot_check` log whose verdict flipped a model-graded
  answer (the regrade is the evidence), or a confirmed `keepfold_patch` that supersedes or updates
  a claim line an AI wrote (tier agent or exposed). A `void` is not used: `events.live` drops the
  void and its target, so no live event id is left to cite. A `remap` is a CLI event, never a
  session's.
- an open mistake that repeats: a mistake id (else a concept) missed in this session and at least
  once before in the last 30 days, and still open (the mistake is open in the fold; a concept's
  latest verdict is not correct).
- a fix that worked: a miss on a concept in this session, a correct answer on it later in the
  same session.
- a way of working seen again and again: a kind of task (`procedures.fold`) with 3 or more runs
  in 90 days and a tool used in half of them, that no playbook covers (a waiting, confirmed or
  retired one, so a rejected proposal is not made twice). The candidate also holds `tools`, the
  names in rate order for `## Tools`; the owner confirms it in Review, as for any playbook.
  It comes from the whole log, not this session's events.

`cue` is built from page titles and tags only (`label`, which returns None for a private, hidden
or unknown page, so that page feeds nothing); the caller frames it as note text. `why` is fixed
text and numbers. `evidence` holds ids of events `events.live` still returns and that no forget
redacted. `verdict_hint` is "confounded" unless the fix is clean (one miss, one named mistake at
most, then a correct answer); the other verdict words are never hinted here (prefer confounded).
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import date, timedelta

from keepfold import procedures, render
from keepfold.events import LESSON_VERDICTS, kind_key, live
from keepfold.prime import matching
from keepfold.tombstone import MARK

CAP = 5
DAYS = 30
EVIDENCE_MAX = 6
NEXT = (
    "Propose each candidate as a playbook with keepfold_add (kind note, tag playbook; "
    "sections Cue, Steps, Pitfalls, Done when, Evidence citing the evidence ids, Confidence), "
    "unconfirmed. Say the owner approves it in Review; nothing here confirms or serves a "
    "lesson. Skip any candidate whose cue does not read as one repeatable situation. A "
    "candidate with `tools` is a way the owner works: write each name as a `- <name>` line under "
    "`## Tools`, in that order, and cite its evidence ids."
)
NONE_NEXT = "No lesson candidates in this session."
_MISS = ("wrong", "partial")
_AI_TIERS = ("agent", "exposed")
HELPED, CONFOUNDED = LESSON_VERDICTS[0], LESSON_VERDICTS[3]  # the verdict words, never retyped
CUE_WORDS = 6  # most task words a routine's cue holds

Label = Callable[[str], "tuple[str, list[str]] | None"]


def _cue(label: Label, key: str) -> str | None:
    got = label(key)
    if got is None:
        return None
    title, tags = got
    tags = [render.plain(str(t), 30) for t in tags if str(t).strip()][:4]
    return f"{render.plain(str(title), 80)}" + (f" [{', '.join(tags)}]" if tags else "")


def _concept(e: dict) -> str | None:
    """The `concept:<id>` a grade or self-report landed on."""
    o = e.get("object")
    return o if isinstance(o, str) and o.startswith("concept:") else None


def _verdict(e: dict) -> str | None:
    pl = e.get("payload") if isinstance(e.get("payload"), dict) else {}
    v = e.get("verdict")
    if v is None and pl.get("kind") == "self_report":
        v = pl.get("verdict")
    return v if e.get("kind") in ("grade", "log") else None


def _graded(evs: list[dict]) -> list[tuple[dict, str, str]]:
    """(event, concept key, verdict) of each graded event, in log order."""
    return [(e, c, v) for e in evs if (c := _concept(e)) and (v := _verdict(e))]


def _usable(e: dict) -> bool:
    return MARK not in json.dumps(e, default=str)  # a forgotten event is not evidence


def corrections(session: list[dict], live_all: list[dict], label: Label) -> list[dict]:
    out = []
    old_tier: dict[tuple, str] = {}  # (page, claim id) -> the tier of the line's latest write
    for e in live_all:
        c = (e.get("payload") or {}).get("change") if e.get("kind") == "change" else None
        if isinstance(c, dict) and c.get("tier") and c.get("claim"):
            for cid in c["claim"] if isinstance(c["claim"], list) else [c["claim"]]:
                old_tier[(c.get("id"), cid)] = c["tier"]
    for e in reversed(session):
        pl = e.get("payload") if isinstance(e.get("payload"), dict) else {}
        if (
            e.get("kind") == "log"
            and pl.get("kind") == "spot_check"
            and pl.get("was")
            and pl.get("verdict") != pl.get("was")
        ):
            regrade = next(
                (
                    r
                    for r in session
                    if (r.get("payload") or {}).get("regrade_of") == pl.get("event")
                ),
                None,
            )
            key = _concept(regrade) if regrade else None
            ids = [e["id"], regrade["id"]] if regrade else []
            why = "The owner corrected a model-graded verdict in this session."
        elif e.get("kind") == "change" and isinstance(pl.get("change"), dict):
            c = pl["change"]
            pairs = [
                u
                for u in [c.get("update_of"), *(c.get("supersedes") or [])]
                if isinstance(u, dict) and isinstance(u.get("claim"), str)
            ]
            ai = any(old_tier.get((u.get("page"), u["claim"])) in _AI_TIERS for u in pairs)
            if c.get("tool") != "patch" or c.get("tier") != "confirmed" or not ai:
                continue
            key, ids = f"me:{c.get('id')}", [e["id"]]
            why = "The owner confirmed a line that replaces one an AI wrote."
        else:
            continue
        cue = _cue(label, key) if key else None
        if cue and all(_usable(x) for x in session if x["id"] in ids):
            out.append({"cue": cue, "why": why, "evidence": ids, "verdict_hint": CONFOUNDED})
    return out


def repeats(
    session: list[dict],
    live_all: list[dict],
    sid: str,
    today: str,
    open_ids: set[str],
    label: Label,
) -> list[dict]:
    since = (date.fromisoformat(today) - timedelta(days=DAYS)).isoformat()
    last: dict[str, str] = {}  # concept key -> its latest verdict anywhere
    for _, c, v in _graded(live_all):
        last[c] = v
    seen: dict[str, tuple[list[str], list[str]]] = {}  # key -> (session miss ids, earlier ids)
    for e in live_all:
        if e.get("kind") != "grade" or e.get("verdict") not in _MISS:
            continue
        here = e.get("session") == sid
        if not here and not (e.get("day") or "") >= since:
            continue
        keys = [f"mistake:{m}" for m in e.get("mistakes") or [] if m in open_ids]
        if not e.get("mistakes") and (c := _concept(e)) and last.get(c) not in (None, "correct"):
            keys = [c]
        for k in keys:
            seen.setdefault(k, ([], []))[0 if here else 1].append(e["id"])
    out = []
    for k, (now, before) in seen.items():
        cue = _cue(label, k) if now and before else None
        ids = [*now[-2:], *before[-2:]]
        by_id = {x["id"]: x for x in live_all}
        if cue and all(_usable(by_id[i]) for i in ids):
            out.append(
                {
                    "cue": cue,
                    "why": f"Missed {len(now) + len(before)} times in {DAYS} days and still open.",
                    "evidence": ids,
                    "verdict_hint": CONFOUNDED,
                }
            )
    return out


def fixes(session: list[dict], label: Label) -> list[dict]:
    out = []
    g = _graded([e for e in session if e.get("kind") in ("grade", "log")])
    for i, (miss, c, v) in enumerate(g):
        if v not in _MISS:
            continue
        fix = next((e for e, c2, v2 in g[i + 1 :] if c2 == c and v2 == "correct"), None)
        cue = _cue(label, c) if fix else None
        if not cue or not (_usable(miss) and _usable(fix)):
            continue
        misses = [1 for _, c2, v2 in g if c2 == c and v2 in _MISS]
        clean = len(misses) == 1 and len(miss.get("mistakes") or []) <= 1
        out.append(
            {
                "cue": cue,
                "why": "A miss was followed by a correct answer in this session.",
                "evidence": [miss["id"], fix["id"]],
                "verdict_hint": HELPED if clean else CONFOUNDED,
            }
        )
    return out


def _common_words(tasks: list[str]) -> list[str]:
    """The content words that at least half of `tasks` hold, most shared first, then A to Z."""
    count = Counter(w for t in tasks for w in set(matching.content_words(t)))
    need = (len(tasks) + 1) // 2
    return sorted((w for w, n in count.items() if n >= need), key=lambda w: (-count[w], w))[
        :CUE_WORDS
    ]


def routines(live_all: list[dict], today: str, filed: Iterable[procedures.Procedure]) -> list[dict]:
    """One candidate per kind of task the owner's AI apps keep doing the same way and no page
    of `filed` (every playbook, retired ones too) covers. Its cue is the words most of its tasks
    share, or the kind key when no run named a task; one with a single shared word is too vague
    to match its own runs again and is skipped."""
    filed = list(filed)
    skill = [e for e in live_all if kind_key(e) == f"log:{procedures.KIND}" and _usable(e)]
    out = []
    for kid, kind in procedures.fold(procedures.runs(skill), filed, today).items():
        key = kid.removeprefix(procedures.UNFILED)
        mine = matching.stems(key)
        words = _common_words([r.task for r in kind.members])
        named = any(r.task for r in kind.members)
        ids = [r.id for r in kind.members if r.id][-EVIDENCE_MAX:]
        if (
            kind.confirmed  # a filed page covers it
            or kind.runs < procedures.MIN_RUNS
            or not (ids and kind.tools)  # no tool at half the runs: nothing usual
            or not (len(words) >= procedures.CUE_SHARED or not named)
            or any(mine and mine <= matching.stems(p.cue) for p in filed)
        ):
            continue
        tools = sorted(kind.tools, key=lambda t: (-t.rate, -t.uses, t.name))
        out.append(
            {
                "cue": " ".join(words) if named else f"Tasks filed as {render.plain(key, 60)}",
                "why": f"The same tools in {kind.runs} similar tasks in the last "
                f"{procedures.WINDOW_DAYS} days.",
                "evidence": ids,
                "verdict_hint": CONFOUNDED,
                "tools": [t.name for t in tools],
            }
        )
    return out


def candidates(
    session_events: list[dict],
    all_events: list[dict],
    sid: str,
    today: str,
    open_ids: set[str],
    label: Label,
    filed: Iterable[procedures.Procedure] = (),
) -> list[dict]:
    """At most CAP `{cue, why, evidence, verdict_hint}` (a routine adds `tools`).
    `session_events`: the session's own events
    (`EventLog.iter_events(session=sid)`); `all_events`: the whole log, for voids and the 30 days.
    `label(key)`: (title, tags) of `concept:<id>`, `mistake:<id>` or `me:<page>`, None for one that
    is private, hidden or unknown. `filed`: a Procedure of each playbook page, retired ones too."""
    voided = {e.get("ref") for e in all_events if e.get("kind") == "void"}
    live_all = live(all_events)
    mine = [
        e
        for e in session_events
        if e.get("kind") != "void" and e.get("id") not in voided and e.get("session") == sid
    ]
    found = [
        *corrections(mine, live_all, label),
        *repeats(mine, live_all, sid, today, open_ids, label),
        *fixes(mine, label),
        *routines(live_all, today, filed),
    ]
    seen, out = set(), []
    for c in found:  # one candidate per cue and source reason, the first (newest) wins
        if (c["cue"], c["why"]) not in seen:
            seen.add((c["cue"], c["why"]))
            out.append(c)
    return out[:CAP]
