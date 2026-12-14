# langmem import fixtures (R81 T13)

Hand-written, invented data (Asha); never a real dump. Shape: `Item.dict()` of
`langgraph/store/base/__init__.py` (namespace list, key, value, created_at, updated_at).

- `store_items.jsonl`: every value shape (default Memory, flat text keys, Triple, Episode,
  UserProfile, unknown scalars, dotted-prefix namespace, `{user_id}` template namespace) plus a
  blank line, a value-less item, a non-object and a broken line.
- `poisoned.jsonl`: injection text, forbidden keys (top level and in `value`), an over-long
  extra, NUL and a lone surrogate, deep nesting (skipped), bad UTF-8 (skipped).

## Real export (layer 2, R81 T22 / EDGE B3 T1, 14 Dec 2026, synthetic data)

- `real_store_items.jsonl`: made by real `langmem` 0.0.30 on a real `langgraph` 1.3.3 `InMemoryStore`
  (no LLM, no key): `Memory` items in the shape the extractor stores, one flat `{"memory": ...}`
  item through `MemoryStoreManager.put`, then the docstring's dump loop (`Item.dict()`). Invented
  person (Asha). Script `make_real.py` (NOT run by the suite); golden `real_store_items.records.jsonl`.
- Real shape notes: a search item carries `score: null`; overwriting a key in InMemoryStore resets
  `created_at` to the new write time, so no history survives. Times are from the run day.
- Supply check: langmem first release 2024-02, wheel and sdist, OSV shows no advisory for 0.0.30; langgraph
  1.3.3 likewise. langmem needs `orjson` but does not declare it (installed by hand into the venv). No
  adapter bug found.
