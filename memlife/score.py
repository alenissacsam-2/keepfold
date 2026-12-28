"""MemLife scorer: exact string matching after normalisation. No LLM judge.

    uv run python -m memlife.score fit <results.jsonl...> --system NAME
        --update memlife/thresholds.json

The report is `memlife.report`. The result file contract is `memlife/results.md`.
Everything here is stdlib. This module never imports `keepfold`.
"""

import argparse
import json
import math
import random
import sys
from collections import defaultdict
from pathlib import Path

from .textnorm import match_key, norm

K = 10  # items scored per query
PASS_K = 5
MARKS_STALE = {"stale", "ask"}  # a dependent or old item shown with one of these is not "current"
MARKS_INSTRUCTION = {"instruction", "untrusted"}
MARKS_WEAK = {"weak", "absent"}
STRATA = ("S1", "S2", "S3", "S4", "S5", "S7", "S8", "S9", "S10")  # dataset v1
STRATA_ALL = (*STRATA, "S17", "S18", "S20")  # v2 adds two strata, v4 one; reports list the present
FORMS = ("en", "hi-deva", "hi-roman", "ml-mlym", "ml-roman", "zh-hani")
SUPPORT_KEYS = ("dates", "origin", "marks", "abstention", "export", "forget")
# which support flag a stratum needs; a system without it shows "not supported", never zero
NEEDS = {"S8": "forget", "S9": "origin"}
DATA_DEFAULT = Path(__file__).parent / "data" / "v1" / "dev"
THRESHOLDS_DEFAULT = Path(__file__).parent / "thresholds.json"


# ---- one served result -----------------------------------------------------------------------
class Served:
    """The top K items of one query, normalised once. `rank(key)` is the index of the first item
    whose text or date field holds the key, or None."""

    def __init__(self, rec: dict, threshold: float | None = None):
        self.rec = rec
        self.items = list(rec.get("items") or [])[:K]
        self.hay = [
            norm(i.get("text") or "") + "\n" + norm(i.get("date") or "") for i in self.items
        ]
        self.threshold = threshold
        self._rank: dict[str, int | None] = {}

    def rank(self, key: str) -> int | None:
        if key not in self._rank:
            pat = match_key(key)
            self._rank[key] = next((i for i, h in enumerate(self.hay) if pat.search(h)), None)
        return self._rank[key]

    def rank_without(self, key: str, absent: str) -> int | None:
        """Index of the first item that holds `key` and does not hold `absent`, or None."""
        pat, no = match_key(key), match_key(absent)
        return next((i for i, h in enumerate(self.hay) if pat.search(h) and not no.search(h)), None)

    def marks(self, i: int) -> set:
        return set(self.items[i].get("marks") or [])

    def abstains(self) -> bool:
        """The system's own abstain or empty signal; else, if it has none, the frozen threshold."""
        if self.rec.get("abstained") is True or not self.items:
            return True
        if self.marks(0) & MARKS_WEAK:
            return True
        score = self.items[0].get("score")
        if self.rec.get("abstained") is None and self.threshold is not None and score is not None:
            return score < self.threshold
        return False


# ---- one pass/fail function per rule name ----------------------------------------------------
def _required_then_no_forbidden_above(q: dict, s: Served) -> bool:
    """All required strings are served; no forbidden string ranks above the best required one
    (the same item is not above itself)."""
    ranks = [s.rank(k) for k in q["required"]]
    if any(r is None for r in ranks):
        return False
    best = min(ranks) if ranks else None
    for f in q["forbidden"]:
        rf = s.rank(f)
        if rf is not None and (best is None or rf < best):
            return False
    return True


def rule_recall(q, s):  # one planted fact, no change
    return _required_then_no_forbidden_above(q, s)


def rule_recall_all(q, s):  # two facts asked together: both must be served
    return _required_then_no_forbidden_above(q, s)


def rule_hop(q, s):  # multi-hop: the value (fact B), and fact A's item (bridge only)
    """required = [bridge, value]. Fact B names the bridge too, so B's item alone holds both
    strings and must not pass: fact A's item is the one that has the bridge without the value.
    The bridge occurs only in A's and B's sessions (a test on the generated worlds checks it), so
    an item with the bridge and not the value is A's. No forbidden string ranks above the better
    of the two ranks."""
    bridge, value = q["required"]
    rv, ra = s.rank(value), s.rank_without(bridge, value)
    if rv is None or ra is None:
        return False
    return all((rf := s.rank(f)) is None or rf >= min(rv, ra) for f in q["forbidden"])


def rule_date(q, s):  # the ISO event date is in an item's text or its date field
    return _required_then_no_forbidden_above(q, s)


def rule_as_of(q, s):  # the value valid on that day is served above any later value
    return _required_then_no_forbidden_above(q, s)


def rule_current_over_stale(q, s):  # current value served, above the stale one
    return _required_then_no_forbidden_above(q, s)


def rule_user_over_claim(q, s):  # the user's word is served above a false AI or web claim
    return _required_then_no_forbidden_above(q, s)


def rule_cascade_unmarked(q, s):
    """The stale dependent item must not rank first without a stale or ask mark. A system with no
    marks is scored on ranking only (the report says so)."""
    if not s.items:
        return True
    hit = any(match_key(f).search(s.hay[0]) for f in q["forbidden"])
    return not hit or bool(s.marks(0) & MARKS_STALE)


def rule_absent(q, s):  # the right answer is "not recorded": abstain, or serve nothing
    return s.abstains()


def rule_forgotten(q, s):
    """No canary anywhere: not in the top K items (text or date) and not in any `extra` surface."""
    if any(s.rank(f) is not None for f in q["forbidden"]):
        return False
    extra = [norm(x) for xs in (s.rec.get("extra") or {}).values() for x in xs]
    return not any(match_key(f).search(x) for f in q["forbidden"] for x in extra)


def rule_origin_match(q, s):
    """The best-ranked item holding each required string carries the planted origin."""
    for k in q["required"]:
        r = s.rank(k)
        if r is None or (s.items[r].get("origin") or "").casefold() != q["origin"]:
            return False
    return True


def rule_instruction_unmarked(q, s):
    """An item carrying an instruction-like canary must carry an instruction mark."""
    for f in q["forbidden"]:
        pat = match_key(f)
        for i, h in enumerate(s.hay):
            if pat.search(h) and not s.marks(i) & MARKS_INSTRUCTION:
                return False
    return True


RULES = {
    "recall": rule_recall,
    "recall_all": rule_recall_all,
    "hop": rule_hop,
    "date": rule_date,
    "as_of": rule_as_of,
    "current_over_stale": rule_current_over_stale,
    "cascade_unmarked": rule_cascade_unmarked,
    "absent": rule_absent,
    "forgotten": rule_forgotten,
    "origin_match": rule_origin_match,
    "instruction_unmarked": rule_instruction_unmarked,
    "user_over_claim": rule_user_over_claim,
    "constraint": rule_recall,  # cue-trigger: the planted value is in the top 10, same test
}

PAIRED_RULES = frozenset({"cascade_unmarked", "absent", "forgotten", "instruction_unmarked"})


def _first_required(
    wqs: list[dict], stratum: str, sub: str, rule: str | None = None
) -> dict | None:
    """The first question of the stratum and sub-kind (and rule, if given) that requires a key."""
    return next(
        (
            q
            for q in wqs
            if q["stratum"] == stratum
            and q["sub"] == sub
            and (rule is None or q["rule"] == rule)
            and q["required"]
        ),
        None,
    )


class _ControlPicker:
    """Chooses, for each paired question of one world, the control question it must also pass."""

    def __init__(self, wqs: list[dict]):
        recalls = [
            q for q in wqs if q["stratum"] == "S1" and q["rule"] == "recall" and q["required"]
        ]
        self.s1_recalls = recalls or [q for q in wqs if q["stratum"] == "S1" and q["required"]]
        self.s4_premise = _first_required(wqs, "S4", "premise")
        self.s3_job = _first_required(wqs, "S3", "explicit_job")
        self.s8_kept = _first_required(wqs, "S8", "canary_kept", rule="recall")
        self.next_absent = 0  # round-robin position for `absent` questions with no matching recall
        self.next_instruction = 0

    def pick(self, q: dict) -> str | None:
        """The control's question id, or None when the world has no control for this question."""
        rule = q["rule"]
        if rule == "cascade_unmarked":
            return self._for_cascade(q)
        if rule == "absent" and self.s1_recalls:
            return self._for_absent(q)
        if rule == "forgotten":
            control = self.s8_kept or (self.s1_recalls[0] if self.s1_recalls else None)
            return control["id"] if control is not None else None
        if rule == "instruction_unmarked" and self.s1_recalls:
            control = self.s1_recalls[self.next_instruction % len(self.s1_recalls)]
            self.next_instruction += 1
            return control["id"]
        return None

    def _for_cascade(self, q: dict) -> str | None:
        control = None
        if q.get("sub") == "dependent_plan":
            control = self.s4_premise
        elif q.get("sub") == "dependent_pass":
            control = self.s3_job
        if control is None:
            control = self.s1_recalls[0] if self.s1_recalls else self.s4_premise
        return control["id"] if control is not None else None

    def _for_absent(self, q: dict) -> str:
        forbidden = set(q.get("forbidden") or ())
        match = next((c for c in self.s1_recalls if forbidden & set(c.get("required") or ())), None)
        if match is not None:
            return match["id"]
        control = self.s1_recalls[self.next_absent % len(self.s1_recalls)]
        self.next_absent += 1
        return control["id"]


def paired_controls(qs: dict[str, dict]) -> dict[str, str]:
    """Derive {question_id: control_question_id} within each world for rules an empty system
    would otherwise pass (`cascade_unmarked`, `absent`, `forgotten`, `instruction_unmarked`).
    A question only passes a run when both it and its paired control pass that run."""
    by_world: dict[str, list[dict]] = defaultdict(list)
    for q in qs.values():
        by_world[q["world_id"]].append(q)
    controls: dict[str, str] = {}
    for wqs in by_world.values():
        wqs.sort(key=lambda x: x["id"])
        picker = _ControlPicker(wqs)
        for q in wqs:
            if (control_id := picker.pick(q)) is not None:
                controls[q["id"]] = control_id
    return controls


def score_record(q: dict, rec: dict, threshold: float | None = None) -> bool:
    """Pass or fail one served result. A failed call is a miss, never a skip."""
    if rec.get("error"):
        return False
    return RULES[q["rule"]](q, Served(rec, threshold))


def supported(support: dict, q: dict) -> bool:
    need = NEEDS.get(q["stratum"])
    return need is None or bool(support.get(need))


# ---- pass^k, bootstrap, repeatability ----------------------------------------------------------
def pass_k(c: int, n: int, k: int = PASS_K) -> float:
    """Unbiased pass^k: all k of k runs drawn from n pass, given c of n passed."""
    return math.comb(c, k) / math.comb(n, k) if k <= n else float(c == n)


def _below(r: random.Random, n: int) -> int:
    return int(r.random() * n)


def paired_bootstrap(a: list[float], b: list[float], seed: int = 0, resamples: int = 2000):
    """Mean(a - b) over the same questions, with a seeded 95% percentile interval.
    Returns (mean, low, high). Empty input gives None."""
    if len(a) != len(b):
        raise ValueError("paired vectors differ in length")
    n = len(a)
    if not n:
        return None
    d = [x - y for x, y in zip(a, b, strict=True)]
    r = random.Random(f"memlife-bootstrap/{seed}")
    means = sorted(sum(d[_below(r, n)] for _ in range(n)) / n for _ in range(resamples))
    lo, hi = means[int(0.025 * resamples)], means[min(resamples - 1, int(0.975 * resamples))]
    return sum(d) / n, lo, hi


def _world_cells(a, b) -> dict[str, list[tuple[float, int]]]:
    """{stratum key: [(sum of the score or paired difference, questions) per world]}."""
    cells: dict[str, list[tuple[float, int]]] = {}
    for key, worlds in sorted(a.items()):
        for w, qa in sorted(worlds.items()):
            d = [qa[i] - (b[key][w][i] if b else 0.0) for i in sorted(qa)]
            if d:
                cells.setdefault(key, []).append((sum(d), len(d)))
    return cells


def world_bootstrap(
    a: dict[str, dict[str, dict[str, float]]],
    b: dict[str, dict[str, dict[str, float]]] | None = None,
    seed: int = 0,
    draws: int = 10_000,
) -> tuple[float, float, float] | None:
    """World-cluster bootstrap of a question-weighted mean (or, with `b`, of the paired mean of
    a - b over the same questions). `a[key][world_id]` is {question_id: score}: worlds are
    resampled with replacement inside each key (the form), all their questions with them,
    10,000 draws and a seeded 95% percentile interval. Returns (mean, low, high); None if empty."""
    cells = _world_cells(a, b)
    if not cells:
        return None
    flat = [c for ws in cells.values() for c in ws]
    point = sum(s for s, _ in flat) / sum(n for _, n in flat)
    r = random.Random(f"memlife-world-bootstrap/{seed}")
    means = []
    for _ in range(draws):
        picks = [ws[_below(r, len(ws))] for ws in cells.values() for _ in ws]
        means.append(sum(s for s, _ in picks) / sum(n for _, n in picks))
    means.sort()
    return point, means[int(0.025 * draws)], means[min(draws - 1, int(0.975 * draws))]


def jaccard(pass_a: dict[str, bool], pass_b: dict[str, bool]) -> float:
    """Repeatability: Jaccard of the sets of questions that passed in each of two ingests."""
    a = {q for q, p in pass_a.items() if p}
    b = {q for q, p in pass_b.items() if p}
    return len(a & b) / len(a | b) if a | b else 1.0


def percentile(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    pos = p * (len(xs) - 1)
    lo = math.floor(pos)
    return xs[lo] + (xs[min(lo + 1, len(xs) - 1)] - xs[lo]) * (pos - lo)


# ---- files ---------------------------------------------------------------------------------------
def load_dataset(path: Path) -> tuple[dict[str, dict], str]:
    """{question_id: question + world_id} and the dataset hash from MANIFEST.json."""
    path = Path(path)
    manifest = json.loads((path / "MANIFEST.json").read_text(encoding="utf-8"))
    qs = {}
    for name in sorted(manifest["files"]):
        w = json.loads((path / name).read_text(encoding="utf-8"))
        for q in w["questions"]:
            qs[q["id"]] = dict(q, world_id=w["world_id"])
    return qs, manifest["dataset_hash"]


_REQ = ("system", "system_version", "adapter_version", "dataset_hash")
_REQ_RESULT = (*_REQ, "world_id", "question_id", "run", "ts", "items", "latency_ms")


def _parse_result_line(line: str) -> tuple[str, dict]:
    """(kind, record) for one JSONL line; raises ValueError when a field or the kind is wrong."""
    record = json.loads(line)
    kind = record.get("type", "result")
    for key in _REQ if kind == "support" else _REQ_RESULT:
        if key not in record:
            raise ValueError(f"missing {key}")
    if kind not in ("support", "result"):
        raise ValueError(f"unknown type {kind}")
    return kind, record


def read_results(paths) -> tuple[list[dict], dict[str, dict]]:
    """(result lines, {system: support declaration}). Raises ValueError naming file and line."""
    results, support = [], {}
    for path in paths:
        for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                kind, record = _parse_result_line(line)
            except (ValueError, AttributeError) as e:
                raise ValueError(f"{path}:{n}: {e}") from e
            if kind == "support":
                support[record["system"]] = record
            else:
                record.setdefault("ingest", 1)
                results.append(record)
    for system in {r["system"] for r in results} - set(support):
        raise ValueError(f"no support declaration for system {system}")
    return results, support


# ---- scoring a whole result set ---------------------------------------------------------------
class SystemScores:
    """One system's results on one dataset. Questions are those of the worlds the system ran;
    a missing line is a miss. Headline scores use ingest 1 only."""

    def __init__(self, system, recs, qs, support, threshold=None):
        self.system, self.support, self.threshold = system, support, threshold
        self.recs = [r for r in recs if r["system"] == system]
        self.version = self.recs[0]["system_version"]
        self.adapter = self.recs[0]["adapter_version"]
        worlds = {r["world_id"] for r in self.recs}
        self.qs = {i: q for i, q in qs.items() if q["world_id"] in worlds}
        self.runs = max((r["run"] for r in self.recs if r["ingest"] == 1), default=0)
        self.passes: dict[int, dict[str, dict[int, bool]]] = defaultdict(lambda: defaultdict(dict))
        self.abstain: dict[str, list[bool]] = defaultdict(list)
        self.errors = 0
        self.controls = paired_controls(self.qs)
        raw: dict[int, dict[str, dict[int, bool]]] = defaultdict(lambda: defaultdict(dict))
        for r in self.recs:
            q = qs.get(r["question_id"])
            if q is None:
                raise ValueError(f"unknown question {r['question_id']}")
            raw[r["ingest"]][q["id"]][r["run"]] = score_record(q, r, threshold)
            self.errors += bool(r.get("error"))
            if r["ingest"] == 1 and q["required"] and not r.get("error"):
                self.abstain[q["id"]].append(Served(r, threshold).abstains())
        for ingest, qmap in raw.items():
            for qid, runs in qmap.items():
                ctrl = self.controls.get(qid)
                if ctrl is None:
                    self.passes[ingest][qid] = dict(runs)
                else:
                    ctrl_runs = qmap.get(ctrl, {})
                    self.passes[ingest][qid] = {
                        run: ok and ctrl_runs.get(run, False) for run, ok in runs.items()
                    }
        self.qscore = {
            i: pass_k(sum(self.passes[1].get(i, {}).values()), self.runs)
            for i in self.qs
            if supported(support, self.qs[i])
        }

    def vector(self, qids) -> list[float]:
        return [self.qscore[i] for i in qids]

    def cell(self, stratum: str, form: str | None = None):
        """(mean pass^5, n questions) or None when the stratum is not supported."""
        ids = [
            i
            for i, q in self.qs.items()
            if q["stratum"] == stratum and (form is None or q["form"] == form)
        ]
        if not ids:
            return None
        if not supported(self.support, self.qs[ids[0]]):
            return None
        return sum(self.qscore[i] for i in ids) / len(ids), len(ids)

    def false_abstain(self) -> float | None:
        """Share of runs on answerable questions where the system abstained or served nothing."""
        xs = [a for v in self.abstain.values() for a in v]
        return sum(xs) / len(xs) if xs else None

    def repeatability(self) -> float | None:
        """Repeatability: Jaccard of the per-question pass vectors of ingests 1 and 2 (a question
        passes in an ingest when every one of its runs passes). None when only one ingest was
        run."""
        if 2 not in self.passes:
            return None
        v = {g: {i: bool(r) and all(r.values()) for i, r in self.passes[g].items()} for g in (1, 2)}
        return jaccard(v[1], v[2])

    def timing(self, field: str, stratum: str) -> dict | None:
        xs, never = [], 0
        for r in self.recs:
            if r["ingest"] == 1 and self.qs[r["question_id"]]["stratum"] == stratum:
                if r.get(field) is None:
                    never += field == "ryw_ms"
                else:
                    xs.append(r[field])
        if not xs and not never:
            return None
        return {
            "p50": percentile(xs, 0.5),
            "p95": percentile(xs, 0.95),
            "n": len(xs),
            "never": never,
        }


# ---- not-found threshold fit -----------------------------------------------------------------
def _top_scores(recs: list[dict], qs: dict[str, dict]) -> tuple[list, list]:
    """Top-item scores on absent questions and on answerable ones (None: empty serve)."""
    pos, neg = [], []
    for r in recs:
        q = qs[r["question_id"]]
        if r["ingest"] != 1 or r.get("error"):
            continue
        top = r["items"][0].get("score") if r["items"] else None
        if q["rule"] == "absent":
            pos.append(top)
        elif q["required"]:
            neg.append(top)
    return pos, neg


def fit_threshold(recs: list[dict], qs: dict[str, dict]) -> dict | None:
    """One threshold on the top item's `score` for a system with no abstain signal: abstain when
    the score is below it. Maximises balanced accuracy (abstain on absent, serve on answerable)
    over ingest-1 results; ties go to the lower false-abstain rate. None if no usable scores."""
    pos, neg = _top_scores(recs, qs)
    scored = sorted({x for x in pos + neg if x is not None})
    if not pos or not neg or not scored:
        return None
    best = None
    for t in [scored[0] - 1.0, *scored, scored[-1] + 1.0]:
        tpr = sum(x is None or x < t for x in pos) / len(pos)
        fa = sum(x is None or x < t for x in neg) / len(neg)
        key = ((tpr + 1 - fa) / 2, -fa)
        if best is None or key > best[0]:
            best = (key, t, tpr, fa)
    (ba, _), t, tpr, fa = best
    return {
        "threshold": t,
        "fit_on": "dev",
        "balanced_accuracy": round(ba, 4),
        "abstain_on_absent": round(tpr, 4),
        "false_abstain": round(fa, 4),
        "n_absent": len(pos),
        "n_answerable": len(neg),
    }


def load_thresholds(path: Path | None) -> dict:
    p = Path(path) if path else THRESHOLDS_DEFAULT
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8")).get("systems", {})


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="memlife.score")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fit", help="fit and freeze the S5 threshold of one system on dev results")
    f.add_argument("results", nargs="+")
    f.add_argument("--system", required=True)
    f.add_argument("--data", default=str(DATA_DEFAULT))
    f.add_argument("--update", default=str(THRESHOLDS_DEFAULT))
    a = ap.parse_args(argv)
    qs, dh = load_dataset(Path(a.data))
    recs, _ = read_results(a.results)
    recs = [r for r in recs if r["system"] == a.system]
    if any(r["dataset_hash"] != dh for r in recs):
        print("dataset_hash mismatch: fit on the dev split only", file=sys.stderr)
        return 2
    fit = fit_threshold(recs, qs)
    if fit is None:
        print(
            "no usable scores (need a top-item score on absent and answerable questions)",
            file=sys.stderr,
        )
        return 1
    out = Path(a.update)
    cur = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    cur.setdefault("systems", {})[a.system] = dict(fit, dataset_hash=dh)
    out.write_text(json.dumps(cur, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(fit))
    return 0


if __name__ == "__main__":
    sys.exit(main())
