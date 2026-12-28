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
        "Linear algebra", "studies",
        ["How do I find the eigenvalues of a 3x3 matrix by hand?",
         "I keep mixing up the rank and the nullity of a matrix.",
         "Can you check my row reduction on this augmented matrix?",
         "What does it mean for a set of vectors to be linearly independent?",
         "I need an intuition for why the determinant gives the volume scaling.",
         "Explain the Gram-Schmidt process with a small example in R3.",
         "Is every symmetric matrix diagonalizable, and why do the eigenvectors come out orthogonal?",
         "I do not see how a change of basis relates to similar matrices.",
         "Walk me through finding the null space of a rectangular matrix.",
         "How is singular value decomposition different from eigendecomposition?",
         "My professor says the dimension theorem is key, but I cannot picture the kernel.",
         "Why does the inverse of a matrix exist only when the determinant is not zero?"],
        ("We decided to go with the Gauss-Jordan method for the whole problem set.", "gauss-jordan"),
        ("I'm building a small Python tool that checks my matrix homework step by step.", "matrix homework"),
        ("I have to submit the linear algebra problem set by 5 January 2027.", "problem set"),
    ),
    "organic-chem": (
        "Organic chemistry", "studies",
        ["Why does an SN2 reaction invert the stereocenter?",
         "I always lose marks drawing the mechanism for aldol condensation.",
         "Which carbocation is more stable here, the tertiary or the allylic one?",
         "Can you quiz me on naming alkenes using IUPAC rules?",
         "What is the difference between an electrophile and a nucleophile in a Grignard reaction?",
         "Help me predict the major product of this E2 elimination with a bulky base.",
         "How do I tell chair conformations of cyclohexane apart and flip them?",
         "I cannot remember when Markovnikov's rule applies and when it does not.",
         "Explain resonance in the benzene ring and why it makes the ring so stable.",
         "What reagents turn a primary alcohol into a carboxylic acid?",
         "My lab report on esterification needs a cleaner yield calculation.",
         "How do I read an NMR spectrum for splitting patterns in ethyl acetate?"],
        ("We settled on recrystallization from ethanol for purifying the lab product.", "recrystallization"),
        ("I'm working on a flashcard deck for the reaction mechanisms in my organic course.", "flashcard deck"),
        ("I have to submit the esterification lab report by 9 January 2027.", "lab report"),
    ),
    "data-structures": (
        "Data structures", "studies",
        ["When should I choose a hash map over a balanced binary search tree?",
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
         "What does it mean when a segment tree answers range queries in logarithmic time?"],
        ("I decided to go with an adjacency list for the graph assignment.", "adjacency list"),
        ("I'm building a visualiser that animates sorting algorithms on arrays.", "visualiser"),
        ("I have to submit the data structures assignment by 12 January 2027.", "data structures assignment"),
    ),
    "indian-history": (
        "Indian history", "studies",
        ["What were the main causes of the revolt of 1857?",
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
         "How were the princely states integrated after independence?"],
        ("We opted for the Mughal revenue system as the essay theme.", "mughal revenue"),
        ("I'm working on a timeline poster of the freedom struggle for the history club.", "timeline poster"),
        ("I have to submit the history essay by 7 January 2027.", "history essay"),
    ),
    "macroeconomics": (
        "Macroeconomics", "studies",
        ["How does the IS-LM model show the effect of a fiscal stimulus?",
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
         "Why is the quantity theory of money criticised by Keynesians?"],
        ("We settled on the Solow model for the macro term paper.", "solow model"),
        ("I'm building a spreadsheet simulator of the multiplier effect for the seminar.", "spreadsheet simulator"),
        ("I have to submit the macroeconomics term paper by 15 January 2027.", "term paper"),
    ),
    "cooking": (
        "Cooking", "life",
        ["What is the right ratio of water to rice for fluffy basmati?",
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
         "Give me a meal prep plan for five lunches under thirty minutes."],
        ("I decided to go with a cast iron pan for all my dosas.", "cast iron"),
        ("I'm working on a little recipe book of my grandmother's dishes.", "recipe book"),
        ("I have to cook dinner for the family on 10 January 2027.", "cook dinner"),
    ),
    "fitness": (
        "Fitness", "life",
        ["How many sets of squats should a beginner do per week?",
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
         "Is a deload week really needed after six weeks of training?"],
        ("We decided to go with a push pull legs split for the winter.", "push pull legs"),
        ("I'm building a habit tracker app for my gym workouts.", "habit tracker"),
        ("I have to register for the 10k run by 14 January 2027.", "register for the 10k"),
    ),
    "travel": (
        "Travel planning", "life",
        ["What is the best month to visit Munnar for the tea gardens?",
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
         "Which currency card has the lowest fees for foreign spending?"],
        ("We settled on the Konkan railway for the Goa trip.", "konkan railway"),
        ("I'm working on a shared itinerary spreadsheet for our friends' trip to Hampi.", "itinerary spreadsheet"),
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
CROSS = [("cooking", "macroeconomics"), ("fitness", "organic-chem"), ("travel", "indian-history"),
         ("cooking", "fitness"), ("data-structures", "travel"), ("linear-algebra", "cooking"),
         ("macroeconomics", "travel"), ("fitness", "data-structures"), ("organic-chem", "cooking"),
         ("indian-history", "fitness")]

# age rows: (page, text, written day, last confirmed day, section, truth card?, why)
AGE = []


def _age() -> list[dict]:
    rows: list[dict] = []

    def add(page, text, day, card, why, section="Now"):
        rows.append({"id": f"a{len(rows):02d}", "page": page, "text": text, "day": day,
                     "section": section, "card": card, "why": why})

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
    for text in ["I live in Pune", "I am a student at Fergusson College",
                 "I speak Malayalam and English at home", "My laptop runs Windows 11"]:
        add("profile", text, "2026-12-01", False, "fact, recently confirmed", "")
    # C: old unconfirmed lines (the page's window passed): volatile -> card, stable -> no card
    for text in ["I am preparing for the GATE exam", "I currently use a Pixel 6 phone",
                 "I work part time at the college library", "I am learning guitar at the moment",
                 "My current focus is the final year project", "I use Windows 10 on my old laptop"]:
        add("profile", text, "2025-06-01", True, "volatile and old", "")
    for text in ["I am vegetarian", "My mother tongue is Malayalam", "I was born in Kochi",
                 "I am allergic to peanuts", "I am left handed", "My blood group is O positive"]:
        add("profile", text, "2025-06-01", False, "stable fact, old", "")
    return rows


def gen() -> None:
    rnd = random.Random(0)
    hubs = {k: {"title": v[0], "area": v[1]} for k, v in TOPICS.items()}
    members = []
    for k, v in TOPICS.items():
        s = v[2]
        for i in range(6):
            a, b = rnd.sample(range(5), 2)
            members.append({"id": f"m-{k}-{i}", "hub": k, "day": f"2026-0{3 + i}-1{i + 1}",
                            "text": f"{s[a]} {s[b]}"})
    chats: list[dict] = []

    def put(kind, topics_, turns, gold=(), traps=()):
        chats.append({"id": f"c{len(chats):03d}", "kind": kind, "truth": topics_,
                      "turns": turns, "gold": list(gold), "traps": list(traps),
                      "day": f"2026-12-{rnd.randint(16, 27)}"})

    def turns3(sents):
        t = [sents[0] + " " + sents[1], sents[2] + " " + sents[3], " ".join(sents[4:])]
        return [x for x in t if x.strip()]

    names = list(TOPICS)
    gold_slots = [(k, t) for k in names for t in ("decision", "project", "commitment")]
    rnd.shuffle(gold_slots)
    # 70 clear single-topic chats: 9 per topic less 2 (70 = 8 topics, 6 or 9 chats)
    plan = [k for k in names for _ in range(9)][:70]
    rnd.shuffle(plan)
    gold_for = {}
    for i, (k, t) in enumerate(gold_slots[:24]):
        gold_for.setdefault(k, []).append(t)
    traps_pool = [("decision", t) for t in TRAP_DECISION] * 1 + [("project", t) for t in TRAP_PROJECT] \
        + [("commit", t) for t in TRAP_COMMIT]
    rnd.shuffle(traps_pool)
    trap_i = 0
    for k in plan:
        v = TOPICS[k]
        sents = rnd.sample(v[2][5:], 4)
        gold, traps = [], []
        if gold_for.get(k):
            t = gold_for[k].pop()
            g = v[{"decision": 3, "project": 4, "commitment": 5}[t]]
            sents.append(g[0])
            gold.append({"type": t, "key": g[1]})
        elif trap_i < len(traps_pool) and rnd.random() < 0.5:
            kind, text = traps_pool[trap_i]
            trap_i += 1
            sents.append(text)
            traps.append({"type": kind, "text": text})
        else:
            sents.append(rnd.choice(v[2][5:]))
        put("clear", [k], turns3(sents), gold, traps)
    for a, b in CROSS:
        sa, sb = rnd.sample(TOPICS[a][2][5:], 2), rnd.sample(TOPICS[b][2][5:], 2)
        extra = []
        if trap_i < len(traps_pool):
            kind, text = traps_pool[trap_i]
            trap_i += 1
            extra = [text]
        put("cross", [a, b], turns3([sa[0], sb[0], sa[1], sb[1], *extra]),
            traps=[{"type": kind, "text": text}] if extra else [])
    for i in range(8):
        put("pets", [], turns3(rnd.sample(PETS, 5)))
    for i in range(4):
        put("random", [], turns3(rnd.sample(RANDOM[i * 2:i * 2 + 2] + rnd.sample(PETS[:3], 3), 5)))
    for t in THIN:
        put("thin", [], [t])
    assert len(chats) == 100, len(chats)
    rnd.shuffle(chats)
    for i, c in enumerate(chats):
        c["id"] = f"c{i:03d}"
    FIX.parent.mkdir(parents=True, exist_ok=True)
    out = {"today": TODAY, "hubs": hubs, "members": members, "chats": chats, "age": _age()}
    FIX.write_bytes((json.dumps(out, indent=1, ensure_ascii=False) + "\n").encode("utf-8"))
    print("wrote", FIX, Counter(c["kind"] for c in chats))


# ---- run -------------------------------------------------------------------------------------


def _fm(**kw) -> str:
    return "".join(f"{k}: {json.dumps(v)}\n" for k, v in kw.items())


def build(root: Path, data: dict) -> None:
    from keepfold.vault import Vault  # noqa: F401  (import check only)

    for d in ("notes", "resources", "events"):
        (root / d).mkdir(parents=True, exist_ok=True)
    areas = {h["area"] for h in data["hubs"].values()}
    for a in sorted(areas):
        (root / "notes" / f"area-{a}.md").write_text(
            f'---\ntitle: "{a.title()}"\nkind: note\nnote_type: structure\ntags: ["topic"]\n'
            f'related: []\n---\n# {a.title()}\n\nHand paragraph.\n', encoding="utf-8", newline="\n")
    for k, h in data["hubs"].items():
        (root / "notes" / f"{k}.md").write_text(
            f'---\ntitle: "{h["title"]}"\nkind: note\nnote_type: structure\ntags: ["topic"]\n'
            f'related: ["[[area-{h["area"]}]]"]\n---\n# {h["title"]}\n\nHand paragraph about '
            f'{h["title"]}.\n', encoding="utf-8", newline="\n")
    for m in data["members"]:
        (root / "resources" / f"{m['id']}.md").write_text(
            f'---\ntitle: "Page {m["id"]}"\nkind: resource\nrelated: ["[[{m["hub"]}]]"]\n---\n'
            f'# Page {m["id"]}\n\nTimeline: [[{m["day"][:8]}01]] · Source: Gemini · Date: '
            f'{m["day"]}\nTopics: [[{m["hub"]}]]\n\n**Me:** {m["text"]}\n', encoding="utf-8",
            newline="\n")
    for c in data["chats"]:
        body = f"# Chat {c['id']}\n\nTimeline: · Source: Claude · Date: {c['day']} · My turns only\n\n"
        body += "".join(f"### {c['day']} 10:{i:02d}\n**Me:** {t}\n\n" for i, t in enumerate(c["turns"]))
        (root / "resources" / f"{c['id']}.md").write_text(
            f'---\ntitle: "Chat {c["id"]}"\nkind: resource\nresource_type: other\n---\n{body}',
            encoding="utf-8", newline="\n")
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t",
                                                    "commit", "-q", "-m", "seed"]):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


class Emb:
    """bge-small (the product's Fast preset) over fastembed, CPU, offline."""

    model = BGE

    def __init__(self, models_dir: Path):
        import numpy as np
        from bench_abstain import BGE_REPO, load_bge, snapshot  # noqa: F401

        self.np, self.f = np, load_bge(models_dir)

    def __call__(self, texts):
        return self.np.asarray(self.f(list(texts)), dtype=self.np.float32)


def _ancestors(tree_parent: dict, hub: str) -> set[str]:
    out, seen = set(), set()
    while hub in tree_parent and hub not in seen:
        seen.add(hub)
        for p in tree_parent[hub]:
            out.add(p)
        hub = next(iter(tree_parent[hub]), None)
        if hub is None:
            break
    return out


def score(root: Path, data: dict, embed) -> dict:
    from keepfold import topics
    from keepfold.catalog import Catalog
    from keepfold.events import EventLog
    from keepfold.index import Index
    from keepfold.night import cards, commitments, extract, file as nfile, proposals
    from keepfold.review import aging, limits
    from keepfold.vault import Vault

    now = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
    v = Vault(root)
    truth = {c["id"]: c for c in data["chats"]}
    res: dict = {}
    # ---- filing + sort cards (night.file, then night.cards via file_chats) ----
    nfile.file_chats(v, embed, now=now)
    ev = list(EventLog(v).iter_events())
    filed = {}
    for e in ev:
        p = e.get("payload") or {}
        if p.get("kind") == "filed":
            for it in p["items"]:
                filed[it["page"]] = it["hubs"]
    idx = Index(v, Catalog.load(v))
    parent = topics.tree(idx).parent
    fs = Counter()
    wrong = []
    for cid, hubs_ in filed.items():
        if cid not in truth:
            continue
        c = truth[cid]
        ok_exact = bool(c["truth"]) and any(h in c["truth"] for h in hubs_)
        ok_path = ok_exact or (
            c["kind"] == "clear"
            and any(h.startswith("area-") and h in {f"area-{data['hubs'][c['truth'][0]]['area']}"}
                    for h in hubs_))
        fs["filed"] += 1
        fs["exact"] += ok_exact
        fs["path"] += ok_path
        fs[f"filed_{c['kind']}"] += 1
        fs[f"right_{c['kind']}"] += ok_path
        if not ok_path:
            wrong.append((cid, c["kind"], c["truth"], hubs_))
    res["filing"] = {**fs, "chats": 100, "wrong": wrong}
    # sort cards
    kinds = Counter()
    sort_cards = []
    for e in ev:
        p = e.get("payload") or {}
        if e.get("kind") == "proposed" and str(e.get("key", "")).startswith("night:sort"):
            sort_cards.append(p)
    cres = []
    for p in sort_cards:
        pages = [x for x in p.get("pages", []) if x in truth]
        t = p.get("type")
        if t == "batch":
            good = sum(any(h == p["hub"] for h in truth[x]["truth"]) for x in pages)
        elif t == "area":
            good = sum(bool(truth[x]["truth"]) and data["hubs"][truth[x]["truth"][0]]["area"] == p.get("area") for x in pages)
        elif t == "new_topic":
            good = sum(truth[x]["kind"] == "pets" for x in pages)
        elif t == "aside":
            good = sum(truth[x]["kind"] in ("thin", "random") for x in pages)
        elif t == "choose":
            good = sum(bool(truth[x]["truth"]) and any(h in truth[x]["truth"] for h in p["rows"].get(x, [])) for x in pages)
        else:
            good = 0
        acc = bool(pages) and good / len(pages) >= 0.8
        cres.append({"kind": f"sort:{t}", "accepted": acc, "n": len(pages), "good": good})
    # ---- proposals from chats (extract tier 0) and commitments ----
    saved_l1 = dict(extract.L1)
    extract.L1.update({k: 10**6 for k in extract.L1 if isinstance(extract.L1[k], int)})
    old_max = commitments.MAX_NIGHT
    commitments.MAX_NIGHT = 10**6
    try:
        extract.run(v, now=now)
        commitments.run(v, now=now)
    finally:
        extract.L1.clear()
        extract.L1.update(saved_l1)
        commitments.MAX_NIGHT = old_max
    ev = list(EventLog(v).iter_events())
    for e in ev:
        p = e.get("payload") or {}
        if e.get("kind") != "proposed" or p.get("type") not in ("decision", "project", "commitment", "loop", "deadline", "promise", "reminder"):
            continue
        if "sources" not in p:
            continue
        cid = (p["sources"] or [""])[0]
        c = truth.get(cid)
        quote = " ".join(p.get("quotes") or [p.get("title", "")]).lower()
        typ = p.get("type")
        gt = "commitment" if p.get("producer") == commitments.PRODUCER else typ
        hit = bool(c) and any(g["type"] == gt and g["key"] in quote for g in c["gold"])
        cres.append({"kind": f"proposal:{gt}", "accepted": hit, "chat": cid, "quote": quote[:100]})
    # ---- age cards ----
    limits.STALE_PER_MONTH = 10**6
    rows = [{**r, "tier": "confirmed", "section": r["section"], "id": r["id"]} for r in data["age"]]
    out = aging.stale(rows, [], data["today"], {}, {})
    got = {c["id"] for c in out}
    cl = {r["id"]: r for r in data["age"]}
    for i in got:
        cres.append({"kind": "age:" + ("lapsed" if cl[i]["why"] == "lapsed future line" else "stale"
                                       if cl[i]["card"] else "false"), "accepted": cl[i]["card"], "id": i,
                     "text": cl[i]["text"]})
    res["age_recall"] = {"planted": sum(r["card"] for r in data["age"]),
                         "found": sum(cl[i]["card"] for i in got)}
    res["cards"] = cres
    res["gold_proposals"] = {t: sum(g["type"] == t for c in data["chats"] for g in c["gold"])
                             for t in ("decision", "project", "commitment")}
    return res


def main() -> None:
    if sys.argv[1:2] == ["gen"]:
        gen()
        return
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
    cards = res.pop("cards")
    by = defaultdict(lambda: [0, 0])
    for c in cards:
        by[c["kind"]][0] += c["accepted"]
        by[c["kind"]][1] += 1
    tot = sum(c["accepted"] for c in cards), len(cards)
    f = res["filing"]
    print(json.dumps({"filing": {k: v for k, v in f.items() if k != "wrong"},
                      "path_precision": f["path"] / max(1, f["filed"]),
                      "exact_precision": f["exact"] / max(1, f["filed"]),
                      "acceptance": tot[0] / max(1, tot[1]), "accepted": tot[0], "cards": tot[1],
                      "by_kind": {k: f"{a}/{n}" for k, (a, n) in sorted(by.items())},
                      "age_recall": res["age_recall"], "gold": res["gold_proposals"]}, indent=1))
    out = Path(os.environ.get("L32_OUT", ROOT / "l32-detail.json"))
    out.write_text(json.dumps({"wrong_filings": f["wrong"], "cards": cards}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
