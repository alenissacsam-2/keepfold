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
