"""docs/CLAIMS.md and docs/CORRECTIONS.md: every public quantitative claim in README.md and
memlife/README.md has a ledger row quoting it (or an explicit reasoned ignore), every cited
verified-source path exists, and the parser is checked on tiny inline examples."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLAIMS_PATH = ROOT / "docs" / "CLAIMS.md"
CORRECTIONS_PATH = ROOT / "docs" / "CORRECTIONS.md"

CLAIM_RE = re.compile(
    r"""
    (?<![\w.])(?:
        \.\d{2,4}(?!\d|\.\d)
      | 0\.\d{2,4}(?!\d|\.\d)
      | \d+\.\d{3,4}(?!\d|\.\d)
      | \d{1,3}(?:,\d{3})*(?:\.\d+)?\s*%
      | \d{1,3}(?:,\d{3})*(?:\.\d+)?\s*(?:ms|s)\b
      | \d+(?:\.\d+)?x\b
      | \d{1,3}(?:,\d{3})*\s+(?:pages|notes|questions|tools|languages)\b
    )
    """,
    re.VERBOSE | re.IGNORECASE,
)
URL_OR_LINK = re.compile(r"\]\([^)]*\)|https?://\S+")
ENFORCED_FILES = ("README.md", "memlife/README.md")
VALID_STATUSES = {"verified-source", "unsourced"}


@dataclass(frozen=True)
class LedgerRow:
    claim_id: str
    claim: str
    location: str
    file: str
    value: str
    source: str
    command: str
    dataset: str
    measured: str
    status: str


def scan_claims(text: str, relpath: str) -> list[tuple[str, int, str]]:
    """Return [(relpath, line_no, value)] for claim-like numbers outside code/comments."""
    out: list[tuple[str, int, str]] = []
    in_code = False
    in_comment = False
    for line_no, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        if "<!--" in line and "-->" not in line and not stripped.startswith("<!-- numbers:"):
            in_comment = True
            continue
        if in_comment:
            if "-->" in line:
                in_comment = False
            continue
        cleaned = URL_OR_LINK.sub(" ", line)
        for m in CLAIM_RE.finditer(cleaned):
            out.append((relpath, line_no, m.group(0).strip()))
    return out


def doc_files(root: Path = ROOT) -> list[Path]:
    """The markdown docs covered by the claims ledger."""
    files = [root / "README.md", root / "memlife" / "README.md"]
    files.extend(
        p
        for p in sorted((root / "docs").glob("*.md"))
        if p.name not in {"CLAIMS.md", "CORRECTIONS.md"}
    )
    bench = root / "docs" / "benchmarks"
    if bench.is_dir():
        files.extend(sorted(bench.glob("*.md")))
    return [p for p in files if p.is_file()]


def parse_ignores(ledger_text: str) -> dict[tuple[str, str], str]:
    """Parse the fenced ```ledger-ignore block into {(file, value): reason}."""
    m = re.search(r"```ledger-ignore\r?\n(.*?)\r?\n```", ledger_text, flags=re.DOTALL)
    if not m:
        return {}
    ignores: dict[tuple[str, str], str] = {}
    for raw in m.group(1).splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        assert ":" in line and "#" in line, (
            f"ledger-ignore line must be 'file: value # reason': {line}"
        )
        entry, reason = line.split("#", 1)
        assert reason.strip(), f"ledger-ignore entry needs a non-empty reason: {line}"
        file_part, val_part = entry.split(":", 1)
        ignores[(file_part.strip(), val_part.strip())] = reason.strip()
    return ignores


def parse_rows(ledger_text: str) -> list[LedgerRow]:
    """Parse ledger table rows from CLAIMS.md text."""
    rows: list[LedgerRow] = []
    in_code = False
    for line in ledger_text.splitlines():
        s = line.strip()
        if s.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not s.startswith("|"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) != 9:
            continue
        if cells[0] == "ID" or set(cells[0]) <= {"-", " "}:
            continue
        claim_id, claim, location, value, source, command, dataset, measured, status = cells
        loc_file = location.split(":", 1)[0].strip().strip("`")
        rows.append(
            LedgerRow(
                claim_id=claim_id,
                claim=claim,
                location=location.strip("`"),
                file=loc_file,
                value=value.strip("`"),
                source=source,
                command=command,
                dataset=dataset,
                measured=measured,
                status=status.strip("`"),
            )
        )
    return rows


def check_ledger(
    docs: list[tuple[str, str]],
    ledger_text: str,
    enforced: tuple[str, ...] = ENFORCED_FILES,
) -> list[str]:
    """Return error strings for every enforced claim lacking a row or ignore entry."""
    ignores = parse_ignores(ledger_text)
    rows = parse_rows(ledger_text)
    covered = {(r.file, r.value) for r in rows if r.value and r.value in r.claim}
    missing: list[str] = []
    for rel, text in docs:
        claims = scan_claims(text, rel)
        if rel not in enforced:
            continue
        for _, line_no, val in claims:
            key = (rel, val)
            if key in ignores or key in covered:
                continue
            missing.append(f"{rel}:{line_no}: unlisted claim {val!r}")
    return missing


def test_enforced_claims_have_ledger_rows():
    ledger_text = CLAIMS_PATH.read_text(encoding="utf-8")
    docs = [(p.relative_to(ROOT).as_posix(), p.read_text(encoding="utf-8")) for p in doc_files()]
    assert {rel for rel, _ in docs} >= set(ENFORCED_FILES)
    missing = check_ledger(docs, ledger_text)
    assert not missing, "\n".join(missing)


def test_ledger_rows_and_sources_are_valid():
    ledger_text = CLAIMS_PATH.read_text(encoding="utf-8")
    ignores = parse_ignores(ledger_text)
    assert ignores, "expected reasoned entries in ledger-ignore"
    rows = parse_rows(ledger_text)
    assert len(rows) >= 150
    seen_ids: set[str] = set()
    for r in rows:
        assert re.fullmatch(r"C\d{3,}", r.claim_id), f"bad ID: {r.claim_id}"
        assert r.claim_id not in seen_ids, f"duplicate ID: {r.claim_id}"
        seen_ids.add(r.claim_id)
        assert r.claim and r.value and r.value in r.claim, (
            f"{r.claim_id}: value {r.value!r} not in claim"
        )
        assert ":" in r.location and (ROOT / r.file).is_file(), (
            f"{r.claim_id}: bad location {r.location}"
        )
        assert r.status in VALID_STATUSES, f"{r.claim_id}: bad status {r.status!r}"
        if r.status == "verified-source":
            paths = [p.strip().strip("`") for p in r.source.split(",") if p.strip()]
            assert paths and paths != ["—"], f"{r.claim_id}: verified-source needs a source path"
            for p in paths:
                assert (ROOT / p).exists(), f"{r.claim_id}: missing source path {p!r}"
        else:
            assert r.source == "—", f"{r.claim_id}: unsourced row should have '—' source"


def test_claims_and_corrections_are_linked():
    assert CORRECTIONS_PATH.is_file()
    assert "Policy" in CORRECTIONS_PATH.read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    filemap = (ROOT / "filemap.md").read_text(encoding="utf-8")
    for doc in ("docs/CLAIMS.md", "docs/CORRECTIONS.md"):
        assert f"]({doc})" in readme, f"README.md missing link to {doc}"
        assert doc in filemap, f"filemap.md missing {doc}"


def test_inline_parser_examples():
    sample_doc = [
        (
            "README.md",
            "Fast scores 0.835 at 12 ms across 100 pages (95% pass, 3x speedup).\n",
        )
    ]
    empty_ledger = (
        "| ID | Claim | Location | Value | Source | Command | Dataset | Measured | Status |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
    )
    missing = check_ledger(sample_doc, empty_ledger, enforced=("README.md",))
    assert len(missing) == 5, missing

    covered_ledger = (
        "```ledger-ignore\n"
        "README.md: 3x  # speed ratio example ignored\n"
        "```\n\n"
        "| ID | Claim | Location | Value | Source | Command | Dataset | Measured | Status |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
        '| C001 | "Fast scores 0.835" | `README.md:1` | `0.835` | `scripts/bench_search.py` '
        "| `uv run python scripts/bench_search.py` | bench | — | `verified-source` |\n"
        '| C002 | "at 12 ms" | `README.md:1` | `12 ms` | `scripts/bench_search.py` '
        "| `uv run python scripts/bench_search.py` | bench | — | `verified-source` |\n"
        '| C003 | "across 100 pages" | `README.md:1` | `100 pages` '
        "| — | — | — | — | `unsourced` |\n"
        '| C004 | "95% pass" | `README.md:1` | `95%` | — | — | — | — | `unsourced` |\n'
    )
    assert check_ledger(sample_doc, covered_ledger, enforced=("README.md",)) == []


def test_ledger_line_references_hold_their_quote():
    sys.path.insert(0, str(ROOT / "scripts"))
    import claims_lines

    wrong = claims_lines.wrong_refs(
        claims_lines.check_refs(CLAIMS_PATH.read_text(encoding="utf-8"))
    )
    assert not wrong, (
        "\n".join(f"{p.claim_id} {p.location}: {p.message}" for p in wrong)
        + "\nfix with: uv run python scripts/claims_lines.py --fix"
    )
