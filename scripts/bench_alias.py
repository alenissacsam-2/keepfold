"""X5.8 scorer for the alias table's first pick (`alias_table.titles_for`).

fixture mode: builds tests/fixtures/alias/pages.json in a temp vault and scores gold.jsonl:
  hit@1 over the positive queries (first title == gold title; an abstain is a miss), the
  ambiguous queries (abstain share, wrong titles), the negative queries (false expansions), and
  topic-hub hijacks: a control build with hub skipping off, where a hijack query's first pick is
  the hub; "gone" = the product's first pick is the gold page for those queries.
copy mode: one vault (a copy, never the owner's): the largest class, the pages in the table, and
  the keys whose class holds a topic hub in the control build (product: 0 by construction).

Usage: uv run python scripts/bench_alias.py fixture|copy [--vault <copy>] [--out <json>]
"""

from __future__ import annotations

import argparse
import json
import shutil
import tempfile
from pathlib import Path

from keepfold import alias_table
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.topics import hub_tree
from keepfold.vault import Vault

FIX = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "alias"
WORK = Path(tempfile.gettempdir()) / "keepfold-alias-fx"


def _build(root: Path) -> None:
    shutil.rmtree(root, ignore_errors=True)
    for p in json.loads((FIX / "pages.json").read_text(encoding="utf-8")):
        f = root / p["rel"]
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(f"---\n{p['front']}---\n{p['body']}\n", encoding="utf-8", newline="\n")


def _table(root: Path, control: bool):
    """The alias table of `root`; control=True lets topic hubs in (the pre-fix behaviour)."""
    real = hub_tree.is_hub
    if control:
        hub_tree.is_hub = lambda n: False
    try:
        vault = Vault(root)
        idx = Index(vault, Catalog.load(vault), save=False)
        return idx, alias_table.table_of(idx)
    finally:
        hub_tree.is_hub = real  # the table is built inside table_of above


def fixture() -> dict:
    _build(WORK)
    gold = [
        json.loads(x)
        for x in (FIX / "gold.jsonl").read_text(encoding="utf-8").splitlines()
        if x.strip()
    ]
    idx, prod = _table(WORK, control=False)
    idx2, ctrl = _table(WORK, control=True)
    try:
        rows, hit, pos, amb_abstain, amb_wrong, neg_false, hij, gone = [], 0, 0, 0, 0, 0, 0, 0
        for g in gold:
            top = (prod.titles_for(g["query"]) or [None])[0]
            ctop = (ctrl.titles_for(g["query"]) or [None])[0]
            if g["kind"] == "positive":
                pos += 1
                hit += top == g["gold"]
                if g.get("hijack") and ctop == "Dynamic hub":
                    hij += 1
                    gone += top == g["gold"]
            elif g["kind"] == "ambiguous":
                amb_abstain += top is None
                amb_wrong += top is not None
            else:
                neg_false += top is not None
            rows.append({"query": g["query"], "kind": g["kind"], "product": top, "control": ctop})
        return {
            "positives": pos,
            "hit_at_1": round(hit / pos, 3),
            "hit_count": hit,
            "ambiguous": sum(g["kind"] == "ambiguous" for g in gold),
            "ambiguous_abstain": amb_abstain,
            "ambiguous_wrong": amb_wrong,
            "negatives": sum(g["kind"] == "negative" for g in gold),
            "negative_false_expansions": neg_false,
            "hub_hijacks_control": hij,
            "hub_hijacks_gone_share": round(gone / hij, 3) if hij else None,
            "largest_class": prod.largest(),
            "rows": rows,
        }
    finally:
        idx.close()
        idx2.close()


def copy_mode(vault: Path) -> dict:
    idx, prod = _table(vault, control=False)
    idx2, ctrl = _table(vault, control=True)
    try:
        hub_ids = {i for i, n in idx2._notes.items() if hub_tree.is_hub(n)}
        hub_keys = sum(
            1
            for tier in (ctrl.keys, ctrl.latin, ctrl.initials)
            for k, ids in tier.items()
            if set(ids) & hub_ids
        )
        return {
            "pages_in_table": len(prod.parent),
            "largest_class": prod.largest(),
            "classes_over_max": sum(len(m) > alias_table.MAX_CLASS for m in prod.classes.values()),
            "control_keys_naming_a_hub": hub_keys,
            "product_keys_naming_a_hub": sum(
                1
                for tier in (prod.keys, prod.latin, prod.initials)
                for k, ids in tier.items()
                if any(i in hub_ids for i in ids)
            ),
        }
    finally:
        idx.close()
        idx2.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["fixture", "copy"])
    ap.add_argument("--vault", type=Path)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    res = fixture() if a.mode == "fixture" else copy_mode(a.vault)
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if a.out:
        a.out.write_text(text, encoding="utf-8", newline="\n")
    print(text)


if __name__ == "__main__":
    main()
