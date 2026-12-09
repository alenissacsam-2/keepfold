# COGX adapter fixtures (R81 T10)

Hand-written and synthetic (invented names, no real data). Shapes follow Cognee's
`cognee/modules/migration/cogx.py` (COGX 0.2, read at `main`, 9 Dec 2026): a folder with
`manifest.json` and `documents.jsonl`, `episodes.jsonl`, `entities.jsonl`, `facts.jsonl`,
`memories.jsonl`, `memory_blocks.jsonl`, `nodes.jsonl` (and `permissions.json`, never read).
Each input has a golden `<case>.records.jsonl` in `memrec.to_dict` form; regenerate with
`KEEPFOLD_WRITE_GOLDEN=1` only after reading the golden against `src/keepfold/mem_cogx.py`.

- `archive/`: one of every record kind, a blank line, an empty document, an entity with no
  description, an empty fact, a validity end with `invalidated_by`, an inferred fact, a
  contradicted memory, a health tag, raw nodes (Entity, Triplet, DocumentChunk, Skill), and a
  `permissions.json` with a made-up email and hash.
- `bundle.zip`: the same files under one top folder `cogx/`; reads exactly like `archive/` (its
  golden is `archive.records.jsonl`).
- `legacy/`: a COGX 0.1 archive: `valid_at`/`invalid_at`, an epoch date, no 0.2 fields.
- `poisoned/`: injection text in every text field, every FORBIDDEN key (top level and in
  metadata and attributes), an over-long field, a 150-deep metadata value, a bad UTF-8 line, a
  `NaN` line, an embedding on an entity and a raw node.
