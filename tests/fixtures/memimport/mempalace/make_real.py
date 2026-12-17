"""NOT run by the test suite. Layer 2 fixture maker (R81 T22 / EDGE B3 T1): real mempalace 3.12.0.

Usage (own throwaway venv, never the repo's):
  uv venv --python 3.12 mp && uv pip install --only-binary :all: mempalace==3.12.0
  python make_real.py <work dir> <out dir>
HOME, USERPROFILE, MEMPALACE_CONFIG_DIR and the palace all point into <work dir>, so no real
home folder is read or written. Real `mempalace mine` on the `sqlite_exact` backend (no embedding
model, no network, no key) and the real `KnowledgeGraph` class. Synthetic data only (Asha).
Writes <out dir>/real_palace/{sqlite_exact.sqlite3,knowledge_graph.sqlite3}.
"""

import os
import sqlite3
import subprocess
import sys

work, out = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
home, cfg, palace, src = (os.path.join(work, d) for d in ("home", "cfg", "palace", "src"))
for d in (home, cfg, src):
    os.makedirs(d, exist_ok=True)
env = dict(
    os.environ, HOME=home, USERPROFILE=home, MEMPALACE_CONFIG_DIR=cfg, MEMPALACE_PALACE_PATH=palace
)
os.environ.update(env)
with open(os.path.join(src, "study_notes.md"), "w", encoding="utf-8") as f:
    f.write(
        "# Study notes\n\nAsha prefers evening study sessions after dinner. "
        "She is preparing for the "
        "GATE exam\nand finds worked examples on Laplace transforms the quickest way to learn.\n"
    )
with open(os.path.join(src, "mock_chat.txt"), "w", encoding="utf-8") as f:
    f.write(
        "> What should I study this week?\nStart with signals and systems, then do two worked "
        "Laplace transform problems.\n\n> I stalled on the inverse transform.\nTry partial "
        "fractions first, then match each term to the table.\n"
    )
# `init` needs no run here: a mempalace.yaml next to the files is all `mine` reads.
with open(os.path.join(src, "mempalace.yaml"), "w", encoding="utf-8") as f:
    f.write("wing: asha\nrooms:\n- name: general\n  description: All project files\n")
subprocess.run(
    [
        sys.executable,
        "-m",
        "mempalace",
        "--palace",
        palace,
        "--backend",
        "sqlite_exact",
        "mine",
        src,
    ],
    env=env,
    stdin=subprocess.DEVNULL,
    check=True,
    timeout=300,
)

from mempalace.knowledge_graph import KnowledgeGraph  # noqa: E402

kg = KnowledgeGraph(db_path=os.path.join(palace, "knowledge_graph.sqlite3"))
kg.add_entity("Asha", "person")
kg.add_triple("Asha", "studies", "signals and systems", valid_from="2026-03-01")
kg.add_triple("Asha", "prefers", "morning study", valid_from="2026-03-01")
kg.invalidate("Asha", "prefers", "morning study", ended="2026-04-10")
kg.add_triple("Asha", "prefers", "evening study", valid_from="2026-04-10")
kg.add_triple("Asha", "preparing_for", "GATE exam", valid_from="2026-03-15")

dest = os.path.join(out, "real_palace")
os.makedirs(dest, exist_ok=True)
for f in ("sqlite_exact.sqlite3", "knowledge_graph.sqlite3"):  # backup folds the WAL in
    s, d = sqlite3.connect(os.path.join(palace, f)), sqlite3.connect(os.path.join(dest, f))
    s.backup(d)
    d.execute("PRAGMA journal_mode=DELETE")
    d.execute("VACUUM")
    d.close()
    s.close()
