"""Lifecycle cascades: when a premise changes, the pages and goal lines that rest on it are served
"(ask)" until the user says (truth maintenance: a dependent is flagged, never changed or hidden).
Folds at read time over the pages, their links and the claim lines; nothing is stored.

Premises and what rests on them:
- a test with a result (any outcome but pending): a plan (track) that links it, once every test
  the plan links has one ("[[zoho-oa]] is done");
- a decision whose status says it no longer holds (superseded, retired): the decisions, projects,
  plans and notes that link it, not one that `supersedes` it;
- a line of me/profile or me/goals revised or retired (its `## Past` line) or held back for a
  newer one (prime.held): the plans and live me/goals lines that share a name the newer line
  dropped (`names`), and the plans a loaded model guessed when the line changed (`guess`,
  recorded with RULE as review.collision's guesses are).

Light: never imports keepfold.semantic, so prime.served_claims (the prime hook) may call it.
"""

from __future__ import annotations

import re
import sys

# the version of `guess`'s rule, recorded with each guess (change.rests.rule); `pages` trusts
# only guesses of this version
RULE = 1
PAGES = ("profile", "goals")  # the me/ pages whose changed lines are premises
GOALS = "goals"  # the page whose live lines can rest on a changed one (job-to-goal)
STALE = ("superseded", "retired")  # semantic.STALE's decision statuses
DEPENDENT_KINDS = ("decision", "project", "track", "note")  # pages that cite a decision
MAX_NAMED = 2  # tests named in one "(ask)"
# a word: letters and digits, plus the Indic signs (vowel marks, virama) `\w` leaves out, so
# Devanagari and Malayalam words stay whole; the danda (U+0964, U+0965) is punctuation
_WORD = r"(?:[^\W_]|[\u0900-\u0963\u0966-\u0dff\u200c\u200d])"  # one word character
_TOKEN = re.compile(_WORD + "+")
_HAN = re.compile("[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]+")  # Han and kana
_HAN_STOP = frozenset("的了是在我你他她它们这那和与就不也都要会着过吗呢吧")  # function characters
HAN_GRAM = 3  # Han characters a shared name holds at least
# function words of the scripts with no capitals: a name pair never holds one (English, Hindi in
# Devanagari and Roman, Malayalam)
_STOP = frozenset((
    "a an and are as at be been but by can did do does for from had has have he her his i if in "
    "is it its me my of on or our she so than that the their them then there they this to was we "
    "were what when which who will with you your not no now also very just into over about more "
    "hai hain tha thi the ho hoon hu ka ke ki ko se mein me par pe ya aur ab mera mere meri nahi "
    "को के का की में से पर और या है हैं था थी थे हो हूँ हूं मैं मेरा मेरी मेरे यह वह ये वो भी तो ही कि जो "
    "नहीं अब एक इस उस कर करना करता रहता "
    "ഞാൻ എന്റെ ഒരു ആണ് ആയി ഉണ്ട് ഇല്ല അത് ഇത് ഈ ആ ഉം എന്ന പോലെ ഇപ്പോൾ ആകണം").split())
_MONTHS = frozenset("January February March April May June July August September October "
                    "November December Monday Tuesday Wednesday Thursday Friday Saturday "
                    "Sunday".split())


def _strong(text: str, m: re.Match) -> bool:
    """A word that names something: capitalised, but not a sentence's plain first word ("Clear
    GATE 2027" -> GATE), unless it is all capitals, mixed case or holds a digit (NCLEX, UWorld,
    2BHK)."""
    w = m.group()
    if len(w) < 2 or w.isdigit() or w == w.lower():
        return False
    before = text[:m.start()].rstrip()
    first = not before or before[-1] in ".!?;:"
    return not first or w.isupper() or w[1:] != w[1:].lower() or any(c.isdigit() for c in w)


def names(text: str) -> set[str]:
    """The name phrases of a line. Latin: each part of a run of capitalised words and numbers
    (only spaces between) that holds a `_strong` word; a single word of 3+ letters, not a month
    or weekday. Han: each HAN_GRAM-character piece of a Han run with no function character.
    Caseless scripts and lowercase Latin (no capital tells a name from a word): each pair of
    neighbouring words, with nothing between them but spaces, that are neither a stopword
    (_STOP) nor a number, nor a capitalised name word, casefolded.
    shortcut: a pair only, so a lone Devanagari or Malayalam word is no name, and _STOP holds
    English, Hindi and Malayalam only; add words or a language when a world needs it."""
    runs, run, end, plain, out = [], [], 0, [], set()
    for m in _TOKEN.finditer(text):
        strong, num = _strong(text, m), m.group().isdigit()
        if plain and text[plain[-1].end():m.start()].strip():  # punctuation breaks a word run
            plain = []
        w = m.group().casefold()
        if strong or num or _HAN.search(w) or w in _STOP or len(w) < 2:
            plain = []
        else:
            if plain:
                out.add(f"{plain[-1].group().casefold()} {w}")
            plain.append(m)
        if run and (not (strong or num) or text[end:m.start()].strip()):
            runs.append(run)
            run = []
        if strong or num:
            run.append((m, strong))
        end = m.end()
    runs.append(run)
    for run in runs:
        for i in range(len(run)):
            for j in range(i + 1, len(run) + 1):
                part = run[i:j]
                p = " ".join(text[part[0][0].start():part[-1][0].end()].split())
                if any(s for _, s in part) and (j - i > 1 or len(p) >= 3 and p not in _MONTHS):
                    out.add(p)
    for h in _HAN.findall(text):
        out |= {g for k in range(len(h) - HAN_GRAM + 1)
                if not _HAN_STOP.intersection(g := h[k:k + HAN_GRAM])}
    return out


def _words(text: str) -> set[str]:
    """The content words of a line: casefolded, 4+ characters, no stopword or number."""
    return {w for m in _TOKEN.finditer(text) if len(w := m.group().casefold()) >= 4
            and w not in _STOP and not w.isdigit() and not _HAN.search(w)}


def _goal_words(ps: list[dict], rows: list[dict]) -> dict[str, dict]:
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
            if r["page"] == GOALS and r["status"] == "live" and t != p["new"] and _why(p, t):
                out |= {w: p for w in _words(t) - _words(p["new"] or "")}
    return out


def _has(text: str, name: str) -> bool:
    if _HAN.fullmatch(name):
        return name in text
    flags = re.I if name == name.casefold() else 0  # a casefolded pair or digits: any case
    return re.search(rf"(?<!{_WORD}){re.escape(name)}(?!{_WORD})", text, flags) is not None


def dropped(old: str, new: str | None) -> set[str]:
    """The names of line `old` that its newer line `new` (None: retired) no longer says."""
    return {n for n in names(old) if new is None or not _has(new, n)}


def shared(old: str, gone: set[str], text: str) -> str:
    """The longest name of `gone` (`dropped` from `old`) that `text` says, "" for none; for Han,
    the longest piece of `old` around one ("新加坡工作", not "加坡工")."""
    found = [n for n in gone if _has(text, n)]
    for h in _HAN.findall(old):
        found += [h[i:j] for i in range(len(h)) for j in range(i + HAN_GRAM, len(h) + 1)
                  if h[i:j] in text and any(g in h[i:j] for g in gone)]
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
        out.append({"page": r["page"], "id": r["id"], "old": claims.bare(r["text"]),
                    "new": claims.bare(new["text"]) if new and new["status"] == "live" else None,
                    "day": claims.past_link(r["text"])[0]})
    out += [{"page": p, "id": i, "old": claims.bare(by_id[p, i]["text"]),
             "new": claims.bare(new), "day": None}
            for (p, i), new in (held or {}).items() if p in PAGES and (p, i) in by_id]
    return out


def _why(p: dict, text: str) -> tuple[str, str] | None:
    """("me/<page> changed", the shared name) when `text` says a name premise `p` dropped."""
    name = shared(p["old"], dropped(p["old"], p["new"]), text)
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
    texts = [t for t in (old, *(g for g in goals if shared(old, gone, g)))
             if cut is not None and sem.cosine_counts(t)]
    ids = [i for i, t in tracks.items() if texts and sem.cosine_counts(t)]
    vecs = review._warm([claims.norm(t) for t in (*texts, *(tracks[i] for i in ids))]) \
        if ids else None
    out = set()
    for v in vecs[:len(texts)] if vecs is not None else ():
        cos = sorted(((float(v @ u), i) for u, i in zip(vecs[len(texts):], ids, strict=True)),
                     reverse=True)
        if cos[0][0] >= cut and (len(cos) == 1 or cos[0][0] - cos[1][0] >= review.MARGIN):
            out.add(cos[0][1])
    return sorted(out)


def _guessed(events) -> dict[tuple[str, str], list[str]]:
    """{(page, changed line's id): plan ids} that `guess` found when the line changed, as the
    unvoided change events record them (`rests`: {rule, on: {id: [plan ids]}}) under RULE; a
    guess of another rule is left out."""
    events = list(events)
    voided = {e.get("ref") for e in events if e.get("kind") == "void"}
    out: dict[tuple[str, str], list[str]] = {}
    for e in events:
        pl = e.get("payload") if e.get("kind") == "change" else None
        c = pl.get("change") if isinstance(pl, dict) else None
        r = c.get("rests") if isinstance(c, dict) else None
        if isinstance(r, dict) and r.get("rule") == RULE and isinstance(r.get("on"), dict) \
                and e.get("id") not in voided:
            for cid, ids in r["on"].items():
                if isinstance(ids, list):
                    out.setdefault((c.get("id"), cid), []).extend(
                        i for i in ids if isinstance(i, str))
    return out


def _days(events) -> tuple[dict[str, str], dict[str, str]]:
    """({page id: the day a change event first named it}, {page id: the day of its last
    `status` set_field}): a page made on or after its premise changed does not rest on it (the
    decision that replaced a superseded one links it)."""
    born: dict[str, str] = {}
    status: dict[str, str] = {}
    for e in events:
        pl = e.get("payload") if e.get("kind") == "change" else None
        c = pl.get("change") if isinstance(pl, dict) else None
        if isinstance(c, dict) and isinstance(c.get("id"), str):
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
    return {r["id"] for r in rows if r["page"] == GOALS and r["status"] == "live"
            and claims.bare(r["text"]) not in news  # a premise's own newer line
            and any(_why(p, claims.bare(r["text"])) for p in ps)}


def pages(notes: dict, edges: list[tuple[str, str]], rows: list[dict], events,
          held: dict | None = None) -> dict[str, tuple[str, str]]:
    """{page id: (why, detail)} for each page that rests on a changed premise. `why` is
    Keepfold's own words with page ids ("[[zoho-oa]] is done", "[[use-postgres]] is superseded",
    "me/goals changed"), safe outside the untrusted wrap; `detail` is note text (the shared name)
    for inside it only. `notes`: the index's pages ({kind, title, fields, body}; no private or
    withheld one), `edges`: its (src, dst) links, `rows`: claims.rows, `events`: the log (when
    each page was made, `_days`), `held`: premises'."""
    out: dict[str, tuple[str, str]] = {}
    kind = {i: n["kind"] for i, n in notes.items()}
    status = {i: str(n["fields"].get("status") or "") for i, n in notes.items()}
    born, stale_on = _days(events)
    tests: dict[str, set[str]] = {}
    for src, dst in edges:
        if src not in kind or dst not in kind or src == dst:
            continue
        if kind[dst] == "assessment" and kind[src] == "track":
            tests.setdefault(src, set()).add(dst)
        elif (kind[dst] == "decision" and status[dst] in STALE and kind[src] in DEPENDENT_KINDS
              and status[src] not in (*STALE, "done", "dropped")
              and not (dst in stale_on and born.get(src, "") >= stale_on[dst])):
            out.setdefault(src, (f"[[{dst}]] is {status[dst]}", ""))
    for t, ids in tests.items():
        done = sorted(i for i in ids if str(notes[i]["fields"].get("outcome") or "pending")
                      != "pending")
        if len(done) == len(ids) and status[t] not in ("done", "dropped"):
            named = " and ".join(f"[[{i}]]" for i in done[:MAX_NAMED])
            out[t] = (f"{named} {'is' if len(done) == 1 else 'are'} done", "")
    ps = [p for p in premises(rows, held) if p["page"] in notes]  # a withheld page is none
    for i, n in notes.items() if ps else ():
        if n["kind"] != "track" or i in out or status[i] in ("done", "dropped"):
            continue
        text = f"{n['title']}\n{n['fields'].get('summary') or ''}\n{n['body']}"
        if why := next((w for p in ps if not (p["day"] and born.get(i, "") >= p["day"])
                        and (w := _why(p, text))), None):
            out[i] = why
    gw = _goal_words(ps, rows) if GOALS in notes else {}  # a withheld goals page is none
    for i, n in notes.items() if gw else ():
        if n["kind"] == "track" and i not in out and status[i] not in ("done", "dropped"):
            text = f"{n['title']}\n{n['fields'].get('summary') or ''}\n{n['body']}"
            if w := next((w for w in sorted(_words(text)) if w in gw and not (
                    gw[w]["day"] and born.get(i, "") >= gw[w]["day"])), None):
                out[i] = (f"me/{gw[w]['page']} changed", w)
    changed = {(p["page"], p["id"]) for p in ps}
    for (page, cid), ids in _guessed(events).items() if changed else ():
        for i in ids:  # by meaning, as `guess` recorded them when the line changed
            if (page, cid) in changed and kind.get(i) == "track" and i not in out \
                    and status[i] not in ("done", "dropped"):
                out[i] = (f"me/{page} changed", "")
    return out


def line(flag: tuple[str, str] | None) -> str:
    """A served row's mark inside the untrusted wrap: " (ask) <why>[: <detail>]", "" for none."""
    if not flag:
        return ""
    return f" (ask) {flag[0]}" + (f": {flag[1]}" if flag[1] else "")
