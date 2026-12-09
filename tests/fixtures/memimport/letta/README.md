# Letta import fixtures (R81 T11)

Hand-written, invented data (Asha, Ravi); never a real export. Shapes follow the sample
`agents/@letta-ai/evie/evie.af` in letta-ai/agent-file (keys `agents`, `blocks`, `block_ids`,
`memory_blocks`, `messages`, `tools`, `created_at`) and letta-code's MemFS (`label` and
`description` frontmatter).

- `sample.af`: two agents; blocks by `block_ids` and in `memory_blocks`; `human`, `persona`,
  `about_me` and a custom block; a system, tool, group and image message left out; a tool with
  source code that never lands.
- `blocks_only.af`: top-level blocks and no agents.
- `poisoned.af`: injection text, every forbidden key, a 300000 character field, a lone surrogate
  and a NUL, a bad time.
- `memfs/`: a MemFS folder: `human.md` (claims), `persona.md` (held page), `notes.md`, an index
  `MEMORY.md`, `system/core.md`, `projects/` (an index and a linked page), `skills/review.md`
  (playbook), `empty.md` (no body, skipped).
