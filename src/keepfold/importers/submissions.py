"""Coding-practice submissions (LeetCode, HackerRank, a generic CSV) as practice evidence.

The student's own exported file, no account and no network. One resource page per platform lists
the problems; each problem that names a concept (its topic tags, else a concept name in its
title) adds one `grade` event, dated at the submission time: Accepted is correct, any other
result is wrong. The events are `imported`, so no checked pass comes of them: a concept they
alone back is Practiced, never Solid. A re-import adds nothing (each event has a key from the
submission itself).
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from keepfold import render, sources
from keepfold.catalog import Catalog, slugify
from keepfold.events import EventLog
from keepfold.vault import Vault, VaultError

MAX_BYTES = 50 << 20
PASSED = {"accepted", "ac", "pass", "passed", "solved", "success", "correct"}
# the id of a page is its label's slug; a re-import rewrites that page from the file given
LABELS = {"leetcode": "LeetCode", "hackerrank": "HackerRank", "generic": "Coding"}
EXPECTED = (
    "LeetCode (title or titleSlug, statusDisplay or status, lang, timestamp), HackerRank "
    "(challenge or name, score or status, language, created_at) or a generic CSV "
    "(problem, result, language, date)"
)


@dataclass(frozen=True)
class Submission:
    problem: str
    passed: bool
    result: str
    lang: str
    when: datetime
    tags: tuple[str, ...] = ()


def _rows(path: Path) -> list[dict]:
    if not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise VaultError("invalid_argument", f"Give a .json or .csv file under 50 MB: {path.name}.")
    text = path.read_text("utf-8-sig", errors="replace")
    if path.suffix.lower() == ".csv":
        rows = list(csv.DictReader(text.splitlines()))
    else:
        try:
            data = json.loads(text)
        except ValueError:
            raise VaultError("invalid_argument", f"{path.name} is not valid JSON.") from None
        if isinstance(data, dict):  # LeetCode's dump nests the list
            data = next((v for v in data.values() if isinstance(v, list)), [])
        rows = data if isinstance(data, list) else []
    return [{str(k).strip().lower(): v for k, v in r.items()} for r in rows if isinstance(r, dict)]


def _platform(keys: set[str]) -> str | None:
    if {"problem", "result", "date"} <= keys:
        return "generic"
    if keys & {"title", "titleslug"} and keys & {"statusdisplay", "status"} and "timestamp" in keys:
        return "leetcode"
    if keys & {"challenge", "name"} and keys & {"score", "status"} and "created_at" in keys:
        return "hackerrank"
    return None


def _when(value) -> datetime | None:
    text = str(value).strip()
    try:
        if re.fullmatch(r"\d{9,13}(\.\d+)?", text):
            n = float(text)
            return datetime.fromtimestamp(n / 1000 if n > 1e11 else n, UTC)
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError, OverflowError, OSError:
        return None
    return when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)


def _tags(value) -> tuple[str, ...]:
    if isinstance(value, str):
        value = re.split(r"[;,|]", value)
    items = value if isinstance(value, list) else []
    names = (i.get("name") or i.get("slug") if isinstance(i, dict) else i for i in items)
    return tuple(str(n).strip() for n in names if n and str(n).strip())


def _result(row: dict, platform: str) -> tuple[bool, str]:
    """(passed, the result as the file words it). A HackerRank row with a score and no status
    passes at full marks, 1 or 100."""
    if platform == "generic":
        raw = row["result"]
    elif platform == "leetcode":
        raw = row.get("statusdisplay") or (
            "Accepted" if row.get("status") in (10, "10") else row.get("status")
        )
    else:
        raw = row.get("status") or f"score {row.get('score')}"
    text = str(raw).strip()
    if platform == "hackerrank" and not row.get("status"):
        try:
            return float(row.get("score")) in (1.0, 100.0), text
        except TypeError, ValueError:
            return False, text
    return text.lower() in PASSED, text


def _submission(row: dict, platform: str) -> Submission | None:
    name = row.get("problem") or row.get("title") or row.get("challenge") or row.get("name")
    when = _when(row.get("date") or row.get("timestamp") or row.get("created_at"))
    if not name or when is None:
        return None
    passed, result = _result(row, platform)
    lang = str(row.get("lang") or row.get("language") or "").strip()
    return Submission(str(name).strip(), passed, result, lang, when, _tags(row.get("topictags")))


def parse(path: Path) -> tuple[str, list[Submission], int]:
    """(platform, its submissions, rows skipped for no name or date). VaultError when no
    row has a known shape."""
    rows = _rows(path)
    platform = next((p for r in rows if (p := _platform(set(r)))), None)
    if platform is None:
        found = ", ".join(sorted({k for r in rows[:5] for k in r})) or "none"
        raise VaultError(
            "invalid_argument",
            f"Cannot tell what {path.name} holds. Expected {EXPECTED}. Found columns: {found}.",
        )
    subs = [s for r in rows if (s := _submission(r, platform))]
    return platform, subs, len(rows) - len(subs)


def _concept_of(sub: Submission, cat: Catalog, hidden: set[str]) -> str | None:
    """The concept a submission is about: its first topic tag that names one, else the longest
    concept name in its title. A private concept never counts."""
    for tag in sub.tags:
        try:
            return cat.resolve(tag, skip=hidden)
        except VaultError:
            continue
    title = sub.problem.casefold()
    names = [(n, i) for n, i in cat._names(("concept",), hidden) if len(n) >= 4]
    for name, cid in sorted(names, key=lambda p: -len(p[0])):
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", title):
            return cid
    return None


def _key(platform: str, sub: Submission) -> str:
    raw = f"{platform}|{sub.problem}|{sub.when.isoformat()}|{sub.result}"
    return "submission:" + hashlib.sha1(raw.encode()).hexdigest()[:20]


def _page(platform: str, rows: list[tuple[Submission, str | None]]) -> str:
    label = LABELS[platform]
    lines = [
        f"# {label} practice (imported)",
        "",
        f"Source: {label} · Imported from the student's own export. Dates are the submission "
        "times; Accepted counts as a pass, any other result as a fail.",
        "",
    ]
    for sub, concept in sorted(rows, key=lambda r: r[0].when):
        bits = [sub.when.strftime("%Y-%m-%d"), render.esc(sub.problem), render.esc(sub.result, 40)]
        if sub.lang:
            bits.append(render.esc(sub.lang, 30))
        if concept:
            bits.append(f"[[{concept}]]")
        lines.append("- " + " · ".join(bits))
    return "\n".join(lines) + "\n"


def _write_page(vault: Vault, platform: str, body: str, last: date) -> None:
    pid = slugify(f"{LABELS[platform]} practice imported")
    summary = f"{LABELS[platform]} submissions the student exported."
    fields = sources._resource_fields(f"{LABELS[platform]} practice (imported)", str(last), summary)
    path = vault.path_for("resource", pid)
    if path.exists():
        vault.update_text(path, lambda _: sources._note_text(pid, fields, body), cap=False)
    else:
        vault.create_note("resource", pid, fields, body, cap=False)


def run(vault: Vault, path: Path, dry_run: bool = False) -> dict:
    """Import the export at `path`; the report holds platform, rows, new, same, linked, unlinked
    and skipped counts."""
    platform, subs, skipped = parse(path)
    cat = Catalog.load(vault)
    from keepfold import planner

    hidden = planner.hidden(vault, cat)
    log = EventLog(vault)
    seen = {e.get("key") for e in log.iter_events(session="import")}
    rows = [(s, _concept_of(s, cat, hidden)) for s in subs]
    new = same = 0
    for sub, concept in rows:
        if concept is None:
            continue
        key = _key(platform, sub)
        if key in seen:
            same += 1
            continue
        new += 1
        if not dry_run:
            log.append(
                session="import",
                kind="grade",
                source="imported",
                key=key,
                now=sub.when,
                fields={
                    "object": f"concept:{concept}",
                    "verdict": "correct" if sub.passed else "wrong",
                    "hints": 0,
                },
            )
    if rows and not dry_run:
        _write_page(vault, platform, _page(platform, rows), max(s.when for s, _ in rows).date())
    linked = sum(c is not None for _, c in rows)
    return {
        "platform": LABELS[platform],
        "rows": len(rows),
        "new": new,
        "same": same,
        "linked": linked,
        "unlinked": len(rows) - linked,
        "skipped": skipped,
    }
