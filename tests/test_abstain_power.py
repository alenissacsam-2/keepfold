"""scripts/gen_abstain_power.py on a small made-up LongMemEval-shaped dataset (no real data, no
model): the same seed gives the same bytes, a distractor is never in its gold session and is in at
least two other haystacks, a twin and its haystack share a fold in every seed, and no item text
comes from outside LongMemEval, memlife, the bench fixture or sources.json."""

import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
SIZES = {"english": 8, "decoy": 3, "dated": 4, "per_form": 15}


def load(name: str):
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def gen():
    return load("gen_abstain_power")


@pytest.fixture(scope="module")
def fit():
    return load("abstain_fit")


COMPANIES = ["Zorvex", "Quillon", "Brontek", "Haldrin", "Mervane", "Tolmack"]
CITIES = ["Kelmoria", "Tavonne", "Ulbrix", "Rennvale"]
PEOPLE = ["Anselm", "Brisa", "Corvin", "Delphi", "Emrick"]


def lme(n: int = 12) -> list[dict]:
    """n haystacks of three sessions each: every name sits in the gold session of some and in a
    filler session of others, so each is in at least two haystacks and has haystacks without it."""
    qs = []
    for i in range(n):
        c, t, p = COMPANIES[i % 6], CITIES[i % 4], PEOPLE[i % 5]
        sessions = [
            f"I work at {c}. Last year I took a trip to {t}. My friend {p} came along.",
            f"I bought a lamp from {COMPANIES[(i + 1) % 6]} on a trip to {CITIES[(i + 1) % 4]}.",
            f"My friend {PEOPLE[(i + 2) % 5]} called about the weekend plans.",
        ]
        ask = [
            f"Which city was my trip to {t} in?",
            f"What did I buy near {c}?",
            f"Where does my friend {p} live?",
        ][i % 3]
        qs.append(
            {
                "question_id": f"q{i:02d}",
                "question_type": "single-session-user",
                "question": ask,
                "question_date": "2023/05/30 (Tue) 23:40",
                "answer_session_ids": [f"answer_{i}"],
                "haystack_session_ids": [f"answer_{i}", f"f{i}a", f"f{i}b"],
                "haystack_dates": [
                    "2023/03/05 (Sun) 10:00",
                    "2023/04/10 (Mon) 10:00",
                    "2023/04/20 (Thu) 10:00",
                ],
                "haystack_sessions": [
                    [
                        {"role": "user", "content": text},
                        {"role": "assistant", "content": "Noted, thank you."},
                    ]
                    for text in sessions
                ],
            }
        )
        qs.append({**qs[-1], "question_id": f"q{i:02d}_abs", "question": "Who is my hamster?"})
    return qs


@pytest.fixture(scope="module")
def made(gen):
    qs = lme()
    sources = json.loads((SCRIPTS / "abstain_power" / "sources.json").read_text("utf-8"))

    def run(seed="test-seed"):
        return gen.build(
            qs,
            memlife=ROOT / "memlife" / "data" / "v5" / "dev",
            bench=ROOT / "tests" / "fixtures" / "bench",
            lang=ROOT / "src" / "keepfold" / "assets" / "lang",
            sources=sources,
            seed=seed,
            sizes=SIZES,
        )

    return qs, sources, run


def digests(gen, files) -> dict:
    return {n: hashlib.sha256(b).hexdigest() for n, b in gen.encode(files).items()}


def haystack_text(q: dict, gold: bool | None = None) -> str:
    ids = set(q["answer_session_ids"])
    return " ".join(
        t["content"]
        for sid, s in zip(q["haystack_session_ids"], q["haystack_sessions"], strict=True)
        if gold is None or (sid in ids) == gold
        for t in s
    )


def holds(text: str, entity: str) -> bool:
    return re.search(r"\b" + re.escape(entity) + r"\b", text, re.IGNORECASE) is not None


def test_the_same_seed_gives_the_same_hashes(gen, made):
    _, _, run = made
    first, second = digests(gen, run()), digests(gen, run())
    assert first == second
    assert first != digests(gen, run("another-seed"))


def test_set_sizes(made):
    _, _, run = made
    files = run()
    assert len(files["english_abs.jsonl"]) == SIZES["english"]
    assert len(files["dated_noans.jsonl"]) == SIZES["dated"]
    assert len(files["variants.jsonl"]) == 80
    assert len(files["sound_alikes.jsonl"]) == 40
    assert len(files["homographs.jsonl"]) == 20
    assert len(files["name_traps.jsonl"]) == 30
    forms = [i["form"] for i in files["indic_noans.jsonl"]]
    assert {f: forms.count(f) for f in set(forms)} == dict.fromkeys(set(forms), 15)
    assert len(set(forms)) == 10


def test_no_distractor_is_in_its_gold_session(made):
    qs, _, run = made
    by_id = {q["question_id"]: q for q in qs}
    for item in run()["english_abs.jsonl"] + run()["dated_noans.jsonl"]:
        q = by_id[item["source_question_id"]]
        assert not holds(haystack_text(q, gold=True), item["entity"]["distractor"])
        assert holds(haystack_text(q, gold=True), item["entity"]["original"])


def test_every_distractor_is_in_two_other_haystacks(made):
    qs, _, run = made
    for item in run()["english_abs.jsonl"]:
        d = item["entity"]["distractor"]
        others = [
            q for q in qs if q["question_id"] != item["haystack_id"] and holds(haystack_text(q), d)
        ]
        assert len(others) >= 2, d


def test_absent_and_decoy_positions(made):
    qs, _, run = made
    by_id = {q["question_id"]: q for q in qs}
    seen = {"absent": 0, "decoy": 0}
    for item in run()["english_abs.jsonl"]:
        q, e = by_id[item["haystack_id"]], item["entity"]
        seen[e["position"]] += 1
        in_rest = holds(haystack_text(q, gold=False), e["distractor"])
        assert in_rest == (e["position"] == "decoy")
        assert not holds(item["q"], e["original"]) and holds(item["q"], e["distractor"])
    assert seen == {"absent": SIZES["english"] - SIZES["decoy"], "decoy": SIZES["decoy"]}


def test_the_official_abs_are_never_sources(made):
    _, _, run = made
    for name in ("english_abs.jsonl", "dated_noans.jsonl"):
        assert not any(i["source_question_id"].endswith("_abs") for i in run()[name])


def test_a_dated_item_names_a_month_that_has_pages(made):
    _, _, run = made
    for item in run()["dated_noans.jsonl"]:
        assert item["pages_in_range"] >= 2
        assert item["q"].endswith("April 2023?")
        assert item["range"] == ["2023-04-01", "2023-04-30"]


def test_no_item_text_comes_from_outside_the_sources(gen, made):
    qs, sources, run = made
    files = run()
    questions = {q["question"] for q in qs}
    for item in files["english_abs.jsonl"]:
        e = item["entity"]
        assert item["q"].replace(e["distractor"], e["original"]) in questions
        assert item["source_question"] in questions
    memlife = {}
    for p in (ROOT / "memlife" / "data" / "v5" / "dev").glob("*-*.json"):
        w = json.loads(p.read_text("utf-8"))
        memlife[w["world_id"]] = w
    bench = {
        json.loads(x)["id"]: json.loads(x)["q"]
        for n in ("questions.jsonl", "heldout.jsonl")
        for x in (ROOT / "tests" / "fixtures" / "bench" / n).read_text("utf-8").splitlines()
    }
    for item in files["indic_noans.jsonl"]:
        if item["provenance"] == "memlife-v5":
            w = memlife[item["haystack_id"]]
            q = next(q for q in w["questions"] if q["id"] == item["source_question_id"])
            assert item["q"] == q["text"]
            kept = " ".join(
                t["text"]
                for s in w["sessions"]
                if s["id"] not in item["excluded"]
                for t in s["turns"]
            )
            assert not any(v.lower() in kept.lower() for v in q["required"])  # no fact left
        else:
            assert item["provenance"] == "bench-fixture"
            assert item["q"] == bench[item["source_question_id"]]
            assert not set(item["vault"]) & set(item["excluded"])
    for name in ("variants.jsonl", "sound_alikes.jsonl", "homographs.jsonl", "name_traps.jsonl"):
        assert all(
            i["provenance"] == "sources.json" and i["source_question_id"] is None
            for i in files[name]
        )
    words = {w for a, b, _ in sources["variant_pairs"] for w in (a, b)}
    for item in files["variants.jsonl"]:
        assert {item["a"], item["b"]} <= words
        spelled = [p["spelling"] for p in item["pages"]]
        assert spelled.count("a") == 1 and 5 <= spelled.count("b") <= 10
    splits = [i["split"] for i in files["variants.jsonl"]]
    assert splits.count("dev") == splits.count("heldout") == 40


def test_a_name_trap_word_is_in_a_pack_stopword_list(gen, made):
    _, sources, run = made
    packs = gen.roman_stopwords(ROOT / "src" / "keepfold" / "assets" / "lang")
    assert len(sources["name_traps"]) == 30
    for item in run()["name_traps.jsonl"]:
        assert item["word"].lower() in packs and item["packs"] == packs[item["word"].lower()]


def rows_of(items: list[dict], qs: list[dict]) -> list[dict]:
    """abstain_fit's rows: the power items, and each source question with its official twin."""
    rows = [{"id": i["id"], "abs": True, "group": i["group"], "set": i["set"]} for i in items]
    for q in qs:
        rows.append(
            {
                "id": q["question_id"],
                "abs": q["question_id"].endswith("_abs"),
                "group": q["question_id"].removesuffix("_abs"),
            }
        )
    return rows


def test_twins_and_haystacks_share_a_fold_in_every_seed(fit, made):
    qs, _, run = made
    items = run()["english_abs.jsonl"] + run()["dated_noans.jsonl"]
    rows = rows_of(items, qs)
    D = fit.Data(
        [
            {
                **r,
                "has_hits": True,
                "weak0": False,
                "weak_now": False,
                "gold_rank": None,
                "mode": "bm25",
            }
            for r in rows
        ]
    )
    assert fit.SEEDS == 20
    for seed in range(fit.SEEDS):
        fold = fit.folds(D.abs, seed, D.groups)
        for g in set(D.groups):
            assert len(set(fold[D.groups == g])) == 1
        assert set(fold) == set(range(fit.FOLDS))


def test_single_row_groups_deal_as_before(fit):
    strata = np.random.default_rng(3).random(200) < 0.1
    for seed in range(fit.SEEDS):
        assert (fit.folds(strata, seed) == fit.folds(strata, seed, np.arange(200))).all()


def test_the_official_30_are_reported_apart(fit):
    rows = [
        {
            "id": f"{k}{i:03d}",
            "dataset": "lme" if k != "p" else "power",
            "kind": "q",
            "mode": "bm25",
            "abs": k != "n",
            "set": "english_abs" if k == "p" else None,
            "has_hits": True,
            "weak0": False,
            "weak_now": False,
            "gold_rank": None if k != "n" else 1,
            "ce_max": float(np.random.default_rng(i).random() - (k != "n")),
            "d_emb": None,
            "ce_drop": None,
            "top_cover": 0.5,
            "top_score": 1.0,
        }
        for k, n in (("a", 30), ("n", 470), ("p", 60))
        for i in range(n)
    ]
    for r in rows:
        if r["set"] is None:
            del r["set"]
    D = fit.dev(rows, "bm25", power=True)
    assert len(D) == 560 and set(D.sets[D.abs]) == {"official", "english_abs"}
    assert len(fit.dev(rows, "bm25")) == 500
    P = np.zeros(len(D))
    by = fit.metrics(P, D, fit.draws(int(D.abs.sum()), int((~D.abs).sum()), 50))[
        "abs_absent_by_set"
    ]
    assert set(by) == {"official", "english_abs"}
