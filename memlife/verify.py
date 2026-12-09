"""`memlife verify`: recompute dataset hashes against MANIFEST.json and check result files.

Stdlib only (no keepfold import), so a stranger can run it before trusting anything else.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

from .gen import dataset_hash

DATA_ROOT = Path(__file__).parent / "data"
_HEX = re.compile(r"[0-9a-f]{64}")


def check_split(split: Path) -> tuple[str | None, list[str]]:
    """(dataset hash from the manifest, problems) for one split directory."""
    try:
        man = json.loads((split / "MANIFEST.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, [f"{split}: cannot read MANIFEST.json ({e})"]
    errs, files = [], {}
    for name, want in sorted(man.get("files", {}).items()):
        try:
            files[name] = (split / name).read_bytes()
        except OSError:
            errs.append(f"{split}: missing {name}")
            continue
        got = hashlib.sha256(files[name]).hexdigest()
        if got != want:
            errs.append(f"{split}: {name} sha256 {got} != manifest {want}")
    for extra in sorted(p.name for p in split.glob("*.json") if p.name != "MANIFEST.json"):
        if extra not in man.get("files", {}):
            errs.append(f"{split}: {extra} is not in MANIFEST.json")
    if not errs and dataset_hash(files) != man.get("dataset_hash"):
        errs.append(f"{split}: recomputed dataset hash {dataset_hash(files)} != manifest")
    return man.get("dataset_hash"), errs


def check_pins(root: Path) -> list[str]:
    errs = []
    for pin in sorted(root.glob("v*/TEST_*.sha256")):
        if not _HEX.fullmatch(pin.read_text(encoding="utf-8").strip()):
            errs.append(f"{pin}: not a sha256")
    return errs


def check_results(path: Path, known: dict[str, str]) -> list[str]:
    """Every line carries system, versions and a dataset hash that one known split produced."""
    errs, support, seen = [], set(), set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as e:
        return [f"{path}: {e}"]
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            r = json.loads(line)
            for k in ("system", "system_version", "adapter_version", "dataset_hash"):
                if not isinstance(r.get(k), str) or not r[k]:
                    raise ValueError(f"missing {k}")
        except ValueError as e:
            errs.append(f"{path}:{n}: {e}")
            break
        if r["dataset_hash"] not in known:
            errs.append(f"{path}:{n}: dataset_hash {r['dataset_hash']} matches no split here")
            break
        seen.add((r["system"], r["system_version"], r["adapter_version"], r["dataset_hash"]))
        if r.get("type") == "support":
            support.add(r["system"])
    if not errs:
        if len(seen) != len({s[0] for s in seen}):
            errs.append(f"{path}: one system has mixed versions or datasets")
        for s in {x[0] for x in seen} - support:
            errs.append(f"{path}: no support line for {s}")
        if not seen:
            errs.append(f"{path}: empty")
    return errs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="memlife verify", description=__doc__.split("\n")[0])
    ap.add_argument("results", nargs="*", help="result JSONL files to check")
    ap.add_argument("--data", default=str(DATA_ROOT), help="data root holding v*/dev")
    a = ap.parse_args(argv)
    root = Path(a.data)
    errs, known = check_pins(root), {}
    splits = sorted(p.parent for p in root.glob("v*/*/MANIFEST.json"))
    if not splits:
        errs.append(f"{root}: no v*/<split>/MANIFEST.json found")
    for s in splits:
        h, e = check_split(s)
        errs += e
        if h and not e:
            known[h] = str(s)
            print(f"ok {s.relative_to(root).as_posix()} {h}")
    for r in a.results:
        errs += check_results(Path(r), known)
        if not any(x.startswith(str(Path(r))) for x in errs):
            print(f"ok {r}")
    for e in errs:
        print(f"FAIL {e}", file=sys.stderr)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
