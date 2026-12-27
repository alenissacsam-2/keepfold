"""Lifecycle cascades: when a premise changes, the pages and goal lines that rest on it are served
"(ask)" until the user says (truth maintenance: a dependent is flagged, never changed or hidden).
Folds at read time over the pages, their links and the claim lines; nothing is stored.

Premises and what rests on them:
- a test with a result (any outcome but pending): a plan (track) that links it, once every test
  the plan links has one ("[[zoho-oa]] is done");
- a decision whose status says it no longer holds (superseded, retired): the decisions, projects,
  plans and notes that link it, not one that `supersedes` it;
- a page a decision links that was edited after the decision's last change event: the decision
  "may be stale: [[page]] changed on <day>" (from the change events' stamps; an edit made outside
  Keepfold's tools has no event, so it is not seen here);
- a line of me/profile or me/goals revised or retired (its `## Past` line) or held back for a
  newer one (prime.held): the plans and live me/goals lines that share a name the newer line
  dropped (`names`), and the plans a loaded model guessed when the line changed (`guess`,
  recorded with RULE as review.collision's guesses are).

- chat pages (`chat_pages`, read when the question is known): a line the user said that holds a
  date or a name a later line of theirs dropped ("I now leave on July 11" after "I will travel on
  3 July") rests on it, so the page it is on is flagged "[[<the change's page>]] changed it".

Light: never imports keepfold.semantic, so prime.served_claims (the prime hook) may call it. The
chat-page fold imports keepfold.implicit and keepfold.origin inside its functions only.
"""

from __future__ import annotations

import functools
import heapq
import logging
import re
import sys
import threading
import time
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterator
from itertools import groupby
from typing import NamedTuple

from keepfold import callgate, langpack
from keepfold import cascade_anchors as anchors
from keepfold.cascade_anchors import Df

# the version of `guess`'s rule, recorded with each guess (change.rests.rule); `pages` trusts
# only guesses of this version
RULE = 1
PAGES = ("profile", "goals")  # the me/ pages whose changed lines are premises
GOALS = "goals"  # the page whose live lines can rest on a changed one (job-to-goal)
STALE = ("superseded", "retired")  # semantic.STALE's decision statuses
DONE = ("done", "dropped")  # a plan with one of these statuses is over: nothing rests on a change
DEPENDENT_KINDS = ("decision", "project", "track", "note")  # pages that cite a decision
MAX_NAMED = 2  # tests named in one "(ask)"
# E-S4 arm B, off by default (today's output). SINGLE_CAP c: a line with no pair anchors on its
# rarest caseless word when that word's df <= c x N (`Df`, counted over the fold's pages).
# MIN_SHARED k: a plan must share k dropped names, not one (`shared`). Set by the bench only.
SINGLE_CAP: float | None = None
MIN_SHARED = 1
# a word: letters and digits, plus the Indic signs (vowel marks, virama) `\w` leaves out, so
# Devanagari and Malayalam words stay whole; the danda (U+0964, U+0965) is punctuation. Meitei
# Mayek's vowel signs and apun iyek (virama) are marks too (as in `translit.INDIC`)
_WORD = (  # one word character
    r"(?:[^\W_]|[\u0900-\u0963\u0966-\u0dff\u200c\u200d"
    r"\uaaeb-\uaaef\uaaf5\uaaf6\uabe3-\uabea\uabec\uabed])"
)
_TOKEN = re.compile(_WORD + "+")
_HAN = re.compile("[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]+")  # Han and kana
_HAN_STOP = frozenset("的了是在我你他她它们这那和与就不也都要会着过吗呢吧")  # function characters
HAN_GRAM = 3  # Han characters a shared name holds at least
# function words of the scripts with no capitals: a name pair never holds one (English, Hindi in
# Devanagari and Roman, Malayalam)
_STOP = frozenset(
    (
        "a an and are as at be been but by can did do does for from had has have he her his i if "
        "in "
        "is it its me my of on or our she so than that the their them then there they this to was "
        "we "
        "were what when which who will with you your not no now also very just into over about "
        "more "
        "hai hain tha thi the ho hoon hu ka ke ki ko se mein me par pe ya aur ab mera mere meri "
        "nahi "
        "को के का की में से पर और या है हैं था थी थे हो हूँ हूं मैं मेरा मेरी मेरे यह वह ये वो भी तो ही कि जो "
        "नहीं अब एक इस उस कर करना करता रहता "
        "ഞാൻ എന്റെ ഒരു ആണ് ആയി ഉണ്ട് ഇല്ല അത് ഇത് ഈ ആ ഉം എന്ന പോലെ ഇപ്പോൾ ആകണം"
    ).split()
)
# the function words no name pair or content word holds: _STOP and the language packs' stopwords
# (Bengali, Urdu, Marathi, Telugu, Tamil, Nepali, in script and romanised). Not the sound keys'
# `_stop_skels`: those stay _STOP's.
_NOT_NAME = _STOP | frozenset(
    w.casefold() for part in ("script", "roman") for w in langpack.merged("stopwords", part)
)
_MONTHS = frozenset(
    "January February March April May June July August September October "
    "November December Monday Tuesday Wednesday Thursday Friday Saturday "
    "Sunday".split()
)


def _strong(text: str, m: re.Match) -> bool:
    """A word that names something: capitalised, but not a sentence's plain first word ("Clear
    GATE 2027" -> GATE), unless it is all capitals, mixed case or holds a digit (NCLEX, UWorld,
    2BHK)."""
    w = m.group()
    if len(w) < 2 or w.isdigit() or w == w.lower():
        return False
    before = text[: m.start()].rstrip()
    first = not before or before[-1] in ".!?;:"
    return not first or w.isupper() or w[1:] != w[1:].lower() or any(c.isdigit() for c in w)


def word_df(notes: dict) -> Df:
    """The df table of the fold's pages: each page's title and body (`cascade_anchors`)."""
    bodies = [f"{n.get('title') or ''}\n{n.get('body') or ''}" for n in notes.values()]
    return anchors.word_df(bodies, _TOKEN)


def names(text: str, df: Df | None = None) -> set[str]:
    """The name phrases of a line. Latin: each part of a run of capitalised words and numbers
    (only spaces between) that holds a `_strong` word; a single word of 3+ letters, not a month
    or weekday. Han: each HAN_GRAM-character piece of a Han run with no function character.
    Caseless scripts and lowercase Latin (no capital tells a name from a word): each pair of
    neighbouring words, with nothing between them but spaces, that are neither a stopword
    (_STOP) nor a number, nor a capitalised name word, casefolded. E-S4 arm B (`df` and
    SINGLE_CAP set): a line with no such name anchors on its rarest caseless word instead.
    shortcut: a pair or one rare word; _STOP holds English, Hindi and Malayalam only, and the
    other packs' stopwords come from `_NOT_NAME`. Add words or a language when a world needs it."""
    tokens = [(m, _strong(text, m), m.group().isdigit()) for m in _TOKEN.finditer(text)]
    out, held = _word_pairs(text, tokens, _NOT_NAME)
    if held and (codes := langpack.engaged([m.group().casefold() for m, _, _ in tokens])):
        out = _word_pairs(text, tokens, latin_not_name(codes))[0]
    for run in _capital_runs(text, tokens):
        out |= _run_names(text, run)
    if df is not None and SINGLE_CAP is not None and not out:
        words = [m.group().casefold() for m, strong, num in tokens if not (strong or num)]
        words = [w for w in words if len(w) >= 2 and w not in _NOT_NAME and not _HAN.search(w)]
        if one := anchors.rarest(words, df, SINGLE_CAP):
            out.add(one)
    return out | _han_names(text)


@functools.cache
def latin_not_name(codes: frozenset[str]) -> frozenset[str]:
    """`_NOT_NAME` and the stopwords of the Latin packs in `codes`."""
    return _NOT_NAME | frozenset(
        w.casefold()
        for part in ("script", "roman")
        for w in langpack.latin_words(codes, "stopwords", part)
    )


# the words only the gated packs' stopwords hold (Indonesian "dan", Swahili "ya", Urdu): `names`
# and `_words` ask whether the line is in such a language when it has one
_LATIN_ONLY = latin_not_name(langpack.gated_codes()) - _NOT_NAME


def _word_pairs(text: str, tokens: list, skip: frozenset[str]) -> tuple[set[str], bool]:
    """(each pair of neighbouring plain words (see `names`), whether one of them is a word only a
    Latin pack's stopwords hold); punctuation breaks a run. `names` asks the gate only when the
    flag is set: no other line pays for it."""
    out: set[str] = set()
    plain: list = []
    held = False
    for m, strong, num in tokens:
        if plain and text[plain[-1].end() : m.start()].strip():
            plain = []
        w = m.group().casefold()
        if strong or num or _HAN.search(w) or w in skip or len(w) < 2:
            plain = []
            continue
        if plain:
            out.add(f"{plain[-1].group().casefold()} {w}")
        held = held or w in _LATIN_ONLY
        plain.append(m)
    return out, held


def _capital_runs(text: str, tokens: list) -> list[list]:
    """The runs of capitalised words and numbers, only spaces between: [(match, strong)]."""
    runs: list[list] = []
    run: list = []
    end = 0
    for m, strong, num in tokens:
        if run and (not (strong or num) or text[end : m.start()].strip()):
            runs.append(run)
            run = []
        if strong or num:
            run.append((m, strong))
        end = m.end()
    runs.append(run)
    return runs


def _run_names(text: str, run: list) -> set[str]:
    """The name parts of one capitalised run: each stretch that holds a strong word and is
    two words or more, or one word of 3+ letters that is no month or weekday."""
    out = set()
    for i in range(len(run)):
        for j in range(i + 1, len(run) + 1):
            part = run[i:j]
            p = " ".join(text[part[0][0].start() : part[-1][0].end()].split())
            if any(s for _, s in part) and (j - i > 1 or len(p) >= 3 and p not in _MONTHS):
                out.add(p)
    return out


def _han_names(text: str) -> set[str]:
    """Each HAN_GRAM-character piece of a Han run that holds no function character."""
    return {
        g
        for h in _HAN.findall(text)
        for k in range(len(h) - HAN_GRAM + 1)
        if not _HAN_STOP.intersection(g := h[k : k + HAN_GRAM])
    }


def _words(text: str) -> set[str]:
    """The content words of a line: casefolded, 4+ characters, no stopword or number."""
    words = [m.group().casefold() for m in _TOKEN.finditer(text)]
    skip = _NOT_NAME
    if not _LATIN_ONLY.isdisjoint(words) and (codes := langpack.engaged(words)):
        skip = latin_not_name(codes)
    return {
        w for w in words if len(w) >= 4 and w not in skip and not w.isdigit() and not _HAN.search(w)
    }


def _goal_words(ps: list[dict], rows: list[dict], df: Df | None = None) -> dict[str, dict]:
    """{word: the premise}: the content words of each live me/goals line that rests on a
    premise of `ps` (`_why`), less the words its newer line still says. A plan sharing one rests
    on that goal and so on the premise (job-to-goal-to-plan: "Staff promotion packet" once "I
    work at Finly" changes and the goal "Get promoted to staff engineer at Finly" rests on it).
    shortcut: one shared word, no stemming ("promoted" is not "promotion"); `guess` is the
    sharper check when a model is warm."""
    from keepfold import claims  # lazy: claims pulls the vault and fold stack, graph imports this

    out: dict[str, dict] = {}
    for p in ps:
        for r in rows:
            t = claims.bare(r["text"])
            if r["page"] == GOALS and r["status"] == "live" and t != p["new"] and _why(p, t, df):
                out |= dict.fromkeys(_words(t) - _words(p["new"] or ""), p)
    return out


def _has(text: str, name: str) -> bool:
    """Whether `text` says `name` as a whole word (a Han name: anywhere in the text)."""
    if _HAN.fullmatch(name):
        return name in text
    flags = re.IGNORECASE if name == name.casefold() else 0  # a casefolded pair or digits: any case
    return re.search(rf"(?<!{_WORD}){re.escape(name)}(?!{_WORD})", text, flags) is not None


def dropped(old: str, new: str | None, df: Df | None = None) -> set[str]:
    """The names of line `old` that its newer line `new` (None: retired) no longer says."""
    return {n for n in names(old, df) if new is None or not _has(new, n)}


def shared(old: str, gone: set[str], text: str) -> str:
    """The longest name of `gone` (`dropped` from `old`) that `text` says, "" for none; for Han,
    the longest piece of `old` around one ("新加坡工作", not "加坡工")."""
    found = [n for n in gone if _has(text, n)]
    if MIN_SHARED > 1 and len(found) < MIN_SHARED:  # E-S4 arm B's k; 1 keeps today's rule
        return ""
    for h in _HAN.findall(old):
        found += [
            h[i:j]
            for i in range(len(h))
            for j in range(i + HAN_GRAM, len(h) + 1)
            if h[i:j] in text and any(g in h[i:j] for g in gone)
        ]
    return max(found, key=len, default="")


def premises(rows: list[dict], held: dict | None = None) -> list[dict]:
    """{page, id, old, new, day} of each changed line of PAGES: a `## Past` line (`new`: its
    newer line followed to the live end, so a line that came back is no change; None when
    retired; `day`: its until day) and each line `held` maps {(page, id): newer line}
    (prime.held's pairs; no day). `rows`: claims.rows, any status."""
    from keepfold import claims

    by_id = {(r["page"], r["id"]): r for r in rows}
    out = []
    for r in rows:
        if r["page"] not in PAGES or r["status"] != "past":
            continue
        new, seen = r, set()
        while new is not None and new["status"] == "past" and (new["page"], new["id"]) not in seen:
            seen.add((new["page"], new["id"]))
            nxt = claims.past_link(new["text"])[1]
            new = by_id.get((new["page"], nxt)) if nxt else None
        out.append(
            {
                "page": r["page"],
                "id": r["id"],
                "old": claims.bare(r["text"]),
                "new": claims.bare(new["text"]) if new and new["status"] == "live" else None,
                "day": claims.past_link(r["text"])[0],
            }
        )
    out += [
        {
            "page": p,
            "id": i,
            "old": claims.bare(by_id[p, i]["text"]),
            "new": claims.bare(new),
            "day": None,
        }
        for (p, i), new in (held or {}).items()
        if p in PAGES and (p, i) in by_id
    ]
    return out


def _why(p: dict, text: str, df: Df | None = None) -> tuple[str, str] | None:
    """("me/<page> changed", the shared name) when `text` says a name premise `p` dropped."""
    name = shared(p["old"], dropped(p["old"], p["new"], df), text)
    return (f"me/{p['page']} changed", name) if name else None


def guess(old: str, new: str | None, rows: list[dict], tracks: dict[str, str]) -> list[str]:
    """The plans (`tracks`: {id: title and summary}) a line `old` of PAGES, now `new` (None:
    retired), rests on by meaning, past the words: for `old` and each live me/goals line naming
    a name it dropped (job-to-goal-to-plan), the plan the loaded model puts at least its cut
    (semantic.Fusion.rests) from it and review.MARGIN ahead of the next plan. [] without a warm
    model or a measured cut. keepfold_patch records them with RULE when the line changes
    (`_guessed`), so a server with no model in memory serves them alike."""
    from keepfold import claims, review

    sem = sys.modules.get("keepfold.semantic")
    cut = sem.fusion().rests if sem is not None else None
    gone = dropped(old, new)
    goals = [claims.bare(r["text"]) for r in rows if r["page"] == GOALS and r["status"] == "live"]
    texts = [
        t
        for t in (old, *(g for g in goals if shared(old, gone, g)))
        if cut is not None and sem.cosine_counts(t)
    ]
    ids = [i for i, t in tracks.items() if texts and sem.cosine_counts(t)]
    vecs = (
        review._warm([claims.norm(t) for t in (*texts, *(tracks[i] for i in ids))]) if ids else None
    )
    out = set()
    for v in vecs[: len(texts)] if vecs is not None else ():
        cos = sorted(
            ((float(v @ u), i) for u, i in zip(vecs[len(texts) :], ids, strict=True)), reverse=True
        )
        if cos[0][0] >= cut and (len(cos) == 1 or cos[0][0] - cos[1][0] >= review.MARGIN):
            out.add(cos[0][1])
    return sorted(out)


def _change(event: dict) -> dict | None:
    """The `change` record of a log event of kind `change`, None for any other event."""
    payload = event.get("payload") if event.get("kind") == "change" else None
    change = payload.get("change") if isinstance(payload, dict) else None
    return change if isinstance(change, dict) else None


def _guessed(events) -> dict[tuple[str, str], list[str]]:
    """{(page, changed line's id): plan ids} that `guess` found when the line changed, as the
    unvoided change events record them (`rests`: {rule, on: {id: [plan ids]}}) under RULE; a
    guess of another rule is left out."""
    events = list(events)
    voided = {e.get("ref") for e in events if e.get("kind") == "void"}
    out: dict[tuple[str, str], list[str]] = {}
    for e in events:
        c = _change(e)
        r = c.get("rests") if c else None
        if (
            isinstance(r, dict)
            and r.get("rule") == RULE
            and isinstance(r.get("on"), dict)
            and e.get("id") not in voided
        ):
            for cid, ids in r["on"].items():
                if isinstance(ids, list):
                    out.setdefault((c.get("id"), cid), []).extend(
                        i for i in ids if isinstance(i, str)
                    )
    return out


def _days(events) -> tuple[dict[str, str], dict[str, str]]:
    """({page id: the day a change event first named it}, {page id: the day of its last
    `status` set_field}): a page made on or after its premise changed does not rest on it (the
    decision that replaced a superseded one links it)."""
    born: dict[str, str] = {}
    status: dict[str, str] = {}
    for e in events:
        c = _change(e)
        if c and isinstance(c.get("id"), str):
            born.setdefault(c["id"], str(e.get("day") or ""))
            if c.get("op") == "set_field" and c.get("target") == "status":
                status[c["id"]] = str(e.get("day") or "")
    return born, status


def goal_lines(rows: list[dict], hidden: set[str] = frozenset()) -> set[str]:
    """The ids of the live me/goals lines that share a name a changed line of PAGES dropped
    (premises over `## Past` lines; job-to-goal: "Get promoted at Finly" once "I work at Finly"
    is revised), none on a `hidden` (private) page. `rows`: claims.rows, any status."""
    from keepfold import claims

    if GOALS in hidden:
        return set()
    ps = [p for p in premises(rows) if p["page"] not in hidden]
    if not ps:
        return set()
    news = {p["new"] for p in ps}
    return {
        r["id"]
        for r in rows
        if r["page"] == GOALS
        and r["status"] == "live"
        and claims.bare(r["text"]) not in news  # a premise's own newer line
        and any(_why(p, claims.bare(r["text"])) for p in ps)
    }


class _View(NamedTuple):
    """The pages one `pages` call reads, indexed once: `notes` as the index serves them, each
    page's `kind` and `status`, and `born` (`_days`)."""

    notes: dict
    kind: dict
    status: dict
    born: dict

    def open_track(self, i: str, out: dict) -> bool:
        """A plan that is still going and not yet flagged."""
        return self.kind.get(i) == "track" and i not in out and self.status[i] not in DONE


def _track_text(n: dict) -> str:
    """The text of a plan a name can show up in: title, summary and body."""
    return f"{n['title']}\n{n['fields'].get('summary') or ''}\n{n['body']}"


def touched(events) -> dict[str, list[str]]:
    """{page id: [ts of the first change event naming it, ts of the last, day of the last]}."""
    out: dict[str, list[str]] = {}
    for e in events:
        c = _change(e)
        if c and isinstance(c.get("id"), str):
            ts, day = str(e.get("ts") or ""), str(e.get("day") or "")
            out.setdefault(c["id"], [ts, ts, day])[1:] = [ts, day]
    return out


def pages(
    notes: dict,
    edges: list[tuple[str, str]],
    rows: list[dict],
    events,
    held: dict | None = None,
    *,
    cites: list[tuple[str, str]] = (),
) -> dict[str, tuple[str, str]]:
    """{page id: (why, detail)} for each page that rests on a changed premise. `why` is
    Keepfold's own words with page ids ("[[zoho-oa]] is done", "[[use-postgres]] is superseded",
    "me/goals changed"), safe outside the untrusted wrap; `detail` is note text (the shared name)
    for inside it only. `notes`: the index's pages ({kind, title, fields, body}; no private or
    withheld one), `edges`: its (src, dst) links, `rows`: claims.rows, `events`: the log (when
    each page was made, `_days`), `held`: premises', `cites`: the (decision, page) links."""
    out: dict[str, tuple[str, str]] = {}
    status = {i: str(n["fields"].get("status") or "") for i, n in notes.items()}
    born, stale_on = _days(events)
    view = _View(notes, {i: n["kind"] for i, n in notes.items()}, status, born)
    tests = _flag_stale_decisions(view, edges, stale_on, out)
    _flag_finished_plans(view, tests, out)
    _flag_edited_citations(view, cites, touched(events), out)
    ps = [p for p in premises(rows, held) if p["page"] in notes]  # a withheld page is none
    df = word_df(notes) if SINGLE_CAP is not None else None  # E-S4 arm B; None = today's rule
    _flag_by_name(view, ps, out, df)
    _flag_by_goal_word(view, ps, rows, out, df)
    _flag_by_guess(view, ps, events, out)
    return out


def _flag_stale_decisions(
    view: _View, edges: list[tuple[str, str]], stale_on: dict[str, str], out: dict
) -> dict[str, set[str]]:
    """Flag each live page that links a superseded or retired decision (one made after the
    decision went stale does not rest on it), in `out`. Returns {plan: the tests it links}."""
    kind, status = view.kind, view.status
    tests: dict[str, set[str]] = {}
    for src, dst in edges:
        if src not in kind or dst not in kind or src == dst:
            continue
        if kind[dst] == "assessment" and kind[src] == "track":
            tests.setdefault(src, set()).add(dst)
        elif (
            kind[dst] == "decision"
            and status[dst] in STALE
            and kind[src] in DEPENDENT_KINDS
            and status[src] not in (*STALE, *DONE)
            and not (dst in stale_on and view.born.get(src, "") >= stale_on[dst])
        ):
            out.setdefault(src, (f"[[{dst}]] is {status[dst]}", ""))
    return tests


def edited_citations(
    cites: list[tuple[str, str]], touched: dict[str, list[str]]
) -> dict[str, tuple[str, str]]:
    """{decision: (ts, "may be stale: [[page]] changed on <day>")} for each (decision, page) of
    `cites` whose page has a change event after the decision's last one, naming the latest
    page. A page made after the decision is a later link, not an edit of what it cited."""
    late: dict[str, tuple[str, str]] = {}
    for src, dst in cites:
        if src not in touched or dst not in touched:
            continue
        (dst_first, dst_last, day), (src_first, src_last, _) = touched[dst], touched[src]
        if dst_first < src_first and dst_last > src_last and dst_last > late.get(src, ("",))[0]:
            late[src] = (dst_last, f"may be stale: [[{dst}]] changed on {day}")
    return late


def _flag_edited_citations(
    view: _View, cites: list[tuple[str, str]], touched: dict[str, list[str]], out: dict
) -> None:
    """Flag each live decision that links a page (not a decision: `_flag_stale_decisions` has
    those) edited after the decision (`edited_citations`), in `out`."""
    live = [
        (src, dst)
        for src, dst in cites
        if view.kind.get(src) == "decision"
        and view.status[src] not in (*STALE, *DONE)
        and view.kind.get(dst, "decision") != "decision"
    ]
    for src, (_, why) in edited_citations(live, touched).items():
        out.setdefault(src, (why, ""))


def _flag_finished_plans(view: _View, tests: dict[str, set[str]], out: dict) -> None:
    """Flag each open plan whose linked tests all have a result, naming up to MAX_NAMED."""
    for t, ids in tests.items():
        done = sorted(
            i for i in ids if str(view.notes[i]["fields"].get("outcome") or "pending") != "pending"
        )
        if len(done) == len(ids) and view.status[t] not in DONE:
            named = " and ".join(f"[[{i}]]" for i in done[:MAX_NAMED])
            out[t] = (f"{named} {'is' if len(done) == 1 else 'are'} done", "")


def _flag_by_name(view: _View, ps: list[dict], out: dict, df: Df | None = None) -> None:
    """Flag each open plan that says a name a changed line of PAGES dropped, unless the plan
    was made on or after the change."""
    for i, n in view.notes.items() if ps else ():
        if not view.open_track(i, out):
            continue
        text = _track_text(n)
        born = view.born.get(i, "")
        if why := next(
            (w for p in ps if not (p["day"] and born >= p["day"]) and (w := _why(p, text, df))),
            None,
        ):
            out[i] = why


def _flag_by_goal_word(
    view: _View, ps: list[dict], rows: list[dict], out: dict, df: Df | None = None
) -> None:
    """Flag each open plan that shares a word with a live goal resting on a changed line."""
    gw = _goal_words(ps, rows, df) if GOALS in view.notes else {}  # a withheld goals page: none
    for i, n in view.notes.items() if gw else ():
        if not view.open_track(i, out):
            continue
        if w := next(
            (
                w
                for w in sorted(_words(_track_text(n)))
                if w in gw and not (gw[w]["day"] and view.born.get(i, "") >= gw[w]["day"])
            ),
            None,
        ):
            out[i] = (f"me/{gw[w]['page']} changed", w)


def _flag_by_guess(view: _View, ps: list[dict], events, out: dict) -> None:
    """Flag each open plan a model put under a changed line when the line changed (`guess`,
    as `_guessed` reads the log)."""
    changed = {(p["page"], p["id"]) for p in ps}
    for (page, cid), ids in _guessed(events).items() if changed else ():
        if (page, cid) not in changed:
            continue
        for i in ids:  # by meaning, as `guess` recorded them when the line changed
            if view.open_track(i, out):
                out[i] = (f"me/{page} changed", "")


def line(flag: tuple[str, str] | None) -> str:
    """A served row's mark inside the untrusted wrap: " (ask) <why>[: <detail>]", "" for none."""
    if not flag:
        return ""
    return f" (ask) {flag[0]}" + (f": {flag[1]}" if flag[1] else "")


# ---- chat pages: what the user's own lines say changed ------------------------------------------
# The chat import writes "My turns only" pages of kind `resource`, with no claim rows or links, so
# nothing above reads them. A pure fold over those pages' dated sentences (a question or a line
# over MAX_SENTENCE characters is none): a *change* is a line, said for the first time, with an
# update word (implicit.is_update) and a date or a name; it changes an earlier line of the same
# subject that gave another date (a *gone* one) or, with no dates, another name; a *dependent* is
# a line said before the change that says the gone date or the dropped name, or (a date pair) any
# date and a subject word of the pair. A change a later line on its subject takes back (the old
# value said again) is none. Nothing is stored; the sentence facts are kept by text.
# shortcut: words match by sound (implicit._key), so two different words that sound alike (a
# subject word, a name) can pair; the query gate (`meets`) is what keeps that from showing.

MAX_SENTENCE = 400
MAX_OLDER = 8  # earlier lines one change line is paired with: the latest that qualify
SHARE = 0.5  # of the shorter line's subject that the two lines of a pair share
_SENT = re.compile(r"(?<=[.!?。！？।])\s*|\n+")
_CHAT_WORD = re.compile(
    r"[^\W_]+(?:[\u0900-\u0dff\u200c\u200d"
    r"\uaaeb-\uaaef\uaaf5\uaaf6\uabe3-\uabea\uabec\uabed]+[^\W_]*)*"
)


class Line(NamedTuple):
    """One sentence of a chat page: `at` (day, time) of its turn, `norm` its words casefolded."""

    pid: str
    at: tuple[str, str]
    text: str
    norm: str
    dates: tuple
    names: frozenset
    keys: frozenset
    grams: frozenset
    cue: bool


class Change(NamedTuple):
    """`new` changes `old`: `gone` the dates `old` gave that `new` does not (date pair) or
    `names` the names (name pair); `keys`, `grams` the subject they share."""

    old: Line
    new: Line
    gone: tuple
    names: frozenset
    keys: tuple
    grams: frozenset


@functools.cache
def _stop_skels() -> frozenset:
    """Skeletons of the function words and update words: never a subject word."""
    from keepfold import implicit, translit

    return frozenset(
        translit.skeleton(w)
        for w in (
            *_STOP,
            *implicit.UPDATE_WORDS,
            *implicit.UPDATE_POSTPONE,
            *implicit.UPDATE_SCRIPT,
        )
    )


def _grams(rest: str) -> frozenset:
    """The Han bigrams of a line's text (its values cut out) less the function strings."""
    from keepfold import implicit
    from keepfold.textnorm import HAN_RE, han_bigrams, han_fold

    out: set[str] = set()
    for run in HAN_RE.findall(implicit._HAN_STOP.sub(" ", rest)):
        run = han_fold(run)
        out.update(han_bigrams(run) if len(run) > 1 else ())
    return frozenset(out)


@functools.lru_cache(maxsize=1 << 16)
def _subject(text: str) -> tuple[frozenset, frozenset]:
    """(sound keys of the subject words, Han bigrams): what two lines share to be on one subject."""
    from keepfold import implicit

    keys = frozenset(k for k in implicit.subject(text)[0] if not k & _stop_skels())
    return keys, _grams(implicit.values(text)[1])


@functools.lru_cache(maxsize=1 << 16)
def _facts(text: str) -> tuple:
    """The `Line` fields after the text, read from it: words, dates, names, the subject's sound
    keys and Han bigrams, and whether it holds an update word."""
    from keepfold import implicit

    return (
        " ".join(_CHAT_WORD.findall(text.casefold())),
        tuple(v for v in implicit.values(text)[0] if v.kind == "date"),
        frozenset(names(text)),
        *_subject(text),
        implicit.is_update(text),
    )


_PLAIN = re.compile(r"[A-Z][A-Za-z]")


def _plain(text: str) -> bool:
    """A Latin line with no digit and no capital past its first letter holds no date and no name
    that counts (names() needs a capital or a number there, and a Latin name needs a capital): it
    is no old line, change, or dependent by date, so its facts are not read. It can still say a
    name a change dropped (shared() reads the text)."""
    return text.isascii() and not any(c.isdigit() for c in text) and not _PLAIN.search(text, 1)


# `callgate.paced`'s slices of the background fold, each about a millisecond (measured on 2,000
# chat pages, 16,000 lines: a page 2-3 ms, a line of `chat_changes` 0.15-0.22 ms, a change's
# flags 0.12-0.18 ms)
PAGE_EVERY, LINE_EVERY, CHANGE_EVERY = 1, 5, 8


class Stopped(Exception):
    """A fold told to stop (its thread's stop Event is set): its result is not wanted."""


def chat_lines(pages, stop: threading.Event | None = None) -> list[Line]:
    """The dated sentences the user said in the chat pages of `pages` (a {id: {body, ...}} map, or
    any iterable of (id, body): a lazy store streams them), oldest first (a page's own order for
    one turn). On a `callgate.background` thread it rests for a running call between pages: the
    pages stream with no store lock held between two of them."""
    out: list[Line] = []
    for pid, body in callgate.paced(
        ((i, n.get("body") or "") for i, n in pages.items()) if hasattr(pages, "items") else pages,
        PAGE_EVERY,
    ):
        if stop is not None and stop.is_set():
            raise Stopped
        if "**Me:**" in body:
            out += (Line(pid, at, sent, *_sentence_facts(sent)) for at, sent in _said(body))
    return sorted(out, key=lambda x: x.at)  # stable: a page's own order stays for one turn


def _said(body: str) -> Iterator[tuple[tuple[str, str], str]]:
    """(the turn's (day, time), sentence) for each statement, not question, of at most
    MAX_SENTENCE characters that the user made in a chat page, in the page's order."""
    from keepfold import origin, reldates

    marks = list(reldates._TURN.finditer(body))
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
        for turn in origin.me_turns(body[m.end() : end]):
            for sent in _SENT.split(turn.removeprefix("**Me:**")):
                sent = sent.strip()
                if sent and not sent.endswith(("?", "？")) and len(sent) <= MAX_SENTENCE:
                    yield (m[1], m[2]), sent


def _sentence_facts(sent: str) -> tuple:
    """The `Line` fields after the text: its words and its facts (`_facts`); a line `_plain`
    says holds none has only its words."""
    if _plain(sent):
        none = frozenset()
        return " ".join(_CHAT_WORD.findall(sent.casefold())), (), none, none, none, False
    return _facts(sent)


def _terms(keys, grams=()):
    """The index terms of a subject: each word's sound keys, their consonants and the first three
    consonants, and each Han bigram. Two words match (an equal key, equal consonants, or three
    alike at the start of longer ones: implicit._near, so പരീക്ഷ meets പരീക്ഷയ്ക്ക്) exactly when
    they share a term."""
    from keepfold import implicit

    for k in keys:
        for x in k:
            yield x
            if c := implicit._consonants(x):
                yield "c:" + c
                if len(c) >= 3:
                    yield "p:" + c[:3]
    yield from grams


@functools.lru_cache(maxsize=1 << 16)
def _term_set(keys: frozenset) -> frozenset:
    """`_terms` of `keys`, as a set (cached: lines repeat their subjects)."""
    return frozenset(_terms(keys))


def _near_keys(a, b) -> list:
    """`a`'s words (sound keys) that the set of words `b` says too, with endings apart."""
    bt = _term_set(frozenset(b))
    return [x for x in a if not bt.isdisjoint(_term_set(frozenset((x,))))]


def _latin(text: str) -> bool:
    """Whether most of the letters of `text` are ASCII."""
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(c.isascii() for c in letters) * 2 > len(letters)


def _real(text: str, found: set[str]) -> set[str]:
    """In a Latin-script line a name has a capital (a lowercase pair there is a word pair)."""
    return {n for n in found if n != n.casefold()} if _latin(text) else set(found)


def _name_keys(found: set[str]) -> frozenset:
    """The sound keys of the words of each name in `found`."""
    from keepfold import implicit

    return frozenset(k for n in found for w in n.split() if (k := implicit._key(w)))


def _enough(ks, gs, *, okeys, ograms, nkeys, ngrams) -> bool:
    """The pair shares at least SHARE of the shorter line's subject (sound keys, Han bigrams)."""
    oh, nh = len(okeys) + len(ograms), len(nkeys) + len(ngrams)
    if not (ks or gs) or not oh or not nh:
        return False
    return (min(len(ks), len(_near_keys(nkeys, okeys))) + len(gs)) / min(oh, nh) >= SHARE


def _pair(o: Line, n: Line) -> Change | None:
    """`n` changes `o` (the date branch when `n` holds dates, else the name branch), or None."""
    if n.dates:
        return _date_change(o, n)
    return None if o.dates else _name_change(o, n)


def _date_change(o: Line, n: Line) -> Change | None:
    """`n` gives a date and `o` gave another, both on one subject."""
    from keepfold import implicit

    gone = tuple(d for d in o.dates if not any(implicit._same_key(d, x) for x in n.dates))
    if not gone:
        return None
    ks, gs = _near_keys(o.keys, n.keys), o.grams & n.grams
    if not _enough(ks, gs, okeys=o.keys, ograms=o.grams, nkeys=n.keys, ngrams=n.grams):
        return None
    return Change(o, n, gone, frozenset(), tuple(ks), gs)


def _name_change(o: Line, n: Line) -> Change | None:
    """Neither line has a date; `n` gives a name `o` does not say and drops one `o` does, both
    on one subject."""
    gone = _real(o.text, {x for x in o.names if not _has(n.text, x)})
    new = _real(n.text, {x for x in n.names if not _has(o.text, x)})
    if not gone or not new:
        return None
    # value words (a dropped or a new name) leave the subject; a word both lines say stays
    gk = {k for k in _name_keys(gone) if not any(k & y for y in n.keys)}
    nk = {k for k in _name_keys(new) if not any(k & y for y in o.keys)}
    okeys = frozenset(k for k in o.keys if not any(k & y for y in gk))
    nkeys = frozenset(k for k in n.keys if not any(k & y for y in nk))
    ks = _near_keys(okeys, nkeys)
    drop = {g for nm in gone | new for g in _grams(nm)} - (o.grams & n.grams)
    gs = (o.grams & n.grams) - drop
    if not _enough(ks, gs, okeys=okeys, ograms=o.grams - drop, nkeys=nkeys, ngrams=n.grams - drop):
        return None
    return Change(o, n, (), frozenset(gone), tuple(ks), gs)


class _Index:
    """The lines by the terms of their subject, and (made on first use) by date month, word and
    Han bigram: where a comparison starts, so a change line meets only lines that could match."""

    def __init__(self, lines: list[Line]):
        self.lines = lines
        # all lines, the lines with a date, and the lines with a name and no date: the three
        # kinds of old line and dependent a change can meet
        self.pools = {"": defaultdict(list), "dated": defaultdict(list), "named": defaultdict(list)}
        for i, x in enumerate(lines):
            for t in set(_terms(x.keys, x.grams)):
                self.pools[""][t].append(i)
                if x.dates:
                    self.pools["dated"][t].append(i)
                elif x.names:
                    self.pools["named"][t].append(i)
        self._months = self._days = self._words = self._hans = None

    def sharing(self, keys, grams, among: str = "") -> set[int]:
        """The lines (of the pool `among`) that share a term with the words and bigrams."""
        pool = self.pools[among]
        return {i for t in set(_terms(keys, grams)) for i in pool.get(t, ())}

    def older(self, n: Line, pool: str, before: int):
        """(index, shared) of each line before index `before` of `pool` that shares a term with a
        word or a Han bigram of `n`, latest first; shared: how many of those words and bigrams.
        Lazy, so a caller that stops early reads only the latest lines."""
        pool = self.pools[pool]

        def unit(terms) -> Iterator[int]:  # one word or bigram: its lines, latest first
            lists = [lst for t in terms if (lst := pool.get(t))]
            down = (
                map(lst.__getitem__, range(bisect_left(lst, before) - 1, -1, -1)) for lst in lists
            )
            return (i for i, _ in groupby(heapq.merge(*down, reverse=True)))

        units = [unit(set(_terms((k,), ()))) for k in n.keys]
        units += [unit(set(_terms((), (g,)))) for g in n.grams]
        for i, same in groupby(heapq.merge(*units, reverse=True)):
            yield i, sum(1 for _ in same)

    def on_day(self, g) -> list[int]:
        """The lines (in order) with a date that may be date `g`: its month, and its day when
        both say one (implicit._same_key then decides on the year)."""
        if self._months is None:
            self._months, self._days = defaultdict(list), defaultdict(list)
            for i, x in enumerate(self.lines):
                for m in {d.key[1] for d in x.dates}:
                    self._months[m].append(i)
                for md in {d.key[1:] for d in x.dates}:
                    self._days[md].append(i)
        m, day = g.key[1:]
        if day is None:
            return self._months.get(m, [])
        return sorted({*self._days.get((m, day), ()), *self._days.get((m, None), ())})

    def saying(self, name: str) -> list[int]:
        """The lines that may say `name` (all its words, or its first two Han characters)."""
        if _HAN.fullmatch(name):
            return sorted(self._han_pairs().get(name[:2], ()))
        words = self._word_lines()
        found = [words.get(m.group().casefold(), set()) for m in _TOKEN.finditer(name)]
        return sorted(set.intersection(*found)) if found else range(len(self.lines))

    def _han_pairs(self) -> dict[str, set[int]]:
        """{two Han characters: the lines that hold them next to each other}, made once."""
        if self._hans is None:
            self._hans = defaultdict(set)
            for i, x in enumerate(self.lines):
                for h in _HAN.findall(x.text):
                    for k in range(len(h) - 1):
                        self._hans[h[k : k + 2]].add(i)
        return self._hans

    def _word_lines(self) -> dict[str, set[int]]:
        """{casefolded word: the lines that say it}, made once."""
        if self._words is None:
            self._words = defaultdict(set)
            for i, x in enumerate(self.lines):
                for m in _TOKEN.finditer(x.text):
                    self._words[m.group().casefold()].add(i)
        return self._words


def _reverted(c: Change, lines: list[Line], ix: _Index, ats: list) -> bool:
    """A later line on the change's subject (it shares a word or a Han bigram with the change line)
    says the old date or name again: the change was taken back."""
    from keepfold import implicit

    n, start = c.new, bisect_right(ats, c.new.at)  # the lines after the change are lines[start:]

    def back(r: Line) -> bool:
        return r.norm != n.norm and bool(_near_keys(r.keys, n.keys) or r.grams & n.grams)

    for g in c.gone:
        same = ix.on_day(g)
        for i in same[bisect_left(same, start) :]:
            if any(implicit._same_key(g, x) for x in lines[i].dates) and back(lines[i]):
                return True
    return any(
        i >= start and _has(lines[i].text, nm) and back(lines[i])
        for nm in c.names
        for i in ix.saying(nm)
    )


def chat_changes(
    lines: list[Line], ix: _Index | None = None, stop: threading.Event | None = None
) -> list[Change]:
    """The (old line, change line) pairs of `lines` (`chat_lines`) that stand. A date pair needs
    the old line to share at least SHARE of the shorter subject's words, so a candidate is kept
    only while the count of the change line's words (and bigrams) it shares allows that."""
    ix = ix or _Index(lines)
    ats = [x.at for x in lines]
    first: dict[str, tuple] = {}
    for x in lines:
        first.setdefault(x.norm, x.at)  # oldest first
    out: list[Change] = []
    for n in callgate.paced(lines, LINE_EVERY):
        if not (n.cue and (n.dates or n.names) and first[n.norm] == n.at):
            continue
        if stop is not None and stop.is_set():
            raise Stopped
        found = _changes_to(n, lines, ix, ats)
        out += [c for c in found if not _reverted(c, lines, ix, ats)]
    return out


def _changes_to(n: Line, lines: list[Line], ix: _Index, ats: list) -> list[Change]:
    """The changes line `n` makes to earlier lines: the latest MAX_OLDER that qualify."""
    pool = "dated" if n.dates else "named"  # the old lines a date or a name change can meet
    un, seen, found = len(n.keys) + len(n.grams), set(), []
    for i, shared_with in ix.older(n, pool, bisect_left(ats, n.at)):  # latest first
        o = lines[i]
        if o.norm == n.norm or o.norm in seen:
            continue
        if n.dates and shared_with < SHARE * min(un, len(o.keys) + len(o.grams)):
            continue
        seen.add(o.norm)
        if c := _pair(o, n):
            found.append(c)
            if len(found) >= MAX_OLDER:
                break
    return found


def chat_pages(notes, stop: threading.Event | None = None) -> dict[str, list[tuple[str, str, str]]]:
    """{page id: [(why, detail, dependent sentence)]} for the chat pages of `notes` (`chat_lines`'
    `pages`; `stop`: raises Stopped once set) that say
    something resting on a changed line (see above). `why` is "[[<the change's page>]] changed
    it" (Keepfold's words and an id); `detail` the gone date as the line said it, or the dropped
    name (note text: inside the untrusted wrap only); the sentence is for the query gate (`meets`).
    {} when no line changes."""
    lines = chat_lines(notes, stop)
    ix = _Index(lines)
    flagger = _Flagger(lines, ix)
    for c in callgate.paced(chat_changes(lines, ix, stop), CHANGE_EVERY):
        if stop is not None and stop.is_set():
            raise Stopped
        flagger.flag_dependents(c)
    return flagger.out


class _Flagger:
    """Flags the chat lines that rest on each change, in time order, into `out` (the result of
    `chat_pages`). The first change's flag on a line stands."""

    def __init__(self, lines: list[Line], ix: _Index):
        self.lines, self.ix = lines, ix
        self.ats = [x.at for x in lines]
        self.out: dict[str, list[tuple[str, str, str]]] = {}
        self.done: set[tuple[str, str]] = set()  # (page, sentence) flagged
        # (words, bigrams) of a pair -> [the date lines sharing one, how far the changes have
        # read them, the lines a change skipped as its own premise]
        self.subject: dict[tuple, list] = {}

    def flag(self, i: int, c: Change, detail: str) -> bool:
        """Flag line `i`; False for a line that says the old or the new line again (the premise
        itself, not something resting on it), which a later change may still flag."""
        d = self.lines[i]
        if (d.pid, d.text) in self.done:
            return True
        if d.norm in (c.old.norm, c.new.norm):
            return False
        self.done.add((d.pid, d.text))
        self.out.setdefault(d.pid, []).append((f"[[{c.new.pid}]] changed it", detail, d.text))
        return True

    def flag_dependents(self, c: Change) -> None:
        """Flag the lines said before change `c` that rest on it."""
        before = bisect_left(self.ats, c.new.at)  # a dependent is said before the change
        if c.gone:
            self._flag_by_date(c, before)
        names_said = sorted({i for nm in c.names for i in self.ix.saying(nm) if i < before})
        for i in names_said:
            lines = self.lines
            if (lines[i].pid, lines[i].text) not in self.done and (  # the dropped name again
                nm := shared(c.old.text, set(c.names), lines[i].text)
            ):
                self.flag(i, c, nm)

    def _flag_by_date(self, c: Change, before: int) -> None:
        """Rule A: a line that says the gone date again. Rule B: any date line on the subject."""
        from keepfold import implicit

        detail, key = c.gone[0].shown, (frozenset(c.keys), c.grams)
        for g in c.gone:
            same = self.ix.on_day(g)
            for i in same[: bisect_left(same, before)]:
                if any(implicit._same_key(g, x) for x in self.lines[i].dates):
                    self.flag(i, c, detail)
        if key not in self.subject:
            self.subject[key] = [sorted(self.ix.sharing(*key, "dated")), 0, []]
        idx, seen, held = self.subject[key]
        cut = bisect_left(idx, before)
        self.subject[key][1:] = [
            max(seen, cut),
            [i for i in held + idx[seen:cut] if not self.flag(i, c, detail)],
        ]


def meets(query: str, sentence: str) -> bool:
    """The question is about the sentence: they share a subject word by sound (the function and
    update words, dates and numbers apart) or a Han bigram."""
    (qk, qg), (sk, sg) = _subject(query), _subject(sentence)
    return bool(qg & sg) or any(a & b for a in qk for b in sk)


# the resource pages (the pages that can be chats: kind `resource`; no column tells a chat without
# reading its body) up to which `ChatFlags` folds in the read itself. A fold of that many stays
# under about 150 ms on the dev box (see tests/test_read_chat_cascade.py); MemLife's worlds hold
# 41-45 chat pages and stay inside it, so the benchmark is deterministic.
CHAT_SYNC_MAX = 64


class ChatFlags:
    """`chat_pages` of one index, kept for its generation and vault. Up to CHAT_SYNC_MAX resource
    pages it runs in the read that needs it; above that, in ONE daemon thread, and a read serves
    the last finished result meanwhile ({} before the first): a flag is advice, a stale one is
    fine. The thread folds with no store lock held (the index streams bodies a batch at a time)
    and ends on `stop` (the store's release calls it). `fold(index, stop)` swaps in another
    pass over the pages (needs.standing's), `empty` is its result before the first, `name` its
    thread's."""

    def __init__(self, index, root, fold=None, empty=None, name="keepfold-chat-flags"):
        self.index, self.root = index, str(root)
        self._fn, self._name = fold, name
        self._lock = threading.Lock()  # the fields below; never held while folding
        self._key: tuple | None = None
        self._flags = {} if empty is None else empty
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._sized: tuple = (None, False)  # (key, big): counted once a generation

    def get(self) -> dict[str, list[tuple[str, str, str]]]:
        """The flags as of the index's generation, or (a big vault, a fold running) the last."""
        key = (self.root, self.index.gen)  # read first: a page changed meanwhile misses next time
        with self._lock:
            if self._key == key:
                return self._flags
            sized = self._sized
        if sized[0] != key:  # a read while the fold runs does not count every page again
            sized = self._sized = (
                key,
                sum(1 for n in self.index._notes.values() if n["kind"] == "resource")
                > CHAT_SYNC_MAX,
            )
        big = sized[1]
        if not big:
            flags = self._fold(None)
            with self._lock:
                self._key, self._flags = key, flags
            return flags
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._stop = stop = threading.Event()
                self._thread = threading.Thread(
                    target=self._run, args=(key, stop), name=self._name, daemon=True
                )
                self._thread.start()
            return self._flags

    def _run(self, key: tuple, stop: threading.Event) -> None:
        try:
            with callgate.background():  # the thread's own: it rests for a running call
                flags = self._fold(stop)
        except Stopped:
            return
        with self._lock:
            if not stop.is_set():
                self._key, self._flags = key, flags

    def _fold(self, stop: threading.Event | None) -> dict:
        """chat_pages over the index's resource pages; {} (and a warning) when it cannot read a
        line: a flag is advice, and must never stop a read."""
        log, chats, t = logging.getLogger(__name__), 0, time.perf_counter()
        if self._fn is not None:
            try:
                return self._fn(self.index, stop)
            except Stopped:
                raise
            except Exception:
                log.warning("%s failed", self._name, exc_info=True)
                return self._flags

        def pages():
            nonlocal chats
            for i, n in self.index.iter_notes(("resource",)):  # bodies of these only
                if "**Me:**" in (body := n["body"] or ""):
                    chats += 1
                    yield i, body

        try:
            flags = chat_pages(pages(), stop)
        except Stopped:
            raise
        except Exception:
            log.warning("chat flags failed", exc_info=True)
            return {}
        log.debug(
            "chat flags (%s): %d of %d chat pages, %.0f ms",
            "background" if stop is not None else "read",
            len(flags),
            chats,
            (time.perf_counter() - t) * 1000,
        )
        return flags

    def stop(self) -> None:
        """End the fold thread and wait for it (never with its lock held: it takes it to land)."""
        with self._lock:
            th, self._thread = self._thread, None
            self._stop.set()
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(2)
