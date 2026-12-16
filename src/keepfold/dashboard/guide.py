"""The Help tab's text: the `/keepfold help` reference and the guide's glossary table."""

from __future__ import annotations

from pathlib import Path

from keepfold import (
    loops,
)
from keepfold.dashboard.export import ASSETS

REPO = Path(__file__).resolve().parents[3]  # a source checkout; installed, assets/help instead
GLOSSARY = "The names, in plain words"  # the GUIDE heading after its number


def _read_help(name: str, *repo_path: str) -> str | None:
    """A help file: the wheel's copy (pyproject force-include), else the checkout's."""
    for p in (ASSETS / "help" / name, REPO.joinpath(*repo_path)):
        if p.is_file():
            return p.read_text(encoding="utf-8")
    return None


def _help() -> dict:
    """The `/keepfold help` reference and the GUIDE glossary table (trusted shipped files)."""
    cmds = _read_help("help.md", "skills", "keepfold", "modes", "help.md")
    text = _read_help("GUIDE.md", "docs", "GUIDE.md") or ""
    # match the heading by name, so renumbering the guide's sections can't lose the glossary
    head = next(
        (
            ln[3:].strip()
            for ln in text.splitlines()
            if ln.startswith("## ") and ln.rstrip().endswith(GLOSSARY)
        ),
        None,
    )
    rows = (
        [ln for ln in loops.section_text(text, head).splitlines() if ln.startswith("|")]
        if head
        else []
    )
    return {"commands_md": cmds, "glossary_md": "\n".join(rows) or None}
