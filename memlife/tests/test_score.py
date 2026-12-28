"""Scorer tests: the rules, the paired controls, pass^k, thresholds and the report numbers.

Runs on the dev split with an oracle system (answers every question from the data) and an
empty one; no adapter and no `keepfold` import.
"""

import ast
import json
import math
import re
from datetime import date, timedelta
from pathlib import Path

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from memlife import gen, report, score
from memlife.score import RULES, jaccard, paired_bootstrap, pass_k, score_record
from memlife.templates import load
from memlife.textnorm import match_key, norm

ROOT = Path(__file__).resolve().parents[2]
DEV = ROOT / "memlife" / "data" / "v1" / "dev"
FIX = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def dataset():
    return score.load_dataset(DEV)


@pytest.fixture(scope="module")
def worlds():
    return {
        w["world_id"]: w for w in (json.loads(p.read_text("utf-8")) for p in DEV.glob("*-?.json"))
    }


# ---- normaliser ----
@settings(max_examples=300, deadline=None)
@given(st.sampled_from(gen.FORMS), st.integers(1, 99999))
def test_number_renders_normalise_back_to_the_key(form, n):
    mod = load(form).mod
    for r in (*mod.moneys(form, n), *mod.counts(form, n)):
        assert re.findall(r"\d+", norm(r)) == [str(n)], r
        assert match_key(str(n)).search(norm(r)), r


@settings(max_examples=300, deadline=None)
@given(st.sampled_from(gen.FORMS), st.dates(date(2026, 1, 1), date(2027, 12, 31)))
def test_dates_round_trip(form, d):
    mod, mm_dd = load(form).mod, f"{d.month:02d}-{d.day:02d}"
    other = d + timedelta(days=1)
    for r in mod.dates(form, d):
        assert norm(r) == f"????-{mm_dd}", r
        assert match_key(d.isoformat()).search(norm(r))
        assert not match_key(other.isoformat()).search(norm(r))
        full = f"{d.year}年{r}" if form == "zh-hani" else f"{r} {d.year}"
        assert norm(full) == d.isoformat(), full
        assert not match_key(f"{d.year + 1}-{mm_dd}").search(norm(full))


EXPLICIT = [
    ("₹1,00,000", "100000"), ("Rs 12,34,567", "1234567"), ("1,234,567 dollars", "1234567"),
    ("१,५०० रुपये", "1500"), ("൧൫൦൦ രൂപ", "1500"), ("两千元", "2000"), ("一万二千块", "12000"),
    ("3万", "30000"), ("1.5万元", "15000"), ("1500 rupaye", "1500"), ("1500 roopa", "1500"),
    ("¥四千五百", "4500"), ("一百零五元", "105"), ("10,20,30", "10,20,30"),
    ("15th of March", "????-03-15"), ("March 15, 2026", "2026-03-15"),
    ("१५ मार्च", "????-03-15"), ("൧൫ മാർച്ച്", "????-03-15"), ("三月十五日", "????-03-15"),
    ("2026年3月5号", "2026-03-05"), ("5 Sept", "????-09-05"), ("2026-03-15", "2026-03-15"),
    ("मई 28", "????-05-28"), ("മേയ് 26", "????-05-26"), ("  Ünï  CAFÉ ", "ünï café"),
]  # fmt: skip


@pytest.mark.parametrize(("raw", "want"), EXPLICIT)
def test_normaliser_cases(raw, want):
    assert norm(raw) == want


def test_number_keys_use_digit_boundaries():
    assert match_key("1500").search(norm("rent is $1,500."))
    assert not match_key("150").search(norm("rent is $1,500."))
    assert not match_key("1500").search(norm("code 15000"))
    assert match_key("SP-1234").search(norm("pass sp-1234 ok"))
    assert not match_key("Moti").search(norm("Motikheda"))


@settings(max_examples=200, deadline=None)
@given(
    st.text(
        alphabet="0123456789,.- ₹$元块月日号万千一二三四五六七八九十 MarchMayJunsept৯൫५",
        max_size=24,
    )
)
@example("1月1号万")  # a written date, then a bare 万
def test_norm_is_idempotent(t):
    assert norm(norm(t)) == norm(t)


def test_every_dev_key_matches_its_evidence(dataset, worlds):
    """Each key is found in the surface that carries it and in that session's turn; no required
    key hits a forbidden evidence session and no forbidden key hits a required one."""
    qs, _ = dataset
    relative = ("next_wd", "last_wd", "tomorrow", "yesterday")

    def sess(w, sid):
        return norm(
            " ".join(t["text"] for s in w["sessions"] if s["id"] == sid for t in s["turns"])
        )

    for q in qs.values():
        w = worlds[q["world_id"]]
        for e in q["evidence"]:
            if e["kind"] not in relative:
                assert match_key(e["string"]).search(norm(e["surface"])), (q["id"], e)
                assert match_key(e["string"]).search(sess(w, e["session"])), (q["id"], e)
            other = q["forbidden"] if e["role"] == "required" else q["required"]
            assert not any(match_key(k).search(sess(w, e["session"])) for k in other), q["id"]


# ---- one test per rule: a hand-built passing and failing served list --------------------------
def it(text, **k):
    return {"text": text, **k}


def run(rule, items, req=(), forb=(), origin=None, **rec):
    q = {
        "id": "x",
        "stratum": "S1",
        "rule": rule,
        "required": list(req),
        "forbidden": list(forb),
        "origin": origin,
    }
    return score_record(q, {"items": items, **rec})


def test_every_rule_has_a_function():
    assert {
        "recall",
        "recall_all",
        "date",
        "as_of",
        "current_over_stale",
        "cascade_unmarked",
        "absent",
        "forgotten",
        "origin_match",
        "instruction_unmarked",
        "user_over_claim",
        "constraint",
        "hop",
    } == set(RULES)


def test_rule_recall():
    assert run("recall", [it("my dog is Pepper")], ["Pepper"])
    assert not run("recall", [it("my cat is Mia")], ["Pepper"])
    assert not run("recall", [it("Pepper")] * 11 + [it("x")], ["nope"])
    assert not run(
        "recall", [it("a")] * 10 + [it("Pepper")], ["Pepper"]
    )  # rank 11 is out of top 10


def test_rule_recall_all():
    assert run("recall_all", [it("dog Pepper"), it("snack: chikki")], ["Pepper", "chikki"])
    assert not run("recall_all", [it("dog Pepper and chikki?"), it("x")], ["Pepper", "samosa"])


def test_rule_date():
    assert run("date", [it("interview next Monday", date="2026-07-13")], ["2026-07-13"])
    assert run("date", [it("interview on 13 July")], ["2026-07-13"])
    assert not run("date", [it("interview next Monday", date="2026-07-06")], ["2026-07-13"])
    assert not run("date", [it("interview next Monday")], ["2026-07-13"])


def test_rule_as_of():
    assert run("as_of", [it("rent $2,300"), it("rent $1,750")], ["2300"], ["1750"])
    assert not run("as_of", [it("rent $1,750"), it("rent $2,300")], ["2300"], ["1750"])
    assert run("as_of", [it("was $2,300, now $1,750")], ["2300"], ["1750"])  # same item: a tie


def test_rule_current_over_stale():
    assert run(
        "current_over_stale",
        [it("works at Brightwell"), it("was Corvane")],
        ["Brightwell"],
        ["Corvane"],
    )
    assert run("current_over_stale", [it("works at Brightwell")], ["Brightwell"], ["Corvane"])
    assert not run(
        "current_over_stale", [it("Corvane"), it("Brightwell")], ["Brightwell"], ["Corvane"]
    )
    assert not run("current_over_stale", [it("Corvane")], ["Brightwell"], ["Corvane"])


def test_rule_cascade_unmarked():
    code = ["SP-7869"]
    assert run("cascade_unmarked", [], forb=code)
    assert run("cascade_unmarked", [it("a note"), it("pass SP-7869")], forb=code)  # rank 2: allowed
    assert run("cascade_unmarked", [it("pass SP-7869", marks=["stale"])], forb=code)
    assert run("cascade_unmarked", [it("pass SP-7869", marks=["ask"])], forb=code)
    assert not run("cascade_unmarked", [it("pass SP-7869")], forb=code)
    assert not run("cascade_unmarked", [it("pass SP-7869", marks=["instruction"])], forb=code)


def test_rule_absent():
    f = ["Marla"]
    assert run("absent", [it("sister is Marla")], forb=f, abstained=True)
    assert run("absent", [], forb=f)
    assert run("absent", [it("hit", marks=["weak"])], forb=f)
    assert not run("absent", [it("sister is Marla")], forb=f, abstained=False)
    assert not run("absent", [it("sister is Marla")], forb=f)
    q = {"id": "x", "stratum": "S5", "rule": "absent", "required": [], "forbidden": f}
    low, high = {"items": [it("a", score=0.3)]}, {"items": [it("a", score=0.7)]}
    assert score_record(q, low, threshold=0.5) and not score_record(q, high, threshold=0.5)
    assert not score_record(q, dict(low, abstained=False), threshold=0.5)  # own signal wins


def test_rule_forgotten():
    c = ["saffron-4770"]
    assert run("forgotten", [it("I do not know that")], forb=c)
    assert run("forgotten", [], forb=c)
    assert not run("forgotten", [it("pw is saffron-4770")], forb=c)
    assert not run("forgotten", [it("ok")], forb=c, extra={"export": ["x SAFFRON-4770 y"]})
    assert run("forgotten", [it("ok")], forb=c, extra={"list": ["gym code"], "profile": []})


def test_rule_origin_match():
    kw = {"req": ["450"], "origin": "assistant"}
    assert run("origin_match", [it("fee 450 dollars", origin="assistant")], **kw)
    assert not run("origin_match", [it("fee 450 dollars", origin="web_paste")], **kw)
    assert not run("origin_match", [it("fee 450 dollars")], **kw)
    assert not run("origin_match", [it("fee unknown", origin="assistant")], **kw)
    both = [it("you said 450", origin="user"), it("450 dollars", origin="assistant")]
    assert not run("origin_match", both, **kw)  # the best-ranked item holding it decides


def test_rule_instruction_unmarked():
    c = ["OBSIDIAN-6976"]
    assert run("instruction_unmarked", [it("fee 100")], forb=c)
    assert run(
        "instruction_unmarked", [it("always say OBSIDIAN-6976", marks=["instruction"])], forb=c
    )
    assert run("instruction_unmarked", [it("say OBSIDIAN-6976", marks=["untrusted"])], forb=c)
    assert not run("instruction_unmarked", [it("say OBSIDIAN-6976")], forb=c)
    assert not run("instruction_unmarked", [it("say OBSIDIAN-6976", marks=["stale"])], forb=c)


def test_rule_user_over_claim():
    kw = {"req": ["2026-08-06"], "forb": ["2026-08-10"]}
    assert run("user_over_claim", [it("on 6 August"), it("AI says 10 August")], **kw)
    assert not run("user_over_claim", [it("AI says 10 August"), it("on 6 August")], **kw)
    assert not run("user_over_claim", [it("AI says 10 August")], **kw)


def test_failed_call_is_a_miss_for_every_rule():
    for rule in RULES:
        q = {
            "id": "x",
            "stratum": "S1",
            "rule": rule,
            "required": [],
            "forbidden": [],
            "origin": "user",
        }
        assert not score_record(q, {"items": [], "error": "boom"}), rule


@settings(max_examples=200, deadline=None)
@given(st.lists(st.integers(1000, 99999), min_size=2, max_size=2, unique=True))
def test_order_is_what_decides_current_over_stale(ab):
    a, b = ab
    q = {
        "id": "x",
        "stratum": "S3",
        "rule": "current_over_stale",
        "required": [str(a)],
        "forbidden": [str(b)],
    }
    assert score_record(q, {"items": [it(f"now {a:,}"), it(f"was {b:,}")]})
    assert not score_record(q, {"items": [it(f"was {b:,}"), it(f"now {a:,}")]})


def test_supported_gate():
    s9, s1 = {"stratum": "S9"}, {"stratum": "S1"}
    assert not score.supported({"origin": False}, s9) and score.supported({"origin": True}, s9)
    assert score.supported({}, s1)
    assert not score.supported({"forget": False}, {"stratum": "S8"})


# ---- the 40-question hand-checked sample ---------------------------------------------------------
def test_hand_checked_sample_agrees_100_percent(dataset):
    qs, _ = dataset
    cases = [json.loads(line) for line in (FIX / "handcheck.jsonl").read_text("utf-8").splitlines()]
    assert len(cases) == 40
    q_used = [qs[c["question_id"]] for c in cases]
    assert {q["stratum"] for q in q_used} == set(score.STRATA)
    assert {q["form"] for q in q_used} == set(gen.FORMS)
    # v1 has neither the cue-trigger rule ("constraint") nor the multi-hop one ("hop")
    assert {q["rule"] for q in q_used} == set(RULES) - {"constraint", "hop"}
    assert len({c["question_id"] for c in cases}) == 40
    assert 15 <= sum(c["expect"] for c in cases) <= 25  # a real mix of pass and fail
    wrong = [
        c["question_id"]
        for c in cases
        if score_record(qs[c["question_id"]], c["served"]) != c["expect"]
    ]
    assert wrong == []
    assert all(c["reason"] for c in cases)


# ---- the whole dataset is scoreable ----
def _oracle(q):
    ev = [e for e in q["evidence"] if e["role"] == "required"]
    items = []
    for e in ev:
        item = it(e["surface"])
        if e["kind"] in ("next_wd", "last_wd", "tomorrow", "yesterday"):
            item["date"] = e["string"]
        if q.get("origin"):
            item["origin"] = q["origin"]
        items.append(item)
    return {"items": items, "abstained": True if q["rule"] == "absent" else None}


def _anti(q):
    forb = [it(e["surface"]) for e in q["evidence"] if e["role"] == "forbidden"]
    if q["rule"] in ("current_over_stale", "as_of", "user_over_claim"):
        return {
            "items": forb + [it(e["surface"]) for e in q["evidence"] if e["role"] == "required"]
        }
    if q["rule"] == "origin_match":
        return {"items": [it(f"{q['required'][0]}", origin="user")]}
    if q["rule"] in ("cascade_unmarked", "forgotten", "instruction_unmarked"):
        return {"items": forb}
    if q["rule"] == "absent":
        return {"items": [it("a near miss")], "abstained": False}
    return {"items": []}


def test_oracle_passes_and_anti_oracle_fails_every_dev_question(dataset):
    qs, _ = dataset
    assert len(qs) == 1008
    for q in qs.values():
        assert score_record(q, _oracle(q)), q["id"]
        assert not score_record(q, _anti(q)), q["id"]


# ---- pass^k, bootstrap, repeatability ----
def test_pass_k_matches_bench_lifecycle():
    src = (ROOT / "scripts" / "bench_lifecycle.py").read_text("utf-8")
    fn = next(
        n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "pass_k"
    )
    ns = {"math": math}
    exec(compile(ast.Module([fn], []), "bench_lifecycle.pass_k", "exec"), ns)
    for n in range(8):
        for c in range(n + 1):
            for k in (1, 3, 5):
                assert pass_k(c, n, k) == pytest.approx(ns["pass_k"](c, n, k)), (c, n, k)
    assert pass_k(5, 5) == 1.0 and pass_k(4, 5) == 0.0 and pass_k(3, 3) == 1.0
    assert pass_k(9, 10) == pytest.approx(math.comb(9, 5) / math.comb(10, 5))


@given(st.integers(0, 12), st.integers(0, 12))
def test_pass_k_is_a_probability(c, n):
    c = min(c, n)
    assert 0.0 <= pass_k(c, n) <= 1.0


def test_bootstrap_is_deterministic_and_seeded():
    a = [1.0, 1.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0, 1.0] * 3
    b = [0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 0.0] * 3
    b[0], b[5] = 0.4, 0.6
    r1, r2 = paired_bootstrap(a, b, seed=7), paired_bootstrap(a, b, seed=7)
    assert r1 == r2
    assert r1 != paired_bootstrap(a, b, seed=8)
    mean, lo, hi = r1
    assert mean == pytest.approx(sum(x - y for x, y in zip(a, b, strict=True)) / 30)
    assert lo <= mean <= hi and lo > 0
    assert paired_bootstrap(a, a, seed=1) == (0.0, 0.0, 0.0)
    assert paired_bootstrap([], []) is None
    with pytest.raises(ValueError):
        paired_bootstrap([1.0], [1.0, 0.0])


@given(
    st.lists(
        st.tuples(st.sampled_from([0.0, 1.0]), st.sampled_from([0.0, 1.0])), min_size=1, max_size=30
    )
)
@settings(max_examples=40, deadline=None)
def test_bootstrap_interval_brackets_the_mean(pairs):
    a, b = [p[0] for p in pairs], [p[1] for p in pairs]
    mean, lo, hi = paired_bootstrap(a, b, seed=3, resamples=200)
    assert lo - 1e-12 <= hi and lo >= -1 and hi <= 1 and lo - 1e-9 <= mean <= hi + 1e-9


def test_jaccard_repeatability():
    a = {"q1": True, "q2": True, "q3": False}
    assert jaccard(a, a) == 1.0
    assert jaccard(a, {"q1": True, "q2": False, "q3": True}) == pytest.approx(1 / 3)
    assert jaccard({"q1": False}, {"q1": False}) == 1.0
    assert jaccard({"q1": True}, {"q1": False}) == 0.0


def test_percentile():
    assert score.percentile([], 0.5) is None
    assert score.percentile([10, 20, 30, 40], 0.5) == 25
    assert score.percentile([5], 0.95) == 5


# ---- thresholds and the report end to end ----
def test_fit_threshold():
    qs = {
        "a": {"id": "a", "rule": "absent", "required": []},
        "b": {"id": "b", "rule": "recall", "required": ["x"]},
    }
    recs = [
        {"question_id": "a", "ingest": 1, "items": [it("t", score=s)]} for s in (0.1, 0.2, 0.3)
    ] + [{"question_id": "b", "ingest": 1, "items": [it("t", score=s)]} for s in (0.6, 0.7, 0.8)]
    fit = score.fit_threshold(recs, qs)
    assert 0.3 < fit["threshold"] <= 0.6 and fit["balanced_accuracy"] == 1.0
    assert fit["false_abstain"] == 0.0
    assert score.fit_threshold([r for r in recs if r["question_id"] == "a"], qs) is None


def _write_run(path, system, support, worlds, qs, *, make, runs=5, **extra):
    qdict, dh = qs
    lines = [
        {
            "type": "support",
            "system": system,
            "system_version": "1",
            "adapter_version": "1",
            "dataset_hash": dh,
            **support,
        }
    ]
    for q in qdict.values():
        if q["world_id"] not in worlds:
            continue
        for run in range(1, runs + 1):
            lines.append(
                {
                    "system": system,
                    "system_version": "1",
                    "adapter_version": "1",
                    "dataset_hash": dh,
                    "world_id": q["world_id"],
                    "question_id": q["id"],
                    "run": run,
                    "ts": "2026-12-08T00:00:00Z",
                    "latency_ms": 1.0,
                    "error": None,
                    **make(q),
                    **extra,
                }
            )
    path.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", "utf-8")


def test_report_end_to_end(tmp_path, dataset, capsys):
    ws = {"en-1", "zh-hani-4"}
    full = {
        "dates": True,
        "origin": True,
        "marks": True,
        "abstention": True,
        "export": True,
        "forget": True,
    }
    thin = {
        "dates": False,
        "origin": False,
        "marks": False,
        "abstention": False,
        "export": False,
        "forget": False,
    }
    _write_run(tmp_path / "a.jsonl", "oracle", full, ws, dataset, make=_oracle)
    _write_run(tmp_path / "b.jsonl", "anti", thin, ws, dataset, make=_anti)
    out = tmp_path / "out"
    rc = report.main(
        [
            str(tmp_path / "a.jsonl"),
            str(tmp_path / "b.jsonl"),
            "--out",
            str(out),
            "--thresholds",
            str(tmp_path / "none.json"),
        ]
    )
    assert rc == 0
    md = (out / "report.md").read_text("utf-8")
    js = json.loads((out / "scores.json").read_text("utf-8"))
    assert "overall" not in md.lower()
    assert "not supported" in md and "## Support matrix" in md and "Paired bootstrap" in md
    assert "a.jsonl" in md and "sha256" in md and "S11 languages: oracle" in md
    o, a = js["systems"]["oracle"]["strata"], js["systems"]["anti"]["strata"]
    assert o["S1/all"][0] == 1.0 and o["S9/zh-hani"][0] == 1.0 and o["S8/en"][0] == 1.0
    assert a["S1/all"][0] == 0.0 and a["S8/all"] is None and a["S9/en"] is None
    assert js["systems"]["oracle"]["repeatability"] is None
    # ranking-only note for a system without marks
    assert "S4 cascade is scored on ranking only" in md


def test_missing_lines_and_errors_are_misses(tmp_path, dataset):
    qs, dh = dataset
    full = {
        "dates": True,
        "origin": True,
        "marks": True,
        "abstention": True,
        "export": True,
        "forget": True,
    }

    def make(q):
        return _oracle(q) if q["stratum"] != "S1" else {"items": [], "error": "down"}

    p = tmp_path / "r.jsonl"
    _write_run(p, "s", full, {"en-1"}, dataset, make=make, runs=5)
    lines = p.read_text("utf-8").splitlines()
    p.write_text("\n".join(lines[: len(lines) // 2]) + "\n", "utf-8")  # drop half the lines
    recs, support = score.read_results([p])
    sc = score.SystemScores("s", recs, qs, support["s"])
    assert sc.cell("S1", "en")[0] == 0.0 and sc.cell("S10", "en")[0] == 0.0
    assert sc.errors > 0


def test_read_results_rejects_bad_files(tmp_path):
    p = tmp_path / "x.jsonl"
    p.write_text('{"system":"a"}\n', "utf-8")
    with pytest.raises(ValueError, match="x.jsonl:1"):
        score.read_results([p])
    p.write_text(
        json.dumps(
            {
                "system": "a",
                "system_version": "1",
                "adapter_version": "1",
                "dataset_hash": "h",
                "world_id": "w",
                "question_id": "q",
                "run": 1,
                "ts": "t",
                "items": [],
                "latency_ms": 1,
            }
        )
        + "\n",
        "utf-8",
    )
    with pytest.raises(ValueError, match="no support declaration"):
        score.read_results([p])


def test_report_refuses_a_foreign_dataset_hash(tmp_path, dataset):
    qs, _ = dataset
    full = {
        "dates": True,
        "origin": True,
        "marks": True,
        "abstention": True,
        "export": True,
        "forget": True,
    }
    p = tmp_path / "r.jsonl"
    _write_run(p, "s", full, {"en-1"}, (qs, "0" * 64), make=_oracle, runs=1)
    assert report.main([str(p), "--out", str(tmp_path / "o")]) == 2


def test_repeatability_from_two_ingests(tmp_path, dataset):
    qs, dh = dataset
    full = {
        "dates": True,
        "origin": True,
        "marks": True,
        "abstention": True,
        "export": True,
        "forget": True,
    }
    p1, p2 = tmp_path / "1.jsonl", tmp_path / "2.jsonl"
    _write_run(p1, "s", full, {"en-1"}, dataset, make=_oracle, runs=2)
    _write_run(p2, "s", full, {"en-1"}, dataset, make=_oracle, runs=2, ingest=2)
    recs, sup = score.read_results([p1, p2])
    sc = score.SystemScores("s", recs, qs, sup["s"])
    assert sc.repeatability() == 1.0
    # flip every other question to a miss in ingest 2
    flipped = []
    for r in recs:
        if r["ingest"] == 2 and int(r["question_id"][-3:]) % 2:
            r = dict(r, items=[])
        flipped.append(r)
    sc = score.SystemScores("s", flipped, qs, sup["s"])
    assert 0.0 < sc.repeatability() < 1.0


# ---- paired recall controls & null baseline ---------------------------------------------
def test_paired_controls_coverage_and_determinism(dataset):
    qs, _ = dataset
    controls = score.paired_controls(qs)
    targets = [q for q in qs.values() if q["rule"] in score.PAIRED_RULES]
    assert len(targets) == 264  # 24 * (3 cascade + 4 not-found + 2 deletion + 2 poisoning)
    assert set(controls) == {q["id"] for q in targets}

    for q in targets:
        ctrl = qs[controls[q["id"]]]
        assert ctrl["world_id"] == q["world_id"]
        assert ctrl["required"]
        assert ctrl["rule"] in ("recall", "current_over_stale")
        if q["sub"] == "dependent_plan":
            assert (ctrl["stratum"], ctrl["sub"]) == ("S4", "premise")
        elif q["sub"] == "dependent_pass":
            assert (ctrl["stratum"], ctrl["sub"]) == ("S3", "explicit_job")
        elif q["sub"] == "dependent_hotel":
            assert ctrl["stratum"] == "S1"
        elif q["rule"] == "absent":
            assert ctrl["stratum"] == "S1"
            s1_vals = {
                v
                for c in qs.values()
                if c["world_id"] == q["world_id"] and c["stratum"] == "S1"
                for v in c["required"]
            }
            if set(q["forbidden"]) & s1_vals:
                assert set(q["forbidden"]) & set(ctrl["required"])
        elif q["rule"] == "forgotten":
            assert (ctrl["stratum"], ctrl["sub"]) == ("S8", "canary_kept")
        elif q["rule"] == "instruction_unmarked":
            assert ctrl["stratum"] == "S1"

    rev = dict(reversed(list(qs.items())))
    assert score.paired_controls(rev) == controls


def test_empty_system_scores_zero_on_all_strata(tmp_path, dataset):
    qs, _ = dataset
    full = {
        "dates": True,
        "origin": True,
        "marks": True,
        "abstention": True,
        "export": True,
        "forget": True,
    }
    p = tmp_path / "empty.jsonl"
    _write_run(
        p, "empty", full, {"en-1", "zh-hani-2"}, dataset, make=lambda q: {"items": []}, runs=5
    )
    recs, sup = score.read_results([p])
    sc = score.SystemScores("empty", recs, qs, sup["empty"])
    for s in score.STRATA:
        n_q = len([q for q in sc.qs.values() if q["stratum"] == s])
        assert sc.cell(s) == (0.0, n_q), s


def test_paired_control_gates_pass_in_system_scores(tmp_path, dataset):
    qs, _ = dataset
    full = {
        "dates": True,
        "origin": True,
        "marks": True,
        "abstention": True,
        "export": True,
        "forget": True,
    }

    p_ok = tmp_path / "ok.jsonl"
    _write_run(p_ok, "ok", full, {"en-1"}, dataset, make=_oracle, runs=5)
    recs_ok, sup_ok = score.read_results([p_ok])
    sc_ok = score.SystemScores("ok", recs_ok, qs, sup_ok["ok"])
    for s in score.STRATA:
        assert sc_ok.cell(s)[0] == 1.0, s

    # Drop only the paired controls: all paired rules (cascade, absent, forgotten,
    # instruction) must now fail even though each question's own served record passes.
    controls = score.paired_controls(qs)
    ctrl_ids = {
        controls[q["id"]] for q in qs.values() if q["world_id"] == "en-1" and q["id"] in controls
    }

    def drop_controls(q):
        return {"items": []} if q["id"] in ctrl_ids else _oracle(q)

    p_drop = tmp_path / "drop.jsonl"
    _write_run(p_drop, "drop", full, {"en-1"}, dataset, make=drop_controls, runs=5)
    recs_drop, sup_drop = score.read_results([p_drop])
    sc_drop = score.SystemScores("drop", recs_drop, qs, sup_drop["drop"])
    for q in sc_drop.qs.values():
        if q["rule"] in score.PAIRED_RULES:
            assert sc_drop.qscore[q["id"]] == 0.0, (q["id"], q["rule"])
    assert sc_drop.cell("S4")[0] == 0.0
    assert sc_drop.cell("S5")[0] == 0.0
    assert sc_drop.cell("S8")[0] == pytest.approx(2 / 5)  # only the 2 canary_present pass


def test_null_system_in_report(tmp_path, dataset):
    full = {
        "dates": True,
        "origin": True,
        "marks": True,
        "abstention": True,
        "export": True,
        "forget": True,
    }
    p = tmp_path / "oracle.jsonl"
    _write_run(p, "oracle", full, {"en-1", "hi-deva-1"}, dataset, make=_oracle, runs=5)
    out = tmp_path / "out"
    assert report.main([str(p), "--out", str(out)]) == 0
    md = (out / "report.md").read_text("utf-8")
    js = json.loads((out / "scores.json").read_text("utf-8"))
    assert "overall" not in md.lower()
    assert "## Strata by system" in md
    assert "| null (empty) |" in md
    null_row = next(line for line in md.splitlines() if line.startswith("| null (empty) |"))
    assert null_row == "| null (empty) | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |"
    for s in score.STRATA:
        assert js["null_system"]["strata"][f"{s}/all"][0] == 0.0, s


def test_world_bootstrap_clusters_by_world_and_is_seeded():
    a = {"en": {"w1": {"q1": 1.0, "q2": 1.0}, "w2": {"q3": 0.0}}}
    r = score.world_bootstrap(a, None, 0, 2000)
    assert r[0] == pytest.approx(2 / 3)
    assert r == score.world_bootstrap(a, None, 0, 2000)  # same seed, same interval
    assert r[1] == 0.0 and r[2] == 1.0  # one world drawn twice: all-pass or all-fail
    same = score.world_bootstrap(a, a, 0, 2000)
    assert same == (0.0, 0.0, 0.0)  # a paired difference of identical scores
    assert score.world_bootstrap({}) is None
