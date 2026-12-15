"""NOT run by the test suite. Layer 2 fixture maker (R81 T22): real basic-memory 1.1.0.

Usage (own throwaway venv, never the repo's):
  uv venv bm && uv pip install --only-binary :all: basic-memory==1.1.0
  set BASIC_MEMORY_HOME=<empty dir> BASIC_MEMORY_CONFIG_DIR=<empty dir> HOME=<empty dir>
  python make_real.py <path to bm executable> <project dir (= BASIC_MEMORY_HOME)>
Then copy <project dir>/*.md (not dot folders) to real_vault/. Synthetic data only.
"""

import subprocess
import sys

bm, proj = sys.argv[1], sys.argv[2]

NOTES = [
    (
        "Asha Rao",
        "people",
        "person",
        ["team", "friend"],
        "# Asha Rao\n\n## Observations\n"
        "- [role] Data engineer at Example Labs #work\n"
        "- [preference] Prefers async updates (weekly)\n"
        "- [goal] Finish the migration guide by March\n\n"
        "## Relations\n- works_at [[Example Labs]]\n- mentors [[Ravi Menon]]\n"
        "- see also [[Missing Note]]\n",
    ),
    (
        "Ravi Menon",
        "people",
        "person",
        ["team"],
        "# Ravi Menon\n\n## Observations\n- [role] Junior analyst\n- [skill] SQL and dbt #tools\n\n"
        "## Relations\n- reports_to [[Asha Rao]]\n- [[Use SQLite]]\n",
    ),
    (
        "Example Labs",
        "orgs",
        "organization",
        [],
        "# Example Labs\n\nA small invented lab.\n\n## Observations\n- [fact] Founded in 2019\n\n"
        "## Relations\n- employs [[Asha Rao]]\n",
    ),
    (
        "Use SQLite",
        "decisions",
        "decision",
        ["db"],
        "# Use SQLite\n\n## Observations\n- [decision] Local first, no server\n"
        "- [risk] Single writer\n\n"
        "## Relations\n- decided_by [[Asha Rao]]\n",
    ),
]
for title, d, typ, tags, body in NOTES:
    cmd = [
        bm,
        "tool",
        "write",
        "--title",
        title,
        "--directory",
        d,
        "--note-type",
        typ,
        "--content",
        body,
    ]
    for t in tags:
        cmd += ["--tags", t]
    subprocess.run(cmd, check=True)
print("done; copy the .md files from", proj)
