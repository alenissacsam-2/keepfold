"""R60 G3: run a MemLife system with graph or ranking constants set in-process, then relabel it.

    uv run python scripts/r60_ablate.py --tag graph -- \
        --system keepfold --split dev --data-version 2 --runs 5 --ingests 1 --model bm25 \
        --out .bench/results/r60/g3/graph-v2.jsonl
    uv run python scripts/r60_ablate.py --tag w1 --set ENTITY_W=1.0 -- <same arguments>
    uv run python scripts/r60_ablate.py --tag off --no-graph -- <same arguments>

`--set NAME=VALUE` (repeatable) sets a module constant before the run. NAME is `graph.X`,
`semantic.X`, or a bare X that is looked up in semantic, then graph. VALUE is a Python literal
(`1.0`, `True`, `"reserved"`), or the plain string if it is not one. A name that does not exist is
an error, so a typo cannot pass as a run of the defaults. `--no-graph` makes the entity step find
nothing (the control run). Everything after `--` goes to `memlife.run.main`, or, with
`--script PATH`, to that script (run as __main__ with the constants set, no relabel:
scripts/bench_longmemeval.py runs in one process too). The adapter runs in this process, so the
constants reach it; the assert after the run fails if one did not hold.

The name fill always runs inline here (`graph.FILL_LATER = False`), as in the tests: a background
fill would make the answer depend on thread timing. Each output record's `system` becomes
`keepfold-<tag>`, the label `memlife.report.intervals` pairs by name. Nothing is written but --out.
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # memlife sits beside scripts/
    sys.path.insert(0, str(ROOT))


def resolve(name: str):
    """(module, attribute) for NAME; SystemExit if no module holds it."""
    from keepfold import graph, semantic

    mods = {"graph": graph, "semantic": semantic}
    if "." in name:
        mod, _, attr = name.partition(".")
        cands = [mods[mod]] if mod in mods else []
    else:
        attr, cands = name, [semantic, graph]
    for m in cands:
        if hasattr(m, attr):
            return m, attr
    raise SystemExit(f"r60_ablate: no constant {name!r} in semantic or graph")


def literal(text: str):
    try:
        return ast.literal_eval(text)
    except ValueError, SyntaxError:
        return text


def relabel(path: Path, tag: str) -> int:
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]
    for r in rows:
        r["system"] = f"keepfold-{tag}"
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
        newline="\n",
    )
    return len(rows)


def _apply_overrides(a: argparse.Namespace) -> dict:
    """Set every `--set NAME=VALUE` constant (and `--no-graph`) in this process's modules;
    return the labels and values that were applied."""
    from keepfold import graph, semantic

    graph.FILL_LATER = False
    applied = {}
    for item in a.set:
        name, eq, text = item.partition("=")
        if not eq:
            raise SystemExit(f"r60_ablate: --set wants NAME=VALUE, got {item!r}")
        mod, attr = resolve(name)
        setattr(mod, attr, value := literal(text))
        applied[f"{mod.__name__.rsplit('.', 1)[-1]}.{attr}"] = value
    if a.no_graph:
        semantic._entities = lambda index, seeds: {s: [] for s in seeds}
        applied["semantic._entities"] = "none"
    return applied


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    cut = argv.index("--") if "--" in argv else len(argv)
    mine, rest = argv[:cut], argv[cut + 1 :]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--tag", required=True, help="system label becomes keepfold-<tag>")
    ap.add_argument("--set", action="append", default=[], metavar="NAME=VALUE")
    ap.add_argument("--script", type=Path, help="run this script instead of memlife.run")
    ap.add_argument("--no-graph", action="store_true", help="control run: no entity neighbours")
    a = ap.parse_args(mine)
    if not a.script and "--out" not in rest:
        raise SystemExit("r60_ablate: pass --out FILE after `--`")
    out = Path(rest[rest.index("--out") + 1]) if "--out" in rest else None

    applied = _apply_overrides(a)
    print(f"r60_ablate: tag={a.tag} set={applied}", flush=True)

    if a.script:
        import runpy

        sys.argv = [str(a.script), *rest]
        sys.path.insert(0, str(a.script.resolve().parent))
        runpy.run_path(str(a.script), run_name="__main__")
        return 0
    from memlife import run

    code = run.main(rest)
    if code == 0:
        # the constants must have been live in the run: the adapter shares this process's modules
        for name, value in applied.items():
            if name != "semantic._entities":
                m, attr = resolve(name)
                assert getattr(m, attr) == value, f"{name} changed during the run"
        print(f"r60_ablate: relabelled {relabel(out, a.tag)} records to keepfold-{a.tag}")
    return code


if __name__ == "__main__":
    sys.exit(main())
