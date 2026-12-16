"""S12: the keyword cover of `semantic._rank`, count share against IDF share (11 Dec 2026).

Under the cosine floor `_rank` admits a keyword hit only when the page matches at least
MIN_KW_COVER of the query's terms, counted equally. A long question's common words ("days",
"passed", "bought") are in no answer page, so the rare words that do match cannot reach the
floor. Variants, all by monkeypatching in this script (production is not touched by a run):

- A      today: count share >= 0.5
- Bxx    IDF cover: the share of the query's IDF weight the page matches >= xx/100, idf = log((n+1)
         / (1+df)) over the terms `_cover` counts (weak_word's shape), the phonetic arm alike
- C      backfill: when the hybrid has no hit at all, the BM25 ranking (recall without the
         embedder) fills the list
- Dxx    Bxx and C

Pre-registered method (written before any number was read; the lead's brief S12-COVER-11DEC):

1. Each haystack is built once; every variant runs on it (they differ only in `_rank`'s admission,
   so the index and the embeddings are shared). Datasets: LongMemEval-S (470 answerable, 30
   `_abs`, and the 40 probes of bench_abstain on its 60 seeded haystacks = 2,400 rows) and LoCoMo
   (all categories; category 5 only in the empty rate). Model bge-small, no cross-encoder, no LLM.
2. Split by sha256(question id): even last hex digit = dev, odd = held-out (a probe by its
   haystack's question id). t for B and D is picked on dev only: the best answerable R@10, ties
   by R@1, then by the higher t. Every reported number is held-out, with 95% bootstrap CIs (1,000
   resamples over questions; probes over their haystacks; seed 0), and the paired difference to
   A for R@10.
3. Metrics: answerable R@1, R@5, R@10 (any gold session in the top k) and the zero-hit rate;
   the empty rate of the unanswerable questions and of the probes (off, pers); LoCoMo R@10 (the
   share of a question's evidence sessions in the top 10, categories 1-4).
4. Accept rule (fixed by the lead): the best held-out R@10 among the variants that keep the probe
   empty rate within 5 points of A (off and pers each) and the unanswerable empty count within 3
   of 30 of A (on all 30: a bound "of 30" has no held-out half), and then the product benches
   (bench_search, memlife) not lower than A beyond noise. None passing: no production change.

    uv run python scripts/bench_cover.py run --lme <longmemeval_s_cleaned.json>
        --locomo <locomo10.json> [--out DIR] [--models-dir DIR] [--limit N] [--shard K/N]
    uv run python scripts/bench_cover.py report [--out DIR] [--md FILE]

Models load only from the read-only cache of `keepfold model download` (as bench_abstain);
nothing is fetched or written there, and HOME is a temp folder during a run.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import shutil
import sys
import tempfile
import time
from datetime import timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench_abstain as ab
import bench_locomo as loc
import bench_longmemeval as lme
import bench_search as bs

from keepfold import semantic
from keepfold.catalog import Catalog
from keepfold.events import local_day
from keepfold.index import Index
from keepfold.vault import Vault

OUT = lme.ROOT / ".bench" / "cover"
LIMIT = 10
TS = (0.4, 0.5, 0.6)
VARIANTS = ["A", *(f"B{int(t * 100)}" for t in TS), "C", *(f"D{int(t * 100)}" for t in TS)]
BOOT, SEED = 1000, 0


# --- the variants -----------------------------------------------------------------------------


def term_hits(index: Index, query: str, phon: bool) -> list[set[str]]:
    """The pages each term of `_cover` matches (the same terms, the same arms)."""
    if phon:
        return [
            ({i for i, _ in index.phon_match(p)} if p else set())
            | (set(index.phw_match(w)) if w else set())
            for p, w in semantic._phon_terms(index, query)
        ]
    return [set(index.fts_ids(t)) if t else set() for t in semantic._terms(query)]


def count_cover(index: Index, query: str, phon: bool = False) -> dict[str, float]:
    """`semantic._cover` as it is at the base commit: the share of terms a page matches."""
    hits, n = term_hits(index, query, phon), {}
    for h in hits:
        for i in h:
            n[i] = n.get(i, 0) + 1
    return {i: c / len(hits) for i, c in n.items()}


def idf_cover(index: Index, query: str, phon: bool = False) -> dict[str, float]:
    """The share of the query's IDF weight a page matches: weak_word's idf (log((n+1)/(1+df)))
    over `_cover`'s terms. A term in no page weighs most (it is a gap), so a query with a word
    nobody holds lowers every page's cover; all weights 0 falls back to the count share."""
    hits = term_hits(index, query, phon)
    n = len(index._notes)
    idf = [math.log((n + 1) / (1 + len(h))) for h in hits]
    total = sum(idf)
    if total <= 0:
        return count_cover(index, query, phon)
    out: dict[str, float] = {}
    for h, w in zip(hits, idf, strict=True):
        for i in h:
            out[i] = out.get(i, 0.0) + w / total
    return out


@contextlib.contextmanager
def variant(name: str):
    old = semantic._cover, semantic.MIN_KW_COVER, semantic._rank
    kind, t = name[0], (int(name[1:]) / 100 if name[1:] else semantic.MIN_KW_COVER)
    semantic._cover = idf_cover if kind in "BD" else count_cover
    semantic.MIN_KW_COVER = t
    if kind in "CD":
        orig = old[2]

        def backfill(index, query, embed, *a, **k):
            out = orig(index, query, embed, *a, **k)
            return out or (orig(index, query, None, *a, **k) if embed is not None else out)

        semantic._rank = backfill
    try:
        yield
    finally:
        semantic._cover, semantic.MIN_KW_COVER, semantic._rank = old


# --- rows -------------------------------------------------------------------------------------


def score_haystack(
    root: Path, pages: dict, now, items: list[dict], embed, *, model: str, done: set
) -> list[dict]:
    """Every item through every variant on the vault at `root`: {item fields, v: {variant:
    {got, n}}}, got the ranked session ids and n the hit count."""
    todo = [i for i in items if (i["id"], model) not in done]
    if not todo:
        return []
    day = local_day(now.astimezone())
    rows = []
    with lme.as_of(bs.MODELS[model]["name"], day, embed):
        idx = Index(Vault(root), Catalog.load(Vault(root)))
        semantic.vectors(idx, embed, len(embed(["x"])[0]))
        for it in todo:
            v = {}
            for name in VARIANTS:
                with variant(name):
                    hits = semantic.recall(idx, it["q"], embed, LIMIT, chats=True, near=True)
                v[name] = {"got": lme.sessions([h["id"] for h in hits], pages), "n": len(hits)}
            rows.append({**{k: x for k, x in it.items() if k != "q"}, "mode": model, "v": v})
    semantic._MEM.clear()
    return rows


def _run_lme(a, model: str, embed, tmp: Path) -> None:
    """LongMemEval: each question's haystack through every variant, into this shard's file."""
    qs = json.loads(a.lme.read_text("utf-8"))
    k, n = (int(x) for x in a.shard.split("/"))
    out = a.out / f"lme-{model}-{k}of{n}.jsonl"
    probes = ab.probe_ids(qs)
    done = ab.done_keys(out)
    for j, q in enumerate((qs[: a.limit] if a.limit else qs)[k - 1 :: n], 1):
        items = ab.lme_items(q, q["question_id"] in probes)
        if all((i["id"], model) in done for i in items):
            continue
        t = time.perf_counter()
        root, pages, _ = lme.make_vault(tmp / "lme" / str(j), q)
        rows = score_haystack(
            root, pages, lme.when(q["question_date"]), items, embed, model=model, done=done
        )
        ab.append(out, rows)
        done |= {(r["id"], r["mode"]) for r in rows}
        shutil.rmtree(tmp / "lme" / str(j), ignore_errors=True)
        print(
            f"lme {j} {q['question_id']} {len(rows)} rows {time.perf_counter() - t:.1f} s",
            file=sys.stderr,
            flush=True,
        )


def _locomo_items(conv: dict, known: set, limit: int) -> list[dict]:
    """The questions of one LoCoMo conversation (the first `limit`, or all) as bench items."""
    qas = conv["qa"][:limit] if limit else conv["qa"]
    return [
        {
            "id": f"{conv['sample_id']}#{i}",
            "dataset": "locomo",
            "kind": "q",
            "type": f"cat{qa.get('category')}",
            "abs": qa.get("category") == 5,
            "q": str(qa["question"]),
            "gold": loc.gold(conv, qa, known),
        }
        for i, qa in enumerate(qas)
    ]


def _run_locomo(a, model: str, embed, tmp: Path) -> None:
    """LoCoMo: each conversation's haystack through every variant, into this model's file."""
    out = a.out / f"locomo-{model}.jsonl"
    done = ab.done_keys(out)
    for j, conv in enumerate(json.loads(a.locomo.read_text("utf-8")), 1):
        hay = loc.haystack(conv)
        items = _locomo_items(conv, set(hay["haystack_session_ids"]), a.limit)
        if all((i["id"], model) in done for i in items):
            continue
        t = time.perf_counter()
        root, pages, _ = lme.make_vault(tmp / "locomo" / str(j), hay)
        now = max(s[1] for s in loc.sessions_of(conv)).replace(hour=12, minute=0) + timedelta(
            days=1
        )
        rows = score_haystack(root, pages, now, items, embed, model=model, done=done)
        ab.append(out, rows)
        done |= {(r["id"], r["mode"]) for r in rows}
        shutil.rmtree(tmp / "locomo" / str(j), ignore_errors=True)
        print(
            f"locomo {j} {conv['sample_id']} {len(rows)} rows {time.perf_counter() - t:.1f} s",
            file=sys.stderr,
            flush=True,
        )


def run(a, models_dir: Path, tmp: Path) -> None:
    """Score the LongMemEval and LoCoMo haystacks the command line asks for."""
    model = a.model
    embed = lme.Cached(ab.load_bge(models_dir))
    t0 = time.perf_counter()
    if "lme" in a.run:
        _run_lme(a, model, embed, tmp)
    if "locomo" in a.run:
        _run_locomo(a, model, embed, tmp)
    print(f"done in {time.perf_counter() - t0:.0f} s", file=sys.stderr)


# --- the report -------------------------------------------------------------------------------


def held_out(qid: str) -> bool:
    """The split: the last hex digit of sha256(question id) is odd."""
    return int(hashlib.sha256(qid.encode()).hexdigest()[-1], 16) % 2 == 1


def hay_id(row: dict) -> str:
    return row["id"].partition("#p")[0] if row["kind"] == "probe" else row["id"]


def _read_new_rows(path: Path, seen: set, into: list[dict]) -> None:
    """Append the rows of a JSON-lines file whose (id, mode) is not `seen` yet; skip bad lines."""
    if not path.exists():
        return
    for line in path.read_text("utf-8").splitlines():
        with contextlib.suppress(ValueError):
            r = json.loads(line)
            if (r["id"], r["mode"]) not in seen:
                seen.add((r["id"], r["mode"]))
                into.append(r)


def load_rows(out: Path, model: str) -> tuple[list[dict], list[dict]]:
    lmes, locs, seen = [], [], set()  # an id twice (two runs on one file): the first row
    for path in sorted(out.glob(f"lme-{model}-*.jsonl")):
        _read_new_rows(path, seen, lmes)
    _read_new_rows(out / f"locomo-{model}.jsonl", seen, locs)
    return lmes, locs


def hit_at(r: dict, name: str, k: int) -> float:
    return float(any(s in r["gold"] for s in r["v"][name]["got"][:k]))


def evidence(r: dict, name: str, k: int = 10) -> float:
    return len(set(r["gold"]) & set(r["v"][name]["got"][:k])) / len(r["gold"])


def empty(r: dict, name: str) -> float:
    return float(r["v"][name]["n"] == 0)


class Boot:
    """Resamples of 1,000 over groups (a question, or a haystack for probes), shared by every
    metric of a table so a paired difference is paired."""

    def __init__(self, groups: list[str]):
        self.u = sorted(set(groups))
        self.ix = {g: n for n, g in enumerate(self.u)}
        rng = np.random.default_rng(SEED)
        self.draw = rng.integers(0, len(self.u), size=(BOOT, len(self.u)))

    def ci(self, rows: list[dict], f) -> tuple[float, float, float]:
        """mean, 2.5th and 97.5th percentile of the mean of `f` over `rows` (grouped)."""
        if not rows:
            return (float("nan"),) * 3
        s, c = np.zeros(len(self.u)), np.zeros(len(self.u))
        for r in rows:
            g = self.ix[hay_id(r)]
            s[g] += f(r)
            c[g] += 1
        tot = s.sum() / c.sum()
        den = c[self.draw].sum(1)
        ok = den > 0
        m = s[self.draw].sum(1)[ok] / den[ok]
        lo, hi = np.percentile(m, [2.5, 97.5])
        return tot, float(lo), float(hi)

    def diff(self, rows: list[dict], fa, fb) -> tuple[float, float, float]:
        """mean of fb - fa with its CI."""
        return self.ci(rows, lambda r: fb(r) - fa(r))


def pct(x: tuple[float, float, float], digits: int = 3) -> str:
    return f"{x[0]:.{digits}f} [{x[1]:.{digits}f}, {x[2]:.{digits}f}]"


def metrics(rows: list[dict], name: str, boot: Boot) -> dict:
    ans = [r for r in rows if r["kind"] == "q" and not r["abs"]]
    una = [r for r in rows if r["kind"] == "q" and r["abs"]]
    off = [r for r in rows if r["kind"] == "probe" and r["probe_kind"] == "off"]
    pers = [r for r in rows if r["kind"] == "probe" and r["probe_kind"] == "pers"]
    f = lambda k: lambda r: hit_at(r, name, k)  # noqa: E731
    return {
        "n_ans": len(ans),
        "R@1": boot.ci(ans, f(1)),
        "R@5": boot.ci(ans, f(5)),
        "R@10": boot.ci(ans, f(10)),
        "zero": boot.ci(ans, lambda r: empty(r, name)),
        "una_empty": boot.ci(una, lambda r: empty(r, name)),
        "n_una": len(una),
        "off": boot.ci(off, lambda r: empty(r, name)),
        "pers": boot.ci(pers, lambda r: empty(r, name)),
    }


def pick(dev: list[dict], boot: Boot, kind: str) -> str:
    """The t of B or D on dev: best answerable R@10, ties by R@1, then the higher t."""
    names = [f"{kind}{int(t * 100)}" for t in TS]
    ans = [r for r in dev if r["kind"] == "q" and not r["abs"]]
    return max(
        names,
        key=lambda n: (
            round(boot.ci(ans, lambda r: hit_at(r, n, 10))[0], 9),
            round(boot.ci(ans, lambda r: hit_at(r, n, 1))[0], 9),
            n,
        ),
    )


def _shown_variants() -> list[str]:
    """The variant names every table lists, in order."""
    return ["A", *(f"B{int(t * 100)}" for t in TS), "C", *(f"D{int(t * 100)}" for t in TS)]


def _headline_lines(model: str, lmes: list[dict], boot: Boot) -> tuple[list[str], dict]:
    """The held-out table of every variant and the paired differences; also every variant's
    held-out metrics, which the accept rule reads."""
    lines = [
        f"## {model}: LongMemEval-S, held-out split (odd), 95% bootstrap CIs, 1,000 resamples",
        "",
    ]
    dev = [r for r in lmes if not held_out(hay_id(r))]
    hold = [r for r in lmes if held_out(hay_id(r))]
    boot = Boot([hay_id(r) for r in lmes])
    lines = [
        f"## {model}: LongMemEval-S, held-out split (odd), 95% bootstrap CIs, 1,000 resamples",
        "",
    ]
    chosen = {k: pick(dev, boot, k) for k in "BD"}
    n_dev = sum(r["kind"] == "q" and not r["abs"] for r in dev)
    lines += [
        f"Dev picks (answerable R@10 on {n_dev} "
        f"dev questions): B -> {chosen['B']}, D -> {chosen['D']}.",
        "",
    ]
    lines += [
        "| variant | R@1 | R@5 | R@10 | zero-hit | unans. empty | probe empty off "
        "| probe empty pers |",
        "|---|---|---|---|---|---|---|---|",
    ]
    shown = ["A", *(f"B{int(t * 100)}" for t in TS), "C", *(f"D{int(t * 100)}" for t in TS)]
    allm = {n: metrics(hold, n, boot) for n in shown}
    for n in shown:
        m = allm[n]
        tag = n + (" (dev pick)" if n in chosen.values() else "")
        lines.append(
            f"| {tag} | {pct(m['R@1'])} | {pct(m['R@5'])} | {pct(m['R@10'])} "
            f"| {pct(m['zero'])} | {pct(m['una_empty'])} | {pct(m['off'])} "
            f"| {pct(m['pers'])} |"
        )
    m = allm["A"]
    lines += [
        "",
        f"Held-out: {m['n_ans']} answerable, {m['n_una']} unanswerable, probes on "
        f"{len({hay_id(r) for r in hold if r['kind'] == 'probe'})} haystacks.",
        "",
    ]
    ans = [r for r in hold if r["kind"] == "q" and not r["abs"]]
    lines += ["Paired R@10 difference to A (held-out answerable):", ""]
    for n in shown[1:]:
        d = boot.diff(ans, lambda r: hit_at(r, "A", 10), lambda r, n=n: hit_at(r, n, 10))
        lines.append(f"- {n}: {pct(d, 4)}")
    return lines, allm


def _accept_lines(lmes: list[dict], allm: dict, boot: Boot) -> list[str]:
    """The accept rule on its numbers: constraints 1 and 2 for every variant, and the best one."""
    shown = _shown_variants()
    lines: list[str] = []
    a_all = metrics(lmes, "A", boot)
    lines += [
        "",
        "Accept rule, constraints 1 and 2 (probes held-out; unanswerable on all 30):",
        "",
        "| variant | probe off drop (pts) | probe pers drop (pts) | unans. empty (of 30) "
        "| held-out R@10 | pass |",
        "|---|---|---|---|---|---|",
    ]
    ok = []
    for n in shown:
        mm = metrics(lmes, n, boot)
        d_off = (allm["A"]["off"][0] - allm[n]["off"][0]) * 100
        d_pers = (allm["A"]["pers"][0] - allm[n]["pers"][0]) * 100
        una = round(mm["una_empty"][0] * mm["n_una"])
        una_a = round(a_all["una_empty"][0] * a_all["n_una"])
        good = d_off <= 5 and d_pers <= 5 and una_a - una <= 3
        if good and n != "A":
            ok.append(n)
        lines.append(
            f"| {n} | {d_off:.1f} | {d_pers:.1f} | {una} (A {una_a}) "
            f"| {allm[n]['R@10'][0]:.3f} | {'yes' if good else 'no'} |"
        )
    best = max(ok, key=lambda n: allm[n]["R@10"][0], default=None)
    lines += [
        "",
        f"Best held-out R@10 among those that pass 1 and 2 (A excluded): {best or 'none'}",
        "",
    ]
    return lines


def _type_lines(lmes: list[dict]) -> list[str]:
    """Answerable R@10 by question type, pooled, for the diagnosis."""
    shown = _shown_variants()
    lines: list[str] = []
    lines += [
        "Answerable R@10 by question type (all 470, no CI):",
        "",
        "| type | n | " + " | ".join(shown) + " |",
        "|---|---|" + "---|" * len(shown),
    ]
    allans = [r for r in lmes if r["kind"] == "q" and not r["abs"]]
    for t in sorted({r["type"] for r in allans}):
        rs = [r for r in allans if r["type"] == t]
        lines.append(
            f"| {t} | {len(rs)} | "
            + " | ".join(f"{np.mean([hit_at(r, n, 10) for r in rs]):.3f}" for n in shown)
            + " |"
        )
    return lines


def _locomo_lines(model: str, locs: list[dict]) -> list[str]:
    """The LoCoMo held-out table."""
    shown = _shown_variants()
    lines: list[str] = []
    lb = Boot([r["id"] for r in locs])
    lh = [r for r in locs if held_out(r["id"])]
    head = [r for r in lh if r["type"] in {"cat1", "cat2", "cat3", "cat4"} and r["gold"]]
    cat5 = [r for r in lh if r["abs"]]
    lines += [
        "",
        f"## {model}: LoCoMo, held-out ({len(head)} questions of categories 1-4 "
        f"with evidence, {len(cat5)} adversarial)",
        "",
        "| variant | R@10 | R@10 pooled all splits | cat5 empty |",
        "|---|---|---|---|",
    ]
    pool = [r for r in locs if r["type"] in {"cat1", "cat2", "cat3", "cat4"} and r["gold"]]
    for n in shown:
        lines.append(
            f"| {n} | {pct(lb.ci(head, lambda r, n=n: evidence(r, n)))} "
            f"| {np.mean([evidence(r, n) for r in pool]):.3f} "
            f"| {pct(lb.ci(cat5, lambda r, n=n: empty(r, n)))} |"
        )
    return lines


def report(out: Path, model: str, md: Path | None) -> str:
    """The markdown report of one model's rows under `out`; also written to `md` when given."""
    lmes, locs = load_rows(out, model)
    if not lmes:
        raise SystemExit(f"no rows for {model} in {out}")
    boot = Boot([hay_id(r) for r in lmes])
    lines, allm = _headline_lines(model, lmes, boot)
    lines += _accept_lines(lmes, allm, boot)
    lines += _type_lines(lmes)
    if locs:
        lines += _locomo_lines(model, locs)
    text = "\n".join(lines) + "\n"
    if md:
        md.write_bytes(text.encode("utf-8"))
    return text


def main() -> None:
    models_dir = Path(os.path.expanduser("~")) / ".keepfold" / "models"  # before HOME moves
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("run", "report"))
    ap.add_argument(
        "--lme",
        type=Path,
        default=lme.ROOT / ".bench" / "longmemeval" / "longmemeval_s_cleaned.json",
    )
    ap.add_argument("--locomo", type=Path, default=lme.ROOT / ".bench" / "locomo" / "locomo10.json")
    ap.add_argument("--run", default="lme,locomo")
    ap.add_argument("--model", default="bge-small", choices=("bge-small",))
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--models-dir", type=Path, default=models_dir)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--shard", default="1/1", metavar="K/N")
    ap.add_argument("--md", type=Path)
    a = ap.parse_args()
    if a.cmd == "report":
        print(report(a.out, a.model, a.md))
        return
    a.out.mkdir(parents=True, exist_ok=True)
    with (
        tempfile.TemporaryDirectory(
            prefix="keepfold-cover-", ignore_cleanup_errors=True, dir=os.environ.get("TMP")
        ) as tmp,
        lme.env(
            HOME=tmp,
            USERPROFILE=tmp,
            APPDATA=tmp,
            LOCALAPPDATA=tmp,
            HF_HOME=tmp,
            HF_HUB_OFFLINE="1",
            HF_HUB_DISABLE_TELEMETRY="1",
        ),
    ):
        os.environ.pop("KEEPFOLD_VAULT", None)
        run(a, a.models_dir, Path(tmp))


if __name__ == "__main__":
    main()
