# Mem0 import fixtures (R81 T7)

Hand-written, invented data (Asha and friends); never a real export. Shapes follow:

- `platform_page.json`: Platform get-all page, `docs/openapi.json` around lines 1265-1390
  (`id`, `memory`, `user_id`, `app_id`, `categories`, `replaced_by`, `synthesized`,
  `expiration_date`, `lifecycle_state`), plus `org_id` and `project_id`.
- `oss_list.json`, `oss.jsonl`: OSS payload, `mem0/memory/main.py:1975-1988` (`data`, `hash`,
  `created_at`, `updated_at`, `actor_id`, `role`, `memory_type`) and the read model at
  `main.py:1248-1267`.
- `with_history.json`: the history table, `mem0/memory/storage.py:108-141` (`memory_id`,
  `old_memory`, `new_memory`, `event`, `created_at`, `is_deleted`).

## Real export (layer 2, R81 T22, 11 Dec 2026, synthetic data)

- `real_oss_list.json`, `real_with_history.json`: made by real `mem0ai` 2.2.1 OSS (own throwaway venv): `Memory.add(..., infer=False)`, `update`, `delete`, then `get_all` and `history`. Real local qdrant store and real SQLite history; only the embedder (hash vectors) and the LLM factory are stubbed, so no key and no network. Telemetry off (`MEM0_TELEMETRY=False`). Invented people (Asha, Ravi).
- Script: `make_real.py` (NOT run by the suite). Goldens: `real_*.records.jsonl`. Ids and timestamps are from the run day.
- Real shape notes: `metadata` is `null` or a dict, `is_deleted` is a bool, `get_all` leaves out deleted memories, and an UPDATE history row keeps the memory's `created_at` while `updated_at` holds the change time.
- It exposed an adapter bug: history `valid_to` used the row's `created_at` (the memory's birth), not `updated_at`. Fixed with a unit test.
