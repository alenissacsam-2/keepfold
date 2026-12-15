"""Command line of the generator: `python -m memlife.gen --seed <s> --out <dir>`."""

import argparse
import json
import sys
from pathlib import Path

from .constants import VERSIONS, WORLDS_PER_FORM
from .dataset import generate


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="memlife.gen", description="MemLife dataset generator.")
    ap.add_argument("--seed", help="the seed string")
    ap.add_argument(
        "--seed-file", help="read the seed from this file (keeps it off the command line)"
    )
    ap.add_argument("--out", required=True)
    ap.add_argument("--worlds-per-form", type=int, default=WORLDS_PER_FORM)
    ap.add_argument(
        "--reveal", action="store_true", help="write the seed into MANIFEST.json (dev split)"
    )
    ap.add_argument(
        "--version",
        type=int,
        choices=VERSIONS,
        default=1,
        help="2 adds S17 and S18; 3 is 2 with hand-written code-mixed hi-roman and ml-roman; "
        "4 adds S20 procedural lessons; 5 moves forget requests off sessions that hold other facts",
    )
    a = ap.parse_args(argv)
    seed = a.seed if a.seed is not None else Path(a.seed_file).read_text(encoding="utf-8").strip()
    files = generate(seed, a.worlds_per_form, a.reveal, a.version)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (out / name).write_bytes(data)
    print(f"dataset_hash {json.loads(files['MANIFEST.json'])['dataset_hash']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
