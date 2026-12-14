Hand-written MemOS fixtures (no real data).
- graph_dump.json: TreeTextMemory.dump shape (nodes + edges), every memory_type, history, edges, an activation-memory key.
- bare_list.json: a bare list of items, an unknown type, a text-less item, a non-object.
- poisoned.json: injection text and every FORBIDDEN key; the parametric node is skipped.
- bad_utf8.json: invalid UTF-8 (skipped as not utf-8); written by the test, not stored.

## Real export (layer 2, R81 T22 / EDGE B3 T1, 14 Dec 2026, synthetic data)

- `real_naive.json`: made by real `MemoryOS` 2.0.33 (`make_real.py`, NOT run by the suite): the real
  `NaiveTextMemory` (`add`, `update`, `dump`) and real `TextualMemoryItem` models. The extractor LLM
  factory is stubbed because nothing calls it (no key, no network, no server); HOME and the MemOS
  base path point into a work folder on D:. The dump is a bare list of `{id, memory, metadata}`.
  Tree memory (Neo4j) and general memory (vector store plus embedder) need a server or an
  embedder, so they are not covered. Golden: `real_naive.records.jsonl`. Invented person (Asha).
- Real shape notes: the metadata carries the full Tree field set with nulls (`sources`,
  `embedding`, `confidence`, `history: []`, `internal_info`...). `status` is `activated` or
  `archived`; the adapter reads both right (archived is past). No adapter bug found.
- Supply check: PyPI `MemoryOS` first release 2025-05-19, MemTensor (GitHub MemTensor/MemOS),
  wheel and sdist, OSV shows no advisory for 2.0.33. Installed from wheels only.
