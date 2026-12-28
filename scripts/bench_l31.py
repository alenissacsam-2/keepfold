"""L31 decisive test: confusion pairs on 20 planted sibling confusions and 40 genuine unrelated
wrong answers. Prints detected planted pairs and false pairs. Seeded, no vault, no model.

Run: uv run python scripts/bench_l31.py"""

import random

from keepfold.confusion import confused_with

PAIRS = [
    ("mitosis", "meiosis", "two identical cells", "four haploid cells"),
    ("bfs", "dfs", "queue", "stack"),
    ("affect", "effect", "verb meaning to influence", "noun meaning result"),
    ("mean", "median", "sum divided by count", "middle value"),
    ("anabolism", "catabolism", "builds molecules", "breaks down molecules"),
    ("speed", "velocity", "scalar", "vector with direction"),
    ("osmosis", "diffusion", "water across a membrane", "particles down a gradient"),
    ("stack", "queue", "last in first out", "first in first out"),
    ("weather", "climate", "short term conditions", "long term average"),
    ("mass", "weight", "amount of matter", "force of gravity"),
    ("virus", "bacteria", "needs a host cell", "single celled organism"),
    ("simile", "metaphor", "uses like or as", "direct comparison"),
    ("inflation", "deflation", "prices rise", "prices fall"),
    ("mutex", "semaphore", "binary lock", "counting signal"),
    ("tcp", "udp", "reliable ordered", "connectionless datagram"),
    ("acid", "base", "donates a proton", "accepts a proton"),
    ("arteries", "veins", "carry blood away from heart", "carry blood back to heart"),
    ("precision", "recall", "true positives over predicted", "true positives over actual"),
    ("alpha", "beta", "helium nucleus", "electron emission"),
    ("hash", "tree", "constant time lookup", "ordered logarithmic lookup"),
]
_wrong = [
    "no idea",
    "i think it is related to energy",
    "something about the cell wall",
    "not sure, maybe the second one",
    "the opposite of what you said earlier",
    "guessing",
]


def build(seed: int = 0):
    rng, ev, n = random.Random(seed), [], 0

    def put(kind, concept, **kw):
        nonlocal n
        n += 1
        ev.append(
            {
                "id": f"{n:06d}",
                "ts": f"2026-01-01T00:{n // 60:02d}:{n % 60:02d}Z",
                "day": "2026-01-01",
                "kind": kind,
                "object": f"concept:{concept}",
                **kw,
            }
        )
        return ev[-1]["id"]

    for a, b, ka, kb in PAIRS:  # each concept asked once with its key
        put("ask", a, answer_key=ka)
        put("ask", b, answer_key=kb)
    planted = {(a, b) for a, b, *_ in PAIRS}
    # a pair is planted once: concept A's wrong answers give B's key (stack/queue is both ways
    # in the list, so only the first direction counts as planted for 'stack', 'queue' below)
    for a, _b, ka, kb in PAIRS:
        ask = put("ask", a, answer_key=ka)
        for _k in range(rng.choice([2, 3])):
            put(
                "grade",
                a,
                ref=ask,
                answer_key=ka,
                verdict="wrong",
                learner_answer=rng.choice([kb, f"it is {kb}", f"{kb}."]),
            )
    # 40 genuine unrelated wrong answers: 20 concepts x 2, none matching another key; 10 of
    # them are a lone coincidental match of another concept's key (a slip, not a pair)
    for i in range(20):
        c = f"topic{i}"
        ask = put("ask", c, answer_key=f"correct answer {i} text")
        for j in range(2):
            lone = i < 10 and j == 0
            ans = rng.choice(PAIRS)[3] if lone else rng.choice(_wrong)
            put(
                "grade",
                c,
                ref=ask,
                answer_key=f"correct answer {i} text",
                verdict="wrong",
                learner_answer=ans,
            )
    return ev, planted


def main() -> int:
    ev, planted = build()
    got = {(a, b) for a, bs in confused_with(ev).items() for b, _ in bs}
    found, false = len(planted & got), len(got - planted)
    print(
        f"planted detected {found}/{len(planted)}; false pairs {false}/40; "
        f"flagged {sorted(got - planted)}"
    )
    return 0 if found >= 17 and false <= 2 else 1


if __name__ == "__main__":
    raise SystemExit(main())
