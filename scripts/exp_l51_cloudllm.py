"""L51: can cloudllm be deleted? Local 2B `Runner.summarise` vs a hand-written reference.

Steps (see docs/benchmarks/prereg/L51.md): gen, local, blind, report. Work files live in --dir.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import tempfile
from pathlib import Path

THEMES = {
    "sourdough baking": [
        "starter feeding schedule",
        "hydration percentages",
        "scoring loaves",
        "Dutch oven tips",
        "whole wheat flour",
        "dense crumb fixes",
    ],
    "learning Spanish": [
        "subjunctive mood drills",
        "rolled r practice",
        "common verb conjugations",
        "Spanish podcasts for beginners",
        "ser versus estar",
        "flashcard decks",
    ],
    "trail running": [
        "shoe grip on mud",
        "hydration vests",
        "hill repeat workouts",
        "ultra race pacing",
        "blister prevention",
        "trail etiquette",
    ],
    "home networking": [
        "mesh wifi placement",
        "router firmware updates",
        "VLAN setup",
        "ethernet cabling",
        "DNS filtering",
        "port forwarding",
    ],
    "personal finance": [
        "index fund basics",
        "emergency fund size",
        "budget spreadsheet",
        "credit score myths",
        "tax deductions",
        "retirement accounts",
    ],
    "birdwatching": [
        "warbler identification",
        "binocular magnification",
        "migration maps",
        "feeder placement",
        "owl calls",
        "field notebooks",
    ],
    "organic chemistry": [
        "SN2 reaction mechanism",
        "chirality and enantiomers",
        "NMR spectra reading",
        "aromatic substitution",
        "protecting groups",
        "reaction yield calculation",
    ],
    "modern jazz piano": [
        "tritone substitution",
        "shell voicings",
        "modal improvisation",
        "comping rhythms",
        "ii-V-I licks",
        "Bill Evans harmony",
    ],
    "container orchestration": [
        "Kubernetes pods explained",
        "Helm chart values",
        "ingress controllers",
        "resource limits",
        "rolling updates",
        "cluster autoscaling",
    ],
    "houseplant care": [
        "fiddle leaf fig browning",
        "grow light spectrum",
        "repotting schedule",
        "fungus gnat control",
        "humidity trays",
        "propagating pothos",
    ],
    "medieval history": [
        "feudal obligations",
        "the Black Death",
        "Viking trade routes",
        "castle siege tactics",
        "guild systems",
        "the Magna Carta",
    ],
    "film photography": [
        "developing black and white film",
        "35mm film stocks",
        "light meter use",
        "push processing",
        "scanning negatives",
        "rangefinder cameras",
    ],
    "machine learning": [
        "gradient descent variants",
        "overfitting and dropout",
        "transformer attention",
        "cross-validation",
        "feature scaling",
        "confusion matrix metrics",
    ],
    "woodworking": [
        "dovetail joints",
        "sharpening chisels",
        "workbench plans",
        "wood finishing oils",
        "hand plane setup",
        "choosing lumber",
    ],
    "marathon nutrition": [
        "carb loading",
        "gel timing",
        "electrolyte tablets",
        "race day breakfast",
        "recovery meals",
        "caffeine and pacing",
    ],
    "astronomy": [
        "Messier objects list",
        "telescope collimation",
        "light pollution maps",
        "meteor shower dates",
        "astrophotography stacking",
        "reading star charts",
    ],
    "SQL databases": [
        "window functions",
        "index selection",
        "query plan reading",
        "normalization forms",
        "transaction isolation",
        "common table expressions",
    ],
    "gardening tomatoes": [
        "blossom end rot",
        "pruning suckers",
        "heirloom varieties",
        "companion planting",
        "trellis methods",
        "soil pH testing",
    ],
    "chess openings": [
        "Sicilian Najdorf",
        "queen's gambit theory",
        "pawn structures",
        "endgame rook technique",
        "tactics puzzles",
        "opening repertoire building",
    ],
    "electric vehicles": [
        "home charger installation",
        "battery degradation",
        "range in cold weather",
        "tax credits",
        "regenerative braking",
        "charging network maps",
    ],
    "calligraphy": [
        "pointed pen nibs",
        "copperplate letterforms",
        "ink flow problems",
        "paper for fountain pens",
        "flourishing",
        "practice drills",
    ],
    "linear algebra": [
        "eigenvalue intuition",
        "matrix decomposition",
        "vector spaces",
        "determinant meaning",
        "orthogonal projection",
        "singular value decomposition",
    ],
    "coffee brewing": [
        "pour over ratios",
        "grind size chart",
        "espresso channeling",
        "water mineral content",
        "cold brew steeping",
        "light roast acidity",
    ],
    "travel in Japan": [
        "rail pass worth",
        "ryokan etiquette",
        "Kyoto temple map",
        "convenience store meals",
        "cherry blossom timing",
        "Tokyo subway tips",
    ],
}
TEMPLATES = [
    "{f}",
    "{f} | a practical guide to {n}",
    "Why {f} matters for {n} - community forum",
    "{n}: {f} explained",
    "My notes on {f} (blog)",
    "{f} - Wikipedia",
    "Beginner mistakes with {f}",
    "{f}? Reddit thread",
]
LABELS = {"ok": "acceptable"}


def gen(d: Path, n: int = 100) -> None:
    rng = random.Random(0)
    names = sorted(THEMES)
    items = []
    for i in range(n):
        a, b = rng.sample(names, 2)
        k = rng.choice([6, 7, 8])
        titles = []
        for name, share in ((a, k // 2 + k % 2), (b, k // 2)):
            for f in rng.sample(THEMES[name], min(share, 6)):
                titles.append(rng.choice(TEMPLATES).format(f=f, n=name))
        rng.shuffle(titles)
        items.append({"id": i, "themes": [a, b], "titles": titles})
    (d / "items.json").write_text(json.dumps(items, indent=1), encoding="utf-8")


def local(d: Path) -> None:
    from keepfold import localllm

    cfg = {
        "localllm": {
            "enabled": True,
            "runner": "lmstudio",
            "model": "qwen3.5-2b-uncensored-hauhaucs-aggressive",
        }
    }
    runner = localllm.find(cfg)
    if runner is None:
        sys.exit("no local runner")
    print("runner:", runner.describe())
    items = json.loads((d / "items.json").read_text(encoding="utf-8"))
    out = [runner.summarise(it["titles"], timeout=120) or "" for it in items]
    (d / "local.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")


def blind(d: Path) -> None:
    items = json.loads((d / "items.json").read_text(encoding="utf-8"))
    ref = json.loads((d / "ref.json").read_text(encoding="utf-8"))
    loc = json.loads((d / "local.json").read_text(encoding="utf-8"))
    rng = random.Random(1)
    key, rows = {}, []
    for it in items:
        swap = rng.random() < 0.5
        pair = (loc[it["id"]], ref[it["id"]]) if swap else (ref[it["id"]], loc[it["id"]])
        key[it["id"]] = "A=local" if swap else "A=ref"
        rows.append({"id": it["id"], "titles": it["titles"], "A": pair[0], "B": pair[1]})
    (d / "score_me.json").write_text(
        json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8"
    )
    (d / "key.json").write_text(json.dumps(key), encoding="utf-8")


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return mid - half, mid + half


def report(d: Path) -> None:
    key = json.loads((d / "key.json").read_text())
    sc = json.loads((d / "scores.json").read_text())  # {id: {"A": 0/1, "B": 0/1}}
    both = {"local": [], "ref": []}
    for i, side in key.items():
        s = sc[i]
        loc, ref = (s["A"], s["B"]) if side == "A=local" else (s["B"], s["A"])
        both["local"].append(loc)
        both["ref"].append(ref)
    n = len(both["local"])
    for arm, v in both.items():
        k = sum(v)
        lo, hi = wilson(k, n)
        print(f"{arm}: {k}/{n} = {k / n:.2f}  Wilson95 [{lo:.2f}, {hi:.2f}]")
    pairs = list(zip(both["local"], both["ref"], strict=True))
    print(
        "local ok & ref ok:",
        sum(a and b for a, b in pairs),
        " local ok only:",
        sum(a and not b for a, b in pairs),
        " ref ok only:",
        sum(b and not a for a, b in pairs),
        " neither:",
        sum(not a and not b for a, b in pairs),
    )
    print("DECISION:", "delete recommended" if sum(both["local"]) / n >= 0.8 else "keep")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["gen", "local", "blind", "report"])
    ap.add_argument("--dir", default=str(Path(tempfile.gettempdir()) / "keepfold-l51"))
    a = ap.parse_args()
    dd = Path(a.dir)
    {"gen": gen, "local": local, "blind": blind, "report": report}[a.step](dd)
