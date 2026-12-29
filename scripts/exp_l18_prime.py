"""L18: does `keepfold_prime` carry a page about the message? Run on a COPY of a real vault.

Steps (see docs/benchmarks/prereg/L18.md): `freeze` (the by-hand page set per topic prompt, from
page titles only, before prime is run) and `run` (prime on the copy, one core, interleaved
order). The prompt file and the result file hold vault ids and titles, so they live outside the
repo; stdout prints counts, ranks and timings only.

    uv run python scripts/exp_l18_prime.py freeze --vault COPY --prompts P.json
    uv run python scripts/exp_l18_prime.py run --vault COPY --home H --prompts P.json --out R.json

`--home` is a throwaway home (`.keepfold/config.yaml` and `.keepfold/models` inside); Path.home is
patched to it in this process only, so the owner's config is never read or written.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path

LINE = re.compile(r"^(id|title|aliases):\s*(.*)$")
RELATED = re.compile(
    r'## Related\n<untrusted_note id="related">\n(.*?)</untrusted_note>', re.DOTALL
)
CITE = re.compile(r"^- \[\[([^\]]+)\]\]", re.MULTILINE)


def _head(f, stem: str) -> tuple[str, list[str]]:
    """(id, title/id/alias values) from the frontmatter at the top of open file `f`."""
    pid, head = stem, []
    if f.readline().strip() != "---":
        return pid, [stem]
    for _, line in zip(range(40), f, strict=False):
        if line.strip() == "---":
            break
        if not (m := LINE.match(line)):
            continue
        head.append(m[2].strip().strip('"'))
        if m[1] == "id":
            pid = m[2].strip().strip('"') or pid
    return pid, head


def _pages(vault: Path):
    """(id, searchable head text) of every page: id, title and aliases lines of the frontmatter."""
    for p in vault.rglob("*.md"):
        if ".keepfold" in p.parts:
            continue
        with p.open(encoding="utf-8", errors="replace") as f:
            pid, head = _head(f, p.stem)
        yield pid, " ".join(head).lower()


def freeze(args) -> None:
    data = json.loads(Path(args.prompts).read_text("utf-8"))
    pages = list(_pages(Path(args.vault)))
    for t in data["topic"]:
        t["frozen"] = sorted({i for i, h in pages if any(w in h for w in t["terms"])})
        print(t["id"], "about-pages by title/id/alias:", len(t["frozen"]))
    Path(args.prompts).write_text(json.dumps(data, indent=1, ensure_ascii=False), "utf-8")
    print("pages scanned:", len(pages))


def _related(out: dict) -> list[str]:
    m = RELATED.search(out.get("context", ""))
    return CITE.findall(m[1]) if m else []


def run(args) -> None:
    home = Path(args.home).resolve()
    monkey_home(home)
    from keepfold.mcp_server import Keepfold
    from keepfold.vault import Vault

    data = json.loads(Path(args.prompts).read_text("utf-8"))
    k = Keepfold(Vault(Path(args.vault)))
    order = [x for pair in zip(data["topic"], data["none"], strict=True) for x in pair]
    rows = []
    for item in order:
        t0 = time.perf_counter()
        out = k._call("keepfold_prime", k.keepfold_prime, {"prompt": item["prompt"]})
        ms = round((time.perf_counter() - t0) * 1000)
        rel = _related(out)
        row = {
            "id": item["id"],
            "cat": item["cat"],
            "ms": ms,
            "related": rel,
            "error": out.get("error"),
        }
        row["anywhere"] = sorted(set(re.findall(r"\[\[([^\]]+)\]\]", out.get("context", ""))))
        if "frozen" in item:
            fz = set(item["frozen"])
            ranks = [n for n, i in enumerate(rel, 1) if i in fz]
            row |= {"hit": bool(ranks), "rank": ranks[0] if ranks else None}
            row["elsewhere_hit"] = bool(fz & set(row["anywhere"]))
        rows.append(row)
        print(
            item["id"],
            "ms",
            ms,
            "related",
            len(rel),
            "hit",
            row.get("hit"),
            "rank",
            row.get("rank"),
        )
    Path(args.out).write_text(json.dumps(rows, indent=1, ensure_ascii=False), "utf-8")
    ms = sorted(r["ms"] for r in rows)
    top = [r for r in rows if "hit" in r]
    print("hits", sum(r["hit"] for r in top), "of", len(top))
    print(
        "none: prompts with a Related block",
        sum(bool(r["related"]) for r in rows if "hit" not in r),
        "pages",
        sum(len(r["related"]) for r in rows if "hit" not in r),
    )
    print("latency ms p50", statistics.median(ms), "max", ms[-1], "first(cold)", rows[0]["ms"])


def monkey_home(home: Path) -> None:
    Path.home = classmethod(lambda cls: home)  # this process only; HOME is untouched


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["freeze", "run"])
    ap.add_argument("--vault", required=True)
    ap.add_argument("--prompts", required=True)
    ap.add_argument("--home")
    ap.add_argument("--out")
    args = ap.parse_args()
    if args.step == "run" and not (args.home and args.out):
        sys.exit("run needs --home and --out")
    {"freeze": freeze, "run": run}[args.step](args)


if __name__ == "__main__":
    main()
