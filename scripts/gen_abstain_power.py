"""The power sets for the abstention fit: no-answer questions in bulk, and the variant, trap and
probe sets of the search experiments. Deterministic (stdlib only, `random.Random(str)` streams),
no model, no network, and never a vault of the owner's.

What it writes into scripts/abstain_power/ (the data is git-ignored; MANIFEST.json holds the
SHA-256 of every file and of every input, and is committed):

- english_abs.jsonl, 200: a LongMemEval-S answerable question (not one of the 30 official `_abs`)
  whose binding entity (a person, company, city, course, amount or month) is swapped for a
  same-type distractor. The distractor occurs in >= 2 other haystacks, is absent from the gold
  session, and is absent from the whole haystack (75%) or present in a non-gold session, a
  cross-document decoy (25%). Types are read off the haystacks by the cue before an entity ("work
  at X", "trip to X", "my sister X"), never from a list of names.
- indic_noans.jsonl, 150, 15 per form (hi-deva, hi-roman, ml-mlym, ml-roman from memlife v5; bn,
  ur, mr, te, ta, ne from the bench fixture, which is the only data with those languages): a
  question asked of a vault with the evidence taken out. memlife: a `recall` question of the
  world, minus every session that holds a value of its (subject, attribute) slot. Bench: a topic
  question over the language's native documents, minus the ones rated 2 for it. (Every memlife
  world of a form has the same slots, so another world's slot is never absent from this one.)
- dated_noans.jsonl, 40: the swap of english_abs with a month the haystack has sessions in.
- variants.jsonl (80 pairs, 40 dev / 40 held-out), sound_alikes.jsonl (40), homographs.jsonl (20),
  name_traps.jsonl (30): small vaults written from sources.json, which is committed before any
  generation. A name trap's word sits in a pack's `stopwords.roman` (assets/lang/*.json).

Every item has `source_question_id` and `haystack_id` (null for the template sets, which have no
source question) and `group`, the id the grouped folds of abstain_fit.py share.

    uv run python scripts/gen_abstain_power.py --lme .bench/longmemeval/longmemeval_s_cleaned.json
    uv run python scripts/gen_abstain_power.py --check     # regenerate, compare with MANIFEST.json
"""

from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import random
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent / "abstain_power"
SEED = "abstain-power-27dec"
SIZES = {
    "english": 200,
    "decoy": 50,  # of the english ones: the cross-document decoys
    "dated": 40,
    "per_form": 15,
}
MEMLIFE_FORMS = ("hi-deva", "hi-roman", "ml-mlym", "ml-roman")
BENCH_FORMS = ("bn", "ur", "mr", "te", "ta", "ne")

MONTHS = [m for m in calendar.month_name if m and m != "May"]  # "May" is also a verb
WEEKDAYS = list(calendar.day_name)
TOKEN = re.compile(r"\$\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?|[A-Za-z][A-Za-z'’-]*")
AMOUNT = re.compile(r"\$\d[\d,]*(?:\.\d+)?")
# "5-day", "3 weeks": its type carries the unit, so a swap keeps it ("QUANTITY:weeks")
QUANTITY = re.compile(
    r"\b\d+(?:\.\d+)?[- ](days?|weeks?|months?|years?|hours?|minutes?|miles?|gallons?|pounds?)\b"
)
WORD = r"[A-Z][A-Za-z0-9&'’-]*"
NAME = WORD + "(?: " + WORD + "){0,2}"  # one to three capitalised words
MID_SENTENCE_NAME = re.compile(r"(?<=[a-z,;] )(" + NAME + ")")
# The word before an entity decides its type; a type needs >= 2 haystacks voting for it.
CUES = {
    "CITY": r"(?:trip to|travel(?:ed|led|ing)? to|visit(?:ed|ing)?|moved to|flew to|flight to|"
    r"living in|live in|lived in|stay(?:ed|ing)? in|vacation in|vacation to|headed to|born in|"
    r"based in)",
    "COMPANY": r"(?:work(?:ed|s|ing)? (?:at|for)|job at|intern(?:ed)? at|"
    r"bought (?:it )?(?:from|at)|ordered (?:it )?from|shop(?:ped|ping)? at|subscri\w+ to|"
    r"account (?:with|on)|using|on|at)",
    "PERSON": r"(?:my (?:friend|sister|brother|mom|dad|mother|father|colleague|boss|cousin|"
    r"neighbor|aunt|uncle|coach|teacher|doctor|wife|husband|partner|roommate|son|daughter)|"
    r"named|called|Dr\.|Mr\.|Ms\.|Mrs\.)",
    "COURSE": r"(?:course in|course on|class in|degree in|major in|studying|studied|"
    r"certification in)",
}
CUE_RX = {t: re.compile(r"\b" + c + " (" + NAME + ")") for t, c in CUES.items()}
MIN_SESSIONS = 40  # sessions a memlife world keeps after an ablation
MIN_VOTES = 2  # haystacks that voted for the type
MIN_SHARE = 0.6
LOWER_MAX = 0.1  # a proper noun is lower-case in at most this share of its occurrences


# --- small helpers ----------------------------------------------------------------------------


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def line(obj: dict) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")


def rng_for(seed: str, label: str) -> random.Random:
    return random.Random(f"{seed}/{label}")


def tokens(text: str) -> list[str]:
    """Lower-case word tokens, a possessive cut ("Rachel's" is "rachel")."""
    out = []
    for t in TOKEN.findall(text):
        t = t.lower().replace("’", "'")
        out.append(t[:-2] if t.endswith("'s") else t.rstrip("'"))
    return out


def _strip(surface: str) -> str:
    """An entity as written, without a possessive ending."""
    surface = surface.rstrip("'’")
    return surface[:-2] if surface.endswith(("'s", "’s")) else surface


def key(entity: str) -> tuple[str, ...]:
    return tuple(tokens(entity))


def user_text(q: dict) -> str:
    return " ".join(t["content"] for s in q["haystack_sessions"] for t in s if t["role"] == "user")


# --- typed entity pools from the haystacks ---------------------------------------------------


class Counts:
    """What the haystacks say, counted once: per surface form the haystacks that hold it (by the
    cue before it, and whatever the cue), and the lower and upper case uses of every word."""

    def __init__(self, qs: list[dict]):
        self.votes: dict[str, Counter] = defaultdict(Counter)  # surface -> type -> haystacks
        self.low, self.cap = Counter(), Counter()
        self.loose, self.amounts, self.quantities = Counter(), Counter(), Counter()
        for q in qs:
            text = user_text(q)
            self._cued(text)
            for w in re.findall(r"[A-Za-z]+", text):
                (self.cap if w[0].isupper() else self.low)[w.lower()] += 1
            self.amounts.update(set(AMOUNT.findall(text)))
            self.quantities.update({m.group(0) for m in QUANTITY.finditer(text)})
            self.loose.update({_strip(m.group(1)) for m in MID_SENTENCE_NAME.finditer(text)})

    def _cued(self, text: str) -> None:
        seen = {(_strip(m.group(1)), typ) for typ, rx in CUE_RX.items() for m in rx.finditer(text)}
        for surface, typ in seen:
            self.votes[surface][typ] += 1

    def proper(self, k: tuple[str, ...]) -> bool:
        """A name: no month or weekday, and no word that is mostly written in lower case."""
        days = MONTH_KEYS | WEEKDAY_KEYS | {d + "s" for d in WEEKDAY_KEYS}
        if not k or k[0] in days or len(k[0]) < 3 or any("'" in t for t in k):
            return False
        low, cap = self.low, self.cap
        return all(low[t] / (low[t] + cap[t] + 1e-9) <= LOWER_MAX for t in k if t.isalpha())


class Pools:
    """Entities typed by the cue before them (or by their shape), with a display form each."""

    def __init__(self, qs: list[dict]):
        counts = Counts(qs)
        self.typed: dict[tuple[str, ...], str] = {}
        self.surface: dict[tuple[str, ...], str] = {}
        self._by_cue(counts)
        self._untyped_names(counts)
        self._display_forms(counts.votes)
        self._by_shape(counts)

    def _by_cue(self, counts: Counts) -> None:
        by_key: dict[tuple[str, ...], Counter] = defaultdict(Counter)
        for surface, c in counts.votes.items():
            by_key[key(surface)].update(c)
        for k, c in by_key.items():
            typ, n = c.most_common(1)[0]
            if not k or n < MIN_VOTES or n / sum(c.values()) < MIN_SHARE:
                continue
            if len(k) < 2 if typ == "COURSE" else not counts.proper(k):
                continue
            self.typed[k] = typ

    def _untyped_names(self, counts: Counts) -> None:
        """A proper noun no cue typed (a title, an event, a brand) is OTHER."""
        for surface, n in sorted(counts.loose.items()):
            k = key(surface)
            if n >= MIN_VOTES and k not in self.typed and counts.proper(k):
                self.typed[k] = "OTHER"
                counts.votes[surface]["OTHER"] += n

    def _display_forms(self, votes: dict[str, Counter]) -> None:
        """The form shown for a key: the most voted, then the first in order."""
        best: dict[tuple[str, ...], tuple[int, str]] = {}
        for surface in sorted(votes):
            n = sum(votes[surface].values())
            if key(surface) not in best or n > best[key(surface)][0]:
                best[key(surface)] = (n, surface)
        self.surface = {k: v[1] for k, v in best.items() if k in self.typed}

    def _by_shape(self, counts: Counts) -> None:
        """Amounts and quantities (typed by their unit) from the text, months and weekdays."""
        for a, n in counts.amounts.items():
            if n >= MIN_VOTES:
                self._add(a, "AMOUNT")
        for a, n in counts.quantities.items():
            if n >= MIN_VOTES:
                self._add(a, "QUANTITY:" + QUANTITY.fullmatch(a).group(1))
        for names, typ in ((MONTHS, "MONTH"), (WEEKDAYS, "WEEKDAY")):
            for name in names:
                self._add(name, typ)

    def _add(self, surface: str, typ: str) -> None:
        self.typed[key(surface)] = typ
        self.surface[key(surface)] = surface

    def of(self, typ: str) -> list[tuple[str, ...]]:
        return sorted(k for k, t in self.typed.items() if t == typ)


MONTH_KEYS = {m.lower() for m in calendar.month_name if m}
WEEKDAY_KEYS = {d.lower() for d in calendar.day_name}


def question_entities(question: str, pools: Pools) -> list[tuple[str, tuple[str, ...], str]]:
    """(surface, key, type) of the typed entities in a question, in text order: the longest typed
    run of words from each capitalised phrase, and every dollar amount."""
    found = []
    for m in re.finditer(QUANTITY.pattern + "|" + NAME + "|" + AMOUNT.pattern, question):
        words = m.group(0).split(" ")
        for n in range(len(words), 0, -1):
            surface = _strip(" ".join(words[:n]))
            k = key(surface)
            if k in pools.typed and (m.start() > 0 or m.group(0)[0] in "$0123456789"):
                found.append((m.start(), surface, k, pools.typed[k]))
                break
    return [(s, k, t) for _, s, k, t in sorted(found)]


# --- part 1 and 5: the LongMemEval entity swaps ----------------------------------------------


class Haystack:
    """What each question's haystack holds of every candidate entity: in the gold sessions, and in
    the others."""

    def __init__(self, qs: list[dict], pools: Pools):
        keys = set(pools.typed)
        self.pools = pools
        self.gold: dict[str, set] = {}
        self.rest: dict[str, set] = {}
        self.df: Counter = Counter()
        for q in qs:
            ids = set(q["answer_session_ids"])
            g, r = [], []
            for sid, sess in zip(q["haystack_session_ids"], q["haystack_sessions"], strict=True):
                (g if sid in ids else r).extend(tokens(" ".join(t["content"] for t in sess)))
            qid = q["question_id"]
            self.gold[qid] = _hits(g, keys)
            self.rest[qid] = _hits(r, keys)
            self.df.update(self.gold[qid] | self.rest[qid])


def _hits(toks: list[str], keys: set[tuple[str, ...]]) -> set[tuple[str, ...]]:
    """The keys (one to three tokens) that occur in the token list as a run."""
    out: set[tuple[str, ...]] = set()
    for n in (1, 2, 3):
        want = {k for k in keys if len(k) == n}
        runs = zip(*(toks[i:] for i in range(n)), strict=False)
        out |= want & (set(runs) if n > 1 else {(t,) for t in set(toks)})
    return out


def distractors(
    typ: str, k: tuple[str, ...], asked: set[str], hay: Haystack, qid: str
) -> list[tuple[str, ...]]:
    """The same-type entities that may replace `k`: in two other haystacks, not in the gold
    session, not in the question. ("8 weeks" for "3 weeks" shares its unit, so it overlaps.)"""
    gold, rest = hay.gold[qid], hay.rest[qid]
    quantity = typ.startswith("QUANTITY")
    out = []
    for d in hay.pools.of(typ):
        if d == k or (set(d) & set(k) and not quantity) or set(d) <= asked or d in gold:
            continue
        if hay.df[d] - (d in rest) >= 2:  # other haystacks only
            out.append(d)
    return out


def swap_options(q: dict, pools: Pools, hay: Haystack) -> list[dict]:
    """Every way to swap one entity of the question: its entity present in the gold session, and
    the distractors per mode ("absent" from the whole haystack, or a "decoy" in a non-gold one)."""
    qid, out = q["question_id"], []
    rest = hay.rest[qid]
    asked = set(tokens(q["question"]))
    for surface, k, typ in question_entities(q["question"], pools):
        if k not in hay.gold[qid]:
            continue
        pool = distractors(typ, k, asked, hay, qid)
        modes = {
            "absent": [d for d in pool if d not in rest],
            "decoy": [d for d in pool if d in rest],
        }
        if any(modes.values()):
            out.append({"surface": surface, "key": k, "type": typ, "modes": modes})
    return out


def swapped(question: str, surface: str, new: str) -> str:
    i = question.index(surface)
    return question[:i] + new + question[i + len(surface) :]


def pick(
    options: dict[str, list[dict]], ids: list[str], mode: str, quota: int, taken: Counter
) -> list[tuple[str, int, str]]:
    """`quota` (question id, option index, mode). First one entity of each question; then, as the
    questions run out, a second entity of a question; last a second distractor for an entity.
    The twins of a question share its fold, so none of this leaks across folds."""
    out: list[tuple[str, int, str]] = []
    for stage in range(3):
        for qid in ids:
            for i, o in enumerate(options[qid]):
                n = taken[qid, i]
                free = len(o["modes"][mode]) > n
                if (
                    len(out) < quota
                    and free
                    and n == (stage == 2)
                    and (stage or _first(taken, qid))
                ):
                    out.append((qid, i, mode))
                    taken[qid, i] += 1
                    break
    return out


def _first(taken: Counter, qid: str) -> bool:
    return not any(c and q == qid for (q, _), c in taken.items())


def english_items(
    by_id: dict[str, dict], options: dict[str, list[dict]], pools: Pools, seed: str, sizes: dict
) -> list[dict]:
    rng = rng_for(seed, "english")
    ids = sorted(options)
    rng.shuffle(ids)
    taken: Counter = Counter()
    chosen = pick(options, ids, "decoy", sizes["decoy"], taken)
    chosen += pick(options, ids, "absent", sizes["english"] - len(chosen), taken)
    items, used = [], defaultdict(set)
    for qid, i, mode in sorted(chosen):
        q, opt = by_id[qid], options[qid][i]
        d = rng.choice([d for d in opt["modes"][mode] if d not in used[qid, i]])
        used[qid, i].add(d)
        new = pools.surface[d]
        items.append(
            {
                "id": f"pen-{len(items) + 1:03d}",
                "set": "english_abs",
                "q": swapped(q["question"], opt["surface"], new),
                "abs": True,
                "gold": [],
                "source_question_id": qid,
                "source_question": q["question"],
                "haystack_id": qid,
                "group": qid,
                "type": q["question_type"],
                "entity": {
                    "type": opt["type"],
                    "original": opt["surface"],
                    "distractor": new,
                    "position": mode,
                },
                "provenance": "longmemeval-s",
            }
        )
    return items


def when(s: str) -> datetime:
    return datetime.strptime(s[:10] + s[-5:], "%Y/%m/%d%H:%M")


def dated_items(
    by_id: dict[str, dict], options: dict[str, list[dict]], pools: Pools, seed: str, n: int
) -> list[dict]:
    """A swapped question that also names a month the haystack has sessions in (the date range
    matches pages, the content entity matches none)."""
    rng = rng_for(seed, "dated")
    ids = sorted(options)
    rng.shuffle(ids)
    items = []
    for qid in ids:
        q = by_id[qid]
        gold = set(q["answer_session_ids"])
        months = Counter(
            (when(d).year, when(d).month)
            for sid, d in zip(q["haystack_session_ids"], q["haystack_dates"], strict=True)
            if sid not in gold
        )
        rich = sorted(m for m, c in months.items() if c >= 2)
        opts = [
            o
            for o in options[qid]
            if o["type"] not in ("MONTH", "WEEKDAY") and o["modes"]["absent"]
        ]
        if not rich or not opts or len(items) >= n:
            continue
        y, mth = rng.choice(rich)
        o = opts[0]
        d = pools.surface[rng.choice(o["modes"]["absent"])]
        base = swapped(q["question"], o["surface"], d).rstrip("?")
        last = calendar.monthrange(y, mth)[1]
        items.append(
            {
                "id": f"dna-{len(items) + 1:03d}",
                "set": "dated_noans",
                "q": f"{base} in {calendar.month_name[mth]} {y}?",
                "abs": True,
                "gold": [],
                "source_question_id": qid,
                "source_question": q["question"],
                "haystack_id": qid,
                "group": qid,
                "type": q["question_type"],
                "as_of": q["question_date"],
                "range": [f"{y}-{mth:02d}-01", f"{y}-{mth:02d}-{last:02d}"],
                "pages_in_range": months[(y, mth)],
                "entity": {
                    "type": o["type"],
                    "original": o["surface"],
                    "distractor": d,
                    "position": "absent",
                },
                "provenance": "longmemeval-s",
            }
        )
    return items


# --- part 2: Indic and romanised no-answer items ---------------------------------------------


def ablation(world: dict, q: dict) -> tuple[dict, list[str]] | None:
    """(the slot a `recall` question asks, the sessions to take out so that none holds a value of
    its (subject, attribute)), or None when the question is no single-slot recall or too little
    of the world would be left."""
    by_value = {s["value"]: s for s in world["slots"]}
    slot = by_value.get(q["required"][0]) if len(q["required"]) == 1 else None
    if q["rule"] != "recall" or not slot:
        return None
    same = [
        x
        for x in world["slots"]
        if (x["subject"], x["attribute"]) == (slot["subject"], slot["attribute"])
    ]
    values = [x["value"].lower() for x in same]
    carriers = {x["session"] for x in same}
    gone = sorted(
        s["id"]
        for s in world["sessions"]
        if s["id"] in carriers
        or any(v in " ".join(t["text"] for t in s["turns"]).lower() for v in values)
    )
    return (slot, gone) if len(world["sessions"]) - len(gone) >= MIN_SESSIONS else None


def memlife_items(data: Path, seed: str, per_form: int) -> list[dict]:
    """A memlife `recall` question asked of its own world with every session that holds a value of
    its (subject, attribute) slot taken out: nothing left says the answer. Every world of a form
    has the same slots, so asking another world's question of this one is no absence."""
    items = []
    for form in MEMLIFE_FORMS:
        worlds = [
            w
            for p in sorted(data.glob(f"{form}-*.json"))
            if (w := json.loads(p.read_text("utf-8")))["form"] == form
        ]
        cands = [
            (w["world_id"], q, *got)
            for w in worlds
            for q in w["questions"]
            if (got := ablation(w, q))
        ]
        rng_for(seed, f"memlife/{form}").shuffle(cands)
        per_world: Counter = Counter()
        seen: set = set()
        for world, q, slot, gone in cands:
            if len(seen) >= per_form:
                break
            if (world, q["text"]) in seen or per_world[world] >= -(-per_form // len(worlds)):
                continue
            seen.add((world, q["text"]))
            per_world[world] += 1
            items.append(
                {
                    "id": f"ina-{form}-{len(seen):02d}",
                    "set": "indic_noans",
                    "form": form,
                    "q": q["text"],
                    "abs": True,
                    "gold": [],
                    "source_question_id": q["id"],
                    "haystack_id": world,
                    "group": world,
                    "excluded": gone,
                    "slot": {"subject": slot["subject"], "attribute": slot["attribute"]},
                    "provenance": "memlife-v5",
                }
            )
    return items


def bench_items(bench: Path, seed: str, per_form: int) -> list[dict]:
    def rows(name: str) -> list[dict]:
        return [json.loads(x) for x in (bench / name).read_text("utf-8").splitlines() if x]

    docs = {d["id"] for d in rows("docs.jsonl")}
    qs = rows("questions.jsonl") + rows("heldout.jsonl")
    items = []
    for code in BENCH_FORMS:
        native = sorted(d for d in docs if re.fullmatch(rf"[nc]-{code}-\d+", d))
        cands = sorted(
            (q for q in qs if q.get("lang") == code and q["type"] == "topic"),
            key=lambda q: q["id"],
        )
        cands = [q for q in cands if [d for d, r in q["rel"].items() if r == 2 and d in native]]
        rng_for(seed, f"bench/{code}").shuffle(cands)
        for n, q in enumerate(cands[:per_form], 1):
            gone = sorted(d for d, r in q["rel"].items() if r == 2 and d in native)
            items.append(
                {
                    "id": f"ina-{code}-{n:02d}",
                    "set": "indic_noans",
                    "form": code,
                    "q": q["q"],
                    "abs": True,
                    "gold": [],
                    "source_question_id": q["id"],
                    "haystack_id": f"bench-{code}",
                    "group": f"bench-{code}",
                    "vault": [d for d in native if d not in gone],
                    "excluded": gone,
                    "provenance": "bench-fixture",
                }
            )
    return items


# --- parts 3 and 4: the template sets --------------------------------------------------------


def variant_items(src: dict, seed: str) -> list[dict]:
    out = []
    for n, (a, b, lang) in enumerate(src["variant_pairs"], 1):
        rng = rng_for(seed, f"variant/{n}")
        pages = []
        n_b = rng.randint(5, 10)
        for spelling, count in (("a", 1), ("b", n_b)):
            word = a if spelling == "a" else b
            for i in range(count):
                pages.append(
                    {
                        "id": f"v{n:03d}-{spelling}{i + 1}",
                        "spelling": spelling,
                        "title": word.capitalize(),
                        "text": rng.choice(src["variant_templates"]).format(w=word),
                    }
                )
        out.append(
            {
                "id": f"var-{n:03d}",
                "set": "variant",
                "split": "dev" if n % 2 else "heldout",
                "lang": lang,
                "a": a,
                "b": b,
                "query_a": a,
                "query_b": b,
                "pages": pages,
                "source_question_id": None,
                "haystack_id": f"variant-{n:03d}",
                "group": f"variant-{n:03d}",
                "provenance": "sources.json",
            }
        )
    return out


def sound_alike_items(src: dict, seed: str) -> list[dict]:
    out = []
    for n, (x, y) in enumerate(src["sound_alikes"], 1):
        rng = rng_for(seed, f"sound/{n}")
        tmpl = src["sound_alike_templates"]
        pages = [
            {"id": f"s{n:03d}-{i + 1}", "title": x.capitalize(), "text": t.format(w=x)}
            for i, t in enumerate(rng.sample(tmpl, len(tmpl)))
        ]
        out.append(
            {
                "id": f"snd-{n:03d}",
                "set": "sound_alike",
                "word": x,
                "trap": y,
                "q": f"notes about the {y}",
                "expect": "pages hold the sound-alike word only: none is an answer",
                "pages": pages,
                "source_question_id": None,
                "haystack_id": f"sound-{n:03d}",
                "group": f"sound-{n:03d}",
                "provenance": "sources.json",
            }
        )
    return out


def homograph_items(src: dict) -> list[dict]:
    out = []
    for n, h in enumerate(src["homographs"], 1):
        page_a = src["homograph_page_a_template"].format(
            w=h["word"], lang=h["a"][0], gloss=h["a"][1]
        )
        out.append(
            {
                "id": f"hom-{n:03d}",
                "set": "homograph",
                "word": h["word"],
                "sense_a": h["a"],
                "sense_b": h["b"],
                "q": h["query"],
                "pages": [
                    {"id": f"h{n:03d}-a", "title": h["word"].capitalize(), "text": page_a},
                    {"id": f"h{n:03d}-b", "title": h["word"].capitalize(), "text": h["page_b"]},
                ],
                "relevant": [f"h{n:03d}-a"],
                "source_question_id": None,
                "haystack_id": f"homograph-{n:03d}",
                "group": f"homograph-{n:03d}",
                "provenance": "sources.json",
            }
        )
    return out


def roman_stopwords(lang: Path) -> dict[str, list[str]]:
    """word -> the packs whose `stopwords.roman` list holds it."""
    out: dict[str, list[str]] = defaultdict(list)
    for p in sorted(lang.glob("*.json")):
        sw = json.loads(p.read_text("utf-8")).get("stopwords") or {}
        for w in sw.get("roman", []):
            out[w.lower()].append(p.stem)
    return out


def name_trap_items(src: dict, lang: Path, seed: str) -> list[dict]:
    roman = roman_stopwords(lang)
    out = []
    for n, name in enumerate(src["name_traps"], 1):
        rng = rng_for(seed, f"name/{n}")
        packs = roman.get(name.lower())
        if not packs:
            raise SystemExit(f"{name} is in no pack's stopwords.roman")
        text, question = rng.choice(src["name_trap_templates"])
        pages = [{"id": f"n{n:03d}-0", "title": name, "text": text.format(w=name)}]
        for i, filler in enumerate(rng.sample(src["name_trap_filler_pages"], 3), 1):
            pages.append({"id": f"n{n:03d}-{i}", "title": f"Day {i}", "text": filler})
        out.append(
            {
                "id": f"nam-{n:03d}",
                "set": "name_trap",
                "word": name,
                "packs": packs,
                "q": question.format(w=name),
                "pages": pages,
                "relevant": [f"n{n:03d}-0"],
                "source_question_id": None,
                "haystack_id": f"name-{n:03d}",
                "group": f"name-{n:03d}",
                "provenance": "sources.json",
            }
        )
    return out


# --- the whole -------------------------------------------------------------------------------


def build(
    qs: list[dict],
    *,
    memlife: Path,
    bench: Path,
    lang: Path,
    sources: dict,
    seed: str = SEED,
    sizes: dict | None = None,
) -> dict[str, list[dict]]:
    """file name -> its items."""
    sizes = {**SIZES, **(sizes or {})}
    pools = Pools(qs)
    hay = Haystack(qs, pools)
    by_id = {q["question_id"]: q for q in qs}
    options = {
        qid: o
        for qid, q in sorted(by_id.items())
        if not qid.endswith("_abs") and (o := swap_options(q, pools, hay))
    }
    return {
        "english_abs.jsonl": english_items(by_id, options, pools, seed, sizes),
        "indic_noans.jsonl": memlife_items(memlife, seed, sizes["per_form"])
        + bench_items(bench, seed, sizes["per_form"]),
        "dated_noans.jsonl": dated_items(by_id, options, pools, seed, sizes["dated"]),
        "variants.jsonl": variant_items(sources, seed),
        "sound_alikes.jsonl": sound_alike_items(sources, seed),
        "homographs.jsonl": homograph_items(sources),
        "name_traps.jsonl": name_trap_items(sources, lang, seed),
    }


def encode(files: dict[str, list[dict]]) -> dict[str, bytes]:
    return {name: b"".join(line(i) for i in items) for name, items in sorted(files.items())}


def manifest(data: dict[str, bytes], inputs: dict[str, str], seed: str, counts: dict) -> dict:
    return {
        "seed": seed,
        "inputs": inputs,
        "counts": counts,
        "files": {n: sha256(b) for n, b in data.items()},
    }


def input_hashes(lme: Path, memlife: Path, bench: Path, sources: Path) -> dict[str, str]:
    out = {"sources.json": sha256(sources.read_bytes()), "longmemeval-s": sha256(lme.read_bytes())}
    out["memlife-v5-dev"] = json.loads((memlife / "MANIFEST.json").read_text("utf-8"))[
        "dataset_hash"
    ]
    for n in ("docs.jsonl", "questions.jsonl", "heldout.jsonl"):
        out[f"bench/{n}"] = sha256((bench / n).read_bytes())
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--lme", type=Path, default=ROOT / ".bench" / "longmemeval" / "longmemeval_s_cleaned.json"
    )
    ap.add_argument("--memlife", type=Path, default=ROOT / "memlife" / "data" / "v5" / "dev")
    ap.add_argument("--bench", type=Path, default=ROOT / "tests" / "fixtures" / "bench")
    ap.add_argument("--lang", type=Path, default=ROOT / "src" / "keepfold" / "assets" / "lang")
    ap.add_argument("--out", type=Path, default=HERE)
    ap.add_argument("--seed", default=SEED)
    ap.add_argument(
        "--check", action="store_true", help="write nothing; compare with MANIFEST.json"
    )
    a = ap.parse_args(argv)
    sources_path = a.out / "sources.json"
    files = build(
        json.loads(a.lme.read_text("utf-8")),
        memlife=a.memlife,
        bench=a.bench,
        lang=a.lang,
        sources=json.loads(sources_path.read_text("utf-8")),
        seed=a.seed,
    )
    data = encode(files)
    new = manifest(
        data,
        input_hashes(a.lme, a.memlife, a.bench, sources_path),
        a.seed,
        {n: len(i) for n, i in sorted(files.items())},
    )
    for n, h in new["files"].items():
        print(f"{h}  {n}  ({new['counts'][n]} items)")
    target = a.out / "MANIFEST.json"
    text = json.dumps(new, indent=1, sort_keys=True) + "\n"
    if a.check:
        ok = target.exists() and json.loads(target.read_text("utf-8")) == new
        print("matches MANIFEST.json" if ok else "DIFFERS from MANIFEST.json (or none yet)")
        return 0 if ok else 1
    for n, b in data.items():
        (a.out / n).write_bytes(b)
    target.write_text(text, encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
