"""The Help tab's text, read from the files Keepfold ships.

`_help` gives the `/keepfold help` reference and the guide's glossary table for the blob's `help`
key. Both files are trusted (the wheel's copy, or the checkout's), unlike note text.
"""

from __future__ import annotations

from pathlib import Path

from keepfold import loops
from keepfold.dashboard.export import ASSETS

REPO = Path(__file__).resolve().parents[3]  # a source checkout; installed, assets/help instead
GLOSSARY = "The names, in plain words"  # the GUIDE heading after its number


def _read_help(name: str, *repo_path: str) -> str | None:
    """A help file: the wheel's copy (pyproject force-include), else the checkout's."""
    for path in (ASSETS / "help" / name, REPO.joinpath(*repo_path)):
        if path.is_file():
            return path.read_text(encoding="utf-8")
    return None


def _glossary_rows(guide: str) -> list[str]:
    """The table rows of the guide's glossary section. The heading is matched by name, so
    renumbering the guide's sections cannot lose the glossary."""
    heading = next(
        (
            line[3:].strip()
            for line in guide.splitlines()
            if line.startswith("## ") and line.rstrip().endswith(GLOSSARY)
        ),
        None,
    )
    if not heading:
        return []
    return [
        line for line in loops.section_text(guide, heading).splitlines() if line.startswith("|")
    ]


def _help() -> dict:
    """The `/keepfold help` reference and the GUIDE glossary table (trusted shipped files)."""
    commands = _read_help("help.md", "skills", "keepfold", "modes", "help.md")
    guide = _read_help("GUIDE.md", "docs", "GUIDE.md") or ""
    return {"commands_md": commands, "glossary_md": "\n".join(_glossary_rows(guide)) or None}
