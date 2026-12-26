"""No code builds a page's path from a legacy kind folder: a vault in the rooms layout keeps its
pages in `4-knowledge/concepts/`, so `root / "concepts"` or `rel.startswith("concepts/")` would miss
them. Paths come from `Vault.path_for`, `dirs`, `home` and `logical`. The allow-list holds the code
that builds its own legacy vaults (red team, evals, the Cortex move), the old-layout templates and
the places that name a folder only to show it."""

import re
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "keepfold"
FOLDERS = (
    "concepts|areas|domains|mistakes|problems|assessments|applications|tracks|sessions|me|"
    "resources|notes|projects|decisions|journal|loops|people|rollups"
)
JOIN = re.compile(rf'/ "({FOLDERS})"(?!\s*/\s*"?[a-z]*\.json)')
PREFIX = re.compile(rf'startswith\(\(?"({FOLDERS})/')
ALLOWED = {
    "redteam.py",  # builds its own legacy vault
    "chat_eval.py",
    "migrate.py",  # the Cortex move, before rooms
    "chats.py",  # ~/.claude/projects/<x>/sessions, not a vault
    "zotero.py",
    "ask.py",  # `me/` prefixes of index keys (page_key: logical folder names)
    "export_notes.py",  # the same, over logical paths
    "sync_resolve.py",
    "prime_hook.py",  # RELATED_DIRS over page_key
    "life_sources.py",
    "finish_stage.py",  # page_key prefixes
    "vector_fill.py",
    "loop_eval.py",  # its own legacy temp vault, keys by logical
    "scaffold.py",  # `me/<page>.md` labels of the starter pages, written through path_for
    "study.py",
    "engine.py",
    "xray.py",  # `me/<page>` ids
    "spaces.py",  # `me/` and folder rules over logical() paths
}


def test_no_source_file_joins_a_legacy_folder_to_a_path():
    bad = []
    for p in sorted(SRC.rglob("*.py")):
        if p.name in ALLOWED:
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if JOIN.search(line) or PREFIX.search(line):
                bad.append(f"{p.relative_to(SRC).as_posix()}:{n}: {line.strip()}")
    assert not bad, "\n".join(bad)
