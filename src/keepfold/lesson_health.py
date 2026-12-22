"""Lesson health, a pure fold over the live `lesson_outcome` log events (nothing is
stored), the order prime serves matching playbooks in, and the provenance suffix on a served
line. No weighting by `source`: every live outcome counts the
same whoever logged it. `grader.client` is server-stamped, `grader.model` self-reported, and both
are untrusted text when shown (`suffix`: plain, clipped, at most 3 clients named)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from keepfold import foldcache, lessons, origin, render
from keepfold.events import LESSON_VERDICTS, kind_key, live
from keepfold.vault import ID_RE, VaultError, is_private, read_notes

KIND = "lesson_outcome"
RECENT = 10  # verdicts kept, oldest first
NAME_MAX, NAMED = 24, 3  # chars of a client name, clients named in a suffix
UNKNOWN = "unknown"
SPEC = foldcache.Spec(
    "lesson.health", ("keepfold.lesson_health",), frozenset({f"log:{KIND}", "void"}), "none", False
)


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
    return {
        pid: Health(c, bc, bm, day, tuple(rec[-RECENT:]))
        for pid, (c, bc, bm, day, rec) in raw.items()
    }


foldcache.memo(SPEC, lambda evs, ctx: health(evs))


def cached(view) -> dict[str, Health]:
    """`health` over a log View: a memo of the outcome and void events; a caller must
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
    out.sort(key=lambda r: health_of.get(r[0]).last_day if r[0] in health_of else "", reverse=True)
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
    helped = sorted(
        ((n["helped"], k) for k, n in h.by_client.items() if n["helped"]),
        key=lambda x: (-x[0], x[1]),
    )
    parts = []
    if c["helped"]:
        parts.append(
            "helped "
            + (
                str(c["helped"])
                if foreign
                else ", ".join(f"{n} in {_name(k)}" for n, k in helped[:NAMED])
            )
        )
    if c["hurt"]:
        parts.append(f"hurt {c['hurt']}")
    if not parts:
        parts.append(f"tried {h.total}, no clear effect")
    text = "; ".join(parts)
    return f" ({text}{f'; tested in {_name(solo)} only' if foreign else ''})"


def says() -> str:
    """The sentence prime adds to the playbook instruction: log the outcome when the task ends."""
    return (
        f" At the end log keepfold_log(kind='{KIND}', payload={{'playbook': <id>, "
        f"'verdict': {'|'.join(LESSON_VERDICTS)}}})."
    )


# ---- retirement (what prime does not serve, and the owner's Retire) -----------------

KEEP = "lessons-health"  # id of the Review Keep's `dismiss` change (holds the playbook id's hash)
LAST, HURT_MIN = 5, 2  # rule (a): the last LAST outcomes since a Keep hold HURT_MIN hurt or more
FORGOTTEN, UNDONE = "its evidence was forgotten", "its evidence was undone"
PAST = "Past"


def _tags(fields) -> list:
    t = fields.get("tags")
    return t if isinstance(t, list) else [t]


def refs(text: str) -> list[str]:
    """The pages `[[linked]]` in `text`, once each (`[[folder/id]]` is its id)."""
    return list(dict.fromkeys(r.strip().rsplit("/", 1)[-1] for r in lessons._LINK.findall(text)))


def _since_keep(events, want: set[str]) -> dict[str, list[str]]:
    """{playbook id: its live verdicts logged after its last Keep, oldest first} for `want`.
    A Keep is a live `dismiss` change on KEEP holding the id's hash (review.text_hash)."""
    from keepfold.review import text_hash

    hashes = {text_hash(p): p for p in want}
    out: dict[str, list[str]] = {p: [] for p in want}
    for e in live(events):
        p = e.get("payload") if isinstance(e.get("payload"), dict) else {}
        if kind_key(e) == f"log:{KIND}":
            if p.get("playbook") in out and p.get("verdict") in LESSON_VERDICTS:
                out[p["playbook"]].append(p["verdict"])
        elif e.get("kind") == "change":
            c = p.get("change")
            if (
                isinstance(c, dict)
                and c.get("tool") == "dismiss"
                and c.get("id") == KEEP
                and c.get("hash") in hashes
            ):
                out[hashes[c["hash"]]] = []
    return out


def _hurt(verdicts: list[str]) -> str | None:
    last = verdicts[-LAST:]
    h, ok = last.count("hurt"), last.count("helped")
    if h > ok and h >= HURT_MIN:
        return f"hurt {h}, helped {ok} in the last {len(last)} uses"
    return None


def _gone(vault, body: str, evs: list[dict]) -> str | None:
    """Rule (b): why the `## Evidence` of `body` is gone, else None. Redaction (keepfold forget)
    leaves `[forgotten]` in a page's text and in an event's payload and a tombstone `i:` entry
    for a page's id; an undone event is a `void` target. A cited id that never existed, or a page
    the owner deleted by hand, is not a reason (the stale_lesson lint names those)."""
    from keepfold import tombstone

    ev = lessons.sections(body).get("Evidence", "")
    if tombstone.MARK in ev:
        return FORGOTTEN
    ids = set(lessons._EVENT.findall(ev))
    if ids:
        voided = {e.get("ref") for e in evs if e.get("kind") == "void"}
        for e in evs:
            if e.get("id") in ids and e.get("kind") != "void":
                if tombstone.MARK in json.dumps(e.get("payload"), default=str):
                    return FORGOTTEN
                if e["id"] in voided:
                    return UNDONE
    for ref in refs(ev):
        if (
            ID_RE.fullmatch(ref)
            and not any(vault.path_for(k, ref).is_file() for k in vault.KIND_DIRS)
            and tombstone.read(vault).has(*tombstone.id_entry(ref))
        ):
            return FORGOTTEN
    return None


def withheld(
    vault, events, today: str = "", ids: set[str] | None = None, health_of: dict | None = None
) -> dict[str, str]:
    """{playbook id: why it is not served}, a pure fold over the live `events` (nothing is stored;
    only the owner's Retire writes to a page). Rule (b), evidence forgotten or undone, wins over
    rule (a), hurt outweighing helped in the last LAST outcomes since the last Keep (a Keep does
    not reach (b)). `ids`: only those playbooks (prime's matches); `health_of`: `health(events)`
    when the caller holds it, so rule (a) reads the log only for a page with HURT_MIN hurt.
    `today` is for symmetry with the Review lists; the fold has no clock."""
    evs = list(events)
    health_of = health(evs) if health_of is None else health_of
    out: dict[str, str] = {}
    hurt = {
        p
        for p, h in health_of.items()
        if h.counts["hurt"] >= HURT_MIN and (ids is None or p in ids)
    }
    if hurt:
        out = {p: why for p, vs in _since_keep(evs, hurt).items() if (why := _hurt(vs))}
    for pid in ids if ids is not None else [n.id for n in _playbooks(vault)]:
        try:
            body = vault.read("note", pid).body
        except VaultError:
            continue
        if why := _gone(vault, body, evs):
            out[pid] = why
    return out


def _playbooks(vault) -> list:
    """The `note` pages tagged `playbook`, private ones too (a caller drops what it must)."""
    from keepfold.review import PLAYBOOK_TAG

    return [n for n in read_notes(vault, "note") if PLAYBOOK_TAG in _tags(n.fields)]


def filed(vault) -> list:
    """The `note` pages tagged `playbook` or `playbook-past` (a retired one stays on file): every
    lesson the owner was ever offered, so a proposal is not made twice."""
    from keepfold.review import PLAYBOOK_TAG

    tags = {PLAYBOOK_TAG, PLAYBOOK_TAG + "-past"}
    return [n for n in read_notes(vault, "note") if tags & set(_tags(n.fields))]


def retire(core, pid: str, why: str = "") -> dict:
    """The owner's Retire of playbook `pid`, through `core` (an tools.keepfold.Keepfold with
    `app_clicks`, so every write here is the owner's own): one session, so `keepfold undo` takes
    it all back. The page's tag `playbook` becomes `playbook-past` and `Retired <day>: <why, or
    the reason it was withheld>` joins its `## Past`, by keepfold_patch's own logged path. The
    page stays; tagging it `playbook` again revives it. VaultError for a page that is no
    playbook."""
    from keepfold.events import local_day
    from keepfold.review import PLAYBOOK_TAG

    v = core.vault
    tags = _tags(v.read("note", pid).fields)
    if PLAYBOOK_TAG not in tags:
        raise VaultError(
            "invalid_argument",
            f"{pid} is not a playbook (it has no `playbook` tag), so there is nothing to retire.",
        )
    core.sessions.require("patch", "retire a playbook")  # opens the session before the first write
    day = local_day(core._now())
    note = (
        " ".join(str(why).split())[:300]
        or withheld(v, core.log.iter_events(), day, {pid}).get(pid)
        or "retired by you"
    )
    core._ensure_section(pid, PAST, kind="note")
    v._edit_fields(
        "note", pid, {"tags": [PLAYBOOK_TAG + "-past" if t == PLAYBOOK_TAG else t for t in tags]}
    )
    out = core._call(
        "keepfold_patch",
        core.keepfold_patch,
        {
            "id": f"{v.KIND_DIRS['note']}/{pid}",
            "op": "append_to_section",
            "target": PAST,
            "text": f"Retired {day}: {note}",
            "user_confirmed": True,
        },
    )
    if "error" in out:
        raise VaultError(out["error"], out.get("message") or out["error"])
    return out


def listing(vault, events, today: str = "", private: bool = False) -> list[dict]:
    """One row per playbook for `keepfold lessons list`: {id, title (plain), served, reason (why
    not, else ""), counts (the four verdicts), last (the day of the last use), clients (at most
    NAMED names, most outcomes first, plain)}. A private page only with `private`. Not served:
    private, withheld (rule a or b), an agent's until the owner confirms it, or flagged unsafe."""
    from keepfold import prime

    evs = list(events)
    held = health(evs)
    rows = [n for n in _playbooks(vault) if private or not is_private(n)]
    ids = {n.id for n in rows}
    sick = withheld(vault, evs, today, ids, held)
    unconfirmed = prime.unconfirmed_notes(vault, ids, evs)
    unsafe = prime.withheld_playbooks(vault, ids, evs)
    out = []
    for n in sorted(rows, key=lambda n: n.id):
        h = held.get(n.id)
        why = (
            "private: never served"
            if is_private(n)
            else sick.get(n.id)
            or (
                "waiting for your confirmation"
                if n.id in unconfirmed
                else "flagged unsafe"
                if n.id in unsafe
                else ""
            )
        )
        by = sorted(((-sum(c.values()), k) for k, c in (h.by_client if h else {}).items()))
        out.append(
            {
                "id": n.id,
                "title": render.plain(str(n.fields.get("title") or n.id), 80),
                "served": not why,
                "reason": why,
                "counts": dict(h.counts) if h else dict.fromkeys(LESSON_VERDICTS, 0),
                "last": h.last_day if h else "",
                "clients": [_name(k) for _, k in by[:NAMED]],
            }
        )
    return out
