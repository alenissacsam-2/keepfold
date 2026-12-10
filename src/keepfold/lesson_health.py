"""R82 L3: lesson health, a pure fold over the live `lesson_outcome` log events (nothing is
stored), the order prime serves matching playbooks in, and the provenance suffix on a served
line. CLAUDE.md wins over HARNESS2 §3: no weighting by `source`, every live outcome counts the
same whoever logged it. `grader.client` is server-stamped, `grader.model` self-reported, and both
are untrusted text when shown (`suffix`: plain, clipped, at most 3 clients named)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from keepfold import foldcache, lessons, origin, render
from keepfold.events import LESSON_VERDICTS, kind_key, live

KIND = "lesson_outcome"
RECENT = 10  # verdicts kept, oldest first
NAME_MAX, NAMED = 24, 3  # chars of a client name, clients named in a suffix
UNKNOWN = "unknown"
SPEC = foldcache.Spec("lesson.health", ("keepfold.lesson_health",),
                      frozenset({f"log:{KIND}", "void"}), "none", False)


@dataclass(frozen=True)
class Health:
    counts: dict  # verdict -> n, all four verdicts present
    by_client: dict  # grader.client -> {verdict: n}
    by_model: dict  # grader.model -> {verdict: n}
    last_day: str  # the day of the last use ("" when no event had one)
    recent: tuple  # the last RECENT verdicts in order

    @property
    def score(self) -> int:
        return self.counts["helped"] - self.counts["hurt"]

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def _bump(table: dict, key: str, verdict: str) -> None:
    table.setdefault(key, dict.fromkeys(LESSON_VERDICTS, 0))[verdict] += 1


def health(events) -> dict[str, Health]:
    """{playbook id: Health} over the live `lesson_outcome` events in `events` (events.live: a
    voided one is gone). An event with an unknown verdict or no playbook id is skipped."""
    raw: dict[str, list] = {}
    for e in live(events):
        if kind_key(e) != f"log:{KIND}":
            continue
        p = e["payload"]
        pid, verdict = p.get("playbook"), p.get("verdict")
        if not isinstance(pid, str) or verdict not in LESSON_VERDICTS:
            continue
        g = e.get("grader") if isinstance(e.get("grader"), dict) else {}
        client, model = (str(g.get(k) or UNKNOWN) for k in ("client", "model"))
        d = raw.setdefault(pid, [dict.fromkeys(LESSON_VERDICTS, 0), {}, {}, "", []])
        d[0][verdict] += 1
        _bump(d[1], client, verdict)
        _bump(d[2], model, verdict)
        d[3] = max(d[3], str(e.get("day") or ""))
        d[4].append(verdict)
    return {pid: Health(c, bc, bm, day, tuple(rec[-RECENT:]))
            for pid, (c, bc, bm, day, rec) in raw.items()}


foldcache.memo(SPEC, lambda evs, ctx: health(evs))


def cached(view) -> dict[str, Health]:
    """`health` over a log View: a K memo (R72) of the outcome and void events; a caller must
    not mutate the result."""
    return foldcache.get(view, SPEC, None)


def cue_hits(body: str, want: set[str]) -> int:
    """How many of the prompt's content words `want` the page's `## Cue` section holds (0 for a
    page without one)."""
    cue = lessons.sections(body).get("Cue", "").lower()
    return sum(t in cue for t in want)


def rank(rows: list, health_of: dict, cues: dict) -> list:
    """`rows` ([(page id, ...)]) best first: net-negative last, then cue match, then score, then
    the last use day, then the order given (stable). `cues`: {id: cue_hits}. A page with no
    outcomes keeps its place among equals; none is dropped."""
    out = list(rows)
    out.sort(key=lambda r: (health_of.get(r[0]).last_day if r[0] in health_of else ""),
             reverse=True)
    out.sort(key=lambda r: health_of[r[0]].score if r[0] in health_of else 0, reverse=True)
    out.sort(key=lambda r: cues.get(r[0], 0), reverse=True)
    out.sort(key=lambda r: r[0] in health_of and health_of[r[0]].score < 0)
    return out


def _name(raw: str) -> str:
    return origin.neutral(render.plain(raw, NAME_MAX))


def _app(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def suffix(h: Health | None, client: str | None = None) -> str:
    """`(helped 4 in Claude, 1 in Gemini; hurt 1)` for a lesson with outcomes, else "". When all
    outcomes came from one client and `client` (the current app) is another, the counts are
    unnamed and the suffix ends `tested in <it> only`. Names are plain text, clipped."""
    if h is None or not h.total:
        return ""
    c = h.counts
    only = len(h.by_client) == 1
    solo = next(iter(h.by_client)) if only else None
    foreign = only and bool(_app(client or "")) and _app(solo) != _app(client or "")
    helped = sorted(((n["helped"], k) for k, n in h.by_client.items() if n["helped"]),
                    key=lambda x: (-x[0], x[1]))
    parts = []
    if c["helped"]:
        parts.append("helped " + (str(c["helped"]) if foreign else ", ".join(
            f"{n} in {_name(k)}" for n, k in helped[:NAMED])))
    if c["hurt"]:
        parts.append(f"hurt {c['hurt']}")
    if not parts:
        parts.append(f"tried {h.total}, no clear effect")
    text = "; ".join(parts)
    return f" ({text}{f'; tested in {_name(solo)} only' if foreign else ''})"


def says() -> str:
    """The sentence prime adds to the playbook instruction: log the outcome when the task ends."""
    return (f" At the end log keepfold_log(kind='{KIND}', payload={{'playbook': <id>, "
            f"'verdict': {'|'.join(LESSON_VERDICTS)}}}).")
