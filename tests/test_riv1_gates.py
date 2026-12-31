"""scripts/riv1_gates.py: the E-RIV-1 gate checker, on small fake outputs of scripts/riv1_run.sh.

Gate order from run_gates: rerun, S8, prime, rank, compare, abstention, docs."""

import importlib.util
import json
import shutil
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "riv1_gates.py"
RERUN, S8, PRIME, RANK, COMPARE, ABSTAIN, DOCS = range(7)
MODELS = ("bm25", "bge-small", "gemma2")


def _mod():
    spec = importlib.util.spec_from_file_location("riv1_gates", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses look the module up by name
    spec.loader.exec_module(mod)
    return mod


def _fake_ranks(root: Path) -> Path:
    """Two-line committed dumps for bm25 and fake (the tests' own, not the repo's)."""
    root.mkdir(parents=True, exist_ok=True)
    for model in ("bm25", "fake"):
        line = {"mode": "weighted", "model": model, "question": "q1", "ids": ["a", "b"]}
        other = {"mode": "weighted", "model": model, "question": "q2", "ids": ["c"]}
        (root / f"{model}.jsonl").write_text(json.dumps(line) + "\n" + json.dumps(other) + "\n")
    return root


def _write_run(out: Path, ranks: Path, **knob) -> None:
    """A clean fake run; a knob breaks one gate: p95_ms, lower, fa_ub, s8_rc, skip, rank_bad."""
    out.mkdir(parents=True, exist_ok=True)
    rc = {"erv0-s8-keepfold": knob.get("s8_rc", 0)}
    steps = [f"erv0-{s}-{k}" for s in ("dev", "heldout") for k in MODELS]
    steps += ["erv0-verify", "erv0-report-dev", "erv0-report-heldout", "erv0-s8-keepfold"]
    steps += ["prime-build", "prime-r1", "prime-r2", "prime-r3", "search-bm25-dump"]
    steps += ["search-fake-dump", "compare-all", "abstain-collect", "abstain-fit", "abstain-locomo"]
    steps = [s for s in steps if s != knob.get("skip")]
    (out / "steps.tsv").write_text(
        "".join(f"{s}\t{rc.get(s, 0)}\t10:00:00\t10:00:01\n" for s in steps), "utf-8"
    )
    for s in ("dev", "heldout"):
        for k in MODELS:
            (out / f"erv0-{s}-{k}.jsonl").write_text('{"world": "w"}\n', "utf-8")
    for r in (1, 2, 3):
        ms = [knob.get("p95_ms", 100.0)] * 50
        (out / f"prime-r{r}.json").write_text(json.dumps({"ms": ms, "ctx_sha": "x"}), "utf-8")
    for model in ("bm25", "fake"):
        shutil.copy(ranks / f"{model}.jsonl", out / f"rank-{model}.jsonl")
    if knob.get("rank_bad"):
        bad = {"mode": "weighted", "model": "bm25", "question": "q1", "ids": ["b", "a"]}
        (out / "rank-bm25.jsonl").write_text(json.dumps(bad) + "\n", "utf-8")
    lower = knob.get("lower", 0.0)
    (out / "compare-all.log").write_text(
        "nDCG@10, all questions\n\nmodel surface old new delta interval\n"
        f"bm25 search weighted+off 0.500 0.510 +0.010 [{lower:+.3f}, +0.020] 1/0/0 2\n",
        "utf-8",
    )
    fa_ub = knob.get("fa_ub", 0.4)
    (out / "abstain-locomo.log").write_text(
        "bm25 total tier 0 (logistic): abs absent 1.000 [1.00, 1.00], "
        f"flagged 1.000 [1.00, 1.00], false-absent 0.10 [0.00, {fa_ub:.2f}], "
        "delta R_any@10 -0.001 [-0.002, 0.000] (n_abs 30, n 100)\n",
        "utf-8",
    )


def _docs(root: Path, marked: bool = True) -> list[Path]:
    root.mkdir(parents=True, exist_ok=True)
    paths = [root / "rivals.md", root / "search.md"]
    for p in paths:
        p.write_text("## E-RIV-1 shipped configs\n" if marked else "# none\n", "utf-8")
    return paths


def _gates(tmp_path: Path, note: Path | None = None, docs_marked: bool = True, **knob):
    mod = _mod()
    ranks = _fake_ranks(tmp_path / "ranks")
    out = tmp_path / "out"
    _write_run(out, ranks, **knob)
    return mod.run_gates(
        out, ranks=ranks, rank_note=note, docs=_docs(tmp_path / "docs", docs_marked)
    )


def test_a_clean_run_passes_every_gate(tmp_path):
    gates = _gates(tmp_path)
    assert all(g.ok for g in gates), [g.detail for g in gates if not g.ok]


def test_a_slow_prime_fails_only_the_prime_gate(tmp_path):
    gates = _gates(tmp_path, p95_ms=250.0)
    assert [g.ok for g in gates] == [True, True, False, True, True, True, True]
    assert "p95 250.0 ms" in gates[PRIME].detail


def test_p95_uses_the_bench_elat_index():
    mod = _mod()
    assert mod.p95([10.0] * 49 + [500.0]) == 10.0
    assert mod.p95([10.0] * 45 + [500.0] * 5) == 500.0


def test_a_missing_timing_round_fails_the_prime_gate(tmp_path):
    gates = _gates(tmp_path, skip="prime-r2")
    assert not gates[PRIME].ok and "missing" in gates[PRIME].detail


def test_a_rank_change_fails_unless_a_note_documents_it(tmp_path):
    assert not _gates(tmp_path / "a", rank_bad=True)[RANK].ok
    note = tmp_path / "note.md"
    note.write_text("the tie rule changed on purpose\n", "utf-8")
    gate = _gates(tmp_path / "b", note=note, rank_bad=True)[RANK]
    assert gate.ok and "documented in note.md" in gate.detail


def test_the_lower_bound_floor_is_minus_half_a_point(tmp_path):
    assert _gates(tmp_path / "a", lower=-0.004)[COMPARE].ok
    assert not _gates(tmp_path / "b", lower=-0.010)[COMPARE].ok


def test_the_false_absent_upper_bound_is_one_point(tmp_path):
    assert _gates(tmp_path / "a", fa_ub=0.9)[ABSTAIN].ok
    assert not _gates(tmp_path / "b", fa_ub=1.2)[ABSTAIN].ok


def test_s8_failure_does_not_touch_the_other_gates(tmp_path):
    gates = _gates(tmp_path, s8_rc=1)
    assert not gates[S8].ok
    assert all(g.ok for i, g in enumerate(gates) if i != S8)


def test_docs_must_name_the_rows(tmp_path):
    assert not _gates(tmp_path, docs_marked=False)[DOCS].ok


def test_compare_rows_reads_both_markers():
    mod = _mod()
    text = (
        "bm25 search 0.500 0.510 +0.010* [+0.001, +0.020] 3/0/1 5\n"
        "gemma2 prime 0.400 0.398 -0.002 [-0.006, +0.001] 1/2/2 5\n"
        "went down, bm25 search:\n"
    )
    assert mod.compare_rows(text) == [
        ("bm25", "search", 0.010, 0.001),
        ("gemma2", "prime", -0.002, -0.006),
    ]
