"""G27 pocket review file: the due cards as one Markdown file to answer on a phone, then the
answers back in as ordinary grade events. A `When:` line is the learner's claim, kept raw in the
payload as `claimed_at`; the event's ts is stamped at import."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from ulid import ULID

from . import atomic, planner, render
from .catalog import Catalog
from .events import EventLog, local_day
from .vault import Vault, VaultError

FILE = "Pocket review.md"
LIMIT = 20
# grade word -> grade event fields; levels folds them (wrong = Again, partial = Hard, ...)
GRADES = {
    "again": {"verdict": "wrong"},
    "hard": {"verdict": "partial"},
    "good": {"verdict": "correct", "hints": 0},
    "easy": {"verdict": "correct", "hints": 0, "confidence": 4},
}
GRADES.update({str(i): GRADES[w] for i, w in enumerate(GRADES, 1)})
_HEAD = re.compile(r"^Pocket export: (\S+)", re.MULTILINE)
_CARD = re.compile(r"<!-- card: (\S+) export: (\S+) -->")
_FIELD = r"^{}:[ \t]*(.*)$"


def _write(v: Vault, path: Path, text: str) -> None:
    if path.resolve().is_relative_to(v.root.resolve()):
        v.write_text(path, text)  # locked, atomic, secret-scanned like Today.md
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(path, text, newline="\n")  # an --out file the owner names, outside the vault


def export(
    v: Vault, out: Path | None = None, limit: int = LIMIT, now: datetime | None = None
) -> tuple[Path, int]:
    now = now or datetime.now(UTC)
    catalog, day = Catalog.load(v), local_day(now)
    states, _ = planner.current_states(v, day, catalog)
    hide = planner.hidden(v, catalog)
    due = sorted(
        (st.next_due or "", c)
        for c, st in states.items()
        if c in catalog.entries and c not in hide and planner.is_due(st, day)
    )[:limit]
    questions, keys = planner.last_questions(v), {}
    for e in EventLog(v).iter_events():
        if isinstance(e.get("answer_key"), str) and str(e.get("object", "")).startswith("concept:"):
            keys[e["object"][8:]] = e["answer_key"]
    eid = str(ULID())
    lines = [
        f"Pocket export: {eid} · {now.strftime('%Y-%m-%d %H:%M')}Z",
        "",
        "Grade each card: again, hard, good or easy. Then run `keepfold pocket import`.",
        "",
    ]
    for _, c in due:
        title = render.esc(catalog.entries[c].title)
        q = (
            render.esc(questions[c], 300)
            if c in questions
            else f"What do you remember about {title}?"
        )
        a = render.esc(keys[c], 300) if c in keys else f"Check your note on {title}."
        lines += [
            f"## {q}",
            "",
            "<details><summary>Answer</summary>",
            "",
            a,
            "",
            "</details>",
            f"<!-- card: {c} export: {eid} -->",
            "Grade: ",
            "When: ",
            "",
        ]
    path = out or v.root / FILE
    _write(v, path, "\n".join(lines))
    return path, len(due)


def import_(v: Vault, path: Path | None = None, now: datetime | None = None) -> dict:
    path = path or v.root / FILE
    if not path.is_file():
        raise VaultError("not_found", f"{path} does not exist; run `keepfold pocket export`.")
    text = path.read_bytes().decode("utf-8")
    head = _HEAD.search(text)
    if not head:
        raise VaultError("invalid_argument", "This is not a pocket review file (no export line).")
    eid, entries = head.group(1), Catalog.load(v).entries
    log = EventLog(v)
    seen = {e.get("key") for e in log.iter_events()}
    n = {"graded": 0, "blank": 0, "already": 0, "unknown": 0, "wrong_export": 0, "bad_grade": 0}
    marks = list(_CARD.finditer(text))
    for m, nxt in zip(marks, [*marks[1:], None], strict=False):  # no cards: None pairs with nothing
        card, exp = m.groups()
        block = text[m.end() : nxt.start() if nxt else len(text)]
        grade = (
            re.search(_FIELD.format("Grade"), block, re.MULTILINE).group(1).strip().lower()
            if re.search(_FIELD.format("Grade"), block, re.MULTILINE)
            else ""
        )
        when = re.search(_FIELD.format("When"), block, re.MULTILINE)
        if exp != eid:
            n["wrong_export"] += 1
        elif card not in entries:
            n["unknown"] += 1
        elif not grade:
            n["blank"] += 1
        elif grade not in GRADES:
            n["bad_grade"] += 1
        elif (key := f"pocket:{eid}:{card}") in seen:
            n["already"] += 1
        else:
            payload = {"pocket_export": eid, "card": card}
            if when and when.group(1).strip():
                payload["claimed_at"] = when.group(1).strip()[:200]
            log.append(
                session="cli",
                kind="grade",
                source="external",
                key=key,
                now=now,
                fields={"object": f"concept:{card}", **GRADES[grade], "payload": payload},
            )
            n["graded"] += 1
    if n["graded"] and "\nImported:" not in text:
        stamp = (now or datetime.now(UTC)).strftime("%Y-%m-%d %H:%M")
        _write(v, path, text.replace("\n", f"\nImported: {stamp}Z\n", 1))
    return n


def summary(n: dict) -> str:
    refused = [
        f"{n[k]} {w}"
        for k, w in (
            ("unknown", "unknown card"),
            ("wrong_export", "from another export"),
            ("bad_grade", "bad grade"),
        )
        if n[k]
    ]
    s = f"{n['graded']} graded, {n['blank']} blank"
    if n["already"]:
        s += f", {n['already']} already imported"
    return s + (
        f", {sum(n[k] for k in ('unknown', 'wrong_export', 'bad_grade'))} refused "
        f"({', '.join(refused)})"
        if refused
        else ""
    )
