"""`python -m memlife <gen|run|score|report|verify> ...`: dispatch to each module's main()."""

from __future__ import annotations

import importlib
import sys

COMMANDS = ("gen", "run", "score", "report", "verify")


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in COMMANDS:
        print(f"usage: memlife {{{'|'.join(COMMANDS)}}} [args]", file=sys.stderr)
        return 2
    # lazy: `verify` must work without importing keepfold (run does)
    return importlib.import_module(f"memlife.{argv[0]}").main(argv[1:])


if __name__ == "__main__":
    sys.exit(main())
