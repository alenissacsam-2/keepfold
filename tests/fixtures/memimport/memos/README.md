Hand-written MemOS fixtures (no real data).
- graph_dump.json: TreeTextMemory.dump shape (nodes + edges), every memory_type, history, edges, an activation-memory key.
- bare_list.json: a bare list of items, an unknown type, a text-less item, a non-object.
- poisoned.json: injection text and every FORBIDDEN key; the parametric node is skipped.
- bad_utf8.json: invalid UTF-8 (skipped as not utf-8); written by the test, not stored.
