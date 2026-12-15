"""G28: a syllabus (PDF, .docx, .ics, .md or .txt) read for PROPOSALS, never for pages. `read`
gives the file's cleaned text, `extract` finds topics (headings) and dated assessments (a line
with an assessment word and a date), `propose` saves the text as one resource page (the source
every quote is checked against) and logs one `proposed` event per finding
(night.proposals.make_syllabus). Nothing becomes a concept, a track or an assessment until the
owner clicks Create in Review (proposals.answer).

The file is untrusted text: control characters out, lines and totals capped, every title
`render.plain`ed (no links, images, HTML) and refused when claims.unsafe, claims.command or a
secret pattern flags it. A date with no year takes the file's most common year, else the import
day's year (the next one when that is over 60 days past), and says so (`assumed`); an ambiguous
numeric date (03/04) is never guessed: the proposal keeps its raw text and no date.

shortcut: heuristics only (headings, same-line dates); a local model could read tables whose
date sits on another line than its label, when the PDFs of real syllabi need it."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from keepfold import claims, dates, render
from keepfold.catalog import page_slug
from keepfold.vault import Vault, VaultError, secret_pattern

LIMIT = {".pdf": 20 * 2**20, ".docx": 20 * 2**20, ".ics": 2**21, ".md": 2**21, ".txt": 2**21}
MAX_CHARS, MAX_LINE, TITLE = 150_000, 400, 80
MAX_TOPICS, MAX_ITEMS = 60, 60
PAST_DAYS = 60  # a month-and-day with no year this far back is next year's

_WORD = r"week|unit|module|chapter|lecture|topic|part|session"
_PREFIXED = re.compile(rf"^(?:[-*•]\s*)?(?:{_WORD})\s*\d+[a-z]?\s*[:.\-–—)]\s*(.+)$", re.IGNORECASE)
_NUMBERED = re.compile(r"^\d{1,2}(?:\.\d{1,2}){0,2}[.)]?\s+([A-Z].+)$")
_MD_HEAD = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_COURSE = re.compile(r"^(?:course(?:\s+(?:title|name))?|subject)\s*[:\-–—]\s*(.+)$", re.IGNORECASE)
_SKIP = re.compile(
    r"^(?:grading|grades?|assessments?|evaluation|schedule|polic(?:y|ies)|textbooks?|"
    r"references?|reading list|prerequisites?|office hours|attendance|academic (?:integrity|"
    r"honesty)|syllabus|course (?:description|overview|outcomes?|objectives?|information|"
    r"details?|schedule|policies)|learning (?:outcomes?|objectives?)|contact|instructors?|"
    r"communication|late|accommodations?|resources?|important dates|contents?|"
    r"introduction to the course|overview|weekly schedule|tentative schedule)\b",
    re.IGNORECASE,
)
_KIND = re.compile(
    r"\b(mid-?terms?|mid-?sem(?:ester)?|end-?sem(?:ester)?|exams?|examinations?|quizz?(?:es)?|"
    r"tests?|viva(?:\s+voce)?|practicals?|assignments?|homeworks?|projects?)\b",
    re.IGNORECASE,
)
_LABEL = {
    "midterm": "midterm",
    "midsem": "midterm",
    "endsem": "exam",
    "exam": "exam",
    "quiz": "quiz",
    "test": "test",
    "viva": "viva",
    "practical": "practical",
    "assignment": "assignment",
    "homework": "assignment",
    "project": "project",
}
_NEEDS_DUE = {"assignment", "project"}  # "Project ideas" is a topic: these need a due word
_DUE = re.compile(r"\b(?:due|deadline|submit|submitted|submission|hand[- ]?in)\b", re.IGNORECASE)
_NUMERIC = r"\b\d{1,2}[/.]\d{1,2}[/.]\d{2,4}\b|\b\d{1,2}/\d{1,2}\b"
_DATE = re.compile(f"{dates._DATE}|{_NUMERIC}", re.IGNORECASE)
_YEAR = re.compile(r"\b(20\d\d)\b")
_WEIGHT = re.compile(r"\(?\b\d{1,3}\s*%\)?|\(\s*\)")
_END = re.compile(r"(?:[\s:;,|\-–—(]|\b(?:on|by|at|is)\b)+$", re.IGNORECASE)


@dataclass(frozen=True)
class Topic:
    title: str
    quote: str


@dataclass(frozen=True)
class Item:
    title: str
    akind: str  # exam, midterm, quiz, test, viva, practical, assignment or project
    raw: str  # the date text as the file wrote it
    date: str | None  # YYYY-MM-DD, or None when the raw text is ambiguous
    assumed: bool  # the year was not in the date text
    quote: str


@dataclass(frozen=True)
class Found:
    course: str
    topics: list[Topic]
    items: list[Item]


# ---- reading ------------------------------------------------------------------------------


def clean(text: str) -> str:
    """The file's text, safe to store and quote: newlines unified, control and bidi characters
    out, each line at most MAX_LINE, all at most MAX_CHARS."""
    lines = (
        render.term(ln).rstrip()[:MAX_LINE]
        for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    )
    return "\n".join(lines)[:MAX_CHARS]


def _ics(raw: str) -> str:
    """One `SUMMARY — YYYY-MM-DD` line per VEVENT or VTODO (DTSTART, else DUE)."""
    raw = re.sub(r"\r?\n[ \t]", "", raw)  # unfold
    out = []
    for _, block in re.findall(r"BEGIN:(VEVENT|VTODO)(.*?)END:\1", raw, re.DOTALL):
        props: dict[str, str] = {}
        for ln in block.splitlines():
            name, _, val = ln.partition(":")
            props.setdefault(name.split(";")[0].strip().upper(), val.strip())
        m = re.match(r"(\d{4})(\d\d)(\d\d)", props.get("DTSTART") or props.get("DUE") or "")
        try:
            day = date(*map(int, m.groups())) if m else None
        except ValueError:
            day = None
        title = re.sub(r"\\([,;\\])", r"\1", re.sub(r"\\[nN]", " ", props.get("SUMMARY", "")))
        if day and title.strip():
            out.append(f"{title.strip()} — {day.isoformat()}")
    return "\n".join(out)


def read(path: Path) -> tuple[str, bool]:
    """(cleaned text, headings count as topics): a PDF or .docx is parsed in more_sources'
    child process (a hostile file cannot hang or crash this one); VaultError says what is
    wrong in one sentence."""
    suffix = path.suffix.lower()
    if suffix not in LIMIT:
        raise VaultError("invalid_argument", "Give a syllabus as .pdf, .docx, .ics, .md or .txt.")
    if not path.is_file():
        raise VaultError("invalid_argument", f"No file at {path}.")
    if path.stat().st_size > LIMIT[suffix]:
        raise VaultError(
            "invalid_argument",
            f"That file is over {LIMIT[suffix] // 2**20} MB; a syllabus is smaller.",
        )
    raw = path.read_bytes()
    if suffix in (".pdf", ".docx"):
        from keepfold import more_sources

        parse = more_sources._Parser()
        try:
            got = parse("pdfpages" if suffix == ".pdf" else "docx", raw)
        finally:
            parse.close()
        if isinstance(got, str):
            raise VaultError("invalid_argument", f"Could not read the file ({got}).")
        text = "\n".join(got[2]) if suffix == ".pdf" else got[2]
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise VaultError("invalid_argument", "The file is not UTF-8 text.") from None
        if suffix == ".ics":
            text = _ics(text)
    if not text.strip():
        raise VaultError("invalid_argument", "The file has no text to read (a scan?).")
    return clean(text), suffix != ".ics"


# ---- dates --------------------------------------------------------------------------------


def resolve(raw: str, hint: int | None, today: date) -> tuple[str | None, bool]:
    """(YYYY-MM-DD or None, year assumed) for the date text `raw`. None: ambiguous or not a
    real day (03/04: day first or month first; 31 February); the caller keeps `raw`."""
    s, year, assumed = raw.lower().strip(), None, False
    try:
        if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s):
            return date(*map(int, m.groups())).isoformat(), False
        if m := re.fullmatch(r"(\d{1,2})[/.](\d{1,2})(?:[/.](\d{2,4}))?", s):
            a, b, y = int(m[1]), int(m[2]), m[3]
            if a > 12 >= b or a == b:
                day, mon = a, b
            elif b > 12 >= a:
                mon, day = a, b
            else:
                return None, False
            year = (int(y) + (2000 if len(y) == 2 else 0)) if y else None
        else:
            mon = next(i for i, n in enumerate(dates._MONTHS, 1) if re.search(rf"\b{n}", s))
            nums = [int(x) for x in re.findall(r"\d+", s)]
            day = next(n for n in nums if n <= 31)
            year = next((n for n in nums if n > 31), None)
        if year is None:
            year, assumed = hint or today.year, True
            if hint is None and date(year, mon, day) < today - timedelta(days=PAST_DAYS):
                year += 1
        return date(year, mon, day).isoformat(), assumed
    except ValueError, StopIteration:
        return None, False


# ---- extraction ---------------------------------------------------------------------------


def _safe(text: str, limit: int = TITLE) -> str | None:
    t = render.plain(text, limit).strip(" .:;,-–—_*#|`")
    if (
        not any(c.isalpha() for c in t)
        or claims.unsafe(t)
        or claims.command(t)
        or secret_pattern(t)
    ):
        return None
    return t


def _topic(line: str) -> str | None:
    """The topic title a heading-like `line` carries, else None."""
    if m := _MD_HEAD.match(line):
        return m[2] if len(m[1]) > 1 else None
    if m := _PREFIXED.match(line):
        return m[1]
    m = _NUMBERED.match(line)
    if m and len(line) <= TITLE and not line.endswith(".") and len(line.split()) < 10:
        return m[1]
    return None


def _course(lines: list[str], stem: str) -> str:
    for ln in lines:
        if (m := _MD_HEAD.match(ln)) and len(m[1]) == 1 and (c := _safe(m[2], 60)):
            return c
        if (m := _COURSE.match(ln)) and (c := _safe(m[1], 60)):
            return c
    first = next((ln for ln in lines if ln.strip()), "")
    if len(first) <= 60 and not _DATE.search(first) and (c := _safe(first, 60)):
        return c
    return _safe(stem, 60) or "Syllabus"


def extract(text: str, today: date, stem: str = "", topics: bool = True) -> Found:
    """The topics and dated assessments in cleaned `text` (see the module docstring)."""
    lines = text.split("\n")
    hint = (Counter(_YEAR.findall(text)).most_common(1) or [(None,)])[0][0]
    hint = int(hint) if hint else None
    found_topics: dict[str, Topic] = {}
    found_items: dict[tuple, Item] = {}
    for ln in lines:
        line = ln.strip()
        if not line:
            continue
        item = _item(line, hint, today)
        if item and len(found_items) < MAX_ITEMS:
            found_items.setdefault((item.title.casefold(), item.raw), item)
        if topics and not item and len(found_topics) < MAX_TOPICS:
            t = _topic(line)
            if t and not _SKIP.match(t) and not _DATE.search(t) and (title := _safe(t)):
                found_topics.setdefault(title.casefold(), Topic(title, line))
    return Found(_course(lines, stem), list(found_topics.values()), list(found_items.values()))


def _item(line: str, hint: int | None, today: date) -> Item | None:
    m, d = _KIND.search(line), _DATE.search(line)
    if not (m and d):
        return None
    akind = _label(m[1])
    if akind in _NEEDS_DUE and not _DUE.search(line):
        return None
    title = (
        _safe(
            _END.sub(
                "",
                _WEIGHT.sub("", _DATE.sub("", line, count=1)).replace("|", " ").lstrip("-*•#> \t"),
            ),
            TITLE,
        )
        or akind.capitalize()
    )
    day, assumed = resolve(d[0], hint, today)
    return Item(title, akind, d[0], day, assumed, line)


def _label(word: str) -> str:
    w = re.sub(r"[-\s]", "", word.lower())
    for k, v in _LABEL.items():
        if w.startswith(k):
            return v
    return "test"


# ---- the source page and the proposals -----------------------------------------------------


def save_source(vault: Vault, found: Found, text: str, name: str) -> str:
    """The page the proposals quote: one resource per distinct text (its id ends in the text's
    hash, so a rerun finds it), written through the vault. Its id."""
    sha = hashlib.sha256(text.encode()).hexdigest()[:8]
    pid = f"syllabus-{page_slug(found.course)[:40].strip('-') or 'file'}-{sha}"
    title = f"Syllabus: {found.course}"
    if not vault.path_for("resource", pid).is_file():
        vault.create_note(
            "resource",
            pid,
            {
                "title": title,
                "kind": "resource",
                "resource_type": "course",
                "status": "reference",
                "covers": [],
                "related": [],
                "summary": f"Syllabus text imported from {render.plain(name, 80)}",
            },
            f"# {title}\n\nImported from {render.plain(name, 80)}; text as read, untrusted.\n\n"
            f"{text}\n",
        )
    return pid


def propose(vault: Vault, path: Path, today: date | None = None, now=None) -> dict:
    """Read `path`, save its text as the source page and log a proposal per finding. Returns
    {"source", "course", "topics": [...], "items": [...]}: each the proposal's payload when new
    (None for one logged before: a rerun adds nothing)."""
    from keepfold.night import proposals

    text, with_topics = read(path)
    today = today or date.today()
    found = extract(text, today, path.stem, with_topics)
    out: dict = {"course": found.course, "topics": [], "items": [], "source": None}
    if not (found.topics or found.items):
        return out
    src = out["source"] = save_source(vault, found, text, path.name)
    for t in found.topics:
        e = proposals.make_syllabus(
            vault, "syllabus_topic", t.title, t.quote, src, course=found.course, now=now
        )
        out["topics"].append((t, e))
    for i in found.items:
        e = proposals.make_syllabus(
            vault,
            "syllabus_assessment",
            i.title,
            i.quote,
            src,
            course=found.course,
            item=i,
            now=now,
        )
        out["items"].append((i, e))
    return out
