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
    """Problems with the TEST_*.sha256 pin files under the data root."""
    errs = []
    for pin in sorted(root.glob("v*/TEST_*.sha256")):
        if not _HEX.fullmatch(pin.read_text(encoding="utf-8").strip()):
            errs.append(f"{pin}: not a sha256")
    return errs


_REQUIRED_KEYS = ("system", "system_version", "adapter_version", "dataset_hash")


def _check_result_line(
    path: Path, n: int, line: str, known: dict[str, str]
) -> tuple[dict | None, str | None]:
    """(record, None) for a good result line, (None, problem) for the first bad one."""
    try:
        record = json.loads(line)
        for key in _REQUIRED_KEYS:
            if not isinstance(record.get(key), str) or not record[key]:
                raise ValueError(f"missing {key}")
    except ValueError as e:
        return None, f"{path}:{n}: {e}"
    if record["dataset_hash"] not in known:
        return None, f"{path}:{n}: dataset_hash {record['dataset_hash']} matches no split here"
    return record, None


def _check_result_totals(path: Path, seen: set, support: set) -> list[str]:
    """Problems that only show once every line has been read."""
    errs = []
    if len(seen) != len({s[0] for s in seen}):
        errs.append(f"{path}: one system has mixed versions or datasets")
    for system in {x[0] for x in seen} - support:
        errs.append(f"{path}: no support line for {system}")
    if not seen:
        errs.append(f"{path}: empty")
    return errs


def check_results(path: Path, known: dict[str, str]) -> list[str]:
    """Every line carries system, versions and a dataset hash that one known split produced."""
    support, seen = set(), set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as e:
        return [f"{path}: {e}"]
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        record, problem = _check_result_line(path, n, line, known)
        if problem:
            return [problem]
        seen.add(tuple(record[key] for key in _REQUIRED_KEYS))
        if record.get("type") == "support":
            support.add(record["system"])
    return _check_result_totals(path, seen, support)


def main(argv: list[str] | None = None) -> int:
    """Run the checks; print `ok ...` per good file, `FAIL ...` to stderr, exit 1 on any problem."""
    parser = argparse.ArgumentParser(prog="memlife verify", description=__doc__.split("\n")[0])
    parser.add_argument("results", nargs="*", help="result JSONL files to check")
    parser.add_argument("--data", default=str(DATA_ROOT), help="data root holding v*/dev")
    args = parser.parse_args(argv)
    root = Path(args.data)
    errs, known = check_pins(root), {}
    splits = sorted(p.parent for p in root.glob("v*/*/MANIFEST.json"))
    if not splits:
        errs.append(f"{root}: no v*/<split>/MANIFEST.json found")
    for split in splits:
        split_hash, split_errs = check_split(split)
        errs += split_errs
        if split_hash and not split_errs:
            known[split_hash] = str(split)
            print(f"ok {split.relative_to(root).as_posix()} {split_hash}")
    for result in args.results:
        errs += check_results(Path(result), known)
        if not any(x.startswith(str(Path(result))) for x in errs):
            print(f"ok {result}")
    for err in errs:
        print(f"FAIL {err}", file=sys.stderr)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
