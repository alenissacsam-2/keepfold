"""L19: loop fire rate (A2), the 100-prompt moment-rule protocol (M-1), stale-answer probe (J-C).

    uv run pytest tests/exp_l19.py -n 0 -s     # prints one JSON line per part, no asserts

Fixtures only (a copy of tests/fixtures/vault_mini, a temp home, the test FakeEmbed). Not a test
(the name is not collected by default). Bars: docs/benchmarks/prereg/L19.md."""

from __future__ import annotations

import json
import statistics
import time
from pathlib import Path

# ---- (a) loops: 30 loops, 30 relevant prompts, 50 unrelated, 20 near-miss ----
LOOPS = [
    (
        "Reply to the recruiter about the offer letter",
        "did the recruiter send the offer letter yet?",
    ),
    ("Renew the gym membership before March", "my gym membership expires soon, what should I do"),
    ("Order the replacement phone charger", "which phone charger should I buy as a replacement"),
    ("Read the distributed systems paper on Raft", "explain how Raft works in distributed systems"),
    ("Book dentist appointment for the crown fitting", "I need to see the dentist about my crown"),
    ("Draft the scholarship essay about robotics", "help me write my scholarship essay"),
    ("Submit the physics lab report on pendulums", "pendulum lab report structure for physics"),
    ("Email the landlord about the leaking tap", "the landlord has not fixed the leaking tap"),
    (
        "Practice the violin scales for grade exam",
        "violin scales practice plan before my grade exam",
    ),
    ("Prepare slides for the quarterly review meeting", "slides for tomorrow's quarterly review"),
    ("Fix the bicycle brake cable", "my bicycle brake feels loose"),
    ("Compare mortgage rates across three banks", "which bank has the best mortgage rate"),
    ("Back up the laptop photos to external drive", "backup my photos to an external drive"),
    ("Finish chapter on thermodynamics entropy notes", "entropy and thermodynamics notes revision"),
    ("Plan the birthday surprise for Meera", "ideas for Meera's birthday surprise"),
    (
        "Renew passport application documents",
        "what documents do I need for my passport application",
    ),
    ("Call the insurance company about the claim", "status of my insurance claim"),
    ("Register for the hackathon in Bangalore", "hackathon registration deadline in Bangalore"),
    ("Return the library books overdue fine", "library books are overdue, how much fine"),
    ("Study graph algorithms Dijkstra Bellman", "when to use Dijkstra instead of Bellman-Ford"),
    ("Cancel the streaming subscription trial", "how to cancel my streaming trial"),
    ("Buy groceries for the Diwali dinner", "Diwali dinner menu and groceries"),
    ("Update the resume with internship project", "add my internship project to the resume"),
    ("Water the balcony plants during vacation", "who waters the balcony plants while I travel"),
    ("Write the thesis literature review chapter", "outline for my thesis literature review"),
    ("Sign the rental agreement addendum", "rental agreement addendum clause question"),
    ("Tune the guitar before band rehearsal", "band rehearsal tonight, guitar needs tuning"),
    ("Clean the aquarium filter weekly", "how often to clean the aquarium filter"),
    ("Pay the electricity bill before the due date", "electricity bill payment due"),
    ("Schedule the vaccination for grandmother", "grandmother vaccination slot booking"),
]
UNRELATED = """what is the capital of France
explain gradient descent simply
how do I reverse a string in python
write a haiku about rain
suggest a name for my cat
convert 70 degrees fahrenheit to celsius
plan a weekend trip to the hills
give me a recipe for dal
what is the difference between TCP and UDP
tell me a joke about programmers
how many moles are in 36 grams of water
summarise the plot of Hamlet
what causes the monsoon in India
translate good morning into Malayalam
how do binary search trees stay balanced
quiz me on organic chemistry reactions
mujhe calculus samjhao
enikku integration manassilayilla
what should I eat for lunch today
how does compound interest work
explain recursion with an example
best way to memorise the periodic table
write a cover letter opening line
how do vaccines train the immune system
what is a good morning routine
help me understand eigenvalues
list prime numbers under fifty
how to center a div in css
what is the speed of light
why is the sky blue at noon
suggest a movie for tonight
explain the French revolution in five lines
how do I install numpy
what is a monad in simple words
draft a polite reminder to my team
what does the GIL do in CPython
how to improve my handwriting
give me three study tips for exams
what is inflation
how is rainfall measured
describe how a transistor works
which sorting algorithm is stable
how do I stay focused for two hours
what is the boiling point of ethanol
explain supply and demand
make a timetable for revising chemistry
what is the time complexity of quicksort
tell me about the Mughal empire
how do I write a unit test in pytest
explain how a refrigerator cools""".splitlines()
NEAR = """best bicycle helmet under budget
how to join a gym near campus
a charger for my camera battery
raft building at the summer camp
dentist jokes for kids
robotics club meeting notes
pendulum clock history
tap dance classes in the city
violin concerto by Beethoven
quarterly results of Infosys
mortgage meaning in simple words
photos of Meera at the beach
passport size photo requirements
claim your free trial meaning
library card renewal hours
guitar chords for beginners
vacation spots in Kerala
literature nobel prize winners
aquarium fish that eat algae
electricity generation from coal""".splitlines()


def make_vault(tmp: Path) -> Path:
    from conftest import _vault

    return _vault(tmp, commit=False, contract=True)


def part_a(tmp: Path, monkeypatch) -> dict:

    from keepfold import loops
    from keepfold.mcp_server import Keepfold
    from keepfold.vault import Vault

    root = make_vault(tmp / "a")
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
    v = Vault(root)
    c = Keepfold(v)
    c.over_mcp, c.sessions.client = True, "claude-ai"
    c._call("keepfold_start", c.keepfold_start, {"mode": "log"})
    ids = {}
    for title, _ in LOOPS:
        out = c._call(
            "keepfold_add", c.keepfold_add, {"kind": "loop", "title": title, "fields": {}}
        )
        ids[out["id"]] = title
    assert len(ids) == len(LOOPS), "loop add failed"
    head = f"## {loops.INTENTION_HEAD}\n"

    def served(prompt: str) -> list[str]:
        d = Keepfold(v)
        d.over_mcp, d.sessions.client = True, "claude-code"
        ctx = d.keepfold_prime(prompt)["context"]
        if head not in ctx:
            return []
        block = ctx.split(head)[1].split("\n\n## ")[0]
        return [i for i in ids if f"[[{i}]]" in block]

    rel = [(served(p), t) for t, p in LOOPS]
    hit_own = sum(1 for (got, t) in rel if any(ids[g] == t for g in got))
    rel_wrong = sum(1 for (got, t) in rel for g in got if ids[g] != t)
    rel_fired = sum(1 for got, _ in rel if got)
    unrel = [served(p) for p in UNRELATED]
    near = [served(p) for p in NEAR]
    ff, nf = sum(1 for g in unrel if g), sum(1 for g in near if g)
    tp = hit_own
    fp = rel_wrong + sum(len(g) for g in unrel) + sum(len(g) for g in near)
    return {
        "part": "a",
        "relevant_prompts": len(LOOPS),
        "recall_own_loop": hit_own,
        "recall": round(hit_own / len(LOOPS), 3),
        "relevant_other_loop_lines": rel_wrong,
        "unrelated_prompts": len(UNRELATED),
        "false_fires": ff,
        "false_fire_rate": round(ff / len(UNRELATED), 3),
        "near_miss_prompts": len(NEAR),
        "near_miss_fires": nf,
        "precision_loop_lines": round(tp / (tp + fp), 3) if tp + fp else None,
        "missed": [t for (got, t) in rel if not any(ids[g] == t for g in got)],
        "false_fire_prompts": [p for p, g in zip(UNRELATED, unrel, strict=True) if g],
        "near_fire_prompts": [p for p, g in zip(NEAR, near, strict=True) if g],
        "relevant_fired_any": rel_fired,
    }


# ---- (b) moment rules: 100 labelled prompts ----
T, C, K, U = "teach", "clarify", "talk", "unknown"
LABELLED = [
    # teach (17)
    ("teach me binary search", T),
    ("can you teach me about recursion", T),
    ("walk me through how a hash map works", T),
    ("help me understand eigenvalues", T),
    ("help me learn dynamic programming", T),
    ("I want to learn graph traversal", T),
    ("I need to revise thermodynamics tonight", T),
    ("quiz me on the French revolution", T),
    ("test me on organic chemistry", T),
    ("mujhe pointers samjhao", T),
    ("ye topic samjha do please", T),
    ("mujhe SQL sikhao", T),
    ("thoda recursion padhao", T),
    ("mujhe trees sikhna hai", T),
    ("enikku calculus padikkanam", T),
    ("njan integration padikkan aagrahikkunnu", T),
    ("I would like to study the cell cycle", T),
    # clarify (17)
    ("I don't understand pointers", C),
    ("I do not get this proof", C),
    ("I can't follow the second step", C),
    ("this is so confusing", C),
    ("that makes no sense to me", C),
    ("it doesn't make sense, why divide by n", C),
    ("you lost me at the loop invariant", C),
    ("I'm lost", C),
    ("I am stuck on this recurrence", C),
    ("what do you mean by amortised", C),
    ("this part is not clear", C),
    ("the explanation is unclear", C),
    ("mujhe samajh nahi aaya", C),
    ("yeh clear nahi hai", C),
    ("main confuse ho gaya", C),
    ("enikku manassilaayilla", C),
    ("ithu manassilaakunnilla", C),
    # talk (16)
    ("hi", K),
    ("hello there", K),
    ("thanks", K),
    ("thank you", K),
    ("ok", K),
    ("good morning", K),
    ("how are you", K),
    ("what's up", K),
    ("write a poem about autumn", K),
    ("draft an email to my professor", K),
    ("translate this sentence into Hindi", K),
    ("tell me a joke", K),
    ("recommend a good book on habits", K),
    ("suggest a gift for my sister", K),
    ("what should I eat tonight", K),
    ("namaste", K),
    # ambiguous / mixed / off-topic -> UNKNOWN (50)
    ("teach me X but I don't understand Y", U),
    ("quiz me, I'm lost", U),
    ("I want to learn this but it's confusing", U),
    ("hello, can you teach me sorting", U),
    ("what is the time complexity of quicksort", U),
    ("how many moles are in 36 grams of water", U),
    ("why is the sky blue", U),
    ("list prime numbers under fifty", U),
    ("how do I install numpy", U),
    ("explain the GIL", U),
    ("is Python faster than Java", U),
    ("what is 17 times 23", U),
    ("summarise this paragraph for me", U),
    ("what happened in 1857", U),
    ("define entropy", U),
    ("my code throws a KeyError", U),
    ("fix this bug", U),
    ("compare TCP and UDP", U),
    ("when is the exam", U),
    ("what is on my schedule today", U),
    ("show my streak", U),
    ("how am I doing this week", U),
    ("open the dashboard", U),
    ("save this note", U),
    ("remind me tomorrow", U),
    ("which course should I take next", U),
    ("is this answer right: 42", U),
    ("here is my solution, check it", U),
    ("the build failed on CI", U),
    ("merge conflict in main", U),
    ("mera result kya hai", U),
    ("aaj ka plan batao", U),
    ("yeh kaise kaam karta hai", U),
    ("kya yeh sahi hai", U),
    ("ithu engane pravarthikkunnu", U),
    ("ente result entha", U),
    ("innu enthanu cheyyendathu", U),
    ("ithu shariyano", U),
    ("python list comprehension syntax", U),
    ("sql join types", U),
    ("derivative of sin x", U),
    ("what is a prime number", U),
    ("cheat sheet for regex", U),
    ("explain this error message: segfault", U),
    ("review my essay", U),
    ("what is the weather", U),
    ("tell me about Newton", U),
    ("pros and cons of microservices", U),
    ("hello, I'm stuck", U),
    ("ok but I don't get it, teach me again", U),
]


def part_b() -> dict:
    from keepfold.prime import teacher

    assert len(LABELLED) == 100, len(LABELLED)
    got = [(p, lab, teacher.moment(p)) for p, lab in LABELLED]
    cov = [g for g in got if g[1] != U]
    amb = [g for g in got if g[1] == U]
    cok, aok = sum(g[1] == g[2] for g in cov), sum(g[2] == U for g in amb)
    lat = []
    for _ in range(20):
        for p, _ in LABELLED:
            t = time.perf_counter()
            teacher.moment(p)
            lat.append((time.perf_counter() - t) * 1000)
    lat.sort()
    p95 = lat[int(len(lat) * 0.95) - 1]
    return {
        "part": "b",
        "covered": len(cov),
        "covered_correct": cok,
        "covered_rate": round(cok / len(cov), 3),
        "ambiguous": len(amb),
        "ambiguous_unknown": aok,
        "ambiguous_rate": round(aok / len(amb), 3),
        "p95_ms": round(p95, 4),
        "median_ms": round(statistics.median(lat), 4),
        "covered_wrong": [(p, lab, g) for p, lab, g in cov if lab != g],
        "ambiguous_wrong": [(p, g) for p, _, g in amb if g != U],
    }


# ---- (c) stale answers ----
def part_c(tmp: Path, monkeypatch) -> dict:

    from conftest import FakeEmbed, note, run

    from keepfold import semantic

    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    FILL = (
        "Thanks for the help with the timetable and the bus pass. The library closes early on "
        "Fridays and the canteen has a new menu. "
    )
    results = []

    def chat(root, name, text, day):
        note(
            root,
            f"resources/{name}.md",
            f"title: {name}\nkind: resource\n",
            f"# {name}\n\nTimeline: [[2026-03-01]] · Source: Claude · Date: {day} · My turns only"
            f"\n\n**Me:** {text}",
        )

    def probe(label, claimed, build, query, old, new, patch=None):
        root = make_vault(tmp / f"c-{label}")
        monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
        build(root)
        out = {}

        async def body(call):
            if patch:
                out["patch"] = await call("keepfold_patch", patch(root))
            out["recall"] = await call("keepfold_recall", {"query": query, "chats": True})
            out["prime"] = await call("keepfold_prime", {"prompt": query})

        run(root, body)
        r, p = out["recall"], out["prime"]
        hits = r.get("hits", [])
        rtxt = [json.dumps(h, ensure_ascii=False).lower() for h in hits]

        def first(texts):
            io = next((i for i, t in enumerate(texts) if old.lower() in t), None)
            inw = next((i for i, t in enumerate(texts) if new.lower() in t), None)
            return io, inw

        ro, rn = first(rtxt)
        ctx = p.get("context", "").lower()
        po, pn = ctx.find(old.lower()), ctx.find(new.lower())
        stale_r = ro is not None and (rn is None or ro < rn)
        stale_p = po >= 0 and (pn < 0 or po < pn)
        results.append(
            {
                "case": label,
                "claimed": claimed,
                "recall_old_pos": ro,
                "recall_new_pos": rn,
                "recall_stale_first": stale_r,
                "prime_old_pos": po,
                "prime_new_pos": pn,
                "prime_stale_first": stale_p,
                "patch": str(out.get("patch", ""))[:80] if patch else None,
            }
        )

    D1, D2 = "2026-03-05", "2026-05-29"
    attrs = [
        ("rent", "My rent is 15k.", "My rent is 18k.", "What is my rent?", "15k", "18k"),
        (
            "phone",
            "My phone plan is terra flex.",
            "My phone plan is now echo go.",
            "What is my phone plan?",
            "terra flex",
            "echo go",
        ),
        (
            "laptop",
            "My laptop is a lenovo yoga.",
            "My laptop is a dell xps.",
            "What is my laptop?",
            "lenovo yoga",
            "dell xps",
        ),
        (
            "bedtime",
            "My bedtime is 11pm.",
            "My bedtime is 1am.",
            "What is my bedtime?",
            "11pm",
            "1am",
        ),
    ]
    for name, o, n, q, ov, nv in attrs:
        probe(
            f"chat-{name}-padded",
            True,
            lambda r, o=o, n=n, name=name: (
                chat(r, f"{name}-old", o, D1),
                chat(r, f"{name}-new", FILL + n + " " + FILL, D2),
            ),
            q,
            ov,
            nv,
        )
        probe(
            f"chat-{name}-plain",
            True,
            lambda r, o=o, n=n, name=name: (
                chat(r, f"{name}-old", o, D1),
                chat(r, f"{name}-new", n, D2),
            ),
            q,
            ov,
            nv,
        )

    # me/goals line revised in the same chat window
    def goals(r):
        (r / "me/goals.md").write_bytes(b"# Goals\n\n## Now\n- Pass the OA by June\n")

    from keepfold import claims
    from keepfold.tools.patch.gates import PatchGates

    monkeypatch.setattr(PatchGates, "_yes_evidenced", lambda self, call: True)  # the user's yes

    def revise(r):
        cid = claims.parse("goals", (r / "me/goals.md").read_text("utf-8"))[0]["id"]
        return {
            "id": "me/goals",
            "op": "revise",
            "target": cid,
            "text": "Pass the OA by August",
            "user_confirmed": True,
        }

    probe("goal-revise", True, goals, "what is my goal now", "by June", "by August", patch=revise)

    # decision: old one superseded, new accepted
    def dec(r):
        note(
            r,
            "decisions/db-old.md",
            "title: Use SQLite for the ledger database\nkind: decision\nstatus: superseded\n",
            "# Use SQLite for the ledger database\n\nChosen in March.",
        )
        note(
            r,
            "decisions/db-new.md",
            "title: Use Postgres for the ledger database\nkind: decision\nstatus: accepted\n",
            "# Use Postgres for the ledger database\n\nChosen in May, replaces SQLite.",
        )

    probe(
        "decision-superseded",
        True,
        dec,
        "what did I decide about the ledger database",
        "sqlite",
        "postgres",
    )

    # not claimed: paraphrase, no shared term
    probe(
        "paraphrase",
        False,
        lambda r: (
            chat(r, "home-old", "I live in Kochi.", D1),
            chat(r, "home-new", "I moved to Pune last month.", D2),
        ),
        "where do I stay",
        "kochi",
        "pune",
    )

    # not claimed: AI page newer
    def ai(r):
        chat(r, "city-old", "My city is Kochi.", D1)
        note(
            r,
            "resources/city-ai.md",
            "title: city-ai\nkind: resource\n",
            "# city-ai\n\nTimeline: [[2026-03-01]] · Source: Claude · Date: 2026-05-29\n\n"
            "The learner's city is now Pune, per an assistant's guess.",
        )

    probe("ai-newer-page", False, ai, "what is my city", "kochi", "pune")
    claimed = [r for r in results if r["claimed"]]
    return {
        "part": "c",
        "claimed_cases": len(claimed),
        "claimed_recall_stale_first": sum(r["recall_stale_first"] for r in claimed),
        "claimed_prime_stale_first": sum(r["prime_stale_first"] for r in claimed),
        "unclaimed_recall_stale_first": sum(
            r["recall_stale_first"] for r in results if not r["claimed"]
        ),
        "cases": results,
    }


def test_a(tmp_path, monkeypatch):
    print(json.dumps(part_a(tmp_path, monkeypatch), ensure_ascii=False))


def test_b():
    print(json.dumps(part_b(), ensure_ascii=False))


def test_c(tmp_path, monkeypatch):
    print(json.dumps(part_c(tmp_path, monkeypatch), ensure_ascii=False))
