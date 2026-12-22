"""Exam-day cram sheet: one printable Markdown page for one dated test, built the night
before from what the vault already holds. A fold, never stored: levels and retrievability come
from the events now, the gist from the concept's note, the missed answers from its grade events,
the self-test prompt from a question already asked (never made up). Nothing is written but the
file `--out` names.

Link walk (no new fields): a test's concepts are the keys of its `tests` map (concept, area or
domain), its `tested_concepts` and `concepts` links, and the concepts of every track that links
the test (a `[[test]]` in the track's body or any field, or the test linking the track): the
track's `[[concept]]` links and its `subject`. A syllabus-made test has none of these until the
learner adds them, and the sheet then says how.

Note text is untrusted: plain (no links, images, HTML, controls), Markdown-escaped on render, and
a line that reads like an instruction or a command is left out (claims.unsafe, claims.command).

A topic sheet (`topic=`) is the same page for a concept, area or domain, with no test and no date:
the concepts are the ones the name holds."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import UTC, date, datetime

from . import claims, levels, planner, render
from .catalog import Catalog
from .events import EventLog, local_day
from .index_cols import edge_targets, link_targets
from .pocket import _write as write  # noqa: F401 (the CLI's: locked atomic write in the vault)
from .vault import Vault, VaultError

MAX_CONCEPTS = 25
GIST_LINES, MISSED = 2, 2
LEFT_OUT = "(left out: it reads like an instruction)"
NONE_LINKED = (
    "No concepts are linked to this test yet. Link them in the test's page: "
    '`tests: {"concept:<id>": 1}` or `tested_concepts: ["[[<id>]]"]`, or list '
    "the test in a track that links its concepts."
)


def _clean(text, limit: int) -> str:
    s = render.plain(str(text or ""), limit)
    return LEFT_OUT if claims.unsafe(s) or claims.command(s) else s


def _test_concepts(v: Vault, catalog: Catalog, test) -> set[str]:
    f = test.fields
    ids = set(planner._weights(catalog, f.get("tests")))
    for key in ("tested_concepts", "concepts"):
        for name in edge_targets(f.get(key) or []):
            if name in catalog.entries:
                ids.update(planner._concepts(catalog, name))
    mine = set(link_targets(test.body)) | {t for x in f.values() for t in edge_targets(x)}
    for tr in v.iter_notes("track"):
        text = [t for x in tr.fields.values() for t in edge_targets(x)] + link_targets(tr.body)
        if test.id in text or tr.id in mine:
            if tr.fields.get("subject"):
                ids.update(planner._concepts(catalog, tr.fields["subject"]))
            for name in link_targets(tr.body):
                if name in catalog.entries:
                    ids.update(planner._concepts(catalog, name))
    return {c for c in ids if c in catalog.entries and catalog.entries[c].kind == "concept"}


def _gist(v: Vault, cid: str) -> list[str]:
    try:
        body = v.read("concept", cid).body
    except VaultError:
        return []
    lines = (re.sub(r"^(?:[-*+>]\s+)+", "", ln.strip()) for ln in body.splitlines())
    keep = [ln for ln in lines if ln and not ln.startswith(("#", "<!--"))]
    return [_clean(ln, 200) for ln in keep[:GIST_LINES]]


def _missed(v: Vault) -> dict[str, list[dict]]:
    """concept -> its wrong or partial answers, oldest first (the question and the learner's
    answer, when the grade kept them)."""
    out: dict[str, list[dict]] = defaultdict(list)
    for it in levels._items(EventLog(v).iter_events(), levels.problem_concepts(v)):
        q, a = it.ev.get("question"), it.ev.get("learner_answer")
        if (
            it.concept
            and it.verdict in ("wrong", "partial")
            and it.ev.get("kind") == "grade"
            and (isinstance(q, str) and q.strip() or isinstance(a, str) and a.strip())
        ):
            out[it.concept].append(
                {"verdict": it.verdict, "question": _clean(q, 200), "answer": _clean(a, 200)}
            )
    return out


def _pick_test(v: Vault, test_id: str | None, day: date) -> dict:
    """The named assessment, else the nearest pending public one from `day`."""
    rows = planner.assessments(v)
    if test_id:
        a = next((r for r in rows if r["id"] == test_id), None)
        if a is None:
            raise VaultError(
                "unknown_id",
                f"No assessment '{test_id}'; list them with "
                "`keepfold recall`, or add one with `keepfold log assessment`.",
            )
        return a
    a = next((r for r in planner._upcoming(v, day) if not r["private"]), None)
    if a is None:
        raise VaultError(
            "not_found",
            "No pending test dated today or later. Add one with "
            "`keepfold log assessment <id> --outcome pending --date YYYY-MM-DD "
            "--kind exam`, or cram a topic with `keepfold cram --topic <name>`.",
        )
    return a


def _topic_concepts(catalog: Catalog, topic: str, hide: set[str]) -> tuple[str, set[str]]:
    """(the topic's title, its visible concepts). A private or unknown topic reads the same."""
    ids = {c for c in planner._concepts(catalog, topic) if c in catalog.entries} - hide
    entry = catalog.entries.get(str(topic).rpartition(":")[2].strip())
    if not ids:
        raise VaultError(
            "not_found",
            f"No concepts found for topic '{topic}'. Name a concept, an area or a domain "
            "(`keepfold find`), or cram a dated test.",
        )
    return (entry.title if entry else str(topic)), ids


def _row(v: Vault, catalog: Catalog, c: str, facts: tuple) -> dict:
    """One concept's line on the sheet; `facts` is (states, last questions, missed answers)."""
    states, questions, missed = facts
    st, title = states.get(c), _clean(catalog.entries[c].title, 80)
    state = st.state if st else "not_started"
    return {
        "id": c,
        "title": title,
        "state": state,
        "level": levels.LABEL[state],
        "retrievability": st.retrievability if st else None,
        "gist": _gist(v, c),
        "missed": missed.get(c, [])[-MISSED:][::-1],
        "prompt": _clean(questions[c], 300)
        if c in questions
        else f"Explain {title} from memory, then check your note.",
    }


def sheet(
    v: Vault,
    test_id: str | None = None,
    today: date | str | None = None,
    now: datetime | None = None,
    topic: str | None = None,
) -> dict:
    """The cram sheet (module docstring): {test: {id, title, date, days}, concepts: [...weakest
    first, at most MAX_CONCEPTS], linked, left_out, made}; with `topic`, `test` names the topic
    (no date) and `topic` is true. VaultError when there is no test or no such topic."""
    if topic and test_id:
        raise VaultError("invalid_argument", "Give a test or --topic, not both.")
    day = (
        date.fromisoformat(str(today)[:10])
        if today
        else date.fromisoformat(local_day(now or datetime.now(UTC)))
    )
    catalog = Catalog.load(v)
    hide = planner.hidden(v, catalog)
    if topic:
        title, ids = _topic_concepts(catalog, topic, hide)
        head = {"id": None, "title": _clean(title, 120), "date": None, "days": None}
    else:
        a = _pick_test(v, test_id, day)
        d = planner._day(a["date"]) if a["date"] else None
        head = {
            "id": a["id"],
            "title": _clean(a.get("title") or planner.label(a), 120),
            "date": d.isoformat() if d else None,
            "days": (d - day).days if d else None,
        }
        ids = _test_concepts(v, catalog, v.read("assessment", a["id"])) - hide
    states, _ = planner.current_states(v, day.isoformat(), catalog)
    facts = (states, planner.last_questions(v), _missed(v))
    out = [_row(v, catalog, c, facts) for c in ids]
    out.sort(
        key=lambda x: (
            -1.0 if x["retrievability"] is None else x["retrievability"],
            levels.STATES.index(x["state"]),
            x["id"],
        )
    )
    return {
        "test": head,
        "topic": bool(topic),
        "concepts": out[:MAX_CONCEPTS],
        "linked": len(out),
        "left_out": max(0, len(out) - MAX_CONCEPTS),
        "made": day.isoformat(),
    }


def _when(days: int | None) -> str:
    if days is None:
        return "no date"
    if days < 0:
        return f"{-days} day{'s' * (days != -1)} ago"
    return f"{days} day{'s' * (days != 1)} to go" + (" (today)" if days == 0 else "")


def render_md(s: dict) -> str:
    """The sheet as a printable Markdown page: note text escaped (render.esc), no HTML."""
    t, e = s["test"], render.esc
    when = "" if s.get("topic") else f"**{t['date'] or 'No date'}** · {_when(t['days'])} · "
    lines = [
        f"# Cram sheet: {e(t['title'])}",
        "",
        f"{when}{len(s['concepts'])} of {s['linked']} concepts, weakest first",
        "",
    ]
    if not s["concepts"]:
        lines += [NONE_LINKED, ""]
    for n, c in enumerate(s["concepts"], 1):
        r = c["retrievability"]
        lines += [
            f"## {n}. {e(c['title'])}",
            "",
            f"Level: {c['level']}" + (f" · recall {round(r * 100)}%" if r is not None else ""),
            "",
        ]
        bullets = [f"- {e(g, 200)}" for g in c["gist"]] + [
            f"- Missed ({m['verdict']}): {e(m['question'], 200)}"
            + (f" You said: {e(m['answer'], 200)}" if m["answer"] else "")
            for m in c["missed"]
        ]
        lines += [
            *bullets,
            *([""] if bullets else []),
            f"- [ ] Test yourself: {e(c['prompt'], 300)}",
            "",
        ]
    if s["left_out"]:
        lines += [
            f"{s['left_out']} more concepts are not on this sheet: they are the ones "
            "you know best.",
            "",
        ]
    lines += [
        "---",
        f"Made by `keepfold cram` on {s['made']} from your notes and answers; "
        "levels worked out now, nothing was changed.",
        "",
    ]
    return "\n".join(lines)


def render_json(s: dict) -> str:
    return json.dumps(s, ensure_ascii=False, indent=2) + "\n"
