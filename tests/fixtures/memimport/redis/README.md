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
