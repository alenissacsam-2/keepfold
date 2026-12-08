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
