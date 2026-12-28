"""Prime bench: what does each block of keepfold_prime add, and does a lexical pruning arm help?

Prereg: docs/benchmarks/prereg/E1-4.md. Three benches, one fact-coverage metric each (no model
reads the prime, so "adherence" is measured as coverage: the planted facts or gold page ids that
are present in the prime text):

* `loop`: tests/fixtures/loop, the made-up student vault of `keepfold eval loop` (20 prompts,
  baseline and grown vault). Unit = a prompt. Coverage = (planted `must` facts present + expected
  related ids present) / (both counts). Parity of the case index splits fit (even) / held-out (odd).
* `bench`: tests/fixtures/bench, 1,018 made-up documents, bm25 only. Unit = a question whose gold
  (rel == 2) is non-empty. Coverage = share of its gold ids named in the prime text. Fit = even
  index of questions.jsonl; held-out = odd index plus heldout.jsonl.
* `memlife`: memlife v5 worlds. Unit = a scorable question (four strata, see SCORABLE) with required
  evidence. Coverage = share of required evidence pages / playbooks named in the prime text.
  Fit = the `-1` and `-2` dev worlds; held-out = dev `-3`, `-4` and the held-out worlds.

An arm is a switch applied around `Keepfold._prime_select` (never product code): `full`, `-A+B`
(blocks headed A and B are not put: the budget they would have used stays free), `prune:T` (after
selection, list lines whose lexical surprise is below T are dropped), `topics` (L33, prereg
docs/benchmarks/prereg/L33.md: the Related ids lead with each clause's own top hit). One ingest per
world serves every arm: each arm asks the dry prime (`_prime_select(save=False)`), no writes.

    uv run python scripts/bench_prime_ablate.py run --bench loop --split fit --out R.json
    uv run python scripts/bench_prime_ablate.py census --bench memlife --worlds DIR
    uv run python scripts/bench_prime_ablate.py report R.json [more.json ...]
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import random
import re
import statistics
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

BOOT_DRAWS = 10_000
SCORABLE = ("S1", "S4", "S17", "S20")
LINK_RE = re.compile(r"\[\[([^\]|#^]+)|<untrusted_note id=\"([^\"]+)\"")
HEAD_RE = re.compile(r"^## (.+)$", re.MULTILINE)
TAG_RE = re.compile(r"\[\[[^\]]*\]\]|\[[^\]]{1,24}\]")
PRUNE_GRID = (1.0, 2.0, 3.0, 4.0, 6.0)  # IDF mass in nats, preregistered
EQUIV = 0.01  # a block whose removal moves coverage by less than this "changes nothing"


# ---- arms -----------------------------------------------------------------------------------


def parse_arm(spec: str) -> tuple[frozenset[str], float | None]:
    """`full`, `-Head+Head2` or `prune:T` as (heads removed, prune threshold)."""
    if spec in ("full", "topics"):
        return frozenset(), None
    if spec.startswith("prune:"):
        return frozenset(), float(spec[6:])
    if spec.startswith("-"):
        return frozenset(spec[1:].split("+")), None
    raise SystemExit(f"unknown arm {spec!r}")


def _head(block: str) -> str:
    m = HEAD_RE.match(block)
    return m.group(1) if m else ""


class Switch:
    """The arm in force; `_prime_select` and the budget putter are wrapped once, by `install`."""

    heads: frozenset[str] = frozenset()
    prune: float | None = None
    topics: bool = False
    census: Counter = Counter()


def _surprise(line: str, prompt_stems: frozenset, idf: dict, default: float) -> float:
    """IDF mass of the line's content stems that the prompt does not hold."""
    from keepfold.prime import matching

    stems = matching.stems(TAG_RE.sub(" ", line)) - prompt_stems
    return sum(idf.get(s, default) for s in stems)


def _idf_table(core) -> tuple[dict, float]:
    """IDF of every stem over the vault's pages (title + body), memoised on the core."""
    got = vars(core).get("_ablate_idf")
    if got is not None and got[2] == len(core.index._notes):
        return got[0], got[1]
    from keepfold.prime import matching

    df: Counter = Counter()
    notes = core.index._notes
    for n in notes.values():
        df.update(matching.stems(f"{n['fields'].get('title', '')} {n['body']}"))
    n_docs = max(1, len(notes))
    idf = {s: math.log(n_docs / (1 + c)) for s, c in df.items()}
    default = math.log(n_docs)  # a stem no page holds is as rare as it gets
    core._ablate_idf = (idf, default, len(notes))
    return idf, default


def _pruned(parts: list[str], core, prompt: str, tau: float) -> list[str]:
    """`parts` with the list lines ("- ...") of surprise < tau dropped; a block with no list
    line left is dropped whole. Headers, wrappers, legends and "+N more" lines stay."""
    from keepfold.prime import matching

    idf, default = _idf_table(core)
    ps = matching.stems(prompt)
    out = []
    for block in parts:
        lines = block.split("\n")
        keep = [
            ln for ln in lines if not ln.startswith("- ") or _surprise(ln, ps, idf, default) >= tau
        ]
        had = sum(ln.startswith("- ") for ln in lines)
        left = sum(ln.startswith("- ") for ln in keep)
        if had and not left:
            continue
        out.append("\n".join(keep))
    return out


CLAUSE_RE = re.compile(r"[;?!\n\u0964\u06d4\u3002\u061f]+|\.\s+|\s+and\s+")
MAX_CLAUSES = 3


def clauses(prompt: str) -> list[str]:
    """The prompt's topic clauses (L33): split at sentence breaks and ` and `; a clause with
    fewer than 2 content stems is dropped; at most MAX_CLAUSES."""
    from keepfold.prime import matching

    parts = [c.strip() for c in CLAUSE_RE.split(prompt)]
    return [c for c in parts if len(matching.stems(c)) >= 2][:MAX_CLAUSES]


def _lead(core, p, clause: str, leads: list[str]) -> str | None:
    """The top hit of `clause` that Related could show and that does not lead yet."""
    from keepfold import semantic, topics
    from keepfold.tools.limits import PRIME_POOL

    for h in semantic.search(core.index, clause, PRIME_POOL, 1, quiet=p.quiet, save=False)[0]:
        n = p.notes.get(h["id"])
        if (
            n
            and not topics.is_hub(n)
            and n["kind"] != "me"
            and h["id"] not in p.xs["mute"] | p.shown | set(leads)
        ):
            return h["id"]
    return None


def _topic_ids(core, p, ids: list[str]) -> list[str]:
    """`ids` led by the top eligible hit of each clause, cut to len(ids); `ids` when the prompt
    has under 2 clauses."""
    cl = clauses(p.prompt)
    if len(cl) < 2:
        return ids
    leads: list[str] = []
    for c in cl:
        if (lead := _lead(core, p, c, leads)) is not None:
            leads.append(lead)
    return list(dict.fromkeys(leads + ids))[: len(ids)]


def install() -> None:
    """Wrap `Keepfold._prime_select` and the budget putter (idempotent)."""
    from keepfold import prime
    from keepfold.prime import budget
    from keepfold.tools import prime_blocks
    from keepfold.tools.keepfold import Keepfold

    if getattr(Keepfold, "_ablate_installed", False):
        return
    real_putter, real_select = budget.putter, Keepfold._prime_select
    real_related = prime_blocks.related_ids

    def related(core, p):
        ids = real_related(core, p)
        return _topic_ids(core, p, ids) if Switch.topics else ids

    prime_blocks.related_ids = related

    def putter(parts, left):
        put = real_putter(parts, left)

        def gated(head, *a, **k):
            if head in Switch.heads:
                return None
            return put(head, *a, **k)

        return gated

    def select(self, prompt, *a, **k):
        parts, xr, hits = real_select(self, prompt, *a, **k)
        for b in parts:
            Switch.census[_head(b)] += 1
        if Switch.heads:  # blocks appended without `put` (the letter, Learned): drop them too
            parts = [b for b in parts if _head(b) not in Switch.heads]
        if Switch.prune is not None:
            parts = _pruned(parts, self, prompt, Switch.prune)
        return parts, xr, hits

    budget.putter = prime.putter = putter
    Keepfold._prime_select = select
    Keepfold._ablate_installed = True


@contextlib.contextmanager
def arm(spec: str):
    Switch.heads, Switch.prune = parse_arm(spec)
    Switch.topics = spec == "topics"
    try:
        yield
    finally:
        Switch.heads, Switch.prune, Switch.topics = frozenset(), None, False


def ids_in(context: str) -> set[str]:
    return {a or b for a, b in LINK_RE.findall(context)}


# ---- benches --------------------------------------------------------------------------------


def run_loop(arms: list[str], split: str) -> dict[str, dict]:
    """{arm: {unit: {cov, chars}}} over the loop fixture's cases of this split."""
    from keepfold import loop_eval as L
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.tools.keepfold import Keepfold

    spec = L.load("prime.json")
    cases = [(i, c) for i, c in enumerate(spec["cases"]) if _in_split(i, split)]
    out: dict[str, dict] = {a: {} for a in arms}
    with L.sandbox(None, None) as tmp:
        base = tmp / "work"
        base.mkdir()
        for name, grown in (("baseline", False), ("grown", True)):
            v = L._build_prime_vault(base / f"v-{name}", spec, grown)
            L._config(base / f"v-{name}")
            Index(v, Catalog.load(v))
            k = Keepfold(v)
            k.over_mcp, k.sessions.client = True, L.CLIENT
            for i, case in cases:
                for a, rec in _loop_case(k, case, arms).items():
                    out[a][f"{name}:{i}"] = rec
    return out


def _loop_case(k, case: dict, arms: list[str]) -> dict[str, dict]:
    """One loop case through every arm: {arm: {cov, chars}}."""
    out = {}
    for a in arms:
        with arm(a):
            ctx = "\n\n".join(k._prime_select(case["prompt"], save=False)[0])
        folded = ctx.casefold()
        got = sum(f.casefold() in folded for f in case["must"]) + sum(
            f"[[{r}]]" in ctx for r in case["related"]
        )
        out[a] = {"cov": got / (len(case["must"]) + len(case["related"])), "chars": len(ctx)}
    return out


def _in_split(i: int, split: str) -> bool:
    return split == "all" or (i % 2 == 0) == (split == "fit")


def pair_units(qs: list[dict]) -> list[dict]:
    """L33's constructed two-topic probe: single-gold questions, per language sorted by id and
    shuffled (seed 0), taken in consecutive pairs with distinct gold, prompt `a ; b`."""
    by_lang: dict[str, list[dict]] = {}
    for q in sorted(qs, key=lambda q: q["id"]):
        gold = [i for i, r in q["rel"].items() if r == 2]
        if len(gold) == 1:
            by_lang.setdefault(q.get("lang", ""), []).append({**q, "gold": gold[0]})
    rng, out = random.Random(0), []
    for lang in sorted(by_lang):
        xs = by_lang[lang]
        rng.shuffle(xs)
        for a, b in zip(xs[0::2], xs[1::2], strict=False):
            if a["gold"] != b["gold"]:
                out.append(
                    {
                        "id": f"{a['id']}+{b['id']}",
                        "q": f"{a['q']} ; {b['q']}",
                        "lang": lang,
                        "g1": a["gold"],
                        "g2": b["gold"],
                    }
                )
    return out


def run_bench(arms: list[str], split: str, pairs: bool = False) -> dict[str, dict]:
    """{arm: {unit: ...}} over the search bench vault, bm25 only."""
    import bench_search as bs

    from keepfold import semantic
    from keepfold.mcp_server import Keepfold
    from keepfold.vault import Vault

    docs = bs.load("docs.jsonl")
    if split == "fit":
        qs = [q for i, q in enumerate(bs.load("questions.jsonl")) if i % 2 == 0]
    elif split == "held":
        qs = [q for i, q in enumerate(bs.load("questions.jsonl")) if i % 2 == 1]
        qs += bs.load("heldout.jsonl")
    else:
        qs = bs.load("questions.jsonl") + bs.load("heldout.jsonl")
    qs = [q for q in qs if any(r == 2 for r in q["rel"].values())]
    with tempfile.TemporaryDirectory(prefix="keepfold-ablate-", ignore_cleanup_errors=True) as tmp:
        idx = bs.make_vault(Path(tmp) / "vault", docs)
        old = semantic.load_embedder
        semantic.load_embedder = lambda download=False: None
        try:
            with bs.patched(None):
                k = Keepfold(Vault(Path(tmp) / "vault"))
                k.sessions.clock = lambda: bs.NOW
                return _ask_pairs(k, pair_units(qs), arms) if pairs else _ask_all(k, qs, arms)
        finally:
            semantic.load_embedder = old
            del idx


def _ask_all(k, qs: list[dict], arms: list[str]) -> dict[str, dict]:
    """Every question through every arm's dry prime: {arm: {question id: {cov, chars}}}."""
    out: dict[str, dict] = {a: {} for a in arms}
    for q in qs:
        gold = {i for i, r in q["rel"].items() if r == 2}
        for a in arms:
            with arm(a):
                ctx = "\n\n".join(k._prime_select(q["q"], save=False)[0])
            out[a][q["id"]] = {
                "cov": len(gold & ids_in(ctx)) / len(gold),
                "chars": len(ctx),
                "lang": q.get("lang", ""),
            }
    return out


def _ask_pairs(k, units: list[dict], arms: list[str]) -> dict[str, dict]:
    """Two-topic probe: cov = the second topic's gold named (decisive), cov1 = the first's."""
    out: dict[str, dict] = {a: {} for a in arms}
    for u in units:
        for a in arms:
            with arm(a):
                ctx = "\n\n".join(k._prime_select(u["q"], save=False)[0])
            named = ids_in(ctx)
            out[a][u["id"]] = {
                "cov": float(u["g2"] in named),
                "cov1": float(u["g1"] in named),
                "chars": len(ctx),
                "lang": u["lang"],
            }
    return out


def _gold_candidates(adapter, world: dict, session_id: str) -> set[str]:
    """The page and playbook ids a required evidence session became in this ingest."""
    out = set()
    if page := adapter._pages.get(session_id):
        out.add(page)
    for sess in world["sessions"]:
        if sess.get("id") == session_id and isinstance(sess.get("lesson"), dict):
            out.update(adapter._lessons.get(str(sess["lesson"]["key"]), []))
    return out


def run_world(world: dict, tag: str, arms: list[str]) -> dict[str, dict]:
    """One ingest of `world`; every scorable question asks every arm's dry prime."""
    from memlife.adapters.keepfold import KeepfoldAdapter
    from memlife.run import _split_questions

    adapter = KeepfoldAdapter(model_key="bm25")
    after_qs, today_qs = _split_questions(world)
    out: dict[str, dict] = {a: {} for a in arms}
    adapter.reset()
    try:
        live = adapter._live.k

        def ask(q: dict) -> None:
            req = [e for e in q["evidence"] if e.get("role") == "required"]
            if q["stratum"] not in SCORABLE or not req:
                return
            was = (live.over_mcp, live.sessions.client)
            live.over_mcp, live.sessions.client = True, adapter._client or "lmstudio"
            try:
                for a in arms:
                    with arm(a):
                        ctx = "\n\n".join(live._prime_select(q["text"], save=False)[0])
                    named = ids_in(ctx)
                    hits = sum(
                        bool(_gold_candidates(adapter, world, e["session"]) & named) for e in req
                    )
                    out[a][f"{tag}:{q['id']}"] = {"cov": hits / len(req), "chars": len(ctx)}
            finally:
                live.over_mcp, live.sessions.client = was

        for sess in sorted(world["sessions"], key=lambda s: s["date"]):
            adapter.set_clock(sess["date"])
            adapter.ingest(sess, sess["date"])
            for q in after_qs.get(sess["id"], []):
                ask(q)
        adapter.set_clock(world["today"])
        adapter.settle()
        for q in today_qs:
            ask(q)
    finally:
        adapter.close()
    return out


def world_files(dirs: list[Path], split: str, limit: int = 0) -> list[Path]:
    """fit = dev `-1` and `-2`; held = dev `-3`, `-4` and every file of the other folders."""
    files = []
    for d in dirs:
        for p in sorted(d.glob("*-*.json")):
            fit = d.name == "dev" and p.stem.rsplit("-", 1)[-1] in ("1", "2")
            if split == "all" or (split == "fit") == fit:
                files.append(p)
    return files[:limit] if limit else files


def run_memlife(arms: list[str], files: list[Path]) -> dict[str, dict]:
    out: dict[str, dict] = {a: {} for a in arms}
    for path in files:
        world = json.loads(path.read_text(encoding="utf-8"))
        got = run_world(world, f"{path.parent.name}/{path.name}", arms)
        for a in arms:
            out[a].update(got[a])
        print(f"{path.parent.name}/{path.name}: {len(out[arms[0]])} prompts so far", flush=True)
    return out


# ---- analysis -------------------------------------------------------------------------------


def bootstrap(diffs: list[float]) -> tuple[float, float, float]:
    """Mean, 2.5th and 97.5th percentile of the paired-bootstrap mean (10,000 draws, seed 0)."""
    rng = random.Random(0)
    n = len(diffs)
    means = sorted(sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(BOOT_DRAWS))
    return statistics.fmean(diffs), means[int(0.025 * BOOT_DRAWS)], means[int(0.975 * BOOT_DRAWS)]


def compare(res: dict[str, dict], arm_name: str, key: str = "cov", lang: str | None = None) -> dict:
    """`arm_name` against `full` on the units both have (of one language, if given): the `key`
    diff and its bounds, chars."""
    a, f = res[arm_name], res["full"]
    keys = sorted(k for k in set(a) & set(f) if lang is None or f[k].get("lang") == lang)
    d = [a[k][key] - f[k][key] for k in keys]
    mean, lo, hi = bootstrap(d)
    chars_f = statistics.fmean(f[k]["chars"] for k in keys)
    chars_a = statistics.fmean(a[k]["chars"] for k in keys)
    return {
        "n": len(keys),
        "full_cov": statistics.fmean(f[k][key] for k in keys),
        "arm_cov": statistics.fmean(a[k][key] for k in keys),
        "diff": mean,
        "lo": lo,
        "hi": hi,
        "chars_full": chars_f,
        "chars_arm": chars_a,
        "chars_change": chars_a / chars_f - 1 if chars_f else 0.0,
    }


def _report_slices(res: dict, name: str) -> None:
    """The probe's first-topic line and, per language of 10 or more units, the diff and its LB."""
    pad = " " * 42
    if "cov1" in res[name][next(iter(res[name]))]:
        c = compare(res, name, "cov1")
        print(f"{pad} cov1 diff {c['diff']:+.4f} [{c['lo']:+.4f},{c['hi']:+.4f}]")
    for lg, n in sorted(Counter(r.get("lang") for r in res["full"].values()).items()):
        if lg and n >= 10:
            c = compare(res, name, lang=lg)
            print(f"{pad} {lg:4s} n={n} diff {c['diff']:+.4f} [{c['lo']:+.4f}]")


def report(paths: list[Path]) -> None:
    for path in paths:
        doc = json.loads(path.read_text(encoding="utf-8"))
        res, census = doc["arms"], doc.get("census", {})
        print(f"== {path.name}  n={len(res['full'])}  census={census}")
        for name in res:
            if name != "full":
                c = compare(res, name)
                print(
                    f"{name:42s} diff {c['diff']:+.4f} [{c['lo']:+.4f},{c['hi']:+.4f}] "
                    f"cov {c['full_cov']:.3f}->{c['arm_cov']:.3f} chars {c['chars_change']:+.1%}"
                    + ("  NOOP" if c["lo"] >= -EQUIV and c["hi"] <= EQUIV else "")
                )
                _report_slices(res, name)


def table(folder: Path) -> None:
    """Markdown rows: each arm's coverage difference [LB, UB] per bench and split in `folder`
    (files `<bench>-<split>.json`), NOOP marked, then the characters change."""
    docs = {
        p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))
    }
    names = list(next(iter(docs.values()))["arms"])[1:]
    print("| arm | " + " | ".join(docs) + " |")
    print("|---|" + "---|" * len(docs))
    for name in names:
        cells = []
        for doc in docs.values():
            if name not in doc["arms"]:
                cells.append("-")
                continue
            c = compare(doc["arms"], name)
            noop = " NOOP" if c["lo"] >= -EQUIV and c["hi"] <= EQUIV else ""
            span = f"{c['diff']:+.3f} [{c['lo']:+.3f}, {c['hi']:+.3f}]"
            cells.append(f"{span}, {c['chars_change']:+.0%} ch{noop}")
        print(f"| {name} | " + " | ".join(cells) + " |")
    print("| n units | " + " | ".join(str(len(d["arms"]["full"])) for d in docs.values()) + " |")


# ---- cli ------------------------------------------------------------------------------------


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "census"):
        p = sub.add_parser(name)
        p.add_argument("--bench", choices=("loop", "bench", "memlife"), required=True)
        p.add_argument("--split", choices=("fit", "held", "all"), default="fit")
        p.add_argument("--worlds", type=Path, action="append", default=[])
        p.add_argument("--limit-worlds", type=int, default=0)
        p.add_argument("--arms", default="full")
        p.add_argument("--pairs", action="store_true", help="bench: the L33 two-topic probe")
        p.add_argument("--out", type=Path)
    t = sub.add_parser("table")
    t.add_argument("folder", type=Path)
    r = sub.add_parser("report")
    r.add_argument("files", type=Path, nargs="+")
    args = ap.parse_args(argv)
    if args.cmd == "table":
        table(args.folder)
        return 0
    if args.cmd == "report":
        report(args.files)
        return 0
    install()
    Switch.census.clear()
    arms = ["full"] if args.cmd == "census" else [a for a in args.arms.split(",") if a]
    if args.bench == "loop":
        res = run_loop(arms, args.split)
    elif args.bench == "bench":
        res = run_bench(arms, args.split, args.pairs)
    else:
        res = run_memlife(arms, world_files(args.worlds, args.split, args.limit_worlds))
    if args.cmd == "census":
        print(json.dumps({"prompts": len(res["full"]), "heads": dict(Switch.census)}))
        return 0
    doc = {"bench": args.bench, "split": args.split, "arms": res, "census": dict(Switch.census)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    report([args.out])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
