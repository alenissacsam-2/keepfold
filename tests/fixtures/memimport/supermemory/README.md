# Supermemory adapter fixtures (R81 T6a)

Hand-written and synthetic (invented names and facts, no real data). Each input has a checked-in
golden, `<case>.records.jsonl`, in `memrec.to_dict` form. The golden is the spec: read it against
`src/keepfold/mem_supermemory.py` before regenerating it with `KEEPFOLD_WRITE_GOLDEN=1`.

The shapes follow the lead's Supermemory research, which cites the vendor's code and docs:

- `v5_memories.json`: a v5 `list/memories` page. Memory fields from `GraphApiMemory`
  (`packages/memory-graph/src/api-types.ts:3-29`, line 91): `isStatic`, `isLatest`, `isForgotten`,
  `isInference` (line 62), `forgetAfter`, `version`, `parentMemoryId`, `rootMemoryId`,
  `updatesMemoryId`, `nextVersionId`, `spaceContainerTag`. The page, `metadata.temporalContext`
  (`documentDate`, `eventDate`), `temporalEventStartMs` and `system.createdAt/updatedAt` follow
  research section 9 (hands-on, Memory v5 `list/memories`) and section 1.2.
- `v5_documents.json`: a v5 `list/documents` page with the fields `id`, `title`, `type`,
  `summary`, `metadata`, `url`, `system.{status, createdAt, updatedAt}`, and `content` with
  `include.content` (`apps/docs/ingestion/document-operations.mdx:46-62`, line 91). `customId`,
  `containerTags` and `source` come from the legacy v3 document shape (research section 9).
- `graph_page.json`: the hidden v5 graph route `{nodes, edges, nextCursor}`
  (`apps/mcp/src/server/client/index.ts:435-470`). Edge types `source`, `updates`, `extends`,
  `derives` and `sourceRelevanceScore` follow `api-types.ts:72-84`.
- `dump/`: the documented JSONL dump (research section 1.5, input A): `documents.jsonl`,
  `memories.jsonl`, `edges.jsonl`, one object per line, with a blank line and a bad line.
  Golden: `dump.records.jsonl`.
- `poisoned.json`: instructions in memory text, a document title and metadata (keys and values).
  They must come through as plain data.
