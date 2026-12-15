"""docs/trust/*.md: every claim line names the file or symbol that backs it.

Format: `[claim: path]` or `[claim: path::symbol]`, several joined by `;`. A path is relative to the
repo root and must exist; a symbol must appear in that file's text (a code name or a heading text).
`[claim: n/a]` marks a line that makes no claim about the code (not applicable, or a plain
statement of what Keepfold lacks). `[claim: org]` marks a duty that is the deploying organisation's.
Every table row in the three answer pages needs a marker."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TRUST = ROOT / "docs" / "trust"
PAGES = sorted(TRUST.glob("*.md"))
TABLE_PAGES = [TRUST / n for n in ("ai-caiq.md", "controls.md", "shared-responsibility.md")]
MARK = re.compile(r"\[claim:\s*([^\]]+)\]")
SPECIAL = {"n/a", "org"}


def refs(text: str):
    for m in MARK.finditer(text):
        for ref in m.group(1).split(";"):
            yield ref.strip()


def rows(path: Path):
    """Data rows of the pages' tables: not the header (the line before `| --- |`) or the rule."""
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if not line.startswith("|") or set(line.replace("|", "").strip()) <= {"-", " "}:
            continue
        if i + 1 < len(lines) and set(lines[i + 1].replace("|", "").strip()) <= {"-", " "}:
            continue
        yield path.name, line


def test_pages_exist():
    assert {p.name for p in PAGES} >= {
        "README.md",
        "ai-caiq.md",
        "controls.md",
        "shared-responsibility.md",
    }


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_every_marker_names_something_real(page):
    bad = []
    for ref in refs(page.read_text(encoding="utf-8")):
        if ref in SPECIAL:
            continue
        path, _, symbol = ref.partition("::")
        target = ROOT / path
        if not target.is_file():
            bad.append(f"{ref}: no such file")
        elif symbol and symbol.strip() not in target.read_text(encoding="utf-8", errors="replace"):
            bad.append(f"{ref}: symbol not in file")
    assert bad == []


@pytest.mark.parametrize("page", TABLE_PAGES, ids=lambda p: p.name)
def test_every_table_row_has_a_marker(page):
    bare = [line[:80] for _, line in rows(page) if not MARK.search(line)]
    assert bare == []
    assert any(True for _ in rows(page))


def test_no_certification_is_claimed():
    for page in PAGES:
        text = page.read_text(encoding="utf-8")
        assert "no SOC 2 report and no ISO 27001 certificate" in text, page.name
    # a certificate claim needs a "no" or "not" in the same sentence
    for page in PAGES:
        for sentence in re.split(r"(?<=[.!?])\s+", page.read_text(encoding="utf-8")):
            if re.search(
                r"\b(certified|attested|SOC 2 (compliant|certified))\b", sentence, re.IGNORECASE
            ):
                assert re.search(r"\b(no|not|nothing|never)\b", sentence, re.IGNORECASE), sentence


def test_plain_words():
    for page in PAGES:
        text = page.read_text(encoding="utf-8")
        assert "—" not in text and "–" not in text, f"{page.name}: dash"
        assert "erased" not in re.sub(r"not erased|nothing erased", "", text), page.name


def test_links_resolve():
    link = re.compile(r"\]\(([^)#]+)(?:#[^)]*)?\)")
    for page in PAGES:
        for target in link.findall(page.read_text(encoding="utf-8")):
            if "://" not in target:
                assert (page.parent / target).exists(), f"{page.name}: {target}"
