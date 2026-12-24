"""The files a new vault starts with: its folders, the .gitignore, the Obsidian colour groups
and bases, and the about-me page templates.

`keepfold.cli.scaffold` writes them; other code reads the constants through `keepfold.cli`
(`ME_PAGES`, `GITIGNORE`, `COLOR_GROUPS`). Data only, no logic.
"""

from __future__ import annotations

import re

from keepfold.vault import CHAT_ARCHIVE, PRIVATE_BROWSE_DIR, Vault

# a new rooms vault starts with these folders; each room folder is made on its first page
ROOM_SECTIONS = (Vault.ROOM_DIRS["me"], "events", ".keepfold", "raw")

SECTIONS = (
    "me",
    "tracks",
    "concepts",
    "areas",
    "domains",
    "mistakes",
    "problems",
    "assessments",
    "applications",
    "sessions",
    "events",
    ".keepfold",
    "resources",
    "notes",
    "projects",
    "decisions",
    "loops",
    "raw",
)


PRE_PUSH = "#!/bin/sh\necho 'keepfold: this vault is local only; push refused.' >&2\nexit 1\n"


WORKSPACE_IGNORE = ".obsidian/workspace*.json"


PRIVATE_BROWSE_IGNORE = PRIVATE_BROWSE_DIR + "/"  # private browsing never enters git


CHAT_ARCHIVE_IGNORE = CHAT_ARCHIVE + "/"  # imported AI chats never enter git
ROOM_CHAT_IGNORE = Vault.ROOM_CHATS + "/"  # the same, in the rooms layout


TMP_IGNORE = ".*.tmp"  # a crash's leftover vault._atomic_write temp file never enters git


FORMAT_KEEP = "!.keepfold/format.json"  # the format stamp is in the vault's history


GITIGNORE = (
    f".keepfold/*\n!.keepfold/config.yaml\n{FORMAT_KEEP}\n{WORKSPACE_IGNORE}\n"
    f"{PRIVATE_BROWSE_IGNORE}\n{CHAT_ARCHIVE_IGNORE}\n{TMP_IGNORE}\n"
)
ROOMS_GITIGNORE = GITIGNORE.replace(
    CHAT_ARCHIVE_IGNORE + "\n", f"{CHAT_ARCHIVE_IGNORE}\n{ROOM_CHAT_IGNORE}\n"
)


OLD_COLOR_GROUPS = [
    ("[keepfold_status:solid]", "1D9E75"),
    ("[keepfold_status:learning]", "BA7517"),
    ("[keepfold_status:needs_refresh]", "993556"),
    ("path:domains", "7F77DD"),
    ("path:areas", "888780"),
    ("path:projects", "7F77DD"),
    ("path:resources", "888780"),
    ("path:notes", "888780"),
    ("path:decisions", "888780"),
]  # before v6: init upgrades only these


COLOR_GROUPS = [  # first match wins in Obsidian, so the order matters
    ("file:my-topic-map", "FFFFFF"),
    ("tag:#topic", "F472B6"),
    ('path:"me/" OR path:"people/"', "FDE68A"),
    ("[keepfold_status:solid]", "22C55E"),
    ("[keepfold_status:needs_refresh]", "F59E0B"),
    ("[keepfold_status:learning]", "3B82F6"),
    ("[keepfold_status:unverified]", "22D3EE"),
    ("[keepfold_status:not_started]", "475569"),
    ('path:"domains/"', "8B5CF6"),
    ('path:"areas/"', "2DD4BF"),
    ('path:"problems/"', "FB923C"),
    ('path:"mistakes/"', "EF4444"),
    ('path:"assessments/" OR path:"applications/"', "FACC15"),
    ('path:"projects/"', "84CC16"),
    ('path:"decisions/"', "10B981"),
    ('path:"journal/"', "C4B5FD"),
    ('path:"notes/"', "A78BFA"),
    ('path:"loops/"', "FDBA74"),
    ('path:"resources/"', "5B4636"),
    ('path:"sessions/" OR path:"events/" OR path:"views/" OR path:"raw/"', "3F3F46"),
    ("file:index OR file:inbox OR file:log OR file:Today OR file:BRIEF", "E2E8F0"),
]


BASES = {
    "views/Due.base": """filters:
  and:
    - file.inFolder("concepts")
    - keepfold_next <= today()
views:
  - type: table
    name: Due
    order:
      - file.name
      - keepfold_status
      - keepfold_next
    sort:
      - property: keepfold_next
        direction: ASC
""",
    "views/Weak.base": """filters:
  and:
    - file.inFolder("concepts")
    - or:
        - keepfold_status == "learning"
        - keepfold_status == "needs_refresh"
views:
  - type: table
    name: Weak
    order:
      - file.name
      - keepfold_status
      - keepfold_next
""",
    "views/Projects.base": """filters:
  and:
    - file.inFolder("projects")
views:
  - type: table
    name: Projects
    groupBy:
      property: status
      direction: ASC
    order:
      - file.name
      - status
      - summary
      - stack
""",
    "views/Resources.base": """filters:
  and:
    - file.inFolder("resources")
views:
  - type: table
    name: Resources
    groupBy:
      property: status
      direction: ASC
    order:
      - file.name
      - status
      - resource_type
      - summary
""",
    "views/Mistakes.base": """filters:
  and:
    - file.inFolder("mistakes")
views:
  - type: table
    name: Mistakes
    order:
      - file.name
      - file.mtime
    sort:
      - property: file.mtime
        direction: DESC
""",
}


# legacy folder name -> its room folder (the kind folders of the old layout, as Obsidian shows them)
_ROOM_OF_FOLDER = {Vault.KIND_DIRS[k]: room for k, room in Vault.ROOM_DIRS.items()}
# a base file's room, by its name: the room of the pages it lists
_BASE_ROOM = {
    "Due": "4-knowledge",
    "Weak": "4-knowledge",
    "Mistakes": "4-knowledge",
    "Projects": "3-projects",
    "Resources": "8-episodes",
}


def color_groups(rooms: bool) -> list[tuple[str, str]]:
    """The graph colour groups of the layout. In the rooms layout each `path:"folder/"` names its
    full room path (`3-projects/decisions/`), because Obsidian's `path:` matches any part of a
    path: a bare `projects/` would also paint `3-projects/decisions/`. `views/` has no folder
    there (the bases sit in their rooms)."""
    if not rooms:
        return COLOR_GROUPS

    def room(m: re.Match) -> str:
        return f'path:"{_ROOM_OF_FOLDER.get(m[1], m[1])}/"'

    return [
        (re.sub(r' OR path:"views/"', "", re.sub(r'path:"([\w-]+)/"', room, q)), color)
        for q, color in COLOR_GROUPS
    ]


def bases(rooms: bool) -> dict[str, str]:
    """The Obsidian bases by vault-relative path: `views/<Name>.base` in the old layout, beside
    their pages in the rooms layout (`4-knowledge/Due.base`), filtering the room folders."""
    if not rooms:
        return BASES
    out = {}
    for rel, text in BASES.items():
        name = rel.removeprefix("views/").removesuffix(".base")
        text = re.sub(
            r'inFolder\("(\w+)"\)', lambda m: f'inFolder("{_ROOM_OF_FOLDER[m[1]]}")', text
        )
        out[f"{_BASE_ROOM[name]}/{name}.base"] = text
    return out


def _page(summary: str, *headings: str, intro: str = "") -> str:
    body = "".join(f"\n## {h}\n" for h in headings)
    return f"---\nsummary: {summary}\n---\n\n# {summary}\n{intro}{body}"


CLAIM_TAIL = ("Past", "Not me")  # v5 F1: reserved on every claim page, never served


ME_PAGES = {
    "me/profile.md": _page("Who I am", "Background", "Current focus", *CLAIM_TAIL),
    "me/teaching-contract.md": _page(
        "How to teach me", "Core rules", intro="\nAsk before you teach. Keep answers short.\n"
    )
    + (
        "\n- Ask a closed-book question before explaining.\n\n## Domain overrides\n\n"
        "<!-- Add `### <domain id>` subsections (e.g. `### math`); only matching ones load. -->\n"
    ),
    "me/preferences.md": _page(
        "My preferences",
        "Coding",
        "Communication",
        "Learning",
        "Workflow",
        "Environment",
        "Career",
        "Personal",
        *CLAIM_TAIL,
    ),
    "me/goals.md": _page("My goals", "Now", "Later", *CLAIM_TAIL),
    "me/setup.md": _page("My setup", "Hardware", "Software", *CLAIM_TAIL),
    "me/personality.md": _page(
        "How I tick",
        "Values",
        "How I think",
        "How I decide",
        "Strengths",
        "Growth edges",
        "Communication",
        "Energy and routines",
        *CLAIM_TAIL,
        intro="\nOne line per entry: `- <trait> — seen: <evidence> (confirmed YYYY-MM-DD)`.\n",
    ),
    "me/portrait.md": _page(
        "My monthly portrait",
        intro="\nOne `## YYYY-MM` section per month, drafted by the assistant and approved by "
        "me.\n",
    ),
    "me/core.md": _page(  # prime.core_lines: pinned, first in every prime
        "Always about me",
        "Core",
        *CLAIM_TAIL,
        intro="\nPinned: every chat starts with these lines, word for word, ahead of "
        "everything else (500 characters in all; a line that does not fit is left out "
        "whole). Only lines you write or confirm count.\n",
    ),
    "me/voice.md": _page(  # PHASE4 V2: served only by keepfold_as_me
        "How I write",
        "Everyone",
        *CLAIM_TAIL,
        intro="\nStyle rules per audience: one `## <audience>` section each (professor, friend, "
        'people/<slug>), e.g. `- Formal greeting, at most 5 sentences, signs "Regards"`.'
        "\n",
    ),
}
