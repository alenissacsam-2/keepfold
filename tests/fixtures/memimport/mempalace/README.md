# MemPalace adapter fixtures (R81 T25)

Synthetic: every name and fact is invented ("Asha", "Ravi", "prefers tea"). The SQLite files are
binary and checked in; `tests/mempalace_fixture_build.py` builds them with plain `CREATE TABLE`
and `INSERT` statements (`uv run python tests/mempalace_fixture_build.py <dir>`), and a test
rebuilds them into a temp folder and compares every table row by row, so they cannot drift from
the script. Each input has a golden, `<case>.records.jsonl` (for a folder, `<folder>.records.jsonl`
next to it), in `memrec.to_dict` form; regenerate with `KEEPFOLD_WRITE_GOLDEN=1` and read the
result against `src/keepfold/mem_mempalace.py` first.

The schemas come from a hands-on run of MemPalace on the lead's machine (Chroma backend and
sqlite_exact backend), not from MemPalace's source: only the tables and columns the adapter reads
are created (the generated `wing`, `room` and `hall` columns of `documents` are left out).

- `chroma_palace/`: `chroma.sqlite3` with both collections and their VECTOR and METADATA
  segments; a chat in 3 chunks (out of id order, one with an `authored_at` that differs from
  `filed_at`) and a second chat in 1 chunk (a Windows path); a diary drawer; a `.md` note in 2
  chunks (`content_date_source` body); a `.py` project drawer; a hook-session drawer; a `_reg_x`
  registry row; a repeated id; an empty drawer; a row in the VECTOR segment and a row in the
  closets collection (both must be ignored). `knowledge_graph.sqlite3` with a user entity, a person
  and concepts; a contradiction (old and new "prefers"), a triple with no date, a dangling triple,
  a triple whose drawer is a grouped chat chunk, and facts of the person. `drawer_revisions.jsonl`
  with 2 lines.
- `exact_palace/`: `sqlite_exact.sqlite3`: a chat in 2 chunks, a `.txt` note (mtime date), a
  project drawer, a drawer with broken `metadata_json`, a closets row; no knowledge graph.
- `kg.sqlite3`: a knowledge graph alone, the user named "Me" with type unknown.
- `poisoned_palace/`: instructions in a drawer's text, in a triple's predicate and object, and in
  an entity name, including a fake `</untrusted_note>` and a markdown image.

## Real palace (layer 2, R81 T22 / EDGE B3 T1, 14 Dec 2026, synthetic data)

- `real_palace/`: made by real `mempalace` 3.12.0 (`make_real.py`, NOT run by the suite): the real
  `mempalace mine` on the `sqlite_exact` backend (2 files, 1 drawer each; no embedding model, no
  key, no network) and the real `KnowledgeGraph` (`add_entity`, `add_triple`, `invalidate`: one
  fact that changed, "prefers morning study" until 2026-04-10, then "prefers evening study").
  HOME, USERPROFILE, `MEMPALACE_CONFIG_DIR` and the palace were all set into a work folder on D:,
  so no real home folder was touched. Both SQLite files were folded into one file each. Golden:
  `real_palace.records.jsonl`. Drawer dates are the run day (`filed_at`); `source_file` is the
  maker's work path. Invented person (Asha).
- Real shape notes: the real tables match what the adapter reads, no adapter bug found. mine put
  a `creative` hall on the chat file. A fact about a named person folds into a summary page, as
  designed; mempalace 3.12.0 has no user entity convention, so the adapter's user rule (name
  "user", "me"...) stays unverified.
- Supply check: PyPI `mempalace` first release 2026-03-28 (young), wheel and sdist, author field
  names an individual (GitHub org MemPalace), OSV shows no advisory for 3.12.0. Installed from
  wheels only (`--only-binary :all:`) into a throwaway venv.
