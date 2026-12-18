"""Build src/keepfold/assets/zawgyi_z2u.json from google/myanmar-tools' Z2U.js (Apache-2.0).

Usage: uv run python scripts/zawgyi_build.py PATH/TO/Z2U.js

Offline: it reads the file you give it and fetches nothing. Output: a list of phases, each a
list of [pattern, replacement, revisit, start_only] in Python `re` syntax ($1 -> \\g<1>, a final
$ -> \\Z, since JS `$` without the m flag means the end of the string only).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "src" / "keepfold" / "assets" / "zawgyi_z2u.json"
PHASE = re.compile(r"var rules\d+ = \[(.*?)\n  \];", re.DOTALL)
RULE = re.compile(
    r"\{\s*p: RegExp\('\^' \+ '(?P<p>.*?)'\),\s*s: '(?P<s>.*?)',(?P<flags>.*?)\n    \},", re.DOTALL
)
UESC = re.compile(r"\\u([0-9A-Fa-f]{4})")


def unescape(js: str) -> str:
    return UESC.sub(lambda m: chr(int(m.group(1), 16)), js)


def convert(source: str) -> list[list[list]]:
    phases = []
    for block in PHASE.findall(source):
        rules = []
        for m in RULE.finditer(block):
            pattern = "^" + unescape(m["p"])
            pattern = pattern[:-1] + r"\Z" if pattern.endswith("$") else pattern
            repl = re.sub(r"\$(\d)", r"\\g<\1>", unescape(m["s"]))
            rules.append(
                [pattern, repl, int("revisit:" in m["flags"]), int("matchOnStart:" in m["flags"])]
            )
        phases.append(rules)
    return phases


def main() -> None:
    source = Path(sys.argv[1]).read_text("utf-8")
    phases = convert(source)
    assert sum(map(len, phases)) == source.count("p: RegExp"), "a rule was not parsed"
    OUT.write_text(json.dumps(phases, separators=(",", ":")) + "\n", "utf-8", newline="\n")


if __name__ == "__main__":
    main()
