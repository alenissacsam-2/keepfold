"""Check the code-style limits in docs/STYLE.md and hold old code with a ratchet.

Run by CI and by hand (`uv run python scripts/check_style.py`). It counts, per file, how often
each limit is broken (file length, function length, complexity, nesting, positional arguments,
return count, private design ids in comments) and compares the counts with
`scripts/style_baseline.json`.

Rules this script keeps:
- A count that rises, or a new file with violations, fails the run.
- A count that falls also fails, until `--update` rewrites the baseline, so every cleanup stays.
- `--table` prints the totals per metric. `--dup` adds the copied-lines total from jscpd.
TypeScript (web/src) gets the function-length limit only, by a line heuristic for formatted code.
It uses only the standard library; ruff and complexipy run from the project's venv.
"""

import argparse
import ast
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import tokenize
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "scripts" / "style_baseline.json"
WEB_SOURCE = "web/src"  # the TypeScript sources; only function length is measured there
SCOPE = [
    "src",
    "ee/keepfold_business/src",
    "memlife",
    "scripts",
    "installer",
    "sdk",
    "integrations",
]

# the copied-lines total sits in the baseline under this name, next to the per-file counts
DUP_KEY = "(jscpd)"

MAX_MODULE_LINES = 1200
MAX_FUNCTION_LINES = 80
MAX_COGNITIVE = 15
MAX_CYCLOMATIC = 10
MAX_RETURNS = 6
MAX_POSITIONAL = 5
MAX_NESTED_BLOCKS = 4

# Ruff rule code -> the metric name it is counted under.
RUFF_METRICS = {
    "C901": "cyclomatic",
    "PLR0911": "returns",
    "PLR0917": "positional_args",
    "PLR1702": "nested_blocks",
}

# A top-level TypeScript function: `function` at column 0, or a `const` with an arrow on its line.
TS_FUNCTION_START = re.compile(
    r"(?:export\s+)?(?:default\s+)?(?:async\s+)?function\b"
    r"|(?:export\s+)?const\s+\w+.*(?:=>|\bfunction\b)"
)

# Ids from private design notes: one capital letter and one or two digits, dashed letter-digit
# ids, SEARCH plus a number, and section marks. Letters plus digits only, so ordinary words and
# hex colours do not match.
PRIVATE_ID = re.compile(
    r"(?<![-\w])"
    r"(?:[RSGBWHDQ]\d{1,2}[a-z]?|[A-Z]-\d+(?:-\d+)*|SEARCH\d+[a-z]?)"
    r"(?![-\w])"
    r"|SPEC\s*§|§\s*\d"
)
# What follows a noqa mark names a lint rule (B008), not a design id.
NOQA_TAIL = re.compile(r"noqa\b.*")

RUFF_CONFIG = f"""\
line-length = 100
target-version = "py314"
preview = true

[lint]
select = {list(RUFF_METRICS)}

[lint.mccabe]
max-complexity = {MAX_CYCLOMATIC}

[lint.pylint]
max-returns = {MAX_RETURNS}
max-positional-args = {MAX_POSITIONAL}
max-nested-blocks = {MAX_NESTED_BLOCKS}
"""


def scope_paths() -> list[str]:
    """The scope folders that exist in this checkout."""
    return [p for p in SCOPE if (ROOT / p).exists()]


def relative(path: str) -> str:
    """A path as it is written in the baseline: relative to the repo, forward slashes."""
    text = re.sub(r"^[\\/]{2}\?[\\/]", "", path)  # complexipy may prefix Windows paths with //?/
    return Path(os.path.relpath(os.path.join(ROOT, text), ROOT)).as_posix()


def python_files() -> list[Path]:
    """Every Python file in the scope, skipping virtualenvs and build folders."""
    skipped = {".venv", "node_modules", "dist", "build", "__pycache__"}
    found = []
    for folder in scope_paths():
        for path in (ROOT / folder).rglob("*.py"):
            if not skipped.intersection(path.parts):
                found.append(path)
    return sorted(found)


def count_into(counts: dict, path: str, metric: str, amount: int = 1) -> None:
    """Add to one file's count for one metric."""
    file_counts = counts.setdefault(path, {})
    file_counts[metric] = file_counts.get(metric, 0) + amount


# ---- measures that need only the standard library --------------------------------------


def long_functions(tree: ast.AST) -> int:
    """How many functions in a parsed file are longer than the limit."""
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    nodes = [n for n in ast.walk(tree) if isinstance(n, functions)]
    return sum(1 for n in nodes if n.end_lineno - n.lineno + 1 > MAX_FUNCTION_LINES)


def comment_and_docstring_text(source: str, tree: ast.AST) -> list[str]:
    """The comments and docstrings of a file, the places a private id must not appear."""
    texts = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            texts.append(NOQA_TAIL.sub("", token.string))
    owners = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    for node in ast.walk(tree):
        if isinstance(node, owners) and (doc := ast.get_docstring(node, clean=False)):
            texts.append(doc)
    return texts


def count_private_ids(texts: list[str]) -> int:
    """How many private design ids appear in the given texts."""
    return sum(len(PRIVATE_ID.findall(text)) for text in texts)


def measure_python_file(path: Path) -> dict[str, int]:
    """The standard-library measures for one file; a file that does not parse counts nothing."""
    source = path.read_text(encoding="utf-8")
    result = {}
    # One mark per oversized file, not its length: a fix that adds two lines to a big file
    # must not fail the ratchet; splitting the file is what clears the mark.
    if len(source.splitlines()) > MAX_MODULE_LINES:
        result["long_module"] = 1
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return result
    result["long_functions"] = long_functions(tree)
    result["private_ids"] = count_private_ids(comment_and_docstring_text(source, tree))
    return {metric: n for metric, n in result.items() if n}


def ts_files() -> list[Path]:
    """Every TypeScript source of the web app."""
    return sorted(p for p in (ROOT / WEB_SOURCE).rglob("*") if p.suffix in {".ts", ".tsx"})


def ts_function_length(lines: list[str], start: int) -> int:
    """Lines from a function's first line to its closing line (a `}`, `)` or `]` at column 0).

    Heuristic for formatted code: the body is every blank or indented line after the start.
    """
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end][0] in " \t"):
        end += 1
    if end < len(lines) and lines[end][0] in "})]":
        return end - start + 1
    while not lines[end - 1].strip():
        end -= 1
    return end - start


def long_ts_functions(source: str) -> int:
    """How many top-level functions of a TypeScript file are longer than the limit."""
    lines = source.splitlines()
    return sum(
        1
        for i, line in enumerate(lines)
        if TS_FUNCTION_START.match(line) and ts_function_length(lines, i) > MAX_FUNCTION_LINES
    )


def measure_typescript(files: list[Path]) -> dict:
    """Function length for every TypeScript file."""
    counts: dict = {}
    for path in files:
        if n := long_ts_functions(path.read_text(encoding="utf-8")):
            count_into(counts, relative(str(path)), "long_functions", n)
    return counts


def measure_stdlib(files: list[Path]) -> dict:
    """File length, function length and private ids for every file."""
    counts: dict = {}
    for path in files:
        for metric, amount in measure_python_file(path).items():
            count_into(counts, relative(str(path)), metric, amount)
    return counts


# ---- measures that shell out ------------------------------------------------------------


def run_ruff(paths: list[str]) -> list[dict]:
    """Run ruff with the style limits (a temporary config) and return its JSON hits."""
    with tempfile.TemporaryDirectory() as folder:
        config = Path(folder) / "ruff.toml"
        config.write_text(RUFF_CONFIG, encoding="utf-8")
        command = ["ruff", "check", "--config", str(config), "--no-cache"]
        command += ["--output-format", "json", *paths]
        done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    if done.returncode not in (0, 1):
        sys.exit(f"ruff failed:\n{done.stderr}")
    return json.loads(done.stdout or "[]")


def measure_ruff(paths: list[str]) -> dict:
    """Count ruff's complexity, return, argument and nesting hits per file."""
    counts: dict = {}
    for hit in run_ruff(paths):
        metric = RUFF_METRICS.get(hit["code"])
        if metric:
            count_into(counts, relative(hit["filename"]), metric)
    return counts


def run_complexipy(paths: list[str]) -> list[dict]:
    """Run complexipy and return one record per function."""
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "complexipy.json"
        command = ["complexipy", *paths, "--output-format", "json", "--output", str(report)]
        command += ["--quiet", "--exclude", ".venv", "--exclude", "node_modules"]
        done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
        if not report.exists():
            sys.exit(f"complexipy failed:\n{done.stdout}{done.stderr}")
        return json.loads(report.read_text(encoding="utf-8"))


def measure_cognitive(paths: list[str]) -> dict:
    """Count the functions whose cognitive complexity is over the limit, per file."""
    counts: dict = {}
    for record in run_complexipy(paths):
        if record["complexity"] > MAX_COGNITIVE:
            count_into(counts, relative(record["path"]), "cognitive")
    return counts


def measure_duplicates() -> int:
    """Total duplicated lines that jscpd reports (needs node; run only with --dup)."""
    with tempfile.TemporaryDirectory() as folder:
        command = ["npx", "--yes", "jscpd@5.4.3", "--config", ".jscpd.json"]
        command += ["--reporters", "json", "--output", folder, "--silent"]
        done = subprocess.run(
            command,
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            shell=sys.platform == "win32",
        )
        report = Path(folder) / "jscpd-report.json"
        if not report.exists():
            sys.exit(f"jscpd failed:\n{done.stdout}{done.stderr}")
        data = json.loads(report.read_text(encoding="utf-8"))
    return data["statistics"]["total"]["duplicatedLines"]


# ---- baseline and comparison ------------------------------------------------------------


def merge(*parts: dict) -> dict:
    """Combine per-file counts from several measures."""
    merged: dict = {}
    for part in parts:
        for path, metrics in part.items():
            merged.setdefault(path, {}).update(metrics)
    return dict(sorted(merged.items()))


def measure_all() -> dict:
    """All per-file counts, as they would be written to the baseline."""
    paths = scope_paths()
    return merge(
        measure_stdlib(python_files()),
        measure_typescript(ts_files()),
        measure_ruff(paths),
        measure_cognitive(paths),
    )


def load_baseline() -> dict:
    """The saved baseline, or an empty one."""
    if not BASELINE.exists():
        return {"files": {}}
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def save_baseline(files: dict) -> None:
    """Write the baseline file with stable ordering and an LF ending."""
    text = json.dumps({"files": files}, indent=1, sort_keys=True) + "\n"
    BASELINE.write_text(text, encoding="utf-8", newline="\n")


def compare(base: dict, now: dict) -> tuple[list[str], list[str]]:
    """Return (rises, falls) as readable lines, comparing every file and metric."""
    rises, falls = [], []
    for path in sorted(set(base) | set(now)):
        old, new = base.get(path, {}), now.get(path, {})
        for metric in sorted(set(old) | set(new)):
            before, after = old.get(metric, 0), new.get(metric, 0)
            line = f"{path}: {metric} {before} -> {after}"
            if after > before:
                rises.append(line)
            elif after < before:
                falls.append(line)
    return rises, falls


def totals(files: dict) -> Counter:
    """The sum of each metric over all files."""
    total: Counter = Counter()
    for metrics in files.values():
        total.update(metrics)
    return total


def print_table(files: dict) -> None:
    """Print the totals per metric, with the number of files each one touches."""
    print(f"{'metric':<18}{'total':>8}{'files':>8}")
    for metric, total in sorted(totals(files).items()):
        touched = sum(1 for metrics in files.values() if metric in metrics)
        print(f"{metric:<18}{total:>8}{touched:>8}")


def report_changes(rises: list[str], falls: list[str]) -> int:
    """Print what changed and return the exit code."""
    for line in rises:
        print(f"RISE  {line}")
    for line in falls:
        print(f"FALL  {line}")
    if rises:
        print("Style limits got worse. Fix the code; see docs/STYLE.md.")
    if falls:
        print("Counts fell. Run `uv run python scripts/check_style.py --update` and commit it.")
    return 1 if rises or falls else 0


def parse_args() -> argparse.Namespace:
    """The command-line options."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--update", action="store_true", help="rewrite the baseline")
    parser.add_argument("--table", action="store_true", help="print the totals per metric")
    parser.add_argument("--dup", action="store_true", help="also count duplicated lines (jscpd)")
    return parser.parse_args()


def add_duplicates(files: dict, baseline: dict, *, measure: bool) -> None:
    """Add the copied-lines total as a pseudo file; without --dup, keep the baseline's number."""
    if measure:
        files[DUP_KEY] = {"dup_lines": measure_duplicates()}
    elif DUP_KEY in baseline["files"]:
        files[DUP_KEY] = baseline["files"][DUP_KEY]


def main() -> int:
    """Measure, then print the table, update the baseline, or compare with it."""
    args = parse_args()
    files = measure_all()
    baseline = load_baseline()
    add_duplicates(files, baseline, measure=args.dup)
    if args.update:
        save_baseline(files)
        print(f"baseline written: {BASELINE.relative_to(ROOT)}")
        return 0
    if args.table:
        print_table(files)
        return 0
    return report_changes(*compare(baseline["files"], files))


if __name__ == "__main__":
    sys.exit(main())
