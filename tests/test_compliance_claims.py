"""docs/COMPLIANCE.md: every row names the file or symbol that backs it.

Same marker format as tests/test_trust_claims.py: `[claim: path]` or `[claim: path::symbol]`,
several joined by `;`. `n/a` and `org` carry no code claim. A row marked Covered or Partly needs
at least one real reference. A row marked Not covered or Deployer's duty must not name code as if
it did the duty, so it may carry only `n/a`, `org` or SECURITY.md."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "docs" / "COMPLIANCE.md"
MARK = re.compile(r"\[claim:\s*([^\]]+)\]")
SPECIAL = {"n/a", "org"}
STATUS = ("Covered", "Partly", "Not covered", "Deployer's duty")


def refs(text: str):
    for m in MARK.finditer(text):
        for ref in m.group(1).split(";"):
            yield ref.strip()


def law_rows():
    """Rows of the two law tables: five cells, the third is a status word."""
    for line in PAGE.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) == 5 and cells[2] in STATUS:
            yield cells


def test_the_page_says_it_is_a_draft():
    text = PAGE.read_text(encoding="utf-8")
    assert "Draft for legal review. Not legal advice." in text.splitlines()[2]


def test_every_marker_names_something_real():
    bad = []
    for ref in refs(PAGE.read_text(encoding="utf-8")):
        if ref in SPECIAL:
            continue
        path, _, symbol = ref.partition("::")
        target = ROOT / path
        if not target.is_file():
            bad.append(f"{ref}: no such file")
        elif symbol and symbol.strip() not in target.read_text(encoding="utf-8", errors="replace"):
            bad.append(f"{ref}: symbol not in file")
    assert bad == []


def test_every_duty_row_is_filled_and_marked():
    rows = list(law_rows())
    assert len(rows) >= 50
    for duty, source, _status, what, backing in rows:
        assert duty and source and what, f"empty cell: {duty[:60]}"
        assert MARK.search(backing), f"no marker: {duty[:60]}"


@pytest.mark.parametrize("status", ["Covered", "Partly"])
def test_covered_rows_cite_code(status):
    rows = [r for r in law_rows() if r[2] == status]
    assert rows
    for duty, _, _, _, backing in rows:
        real = [r for r in refs(backing) if r not in SPECIAL]
        assert real, f"{status} row has no code reference: {duty[:60]}"


@pytest.mark.parametrize("status", ["Not covered", "Deployer's duty"])
def test_open_rows_claim_no_code(status):
    rows = [r for r in law_rows() if r[2] == status]
    assert rows
    for duty, _, _, _, backing in rows:
        for r in refs(backing):
            assert r in SPECIAL or r == "SECURITY.md", f"{status} row cites code: {duty[:60]}"


def test_duties_the_brief_names_have_a_row():
    text = " ".join(" ".join(r[:2]) for r in law_rows())
    for word in (
        "Notice",
        "Consent",
        "grievance",
        "nominate",
        "Breach",
        "children",
        "Significant Data Fiduciary",
        "outside India",
        "Right to correction",
        "Right to erasure",
        "Right of access",
        "portability",
        "Right to object",
        "Data protection by design",
        "Processor contract",
        "Records of processing",
        "Security of processing",
        "impact assessment",
        "Transfers to third countries",
        "Storage limitation",
        "Lawful basis",
        "Breach notice to the authority",
    ):
        assert word.lower() in text.lower(), word


def test_no_certification_is_claimed():
    text = PAGE.read_text(encoding="utf-8")
    assert "does not say that Keepfold, or anyone who runs it, complies" in text
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if re.search(r"\b(certified|attested|compliant|certification)\b", sentence, re.IGNORECASE):
            assert re.search(r"\b(no|not|nothing|never|does not)\b", sentence, re.IGNORECASE), (
                sentence
            )


def test_plain_words():
    text = PAGE.read_text(encoding="utf-8")
    assert "—" not in text and "–" not in text, "dash"
    assert "erased" not in re.sub(r"not erased|nothing erased", "", text)


def test_linked_from_trust_readme_and_filemap():
    assert "../COMPLIANCE.md" in (ROOT / "docs" / "trust" / "README.md").read_text(encoding="utf-8")
    assert "docs/COMPLIANCE.md" in (ROOT / "filemap.md").read_text(encoding="utf-8")


def test_links_resolve():
    link = re.compile(r"\]\(([^)#]+)(?:#[^)]*)?\)")
    for target in link.findall(PAGE.read_text(encoding="utf-8")):
        if "://" not in target:
            assert (PAGE.parent / target).exists(), target
