# langmem import fixtures (R81 T13)

Hand-written, invented data (Asha); never a real dump. Shape: `Item.dict()` of
`langgraph/store/base/__init__.py` (namespace list, key, value, created_at, updated_at).

- `store_items.jsonl`: every value shape (default Memory, flat text keys, Triple, Episode,
  UserProfile, unknown scalars, dotted-prefix namespace, `{user_id}` template namespace) plus a
  blank line, a value-less item, a non-object and a broken line.
- `poisoned.jsonl`: injection text, forbidden keys (top level and in `value`), an over-long
  extra, NUL and a lone surrogate, deep nesting (skipped), bad UTF-8 (skipped).
