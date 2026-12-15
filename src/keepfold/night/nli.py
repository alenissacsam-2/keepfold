"""R61 T1: the night pass `nli` finds statements on two pages that seem to disagree, where at
least one side is the owner's own word, and logs each pair as one flag. It never edits a page.

Statements (D3) are sentences of 4-40 words (a Han character counts as a word) and at most 300
characters, no heading, question, code, quote or table line, holding a name key, a number or a
date; at most MAX_STMTS a page, the owner's own first. Pairs (D4) never join a page to itself or
two me/ pages, need one own side (anchor's rules: `you` pages not import-headed, `**Me:**` turns
of a "My turns only" chat without a pasted web quote, me/ lines not held by an AI tier), and
skip browse, rollup, session and people pages and pages with recall weight 0. Private pages are
read too (R61 Q3): a flag with a private page on either side is never an event. It lives in the
app-local store `PRIVATE_FILE` (page ids, line hashes and a salted pid, no text), and `pending`
returns it only with `private=True`, which only the app's Review route passes.

Tier R (rules, no model), the first that holds: `rule:polarity` (the same facts, one says no;
`review.opposed`, plus the Hindi, Malayalam and Chinese negators), `rule:date` (the same facts,
disjoint days; a relative date resolves against its own page's date) and `rule:number` (the same
facts, numbers differing; ranges and "about" widen a value). A line that says something ended
("used to", "no longer") or has another past tense never clashes with a present one: that is a
change over time. SHIP names the kinds allowed to flag; R61 F1 set it from the held-out fresh split.
Tier M is a seam: `run(..., model=)` takes `model(pairs) -> list[bool]` over the gated pairs the
rules left (T2 builds it); with `model=None` the tick is Tier R alone.

Candidates (D5) come from changed pages only: a page whose (mtime_ns, size) or the rule/model
`ext` differs from its ledger row (pass `nli`, page ids and sigs only, no text), newest first.
Partners are the page's graph neighbours, its typed-edge links and the FTS5 BM25 hits of its
statements (`_search`: the rarest words of a statement, no model), at most MAX_PARTNERS; a
statement pair needs a shared name key, or two shared content words with Jaccard 0.2; the best
PARTNER_TOP partner statements a statement keep. Caps: MAX_READ statements, MAX_NEW flags and
MODEL_PAIRS model pairs a Keepfold day, MAX_OPEN open flags, MAX_PER_PAGE open flags a page. A
page's ledger row is written once all its pairs are done. Speed: a tick with no changed page
returns at one fingerprint compare (meta `nli_fp`), and no tick runs past its deadline: every
long loop checks it, and a page cut short is not marked done.

A flag (D7) is a `log` event of payload kind `contradiction`, key `night:nli:<sha1(pid)[:16]>`:
the pid, `ext`, the two (page, linehash) pairs and `by`; no text, no score. `pending` folds the
events with the pages' current text; `answered` reads the owner's clicks (`change` events with
`confirm: clicked` and the `night_contra` stamp) and nothing else can answer a flag."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from collections import ChainMap, Counter
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from itertools import zip_longest
from typing import NamedTuple

from keepfold import (
    anchor,
    claims,
    dates,
    edge_history,
    excerpt,
    graph,
    harvest,
    origin,
    review,
    topics,
)
from keepfold.catalog import Catalog
from keepfold.events import EventLog, local_day
from keepfold.index import Index
from keepfold.night import record
from keepfold.night.ledger import Ledger
from keepfold.vault import Vault

PRIVATE_FILE = ".keepfold/private-contra.json"  # R61 Q3: flags with a private page, app-only
PASS, KIND, PRODUCER = "nli", "contradiction", "night_contra"
RULES = "r1"  # the rule version: a bump re-checks every page over the following ticks
ASK_ID = "contra"  # the owner's click: `change.id`; tool `dismiss` (Not a clash), `decide` (Both)
OPEN_DAYS = 30
MIN_WORDS, MAX_WORDS, MAX_CHARS, MAX_STMTS = 4, 40, 300, 40
PARTNER_TOP, SEARCH_LIMIT, JACCARD = 3, 8, 0.2
MAX_READ, MAX_NEW, MAX_OPEN, MAX_PER_PAGE, MODEL_PAIRS = 400, 5, 20, 2, 2000
SHIP = frozenset({"rule:polarity", "rule:date", "rule:number"})  # go on every form: R61 F1
SKIP_KINDS = frozenset(anchor.MACHINE) | {"person", "people"}
Model = Callable[[list[tuple[str, str]]], list[bool]]


# ---- Tier R -------------------------------------------------------------------------------

_INDIC_NEG = frozenset("नहीं नही नहि मत nahi nahin nhi ഇല്ല അല്ല illa alla".split())
# the word a Malayalam illa/alla answers: it replaces the verb, so the pair is one slot
_INDIC_POS = frozenset("ഉണ്ട് ആണ് und undu aanu".split())
_INDIC_SLOT = _INDIC_NEG | _INDIC_POS
# Malayalam also negates the last word by a suffix (വിൽക്കുന്നു / വിൽക്കുന്നില്ല)
_ML_NEG = re.compile(r"(?:ില്ല|ല്ല|[ia]lla)$")
_ML_YES = re.compile(r"(?:ുണ്ട്|ാണ്|ും|ു|ി|und|aanu|um|u|i)$")
_HAN_NEG = re.compile("没有|不|没|未|别")
_AUX = frozenset({"do", "does", "did"})
# an auxiliary's class, "" for the do-family: has/have, is/are/am and was/were agree under "n't"
_AUXES = {
    "do": "",
    "does": "",
    "did": "",
    "has": "have",
    "have": "have",
    "had": "had",
    "is": "be",
    "are": "be",
    "am": "be",
    "was": "was",
    "were": "was",
    "will": "will",
    "would": "would",
    "can": "can",
    "could": "could",
    "shall": "shall",
    "should": "should",
}
_NT = {"wo": "will", "ca": "can", "sha": "shall", "ai": "be"}  # won't, can't, shan't, ain't
_SPREAD = re.compile(r"(?<=\d)(?=[^\W\d_])|(?<=[^\W\d_])(?=\d)")  # "3年" -> "3 年"
_NUM = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)*)(?:\s*(?:-|–|—|to)\s*(\d+(?:[.,]\d+)*))?(?![\w])")
_APPROX = re.compile(
    r"\b(?:about|around|approximately|approx|roughly|nearly|almost)\b|[~≈]"
    r"|大约|大概|左右|लगभग|करीब|ഏകദേശം",
    re.IGNORECASE,
)
_HAN = re.compile("[\u4e00-\u9fff]")
_YEAR = re.compile(r"(?:19|20)\d\d")
_YEAR_AFTER = re.compile(r"\b(?:in|during|since|until|till|year|fy)\s*$", re.IGNORECASE)
_ISO = re.compile(r"\d{4}-\d{1,2}-\d{1,2}")


def _aux(w: str) -> str | None:
    """The class of auxiliary word `w` ("" for do/does/did), None for any other word."""
    if w == "cannot":
        return "can"
    return _AUXES.get(_NT.get(w[:-3], w[:-3]) if w.endswith("n't") else w)


def _core(text: str, aux: bool = False, ml: bool = False) -> tuple[frozenset, bool]:
    """(the content words without negation words, whether the line says no). `aux`: the
    auxiliaries stay as classes ("§have"), so "has" and "doesn't have" agree. `ml`: the last word
    of a Malayalam line loses its negation or tense suffix (the verb ending carries the "no")."""
    words = review._words(text)
    neg = review.negated(text) or any(w in _INDIC_NEG for w in words) or bool(_HAN_NEG.search(text))
    if ml and words:
        if m := _ML_NEG.search(words[-1]):
            words[-1], neg = words[-1][: m.start()], True
        else:
            words[-1] = _ML_YES.sub("", words[-1])
    cls: set[str] = set()
    if aux:
        keep = []
        for w in words:
            c = _aux(w)
            if c is None:
                keep.append(w)
            elif c:
                cls.add("§" + c)
        words = keep
    rest = _HAN_NEG.sub(
        lambda m: "有" if m[0] == "没有" else "",  # 没有 is the negated 有
        " ".join(w for w in words if w and w not in _INDIC_SLOT),
    )
    return (review._bag(rest) - review._POLE - _AUX) | cls, neg


def _tense(text: str) -> tuple:
    return review.ended(text), review._past(text)


def _ml_neg(text: str) -> bool:
    words = review._words(text)
    return bool(words and _ML_NEG.search(words[-1]))


def _polarity(a: str, b: str) -> bool:
    if _tense(a) != _tense(b):
        return False
    for ml in (False, True) if _ml_neg(a) or _ml_neg(b) else (False,):
        (x, nx), (y, ny) = _core(a, True, ml), _core(b, True, ml)
        if any(not t.startswith("§") for t in x) and x == y and nx != ny:
            return True
    return review.opposed(a, b)


def _value(s: str) -> float:
    thousands = re.fullmatch(r"\d{1,3}(?:,\d{3})+", s)
    return float(s.replace(",", "") if thousands else s.replace(",", "."))


def _numbers(text: str) -> tuple[list[tuple[float, float]], str, tuple] | None:
    """(the value range of each number in order, the text without them, the years); None when a
    number does not parse. A range is its two ends; "about" widens a value by a tenth. Explicit
    dates are no numbers here (`rule:date` reads them). A year (1900-2100) is no count: one after
    in/during/since/until/year, or any other beside a count ("sold 14 kites in 2025")."""
    text = _SPREAD.sub(" ", re.sub(dates._DATE, " ", text, flags=re.IGNORECASE))
    wide, out, years = bool(_APPROX.search(text)), [], []
    found = list(_NUM.finditer(text))
    like = [bool(_YEAR.fullmatch(m[1]) and (not m[2] or _YEAR.fullmatch(m[2]))) for m in found]
    try:
        for m, y in zip(found, like, strict=True):
            if y and (_YEAR_AFTER.search(text[: m.start()]) or not all(like)):
                years += [m[1], m[2]] if m[2] else [m[1]]
                continue
            lo = _value(m[1])
            hi = _value(m[2]) if m[2] else lo
            lo, hi = min(lo, hi), max(lo, hi)
            out.append((lo * 0.9, hi * 1.1) if wide else (lo, hi))
    except ValueError:
        return None
    return out, _NUM.sub(" ", text), tuple(sorted(years))


def _number_clash(a: str, b: str) -> bool:
    """Years that differ are two periods, never a clash of the counts beside them."""
    na, nb = _numbers(a), _numbers(b)
    if (
        na is None
        or nb is None
        or not na[0]
        or len(na[0]) != len(nb[0])
        or na[2] != nb[2]
        or _tense(a) != _tense(b)
    ):
        return False
    (x, nx), (y, ny) = _core(na[1]), _core(nb[1])
    return (
        bool(x)
        and x == y
        and nx == ny
        and any(h1 < l2 or h2 < l1 for (l1, h1), (l2, h2) in zip(na[0], nb[0], strict=True))
    )


def _day(text: str, own: date | None, today: date):
    """(first day, last day, span, relative) the text names, or None. A relative date
    ("yesterday") resolves against the page's own date and, for an undated page, names nothing."""
    got = dates._when(text, own or today)
    if got is None:
        return None
    later = dates._when(text, today + timedelta(days=400))
    rel = later is None or later[:2] != got[:2]
    return None if rel and own is None else (*got, rel)


def _date_clash(a: str, b: str, da: date | None, db: date | None, today: date) -> bool:
    """Two relative dates on two pages differ only because the pages do: one side must be
    absolute. An ISO date is read apart from the word before it ("在2026-03-22"), and a
    Chinese 在/于 before a day is no part of what the sentence says."""
    a, b = _ISO.sub(" \\g<0> ", a), _ISO.sub(" \\g<0> ", b)
    ga, gb = _day(a, da, today), _day(b, db, today)
    if ga is None or gb is None or (ga[3] and gb[3]):
        return False
    if _tense(a) != _tense(b) or not (ga[1] < gb[0] or gb[1] < ga[0]):
        return False
    ra = re.sub("[在于於]\\s*$", "", a[: ga[2][0]]) + " " + a[ga[2][1] :]
    rb = re.sub("[在于於]\\s*$", "", b[: gb[2][0]]) + " " + b[gb[2][1] :]
    (x, nx), (y, ny) = _core(ra), _core(rb)
    return bool(x) and x == y and nx == ny


def clash(
    a: str, b: str, da: date | None = None, db: date | None = None, today: date | None = None
) -> str | None:
    """The `by` tag of the first rule that says statements `a` and `b` disagree, else None.
    `da`, `db`: the pages' dates, which a relative date resolves against."""
    if " ".join(a.casefold().split()) == " ".join(b.casefold().split()):
        return None
    today = today or date.today()
    if _polarity(a, b):
        return "rule:polarity"
    if _date_clash(a, b, da, db, today):
        return "rule:date"
    return "rule:number" if _number_clash(a, b) else None


# ---- statements ---------------------------------------------------------------------------


class Stmt(NamedTuple):
    page: str
    text: str
    h: str  # the linehash
    own: bool
    me: bool  # a line of a me/ page
    keys: frozenset
    toks: frozenset


_SENT = re.compile(r"(?<=[.!?])\s+|(?<=[。！？])")
_BULLET = anchor._BULLET


def line_hash(text: str) -> str:
    return hashlib.sha1(" ".join(excerpt._plain(text).casefold().split()).encode()).hexdigest()[:16]


def _size(text: str) -> int:
    return len(_HAN.findall(text)) + len(review._words(_HAN.sub(" ", text)))


def _read(body: str) -> list[tuple[str, list | None]]:
    """The lines of `body` that may hold a statement, each with its `**Me:**` turn (the list of
    that turn's lines, as origin.me_turns cuts it) or None: no heading, quote, table, code or
    fenced line."""
    out, fence, turn = [], False, None
    for ln in body.splitlines():
        s = ln.strip()
        if s.startswith(("```", "~~~")):
            fence = not fence
            continue
        if fence:
            continue
        if ln.startswith("**Me:**"):
            turn = []
        elif turn is not None and origin._SPEAKER.match(ln):
            turn = None
        if (
            not s
            or s.startswith(("#", ">", "|"))
            or (ln.startswith(("    ", "\t")) and not _BULLET.match(ln))
        ):
            continue
        if turn is not None:
            turn.append(ln)
        out.append((ln, turn))
    return out


def _sentences(n: dict, pid: str, ai, ai_lines) -> list[tuple[str, bool]]:
    """Every sentence of a page as (plain text, the owner's own word); [] for a page never
    read. `ai`: origin.ai_pages; `ai_lines(id)`: the held lines of a me/ page (anchor's)."""
    kind, body = n["kind"], n["body"]
    if kind in SKIP_KINDS:
        return []
    tag = origin.page(n, pid, ai)
    if tag == origin.BROWSE:
        return []
    mine = tag == origin.CHAT and _mine(body)
    held = ai_lines(pid) if kind == "me" else set()
    own_page = tag == origin.YOU and not (kind == "resource" and anchor._header(body))
    pasted: dict[int, bool] = {}
    out = []
    for ln, turn in _read(body):
        own = own_page
        if tag == origin.CHAT:
            if turn is not None and id(turn) not in pasted:
                t = "\n".join(turn)
                pasted[id(turn)] = origin.web_paste(t, sorted(anchor.tokens(t)), anchor.tokens)
            own = bool(mine and turn is not None and not pasted[id(turn)])
        text = _BULLET.sub("", ln.strip(), count=1).removeprefix("**Me:**").strip()
        if kind == "me":
            m = claims.ID_TAIL.search(ln.rstrip())
            text = claims.bare(text)
            own = own and not ((m and m[1] in held) or text[:20] in held)
        for sent in _SENT.split(excerpt._TAIL.sub("", text)):
            if sent := excerpt._plain(sent):
                out.append((sent, own))
    return out


def _mine(body: str) -> bool:
    from keepfold.chat_import import MINE

    return bool((tl := origin._TIMELINE.search(body)) and MINE in tl[0])


def checkable(text: str) -> frozenset | None:
    """The name keys of a statement of 4-40 words that is no question and holds a name key,
    a number or a date; None otherwise."""
    if (
        text.endswith(("?", "？"))
        or len(text) > MAX_CHARS
        or not MIN_WORDS <= _size(text) <= MAX_WORDS
    ):
        return None
    keys = frozenset(graph.keys(text))
    return keys if keys or re.search(r"\d", text) else None


def statements(n: dict, pid: str, ai, ai_lines) -> list[Stmt]:
    """The page's checkable statements (the module docstring), own first, once each."""
    from keepfold.semantic import STOPWORDS

    out, seen = [], set()
    for text, own in sorted(_sentences(n, pid, ai, ai_lines), key=lambda s: not s[1]):
        h = line_hash(text)
        if h in seen or (keys := checkable(text)) is None:
            continue
        seen.add(h)
        out.append(
            Stmt(
                pid,
                text,
                h,
                own,
                n["kind"] == "me",
                keys,
                frozenset(anchor.tokens(text) - STOPWORDS),
            )
        )
        if len(out) >= MAX_STMTS:
            break
    return out


def _gate(s: Stmt, t: Stmt) -> float:
    """0 when the two statements need not be compared; else how alike their subjects are."""
    shared = s.toks & t.toks
    j = len(shared) / (len(s.toks | t.toks) or 1)
    if s.keys & t.keys:
        return 1.0 + j
    return j if len(shared) >= 2 and j >= JACCARD else 0.0


def _allowed(s: Stmt, t: Stmt) -> bool:
    return s.page != t.page and not (s.me and t.me) and (s.own or t.own)


def pid_of(s: Stmt, t: Stmt, salt: str = "") -> str:
    """The pair's id. `salt` (a private flag's): the answer event carries this pid, so it must
    not be a hash anyone can rebuild from a page id and a line."""
    pair = sorted(f"{x.page}:{x.h}" for x in (s, t))
    return hashlib.sha1((salt + "contra" + "|".join(pair)).encode()).hexdigest()[:16]


def _stored(vault: Vault) -> dict:
    """PRIVATE_FILE: {salt, flags: [{pid, day, ext, by, a, b}], done: {page: [sig, ext]}}. The
    index keeps a private page as a marker row, so its ledger rows live here, never in
    night.sqlite (a no-private backup carries that). Empty when none or unreadable."""
    try:
        data = json.loads((vault.root / PRIVATE_FILE).read_text(encoding="utf-8"))
    except OSError, ValueError:
        data = None
    data = data if isinstance(data, dict) else {}
    if not isinstance(data.get("flags"), list):
        data["flags"] = []
    if not isinstance(data.get("done"), dict):
        data["done"] = {}
    return data


def forget(vault: Vault, ids) -> None:
    """Drop the store's flags and rows that name a forgotten page (`keepfold forget`)."""
    ids, data = set(ids), _stored(vault)
    keep = [
        f
        for f in data["flags"]
        if not ids & {f.get("a", {}).get("page"), f.get("b", {}).get("page")}
    ]
    done = {k: v for k, v in data["done"].items() if k not in ids}
    if (len(keep), len(done)) != (len(data["flags"]), len(data["done"])):
        _save(vault, {**data, "flags": keep, "done": done})


def _save(vault: Vault, data: dict) -> None:
    vault.write_text(vault.root / PRIVATE_FILE, json.dumps(data, indent=1) + "\n")


# ---- flags: answers and the pending fold --------------------------------------------------


def _voided(events) -> set:
    return {e.get("ref") for e in events if e.get("kind") == "void"}


def answered(events) -> dict[str, str]:
    """pid -> "dismiss" (Not a clash) or "keep_both" (Both hold): the owner's clicks only,
    `change` events that are not voided with `confirm: clicked`, the `night_contra` stamp and
    the contra id; any other event, MCP's included, never answers."""
    events = list(events)
    voided, out = _voided(events), {}
    for e in events:
        c = (e.get("payload") or {}).get("change") if e.get("kind") == "change" else None
        if (
            isinstance(c, dict)
            and e.get("id") not in voided
            and c.get("confirm") == "clicked"
            and c.get("producer") == PRODUCER
            and c.get("id") == ASK_ID
            and c.get("tool") in ("dismiss", "decide")
            and isinstance(c.get("hash"), str)
        ):
            out[c["hash"]] = "dismiss" if c["tool"] == "dismiss" else "keep_both"
    return out


def _ai_lines(vault, evs):
    rows: list = []

    def lines(pid: str) -> set[str]:
        if not rows:
            rows.append({})  # read the tiers once, on the first me/ page
            rows.extend(
                r for r in claims.tiers(vault, evs, past=True) if origin.claim(r) == origin.AI
            )
        return {
            x for r in rows[1:] if r["page"] == pid for x in (r["id"], claims.bare(r["text"])[:20])
        }

    return lines


def _side(vault, idx, notes, notes_ok, pid, h, ai, ai_lines, private=False):
    """(Stmt, page dict) of the page's sentence with linehash `h`, or None when the page is
    gone, private (unless `private`: a private flag's side), never read or the line was edited."""
    n = notes.get(pid)
    if (
        n is None
        or (pid in idx._private and not private)
        or n["kind"] in SKIP_KINDS
        or pid not in notes_ok
    ):
        return None
    for text, own in _sentences(n, pid, ai, ai_lines):
        if line_hash(text) == h:
            return text, own, n
    return None


def live(events, today: str) -> list[tuple[dict, dict]]:
    """(event, payload) of every flag that may still wait, newest first, from the log alone:
    not voided, no click, less than OPEN_DAYS old. `pending` re-reads their lines; a caller
    checks this first so a vault with no waiting flag never opens an index."""
    events = list(events)
    fresh = (date.fromisoformat(today) - timedelta(days=OPEN_DAYS)).isoformat()
    voided, done = _voided(events), answered(events)
    return [
        (e, p)
        for e in reversed(events)
        if e.get("kind") == "log"
        and e.get("source") == record.SOURCE
        and isinstance(p := e.get("payload"), dict)
        and p.get("kind") == KIND
        and e.get("id") not in voided
        and p.get("pid") not in done
        and (e.get("day") or "") > fresh
    ]


def stored_live(vault: Vault, events, today: str) -> list[dict]:
    """The private store's flags that may still wait (not answered, less than OPEN_DAYS old):
    from the file alone, so a caller opens no index for none."""
    fresh = (date.fromisoformat(today) - timedelta(days=OPEN_DAYS)).isoformat()
    done = answered(events)
    return [
        f
        for f in _stored(vault).get("flags", ())
        if isinstance(f, dict) and f.get("pid") not in done and (f.get("day") or "") > fresh
    ]


def pending(vault: Vault, today: str, events=None, idx=None, private: bool = False) -> list[dict]:
    """The flags that wait, newest first: live events less than OPEN_DAYS old with no click,
    both lines still on their pages (re-hashed now), neither page private or gone, one side
    still the owner's own and not two me/ lines. `private`: also the flags with a private page
    (R61 Q3), only for the app's own Review; every other caller leaves it False and never sees
    one. Each: `pid`, `id` (the event's), `day`, `by`,
    `a` (the owner's own side) and `b`, each {page, line, text (plain, at most 160 characters),
    title, date, origin, own, private}; `private` on the flag too. Text is note text: the
    caller escapes or wraps it."""
    events = list(events if events is not None else EventLog(vault).iter_events())
    flags = [(e, p, False) for e, p in live(events, today)]
    if private:
        flags += [
            ({"id": f"private:{f['pid']}", "day": f.get("day")}, f, True)
            for f in reversed(stored_live(vault, events, today))
        ]
    if not flags:
        return []  # no flag waits: the index is never opened
    own_idx = idx is None
    if own_idx:
        idx = Index(vault, Catalog.load(vault))
    try:
        ai, held = origin.ai_for(vault), _ai_lines(vault, events)
        notes = idx._notes
        if any(hidden for *_, hidden in flags):  # a private page is a marker row in the index
            from keepfold import ask

            notes = ChainMap({i: n for i, (_, n) in ask.private_pages(vault, idx).items()}, notes)
        ok = set(notes)
        out = []
        for e, p, hidden in flags:
            try:
                sides = [
                    _side(vault, idx, notes, ok, x["page"], x["line"], ai, held, hidden)
                    for x in (p["a"], p["b"])
                ]
            except KeyError, TypeError:
                continue
            if None in sides:
                continue
            info = []
            for x, (text, own, n) in zip((p["a"], p["b"]), sides, strict=True):
                tag = origin.AI if n["kind"] == "me" and not own else origin.page(n, x["page"], ai)
                info.append(
                    {
                        "page": x["page"],
                        "line": x["line"],
                        "text": excerpt._cut(text),
                        "title": n.get("title") or x["page"],
                        "own": own,
                        "origin": tag,
                        "private": x["page"] in idx._private,
                        "date": topics.page_date(x["page"], n.get("fields") or {}, n["body"]),
                    }
                )
            if not (info[0]["own"] or info[1]["own"]) or all(
                n["kind"] == "me" for _, _, n in sides
            ):
                continue
            if not info[0]["own"]:
                info.reverse()
            out.append(
                {
                    "pid": p.get("pid"),
                    "id": e["id"],
                    "day": e.get("day"),
                    "by": p.get("by"),
                    "a": info[0],
                    "b": info[1],
                    "private": hidden,
                }
            )
        return out
    finally:
        if own_idx:
            idx.close()


# ---- the pass -----------------------------------------------------------------------------

# the tick's speed knobs (R61 F2)
SEARCH_TERMS = 2  # the statement's rarest words a search uses
MAX_PARTNERS = 12  # partner pages a page is read against: neighbours, links, then search hits
CACHE_PAGES = 4096  # pages whose statements one tick keeps
MAX_SEARCHES = 8  # statements of a page that search for partners (own first)


def _links(idx) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for s, d, _ in edge_history.current(idx):
        out.setdefault(s, set()).add(d)
        out.setdefault(d, set()).add(s)
    return out


def _search(idx, text: str, dfs: dict[str, int] | None = None) -> list[str]:
    """The SEARCH_LIMIT best pages for `text`: BM25 over the index's FTS table, no model and no
    per-page weighing (`semantic.recall` weighs every page, O(pages)). Of the statement's plain
    words (numbers last) the SEARCH_TERMS with the lowest document frequency do the search: a
    page holding all of them ranks first (few pages to walk); with too few such pages, the
    rarest alone must be on the page and the others rank it. A statement with no such word (Han,
    or words the vault never says) is ranked over all its terms. `dfs`: a word's document
    frequency, kept by the caller for a tick. shortcut: exact words (no prefixes, no stemming)
    and no warm-embedder hits; a hit that needs either is one more candidate lost."""
    from keepfold import semantic

    try:
        terms = semantic._terms(text)
        plain = {
            t.strip('"*'): f'"{t.strip(chr(34) + "*")}"'
            for t in terms
            if re.fullmatch(r'"[^\s"*]+"\*?', t)
        }
        dfs = {} if dfs is None else dfs
        if need := [w for w in plain if w not in dfs]:
            got = idx.vocab(need)[1]
            dfs.update({w: got.get(w, 0) for w in need})
        # numbers rank last: a partner that differs in a number or a day is the one to find
        words = [
            plain[w]
            for *_, w in sorted(
                (not any(c.isalpha() for c in w), dfs[w], w) for w in plain if dfs[w]
            )[:SEARCH_TERMS]
        ]
        if not words:
            return idx.fts_top(" OR ".join(terms), SEARCH_LIMIT) if terms else []
        hits = idx.fts_top(" AND ".join(words), SEARCH_LIMIT)  # all of them: the few pages to rank
        if len(hits) < SEARCH_LIMIT and len(words) > 1:  # too few: the rarest alone, others rank
            more = idx.fts_top(f"{words[0]} AND ({' OR '.join(words)})", SEARCH_LIMIT)
            hits += [i for i in more if i not in hits][: SEARCH_LIMIT - len(hits)]
        return hits
    except Exception:  # noqa: BLE001  (a search that fails only costs candidates)
        return []


def _ref(n: dict, pid: str) -> date | None:
    d = topics.page_date(pid, n.get("fields") or {}, n["body"])
    return date.fromisoformat(d) if d else None


def _budget(led: Ledger, day: str, name: str) -> int:
    """What a Keepfold day has used of the counter `name` (meta `nli_<name>`, reset each day)."""
    n = int(day.replace("-", ""))
    if led.meta("nli_day") != n:
        led.set_meta("nli_day", n)
        for k in ("read", "model"):
            led.set_meta(f"nli_{k}", 0)
    return int(led.meta(f"nli_{name}") or 0)


def run(app, until: float, now: datetime | None = None, model: Model | None = None) -> dict:
    """One night tick (the module docstring) until `until` (a `time.monotonic()` deadline).
    Counts: `pages` done, `pairs` compared, `flags` logged, `model_pairs` sent to the model,
    `left` changed pages not done. `model`: T2's seam; its `revision` attribute, if any, joins
    the ledger `ext`. `now`: for tests."""
    vault = Vault(app.root)
    idx, led = Index(vault, Catalog.load(vault)), Ledger(vault)
    try:
        return _tick(vault, idx, led, until, now or datetime.now(UTC), model)
    finally:
        led.close()
        idx.close()


def _psigs(idx) -> dict[str, str]:
    """id -> "mtime_ns:size" of the private pages: `page_sigs` and the fingerprint hold open
    pages only, and the index keeps no text of a private one."""
    priv = idx._private
    return {
        i: f"{st[0]}:{st[1]}"
        for p, i in [*idx._ids.items()]
        if i in priv and (st := idx._stats.get(p))
    }


def _fingerprint(idx, led, ext: str) -> str:
    """One compare for "no page changed": the pages' count, newest mtime, summed sizes and
    mtimes, the ledger's rows of this pass, the private pages and `ext`. Meta `nli_fp` holds it
    after a tick that left nothing to do. shortcut: a page that stops being a folded duplicate
    (a voided harvest) changes none of these, and waits for its next edit or an RULES bump."""
    held = led.db.execute("SELECT count(*) FROM items WHERE pass = ?", (PASS,)).fetchone()[0]
    key = repr(
        (ext, idx.page_fingerprint(), held, sorted(idx._private), sorted(_psigs(idx).items()))
    )
    return "f" + hashlib.sha1(key.encode()).hexdigest()[:24]


class _Late(Exception):
    """The tick's deadline passed inside a long loop."""


def _tick(vault, idx, led, until, now, model) -> dict:
    def check() -> None:
        if time.monotonic() >= until:
            raise _Late

    rev = getattr(model, "revision", "")  # a model's revision joins the ledger ext
    ext = RULES + (f".{rev}" if rev else "")
    fp = _fingerprint(idx, led, ext)
    if led.meta("nli_fp") == fp:  # nothing changed since a tick that left nothing to do
        return dict(Counter(pages=0, pairs=0, flags=0, model_pairs=0, left=0))
    log = EventLog(vault)
    evs = list(log.iter_events())
    today = local_day(now)
    today_d = date.fromisoformat(today)
    quiet, private = harvest.quiet(evs), idx._private
    memo: dict[str, bool] = {}
    dfs: dict[str, int] = {}  # a word's document frequency, for the searches

    def elig(i: str) -> bool:  # asked for the changed pages and their partners only
        if i not in memo:
            memo[i] = i in notes and notes[i]["kind"] not in SKIP_KINDS and quiet.get(i, 1.0) != 0
        return memo[i]

    psigs, store = _psigs(idx), _stored(vault)
    sigs = {**idx.page_sigs(), **psigs}
    rows = {
        r[0]: r[1:]
        for r in led.db.execute("SELECT item, sig, ext FROM items WHERE pass = ?", (PASS,))
    }
    rows.update({i: tuple(v) for i, v in store["done"].items() if i in psigs})
    changed = [i for i in (*idx._notes, *psigs) if rows.get(i) != (sigs.get(i), ext)]
    pn: dict[str, dict] = {}  # the private pages' text, read from their files for this tick
    if changed and psigs:
        from keepfold import ask

        pn = {i: n for i, (_, n) in ask.private_pages(vault, idx).items()}
    notes = ChainMap(pn, idx._notes) if pn else idx._notes
    dated = {}
    try:
        for n, i in enumerate(changed):
            if n % 256 == 0:
                check()
            if elig(i):
                dated[i] = topics.page_date(i, notes[i].get("fields") or {}, notes[i]["body"])
    except _Late:  # too many to date inside the tick: the next one dates the rest
        return dict(Counter(pages=0, pairs=0, flags=0, model_pairs=0, left=len(changed)))
    todo = sorted(dated, key=lambda i: (dated[i], i), reverse=True)  # newest first
    out = Counter(pages=0, pairs=0, flags=0, model_pairs=0, left=len(todo))
    if not todo:
        led.set_meta("nli_fp", fp)
        return dict(out)
    graph.ensure(idx._store)  # the name keys neighbours reads: a few inline, more on a thread
    ai, held, links = origin.ai_for(vault), _ai_lines(vault, evs), _links(idx)
    done = answered(evs)
    open_flags = pending(vault, today, evs, idx, private=True)
    per_page = Counter(x["page"] for f in open_flags for x in (f["a"], f["b"]))
    new_today = sum(
        1
        for e in evs
        if e.get("day") == today
        and e.get("source") == record.SOURCE
        and (e.get("payload") or {}).get("kind") == KIND
    )
    new_today += sum(1 for f in store["flags"] if f.get("day") == today)
    read, used = _budget(led, today, "read"), _budget(led, today, "model")
    cache: dict[str, list[Stmt]] = {}

    def stmts(i: str) -> list[Stmt]:
        if i not in cache:
            if len(cache) >= CACHE_PAGES:
                cache.clear()
            cache[i] = statements(notes[i], i, ai, held)
        return cache[i]

    def emit(s: Stmt, t: Stmt, by: str) -> bool:
        """Log the flag; False when it is not new, answered, or over a per-page cap."""
        nonlocal new_today
        hidden = s.page in private or t.page in private
        if hidden and not store.get("salt"):
            store["salt"] = secrets.token_hex(16)
        pid = pid_of(s, t, store["salt"] if hidden else "")
        key = record.event_key(PASS, [pid])
        if (
            pid in done
            or (hidden and any(f.get("pid") == pid for f in store["flags"]))
            or (not hidden and log.has_key(key))
            or per_page[s.page] >= MAX_PER_PAGE
            or per_page[t.page] >= MAX_PER_PAGE
        ):
            return False
        a, b = sorted(((s.page, s.h), (t.page, t.h)))
        body = {
            "pid": pid,
            "ext": ext,
            "a": {"page": a[0], "line": a[1]},
            "b": {"page": b[0], "line": b[1]},
            "by": by,
        }
        if hidden:  # R61 Q3: never an event, so no tool, export or receipt can name the page
            store["flags"].append({**body, "day": today})
            _save(vault, store)
        else:
            log.append(
                session=record.SESSION,
                kind="log",
                source=record.SOURCE,
                now=now,
                key=key,
                fields={"payload": {"kind": KIND, **body}},
            )
        new_today += 1
        per_page[s.page] += 1
        per_page[t.page] += 1
        out["flags"] += 1
        return True

    pinv: dict[str, set[str]] = {}  # name key or word -> private pages whose statements hold it

    def private_partners(sp: list[Stmt], page: str) -> list[str]:
        """The private pages (the index cannot search them) that share most names and words
        with the page's statements, at most MAX_PARTNERS."""
        if not pinv:
            built: dict[str, set[str]] = {}
            for i in pn:
                check()
                if elig(i):
                    for t in stmts(i):
                        for w in (*t.keys, *t.toks):
                            built.setdefault(w, set()).add(i)
            pinv.update(built or {"": set()})  # {"": {}} marks it built
        hits = Counter(i for s in sp for w in (*s.keys, *s.toks) for i in pinv.get(w, ()))
        hits.pop(page, None)
        return [i for i, _ in sorted(hits.items(), key=lambda x: (-x[1], x[0]))[:MAX_PARTNERS]]

    def full() -> bool:
        return new_today >= MAX_NEW or len(open_flags) + out["flags"] >= MAX_OPEN

    def stmts_c(i: str) -> list[Stmt]:
        check()  # a partner page's statements are read here: the long loop
        return stmts(i)

    dirty = False
    for page in todo:
        if time.monotonic() >= until or full():
            break
        sp = stmts(page)
        if read and read + len(sp) > MAX_READ:
            break
        partners: list[str] = []
        pairs, stop = {}, False
        try:
            if sp:
                order = [i for i, _ in graph.neighbours(idx, [page]).get(page, ())]
                order += sorted(links.get(page, set()))
                found = []
                for s in sp[:MAX_SEARCHES]:
                    check()
                    found.append(_search(idx, s.text, dfs))
                for rank in zip_longest(*found):  # every statement's best hit first
                    order += [i for i in rank if i is not None]
                partners = [i for i in dict.fromkeys(order) if elig(i) and i != page][:MAX_PARTNERS]
                if pn:
                    partners += [i for i in private_partners(sp, page) if i not in partners]
            for s in sp:
                best = []
                for q in partners:
                    for t in stmts_c(q):
                        if _allowed(s, t) and (g := _gate(s, t)):
                            best.append((g, t.text, t))
                best.sort(key=lambda x: (-x[0], x[1]))
                for _, _, t in best[:PARTNER_TOP]:
                    pairs.setdefault(pid_of(s, t), (s, t))
        except _Late:  # the page is not done: the next tick starts it again
            break
        later = []
        for s, t in pairs.values():
            if time.monotonic() >= until or full():
                stop = True
                break
            out["pairs"] += 1
            by = clash(
                s.text, t.text, _ref(notes[s.page], s.page), _ref(notes[t.page], t.page), today_d
            )
            if by in SHIP:
                emit(s, t, by)
            elif model is not None:  # no rule, or one SHIP leaves to the model
                later.append((s, t))
        if later and not stop and model is not None and used < MODEL_PAIRS:
            later = later[: MODEL_PAIRS - used]
            used += len(later)
            out["model_pairs"] += len(later)
            try:
                verdicts = model([(s.text, t.text) for s, t in later])
            except Exception:  # noqa: BLE001  (Tier R alone for the rest of the tick)
                model, verdicts = None, []
                out["model_failed"] += 1
            for (s, t), v in zip(
                later, verdicts if len(verdicts) == len(later) else [], strict=False
            ):
                if v and full():
                    stop = True
                    break
                if v:
                    emit(s, t, "nli")
        if stop:
            break
        read += len(sp)
        led.set_meta("nli_read", read)
        led.set_meta("nli_model", used)
        if page in psigs:  # never night.sqlite: it names no private page
            store["done"][page] = [sigs.get(page), ext]
            dirty = True
        else:
            led.put(PASS, page, "done", sig=sigs.get(page), ext=ext, at=time.time())
        out["pages"] += 1
        out["left"] -= 1
    if dirty:
        _save(vault, store)
    if not out["left"]:
        led.set_meta("nli_fp", _fingerprint(idx, led, ext))
    return dict(out)
