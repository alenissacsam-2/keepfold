"""Previous-year question papers: a past paper's questions as `ask` events, so they come up in
the app's Review when their concept is due.

`parse` reads a CSV (a `question` column, optional `year`, `subject`, `marks`) or a Markdown or
plain list: one question a line (a bullet or a number is dropped, an indented line continues the one
above), a `## 2023` heading sets the year, any other heading the subject, a trailing `[5 marks]`
the marks. `plan` pairs each question with the concept its subject names (else the default
concept); `apply` writes one keyed `ask` per question, so running it again adds nothing. The tag
(`[2023 · Physics · 5 marks]`) leads the question text. Only the text it is given is read; the
text is untrusted and shown as plain words by Review. Writes go through `EventLog`."""

from __future__ import annotations

import csv
import hashlib
import io
import re
from dataclasses import dataclass

from keepfold.catalog import Catalog
from keepfold.events import EventLog
from keepfold.vault import Vault, VaultError

QUESTION_MAX = 400  # study_review.QUESTION_MAX: what Review shows
_YEAR = re.compile(r"(?:19|20)\d{2}(?:[-/]\d{2,4})?")
_HEADING = re.compile(r"^#{1,6}\s+(.*)$")
_LEAD = re.compile(r"^\s*(?:[-*+]|Q?\d{1,3}[.):]|\([a-z0-9]{1,3}\))\s+", re.IGNORECASE)
_MARKS = re.compile(r"\s*[\[(]\s*(\d{1,3})\s*(?:marks?|m)\s*[\])]\s*$", re.IGNORECASE)


@dataclass
class Question:
    text: str
    year: str = ""
    subject: str = ""
    marks: str = ""

    def tag(self) -> str:
        parts = [self.year, self.subject, f"{self.marks} marks" if self.marks else ""]
        return f"[{' · '.join(p for p in parts if p)}] " if any(parts) else ""

    def asked(self) -> str:
        return f"{self.tag()}{self.text}"[:QUESTION_MAX]


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def _csv_questions(text: str) -> list[Question] | None:
    """The questions of a CSV with a `question` column, or None when `text` is not one."""
    rows = list(csv.reader(io.StringIO(text)))
    head = [c.strip().casefold() for c in rows[0]] if rows else []
    if "question" not in head:
        return None
    col = {
        name: head.index(name) for name in ("question", "year", "subject", "marks") if name in head
    }
    out = []
    for r in rows[1:]:
        cell = {k: _one_line(r[i]) if i < len(r) else "" for k, i in col.items()}
        if cell["question"]:
            out.append(
                Question(cell["question"], *(cell.get(k, "") for k in ("year", "subject", "marks")))
            )
    return out


def parse(text: str) -> list[Question]:
    if (rows := _csv_questions(text)) is not None:
        return rows
    out: list[Question] = []
    year = subject = ""
    for raw in filter(str.strip, text.splitlines()):
        if m := _HEADING.match(raw.strip()):
            year, subject = _heading(_one_line(m.group(1)), year, subject)
        elif raw[0].isspace() and out and not _LEAD.match(raw):  # a wrapped line of the last one
            out[-1].text = f"{out[-1].text} {_one_line(raw)}"
        elif q := _question(raw, year, subject):
            out.append(q)
    return out


def _heading(head: str, year: str, subject: str) -> tuple[str, str]:
    """(year, subject) after a heading: a year heading sets the year, any other the subject."""
    return (head, subject) if _YEAR.fullmatch(head) else (year, head)


def _question(raw: str, year: str, subject: str) -> Question | None:
    line = _one_line(_LEAD.sub("", raw))
    marks = ""
    if m := _MARKS.search(line):
        marks, line = m.group(1), line[: m.start()]
    return Question(line, year, subject, marks) if line else None


def _concept(catalog: Catalog, name: str) -> str | None:
    try:
        return catalog.resolve(name) if name else None
    except VaultError:
        return None


def plan(vault: Vault, questions: list[Question], *, concept: str | None, year: str, subject: str):
    """([(concept id, Question)], [skipped lines]): a question's own year and subject win over the
    defaults; its concept is the one its subject names, else `concept`."""
    catalog = Catalog.load(vault)
    fallback = _concept(catalog, concept or "")
    if concept and fallback is None:
        raise VaultError("unknown_concept", f"No concept named '{concept}'.")
    found, skipped = [], []
    for q in questions:
        q.year, q.subject = q.year or year, q.subject or subject
        if cid := _concept(catalog, q.subject) or fallback:
            found.append((cid, q))
        else:
            skipped.append(f"{q.text[:60]}: no concept for subject '{q.subject}'; pass --concept")
    return found, skipped


def apply(vault: Vault, found: list[tuple[str, Question]]) -> tuple[int, int, list[str]]:
    """Write one keyed `ask` per question: (added, already there, refused lines). The event log
    refuses a question that holds a secret."""
    log, added, already, refused = EventLog(vault), 0, 0, []
    for cid, q in found:
        key = "pyq:" + hashlib.sha1(f"{cid}\n{q.asked()}".encode()).hexdigest()
        if log.has_key(key):
            already += 1
            continue
        fields = {"object": f"concept:{cid}", "question": q.asked(), "item_type": "recall"}
        try:
            log.append(session="cli", kind="ask", source="external", key=key, fields=fields)
        except VaultError as e:
            refused.append(f"{q.text[:60]}: {e}")
        else:
            added += 1
    return added, already, refused
