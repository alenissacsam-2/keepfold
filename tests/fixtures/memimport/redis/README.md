# Redis Agent Memory import fixtures (R81 T16)

Hand-written, invented data (Asha, Ravi); never a real export. Shapes follow `redis/agent-memory-server`
at 843d207, `V0/agent_memory_server/models.py` (MemoryRecord, MemoryMessage, WorkingMemory,
SessionListResponse, MemoryRecordResults) and the Redis docs "Long-term memory" page (product keys).

- `search_page.json`: long-term search page; semantic, episodic with `event_date`, message type,
  custom type, no type, bad date, blank text, `documentManaged`, a non-object; vectors, `dist` and
  scores in the page.
- `product_list.json`: bare list in the product's camelCase keys (`memoryId`, `ownerId`,
  `namespaceId`, `attributes`, `documentManaged`).
- `working_memory.json`: one working memory with messages and an inner memory.
- `sessions.json`: `{"sessions": [working memory, ...]}`.
- `memories.jsonl`: one memory per line, with a blank, a bad and a non-object line.
- `poisoned.json`: prompt injection, every FORBIDDEN key (top level and metadata), over-long
  fields, deep nesting, a bad date.

## Real export (layer 2, 14 Dec 2026, synthetic data)

- `real_working_memory.json`: made by the real Redis Agent Memory Server (`make_real.py`, NOT run by
  the suite; golden `real_working_memory.records.jsonl`). Two invented working memories (Asha) were
  written with `PUT /v1/working-memory/{id}`, then exported as the docs say: `GET /v1/working-memory/`
  for the session ids, `GET /v1/working-memory/{id}` for each, saved as `{"sessions": [...]}`.
- Image `redislabs/agent-memory-server@sha256:eee2a81fcc71e72414b6ed42ca5be954540c814f46265b2223e8d9b856916ef9`
  (vendor org on Docker Hub) on `redis/redis-stack-server@sha256:798ab84d9f266936b034ab11c4d04a2b8e4b441884c5aa7d17ac951eefdf742a`,
  run with `DISABLE_AUTH=true`, no key. No client package: `make_real.py` uses `urllib` only, so
  there was no PyPI package to check.
- Not covered: long-term memories. Storing one needs an embedding call; with no OpenAI key the server
  logged `litellm.AuthenticationError` and `POST /v1/long-term-memory/search` returned nothing. The
  long-term shapes (`search_page.json`, `memories.jsonl`) stay hand-written.
- Real shape notes: messages carry `id`, `created_at`, `persisted_at`, `discrete_memory_extracted`;
  timestamps are the run time; the adapter read the real shape with no change.
