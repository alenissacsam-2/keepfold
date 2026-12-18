"""Check and fix the `path:N` line references in docs/CLAIMS.md.

Every ledger row names a file and a line, like `README.md:30`, and quotes the claim. The right
line is the one in that file where the quote starts (whitespace collapsed). Files move, so the
numbers drift. `tests/test_claims_ledger.py` calls `check_refs`; run `--fix` to repair the drift.

Usage: `uv run python scripts/claims_lines.py --check` (exit 1 on a wrong reference) or `--fix`.
A row whose quote is not in its file, or whose location lists several lines, is listed and
never rewritten, and it does not fail `--check`.
"""

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLAIMS = ROOT / "docs" / "CLAIMS.md"
LOCATION = re.compile(r"`([^`:]+):(\d+)(?:-(\d+))?`")  # one file, one line or one range


@dataclass(frozen=True)
class Problem:
    claim_id: str
    location: str
    message: str
    fixed: str = ""  # the corrected location, empty when the row cannot be placed


def collapse(text: str) -> tuple[str, list[int]]:
    """Return the text with whitespace runs as one space, and the source line of each char."""
    out: list[str] = []
    lines: list[int] = []
    for number, line in enumerate(text.split("\n"), 1):
        for word in line.split():
            if out:
                out.append(" ")
                lines.append(number)
            out.append(word)
            lines.extend([number] * len(word))
    return "".join(out), lines


def quote_lines(text: str, quote: str) -> list[int]:
    """Return the line where each occurrence of the quote starts."""
    flat, lines = collapse(text)
    needle = " ".join(quote.split(" ... ")[0].split())  # " ... " joins separate pieces of text
    found = []
    start = flat.find(needle) if needle else -1
    while start != -1:
        found.append(lines[start])
        start = flat.find(needle, start + 1)
    return found


def quote_of(cell: str) -> str:
    """Return the text between the first and last double quote (a note may follow the quote)."""
    inner = cell[1 : cell.rfind('"')] if cell.startswith('"') and cell.count('"') > 1 else cell
    return inner.strip()


def ledger_rows(ledger_text: str) -> list[tuple[str, str, str]]:
    """Return (claim_id, quote, location) for each ledger table row."""
    rows = []
    for line in ledger_text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 9 and re.fullmatch(r"C\d{3,}", cells[0]):
            rows.append((cells[0], quote_of(cells[1]), cells[2]))
    return rows


def check_row(claim_id: str, quote: str, location: str) -> Problem | None:
    """Return a Problem when the location is wrong, None when it holds the quote."""
    match = LOCATION.fullmatch(location)
    if not match:
        return Problem(claim_id, location, "several lines in one location, check by hand")
    path = ROOT / match.group(1)
    old = int(match.group(2))
    end = int(match.group(3) or old)
    found = quote_lines(path.read_text(encoding="utf-8"), quote)
    if not found:
        return Problem(claim_id, location, f"quote not in {match.group(1)}: {quote[:60]!r}")
    if any(old <= n <= end for n in found):
        return None
    new = min(found, key=lambda n: abs(n - old))
    fixed = f"`{match.group(1)}:{new}" + (f"-{new + end - old}" if match.group(3) else "") + "`"
    return Problem(claim_id, location, f"line {new} holds the quote", fixed)


def check_refs(ledger_text: str) -> list[Problem]:
    """Return one Problem per ledger row whose line reference is wrong or cannot be placed."""
    problems = (check_row(*row) for row in ledger_rows(ledger_text))
    return [p for p in problems if p]


def wrong_refs(problems: list[Problem]) -> list[Problem]:
    """Keep the rows whose quote is in the file but at another line (the fixable ones)."""
    return [p for p in problems if p.fixed]


def apply_fixes(ledger_text: str, problems: list[Problem]) -> str:
    """Rewrite each wrong location inside its own ledger row."""
    fixes = {p.claim_id: p for p in wrong_refs(problems)}
    out = []
    for line in ledger_text.split("\n"):
        cell = line.split("|")[1].strip() if line.startswith("| C") else ""
        problem = fixes.get(cell)
        if problem:
            line = line.replace(problem.location, problem.fixed, 1)
        out.append(line)
    return "\n".join(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="list wrong references, exit 1")
    mode.add_argument("--fix", action="store_true", help="rewrite wrong line numbers in place")
    args = parser.parse_args()
    text = CLAIMS.read_text(encoding="utf-8")
    problems = check_refs(text)
    for p in problems:
        print(f"{p.claim_id} {p.location}: {p.message}" + (f" -> {p.fixed}" if p.fixed else ""))
    if args.fix:
        CLAIMS.write_text(apply_fixes(text, problems), encoding="utf-8", newline="\n")
        print(f"fixed {len(wrong_refs(problems))}")
        return 0
    return 1 if wrong_refs(problems) else 0


if __name__ == "__main__":
    sys.exit(main())
