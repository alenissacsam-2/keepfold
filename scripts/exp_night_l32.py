"""L32 (X5.13, night tier 0/1 half): 100 synthetic chats and 60 age-card lines with planted truth.

`gen` writes tests/fixtures/night_l32/l32.json (seed 0; the truth lives in the file, no scoring).
`run` builds a throwaway vault, runs the night's file pass (real bge-small, CPU, no LLM), the
extract and commitments passes (rules, no model) and the age-card fold (review.aging.stale),
then scores every proposed card against the planted truth. Rules: docs/benchmarks/prereg/L32.md.
No model is called but the embedder; nothing is written outside a temp folder.

    uv run python scripts/exp_night_l32.py gen
    uv run python scripts/exp_night_l32.py run [--models-dir DIR]
"""

from __future__ import annotations

import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "night_l32" / "l32.json"
TODAY = "2026-12-28"
BGE = "BAAI/bge-small-en-v1.5"

# topic id -> (title, area, 12 user sentences: 0-4 build the hub's member pages, 5-11 the chats,
#              decision, project, commitment). Each gold item is (text, key words).
TOPICS = {
    "linear-algebra": (
        "Linear algebra",
        "studies",
        [
            "How do I find the eigenvalues of a 3x3 matrix by hand?",
            "I keep mixing up the rank and the nullity of a matrix.",
            "Can you check my row reduction on this augmented matrix?",
            "What does it mean for a set of vectors to be linearly independent?",
            "I need an intuition for why the determinant gives the volume scaling.",
            "Explain the Gram-Schmidt process with a small example in R3.",
            "Is every symmetric matrix diagonalizable, and why do the eigenvectors come out orthogonal?",  # noqa: E501
            "I do not see how a change of basis relates to similar matrices.",
            "Walk me through finding the null space of a rectangular matrix.",
            "How is singular value decomposition different from eigendecomposition?",
            "My professor says the dimension theorem is key, but I cannot picture the kernel.",
            "Why does the inverse of a matrix exist only when the determinant is not zero?",
        ],
        (
            "We decided to go with the Gauss-Jordan method for the whole problem set.",
            "gauss-jordan",
        ),
        (
            "I'm building a small Python tool that checks my matrix homework step by step.",
            "matrix homework",
        ),
        ("I have to submit the linear algebra problem set by 5 January 2027.", "problem set"),
    ),
    "organic-chem": (
        "Organic chemistry",
        "studies",
        [
            "Why does an SN2 reaction invert the stereocenter?",
            "I always lose marks drawing the mechanism for aldol condensation.",
            "Which carbocation is more stable here, the tertiary or the allylic one?",
            "Can you quiz me on naming alkenes using IUPAC rules?",
            "What is the difference between an electrophile and a nucleophile in a Grignard reaction?",  # noqa: E501
            "Help me predict the major product of this E2 elimination with a bulky base.",
            "How do I tell chair conformations of cyclohexane apart and flip them?",
            "I cannot remember when Markovnikov's rule applies and when it does not.",
            "Explain resonance in the benzene ring and why it makes the ring so stable.",
            "What reagents turn a primary alcohol into a carboxylic acid?",
            "My lab report on esterification needs a cleaner yield calculation.",
            "How do I read an NMR spectrum for splitting patterns in ethyl acetate?",
        ],
        (
            "We settled on recrystallization from ethanol for purifying the lab product.",
            "recrystallization",
        ),
        (
            "I'm working on a flashcard deck for the reaction mechanisms in my organic course.",
            "flashcard deck",
        ),
        ("I have to submit the esterification lab report by 9 January 2027.", "lab report"),
    ),
    "data-structures": (
        "Data structures",
        "studies",
        [
            "When should I choose a hash map over a balanced binary search tree?",
            "Can you explain how a min-heap supports extract-min in logarithmic time?",
            "I do not get why amortized analysis makes dynamic arrays cheap to append.",
            "How do I detect a cycle in a linked list with two pointers?",
            "What is the trick behind union-find with path compression?",
            "Explain how a trie stores strings and where it beats a hash table.",
            "Walk me through rotations in an AVL tree after an insert.",
            "Why is quicksort worst case quadratic and how does a random pivot help?",
            "I need to implement a queue using two stacks, how does that work?",
            "How do graph adjacency lists compare with adjacency matrices for sparse graphs?",
            "Help me trace breadth first search on this small directed graph.",
            "What does it mean when a segment tree answers range queries in logarithmic time?",
        ],
        ("I decided to go with an adjacency list for the graph assignment.", "adjacency list"),
        ("I'm building a visualiser that animates sorting algorithms on arrays.", "visualiser"),
        (
            "I have to submit the data structures assignment by 12 January 2027.",
            "data structures assignment",
        ),
    ),
    "indian-history": (
        "Indian history",
        "studies",
        [
            "What were the main causes of the revolt of 1857?",
            "Help me compare the administration of the Mauryas and the Guptas.",
            "Why did the Mughal empire decline after Aurangzeb?",
            "Can you summarise the Bhakti and Sufi movements for my exam?",
            "What did the Cabinet Mission of 1946 propose?",
            "Explain the Permanent Settlement and how it affected Bengal peasants.",
            "I mix up the Harappan sites, which one has the Great Bath?",
            "How did the Swadeshi movement spread after the partition of Bengal?",
            "Give me a timeline of the Chola maritime expeditions.",
            "What was the role of the Non-Cooperation movement in 1920?",
            "Compare the Delhi Sultanate's iqta system with Mughal mansabdari.",
            "How were the princely states integrated after independence?",
        ],
        ("We opted for the Mughal revenue system as the essay theme.", "mughal revenue"),
        (
            "I'm working on a timeline poster of the freedom struggle for the history club.",
            "timeline poster",
        ),
        ("I have to submit the history essay by 7 January 2027.", "history essay"),
    ),
    "macroeconomics": (
        "Macroeconomics",
        "studies",
        [
            "How does the IS-LM model show the effect of a fiscal stimulus?",
            "I find the difference between nominal and real GDP confusing.",
            "Why does the central bank raise interest rates to fight inflation?",
            "Can you explain the multiplier effect with a numeric example?",
            "What is the Phillips curve trade-off and why did it break in the 1970s?",
            "Explain how a current account deficit is financed.",
            "What is crowding out and when does it happen?",
            "Help me with the Solow growth model steady state calculation.",
            "How do exchange rates adjust under purchasing power parity?",
            "What are automatic stabilisers and give two examples?",
            "Compare monetary and fiscal policy during a recession.",
            "Why is the quantity theory of money criticised by Keynesians?",
        ],
        ("We settled on the Solow model for the macro term paper.", "solow model"),
        (
            "I'm building a spreadsheet simulator of the multiplier effect for the seminar.",
            "spreadsheet simulator",
        ),
        ("I have to submit the macroeconomics term paper by 15 January 2027.", "term paper"),
    ),
    "cooking": (
        "Cooking",
        "life",
        [
            "What is the right ratio of water to rice for fluffy basmati?",
            "How long should I marinate chicken in yoghurt before roasting?",
            "Can you give me a simple dal tadka recipe for a weeknight?",
            "My dosa batter did not ferment overnight, what went wrong?",
            "How do I keep paneer soft when I fry it?",
            "What spices go into a basic garam masala blend?",
            "Is it better to temper mustard seeds before or after the onions?",
            "How do I make a roux without lumps for a white sauce?",
            "Suggest a quick vegetarian dinner with chickpeas and spinach.",
            "How do I sharpen a kitchen knife without a whetstone?",
            "What can I substitute for tamarind in a sambar?",
            "Give me a meal prep plan for five lunches under thirty minutes.",
        ],
        ("I decided to go with a cast iron pan for all my dosas.", "cast iron"),
        ("I'm working on a little recipe book of my grandmother's dishes.", "recipe book"),
        ("I have to cook dinner for the family on 10 January 2027.", "cook dinner"),
    ),
    "fitness": (
        "Fitness",
        "life",
        [
            "How many sets of squats should a beginner do per week?",
            "What is a sensible warm-up before a heavy deadlift day?",
            "Can you make me a three day push pull legs routine?",
            "My knees hurt after running, should I change my shoes or my form?",
            "How much protein do I need if I lift four times a week?",
            "How do I progress from knee push-ups to a full push-up?",
            "Is it ok to train abs every day or do they need rest?",
            "What heart rate zone is best for building a base for a 10k?",
            "How do I stop my lower back rounding on the barbell row?",
            "Suggest a stretching routine for tight hips after sitting all day.",
            "How long should I rest between sets when I am doing hypertrophy work?",
            "Is a deload week really needed after six weeks of training?",
        ],
        ("We decided to go with a push pull legs split for the winter.", "push pull legs"),
        ("I'm building a habit tracker app for my gym workouts.", "habit tracker"),
        ("I have to register for the 10k run by 14 January 2027.", "register for the 10k"),
    ),
    "travel": (
        "Travel planning",
        "life",
        [
            "What is the best month to visit Munnar for the tea gardens?",
            "Can you build a four day itinerary for Jaipur on a budget?",
            "Is it cheaper to book the train to Goa two months ahead?",
            "Which hostels near Hampi are good for solo travellers?",
            "Do I need a permit for a trek in Sikkim in winter?",
            "How do I pack light for a two week backpacking trip?",
            "What are the visa requirements for Indians visiting Thailand?",
            "Suggest a route for a road trip from Pune to Kochi over five days.",
            "How early should I reach the airport for an international flight?",
            "What travel insurance covers a cancelled flight?",
            "Compare the Konkan railway with the highway for a weekend trip to Goa.",
            "Which currency card has the lowest fees for foreign spending?",
        ],
        ("We settled on the Konkan railway for the Goa trip.", "konkan railway"),
        (
            "I'm working on a shared itinerary spreadsheet for our friends' trip to Hampi.",
            "itinerary spreadsheet",
        ),
        ("I have to pay the Hampi homestay deposit by 11 January 2027.", "homestay deposit"),
    ),
}

# a coherent topic with no hub (the sort card for it is a good card) and chats that fit no hub
PETS = [
    "My puppy keeps chewing the sofa, how do I redirect that?",
    "What vaccines does a kitten need in the first four months?",
    "How often should I walk a beagle that has lots of energy?",
    "Can a rescue dog learn to stop pulling on the leash?",
    "What food is safe for a rabbit besides carrots and hay?",
    "My cat scratches the door at night, what should I try?",
    "How do I introduce a new puppy to my older cat?",
    "Which flea treatment is gentle on a young dog?",
    "How can I teach my dog to stay while I open the door?",
    "Is it normal for a hamster to sleep all day?",
    "What should I put in a first aid kit for my pets?",
    "How do I trim a dog's nails without hurting him?",
]
RANDOM = [
    "What is a good name for a goldfish that sounds funny?",
    "Translate good morning into Spanish and French.",
    "Explain how bluetooth earphones pair with a phone.",
    "Write a two line poem about monsoon evenings.",
    "Who won the 1994 football world cup final?",
    "Is it true that lightning never strikes the same place twice?",
    "Give me five riddles for a kids birthday party.",
    "How do I convert a heic photo to jpg on my laptop?",
]
THIN = ["hi", "thanks", "ok cool", "test", "continue", "yes", "hmm", "go on"]
# trap sentences, never a decision, a project or a deadline of the owner
TRAP_DECISION = [
    "Should we decide between the library and the hostel for studying this weekend?",
    "If I decided to drop the elective, would the credits still count?",
    "My brother decided to go with the cheaper phone plan.",
    "We have not decided whether to go with the group project or the solo one.",
]
TRAP_PROJECT = [
    "I'm working on my accent these days.",
    "I'm building up my stamina slowly.",
    "I'm working on getting more sleep.",
    "I'm building confidence before the interview.",
]
TRAP_COMMIT = [
    "If I had to submit it by Friday I would panic.",
    "Should I submit the form on 3 January?",
    "I did not have to finish it by 5 December.",
    "My friend has to submit his report by 9 January.",
]
CROSS = [
    ("cooking", "macroeconomics"),
    ("fitness", "organic-chem"),
    ("travel", "indian-history"),
    ("cooking", "fitness"),
    ("data-structures", "travel"),
    ("linear-algebra", "cooking"),
    ("macroeconomics", "travel"),
    ("fitness", "data-structures"),
    ("organic-chem", "cooking"),
    ("indian-history", "fitness"),
]


def _age() -> list[dict]:
    rows: list[dict] = []

    def add(page, text, day, card, why, *, section="Now"):
        rows.append(
            {
                "id": f"a{len(rows):02d}",
                "page": page,
                "text": text,
                "day": day,
                "section": section,
                "card": card,
                "why": why,
            }
        )

    # A: a future-tense line whose own day has passed -> card (15)
    for text, day in [
        ("I will submit the thesis draft by 15 Nov 2026", "2026-10-01"),
        ("Going to move to Bangalore on 1 Dec 2026", "2026-11-02"),
        ("My next exam is on 3 Dec 2026", "2026-11-10"),
        ("I plan to start the Coursera course on 2026-09-01", "2026-08-20"),
        ("We will visit Mysore on 20 Nov 2026", "2026-11-01"),
        ("The interview is scheduled for 10 Dec 2026", "2026-12-01"),
        ("I will take the GATE mock test on 28 Nov 2026", "2026-11-15"),
        ("I'm going to switch to the night shift on 1 Dec 2026", "2026-11-20"),
        ("My lease ends and I will move out on 15 Oct 2026", "2026-09-10"),
        ("I'll renew my passport by 30 Nov 2026", "2026-11-03"),
        ("Next, the viva is due on 5 Dec 2026", "2026-11-12"),
        ("I aim to finish the Rust book by 31 Oct 2026", "2026-09-30"),
        ("I will submit the report by Friday", "2026-11-12"),
        ("I'll call the bank tomorrow", "2026-12-10"),
        ("The workshop will happen on 12 Dec 2026", "2026-12-02"),
    ]:
        add("goals", text, day, True, "lapsed future line")
    # B: no card: future day still ahead (4), past tense (4), undated future (4), facts (4)
    for text, day in [
        ("My exam is due on 20 Jan 2027", "2026-12-15"),
        ("I will submit the application by 15 Feb 2027", "2026-12-20"),
        ("We are going to visit Kochi on 3 Mar 2027", "2026-12-22"),
        ("I plan to start the internship on 1 Jun 2027", "2026-12-18"),
        ("I finished the thesis draft on 15 Nov 2026", "2026-12-01"),
        ("I already submitted the report on 3 Dec 2026", "2026-12-05"),
        ("I was at the workshop on 12 Dec 2026", "2026-12-14"),
        ("I had my viva on 5 Dec 2026", "2026-12-06"),
        ("I will learn Rust someday", "2026-12-10"),
        ("I want to read more history books next year", "2026-12-12"),
        ("I will always prefer window seats", "2026-12-08"),
        ("I'm going to keep running three times a week", "2026-12-16"),
    ]:
        add("goals", text, day, False, "not lapsed")
    for text in [
        "I live in Pune",
        "I am a student at Fergusson College",
        "I speak Malayalam and English at home",
        "My laptop runs Windows 11",
    ]:
        add("profile", text, "2026-12-01", False, "fact, recently confirmed", section="")
    # C: old unconfirmed lines (the page's window passed): volatile -> card, stable -> no card
    for text in [
        "I am preparing for the GATE exam",
        "I currently use a Pixel 6 phone",
        "I work part time at the college library",
        "I am learning guitar at the moment",
        "My current focus is the final year project",
        "I use Windows 10 on my old laptop",
    ]:
        add("profile", text, "2025-06-01", True, "volatile and old", section="")
    for text in [
        "I am vegetarian",
        "My mother tongue is Malayalam",
        "I was born in Kochi",
        "I am allergic to peanuts",
        "I am left handed",
        "My blood group is O positive",
    ]:
        add("profile", text, "2025-06-01", False, "stable fact, old", section="")
    return rows


class _Gen:
    """The fixture's random choices, in the order of the registered run (seed 0)."""

    def __init__(self) -> None:
        self.rnd = random.Random(0)
        self.chats: list[dict] = []
        self.traps: list[tuple[str, str]] = []
        self.trap_i = 0

    def members(self) -> list[dict]:
        out = []
        for k, v in TOPICS.items():
            s = v[2]
            for i in range(6):
                a, b = self.rnd.sample(range(5), 2)
                day = f"2026-0{3 + i}-1{i + 1}"
                out.append({"id": f"m-{k}-{i}", "hub": k, "day": day, "text": f"{s[a]} {s[b]}"})
        return out

    def put(self, kind, truth, turns, gold=(), traps=()) -> None:
        self.chats.append(
            {
                "id": f"c{len(self.chats):03d}",
                "kind": kind,
                "truth": truth,
                "turns": turns,
                "gold": list(gold),
                "traps": list(traps),
                "day": f"2026-12-{self.rnd.randint(16, 27)}",
            }
        )

    @staticmethod
    def turns3(sents) -> list[str]:
        t = [sents[0] + " " + sents[1], sents[2] + " " + sents[3], " ".join(sents[4:])]
        return [x for x in t if x.strip()]

    def next_trap(self) -> tuple[str, str] | None:
        if self.trap_i >= len(self.traps):
            return None
        self.trap_i += 1
        return self.traps[self.trap_i - 1]

    def clear(self) -> None:
        rnd, names = self.rnd, list(TOPICS)
        gold_slots = [(k, t) for k in names for t in ("decision", "project", "commitment")]
        rnd.shuffle(gold_slots)
        plan = [k for k in names for _ in range(9)][:70]
        rnd.shuffle(plan)
        gold_for: dict[str, list[str]] = {}
        for k, t in gold_slots[:24]:
            gold_for.setdefault(k, []).append(t)
        self.traps = (
            [("decision", t) for t in TRAP_DECISION]
            + [("project", t) for t in TRAP_PROJECT]
            + [("commit", t) for t in TRAP_COMMIT]
        )
        rnd.shuffle(self.traps)
        for k in plan:
            v = TOPICS[k]
            sents, gold, traps = rnd.sample(v[2][5:], 4), [], []
            if gold_for.get(k):
                t = gold_for[k].pop()
                g = v[{"decision": 3, "project": 4, "commitment": 5}[t]]
                sents.append(g[0])
                gold.append({"type": t, "key": g[1]})
            elif self.trap_i < len(self.traps) and rnd.random() < 0.5:
                kind, text = self.next_trap()
                sents.append(text)
                traps.append({"type": kind, "text": text})
            else:
                sents.append(rnd.choice(v[2][5:]))
            self.put("clear", [k], self.turns3(sents), gold, traps)

    def cross(self) -> None:
        for a, b in CROSS:
            sa = self.rnd.sample(TOPICS[a][2][5:], 2)
            sb = self.rnd.sample(TOPICS[b][2][5:], 2)
            trap = self.next_trap()
            extra = [trap[1]] if trap else []
            traps = [{"type": trap[0], "text": trap[1]}] if trap else []
            self.put("cross", [a, b], self.turns3([sa[0], sb[0], sa[1], sb[1], *extra]), (), traps)

    def rest(self) -> None:
        for _ in range(8):
            self.put("pets", [], self.turns3(self.rnd.sample(PETS, 5)))
        for i in range(4):
            five = self.rnd.sample(RANDOM[i * 2 : i * 2 + 2] + self.rnd.sample(PETS[:3], 3), 5)
            self.put("random", [], self.turns3(five))
        for t in THIN:
            self.put("thin", [], [t])


def gen() -> None:
    g = _Gen()
    hubs = {k: {"title": v[0], "area": v[1]} for k, v in TOPICS.items()}
    members = g.members()
    g.clear()
    g.cross()
    g.rest()
    assert len(g.chats) == 100, len(g.chats)
    g.rnd.shuffle(g.chats)
    for i, c in enumerate(g.chats):
        c["id"] = f"c{i:03d}"
    FIX.parent.mkdir(parents=True, exist_ok=True)
    out = {"today": TODAY, "hubs": hubs, "members": members, "chats": g.chats, "age": _age()}
    FIX.write_bytes((json.dumps(out, indent=1, ensure_ascii=False) + "\n").encode("utf-8"))
    print("wrote", FIX, Counter(c["kind"] for c in g.chats))


# ---- run -------------------------------------------------------------------------------------


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def build(root: Path, data: dict) -> None:
    """The throwaway vault: area and topic hubs, filed member pages, the chats to file."""
    for d in ("notes", "resources", "events"):
        (root / d).mkdir(parents=True, exist_ok=True)
    head = 'kind: note\nnote_type: structure\ntags: ["topic"]\n'
    for a in sorted({h["area"] for h in data["hubs"].values()}):
        t = a.title()
        _write(
            root / "notes" / f"area-{a}.md",
            f'---\ntitle: "{t}"\n{head}related: []\n---\n# {t}\n\nHand paragraph.\n',
        )
    for k, h in data["hubs"].items():
        t = h["title"]
        _write(
            root / "notes" / f"{k}.md",
            f'---\ntitle: "{t}"\n{head}related: ["[[area-{h["area"]}]]"]\n---\n# {t}\n\n'
            f"Hand paragraph about {t}.\n",
        )
    for m in data["members"]:
        _write(
            root / "resources" / f"{m['id']}.md",
            f'---\ntitle: "Page {m["id"]}"\nkind: resource\nrelated: ["[[{m["hub"]}]]"]\n---\n'
            f"# Page {m['id']}\n\nTimeline: [[{m['day'][:8]}01]] · Source: Gemini · Date: "
            f"{m['day']}\nTopics: [[{m['hub']}]]\n\n**Me:** {m['text']}\n",
        )
    for c in data["chats"]:
        body = (
            f"# Chat {c['id']}\n\nTimeline: · Source: Claude · Date: {c['day']} · My turns only\n\n"
        )
        body += "".join(
            f"### {c['day']} 10:{i:02d}\n**Me:** {t}\n\n" for i, t in enumerate(c["turns"])
        )
        _write(
            root / "resources" / f"{c['id']}.md",
            f'---\ntitle: "Chat {c["id"]}"\nkind: resource\nresource_type: other\n---\n{body}',
        )
    for args in (
        ["init", "-q"],
        ["add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "seed"],
    ):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


class Emb:
    """bge-small (the product's Fast preset) over fastembed, CPU, offline."""

    model = BGE

    def __init__(self, models_dir: Path):
        import numpy as np
        from bench_abstain import load_bge

        self.np, self.f = np, load_bge(models_dir)

    def __call__(self, texts):
        return self.np.asarray(self.f(list(texts)), dtype=self.np.float32)


def _payloads(v):
    from keepfold.events import EventLog

    for e in EventLog(v).iter_events():
        yield e, e.get("payload") or {}


def _filing(v, truth: dict, data: dict) -> dict:
    """Score the filed events: exact hub, path (the area hub of a single-topic chat counts)."""
    filed = {}
    for _, p in _payloads(v):
        if p.get("kind") == "filed":
            for it in p["items"]:
                filed[it["page"]] = it["hubs"]
    fs, wrong = Counter(), []
    for cid, hubs_ in filed.items():
        c = truth[cid]
        ok_exact = bool(c["truth"]) and any(h in c["truth"] for h in hubs_)
        area = f"area-{data['hubs'][c['truth'][0]]['area']}" if c["kind"] == "clear" else None
        ok_path = ok_exact or area in hubs_
        fs["filed"] += 1
        fs["exact"] += ok_exact
        fs["path"] += ok_path
        fs[f"filed_{c['kind']}"] += 1
        fs[f"right_{c['kind']}"] += ok_path
        if not ok_path:
            wrong.append((cid, c["kind"], c["truth"], hubs_))
    return {**fs, "chats": 100, "wrong": wrong}


def _good_pages(p: dict, pages: list, truth: dict, data: dict) -> int:
    """How many of a sort card's chats the card is right about (the prereg rules)."""
    t = p.get("type")
    if t == "batch":
        return sum(p["hub"] in truth[x]["truth"] for x in pages)
    if t == "area":
        want = p.get("area")
        areas = (
            f"area-{data['hubs'][truth[x]['truth'][0]]['area']}" if truth[x]["truth"] else None
            for x in pages
        )
        return sum(a == want for a in areas)
    if t == "new_topic":
        return sum(truth[x]["kind"] == "pets" for x in pages)
    if t == "aside":
        return sum(truth[x]["kind"] in ("thin", "random") for x in pages)
    if t == "choose":
        rows = p["rows"]
        return sum(any(h in truth[x]["truth"] for h in rows.get(x, [])) for x in pages)
    return 0


def _sort_cards(v, truth: dict, data: dict) -> list[dict]:
    out = []
    for e, p in _payloads(v):
        if p.get("kind") != "proposed" or not str(e.get("key", "")).startswith("night:sort:"):
            continue
        pages = [x for x in p.get("pages", []) if x in truth]
        good = _good_pages(p, pages, truth, data)
        out.append(
            {
                "kind": f"sort:{p.get('type')}",
                "accepted": bool(pages) and good / len(pages) >= 0.8,
                "n": len(pages),
                "good": good,
                "mix": dict(Counter(truth[x]["kind"] for x in pages)),
                "card": {k: val for k, val in p.items() if k in ("area", "hub", "name")},
            }
        )
    return out


def _proposal_cards(v, truth: dict) -> list[dict]:
    """Decision, project and commitment proposals, uncapped: gold when the chat holds one."""
    from keepfold.night import commitments, extract

    now = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
    saved, old_max = dict(extract.L1), commitments.MAX_NIGHT
    extract.L1.update({k: 10**6 for k in extract.L1 if isinstance(extract.L1[k], int)})
    commitments.MAX_NIGHT = 10**6
    try:
        extract.run(v, now=now)
        commitments.run(v, now=now)
    finally:
        extract.L1.clear()
        extract.L1.update(saved)
        commitments.MAX_NIGHT = old_max
    out = []
    for _, p in _payloads(v):
        if p.get("kind") != "proposed" or p.get("type") not in (
            "decision",
            "project",
            "commitment",
        ):
            continue
        cid = (p["sources"] or [""])[0]
        quote = " ".join(p.get("quotes") or [p.get("title", "")]).lower()
        gt = "commitment" if p.get("producer") == commitments.PRODUCER else p.get("type")
        gold = truth.get(cid, {}).get("gold", [])
        hit = any(g["type"] == gt and g["key"] in quote for g in gold)
        out.append({"kind": f"proposal:{gt}", "accepted": hit, "chat": cid, "quote": quote[:100]})
    return out


def _age_cards(data: dict) -> tuple[list[dict], dict]:
    from keepfold.review import aging, limits

    limits.STALE_PER_MONTH = 10**6
    page = os.environ.get("L32_LAPSED_PAGE")  # post hoc variant: the lapsed lines on this page
    lapsed = "lapsed future line"
    rows = [
        {**r, "tier": "confirmed", "page": page if page and r["why"] == lapsed else r["page"]}
        for r in data["age"]
    ]
    got = {c["id"] for c in aging.stale(rows, [], data["today"], {}, {})}
    cl = {r["id"]: r for r in data["age"]}
    out = []
    for i in got:
        r = cl[i]
        kind = "lapsed" if r["why"] == lapsed else "stale" if r["card"] else "false"
        out.append({"kind": f"age:{kind}", "accepted": r["card"], "id": i, "text": r["text"]})
    recall = {
        "planted": sum(r["card"] for r in data["age"]),
        "found": sum(cl[i]["card"] for i in got),
    }
    return out, recall


def score(root: Path, data: dict, embed) -> dict:
    from keepfold.night import file as nfile
    from keepfold.vault import Vault

    v = Vault(root)
    truth = {c["id"]: c for c in data["chats"]}
    nfile.file_chats(v, embed, now=datetime(2026, 12, 28, 12, 0, tzinfo=UTC))
    filing = _filing(v, truth, data)
    cards = _sort_cards(v, truth, data) + _proposal_cards(v, truth)
    age, recall = _age_cards(data)
    gold = {t: sum(g["type"] == t for c in data["chats"] for g in c["gold"]) for t in GOLD_TYPES}
    return {"filing": filing, "cards": cards + age, "age_recall": recall, "gold_proposals": gold}


GOLD_TYPES = ("decision", "project", "commitment")


def _report(res: dict) -> None:
    cards, f = res.pop("cards"), res["filing"]
    by: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for c in cards:
        by[c["kind"]][0] += c["accepted"]
        by[c["kind"]][1] += 1
    acc = sum(c["accepted"] for c in cards)
    summary = {
        "filing": {k: val for k, val in f.items() if k != "wrong"},
        "path_precision": f["path"] / max(1, f["filed"]),
        "exact_precision": f["exact"] / max(1, f["filed"]),
        "acceptance": acc / max(1, len(cards)),
        "accepted": acc,
        "cards": len(cards),
        "by_kind": {k: f"{a}/{n}" for k, (a, n) in sorted(by.items())},
        "age_recall": res["age_recall"],
        "gold": res["gold_proposals"],
    }
    print(json.dumps(summary, indent=1))
    out = Path(os.environ.get("L32_OUT", ROOT / "l32-detail.json"))
    out.write_text(json.dumps({"wrong_filings": f["wrong"], "cards": cards}, indent=1), "utf-8")


def main() -> None:
    if sys.argv[1:2] == ["gen"]:
        gen()
        return
    if sys.platform == "win32":  # the owner is using the PC: Idle priority
        import ctypes

        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x40)
    models = Path(os.environ.get("L32_MODELS", str(ROOT / ".bench" / "models")))
    if "--models-dir" in sys.argv:
        models = Path(sys.argv[sys.argv.index("--models-dir") + 1])
    data = json.loads(FIX.read_text(encoding="utf-8"))
    tmp = Path(tempfile.mkdtemp(prefix="l32-", dir=os.environ.get("TMP")))
    home = tmp / "home"
    home.mkdir()
    for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        os.environ[var] = str(home)
    os.environ.pop("KEEPFOLD_VAULT", None)
    Path.home = classmethod(lambda cls: home)  # type: ignore[method-assign]
    sys.path.insert(0, str(ROOT / "scripts"))
    root = tmp / "vault"
    root.mkdir()
    try:
        build(root, data)
        res = score(root, data, Emb(models))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    _report(res)


if __name__ == "__main__":
    main()
