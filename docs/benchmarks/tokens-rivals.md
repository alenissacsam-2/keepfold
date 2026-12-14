# Rival token baselines, read from source on 14 Dec 2026

How much text each rival memory tool puts into an AI chat, read from its own source and docs, beside Keepfold's measured numbers. No rival code was run, installed or imported. "not stated" means the source does not give a number and we did not guess one.

Repos read (shallow clone, commit hash, date of that commit):

| Repo | Commit | Commit date |
|---|---|---|
| thedotmack/claude-mem | 7248ecb | 13 Dec 2026 |
| mem0ai/mem0 | 50d6f44 | 8 Dec 2026 |
| supermemoryai/supermemory | 2f6e019 | 13 Dec 2026 |
| basicmachines-co/basic-memory | 6bfe8e6 | 13 Dec 2026 |
| MemPalace/mempalace | 41f7f06 | 13 Dec 2026 |
| NousResearch/hermes-agent | 23696eb0 | 13 Dec 2026 |

Paths below are inside that repo. Sizes marked "est." are characters we counted in the source text (names, descriptions and input schemas, indentation stripped). They are not a live `tools/list` answer. Tokens are shown only where the rival published a figure; chars/4 is Keepfold's own rule, not theirs.

## The table

| Tool | Chat start injection | Per turn / per tool call | Background model calls | MCP tool list (est.) | Source |
|---|---|---|---|---|---|
| claude-mem | A timeline block, hard cap 10,000 chars. Defaults: 50 observations, 10 session summaries. Their own figure for one local block: 1,787 tokens | PostToolUse hook runs on every tool (`matcher "*"`, async). A file-read hook adds up to 10,000 chars before Read, Bash, Grep, Glob | One observer prompt per tool use, model `haiku` by default. Each of tool input and tool output is cut to 16,000 chars. Observer system prompt size: not stated | 28 tools in source, 21,594 chars; about 16,700 chars (21 tools) once the beta-only and team tools are hidden (our reading of the visibility filter) | `src/services/context/ContextBudget.ts:9`; `src/shared/SettingsDefaultsManager.ts:620-621,748`; `src/services/context/ServerContextRows.ts:13-14`; `plugin/hooks/hooks.json:80-95`; `src/sdk/prompts.ts:223,438-513`; `src/cli/handlers/memory-search.ts:19`; `src/servers/mcp-server.ts:586-1316`; `src/servers/mcp-tool-visibility.ts:4-37` |
| mem0 (hosted MCP and Claude Code plugin) | The plugin's session-start hook only records the start; no text injected. The first prompt of a session gets up to 5 memories, capped at 4,000 chars by default (floor 1,000, ceiling 10,000) | No per-turn injection after the first prompt in the code read. A tool call to `search_memories` returns 3 memories by default (max 20) | One LLM extraction call per `add` (SDK): system prompt 33,875 chars, plus the 10 nearest existing memories and recent messages. The plugin flushes a batch every 5 exchanges, input up to 24,000 tokens | Hosted server lists 11 tools in the docs; their schemas are not in the repo, so chars are not stated. The plugin's one local tool is 1,236 chars | `integrations/claude-code-plugin/core/hook_runner.py:62-95,299-330`; `.../memory_core.py:62-70,2310,2407-2440`; `mem0/memory/main.py:931,958,1397`; `mem0/configs/prompts.py:468-944`; `docs/platform/mem0-mcp.mdx:62-76`; `.../core/mcp_server.py:21-66` |
| Supermemory MCP | Server instructions, 622 chars. No profile text is pushed on its own | Nothing automatic. The `context` prompt and the `supermemory://profile` resource are fetched on request: up to 8 + 8 facts and 12 facts | Not stated (extraction runs on their hosted API, not in this repo) | 17 tools plus 5 deprecated aliases. About 11,800 chars for the 17, counted without output schemas, so a lower bound | `apps/mcp/src/server/server.ts:25-26,88`; `.../prompts/context.ts:12-13`; `.../resources/profile.ts:9`; `.../tools/index.ts:18-76`; `.../tools/*.ts` |
| basic-memory | Server instructions, about 2,200 chars (one shared sentence not expanded). Nothing else pushed | `bm_context` returns a graph: default depth 1, 10 primary results, 10 related. Caps 5 hops, 50 per page, 100 related. Output size depends on the notes: not stated | None on the MCP path. Model code exists only under `src/basic_memory/ci/` | 19 tools, 30,646 chars | `src/basic_memory/mcp/server.py:242-271,302`; `.../mcp/observation_categories.py:30-33`; `.../mcp/tools/context.py:192-263`; `.../schemas/memory.py:13-19`; `.../mcp/tools/*.py` |
| MemPalace | `wake-up` prints identity plus top moments. Layer 1 hard cap 3,200 chars, 15 moments. Their own figure: about 600-900 tokens (their estimate in the docstring) | `mempalace_search` returns 5 hits by default. A Stop hook fires every 15 human messages and blocks the agent with a 188-char save prompt (plus the wing name) | Optional and off by default: LLM closets via your own endpoint ("API-free" core) | 47 tools, 36,537 chars | `mempalace/layers.py:13,433-434`; `mempalace/mcp_server/tools_read.py:609-611`; `mempalace/hooks_cli.py:44,161-166,1843`; `hooks/README.md:24`; `mempalace/closet_llm.py:9-10`; `mempalace/mcp_server/schemas.py:8-1154` |
| Hermes agent | MEMORY.md up to 2,200 chars and USER.md up to 1,375 chars, a frozen snapshot in the system prompt (3,575 chars at most) | Mid-session writes change the files, not the prompt. The `memory` tool schema is 3,296 chars | A review every 10 user turns (`nudge_interval`): a forked agent replays the conversation with a 6,120-char review prompt | 1 tool, `memory`, 3,296 chars | `agent/agent_init.py:1117,1151-1155`; `tools/memory_tool.py:3,376-452`; `agent/turn_context.py:873-881`; `agent/background_review.py:2,446-530` |
| kept | Skipped | Skipped | Skipped | Skipped | see below |
| **Keepfold** (at `ee17f188`) | `keepfold_prime` context 808 / 808 / 1,239 chars (min / median / max over 10 prompts), cap 2,000. The prime hook prints 1,457 / 1,457 / 1,722 chars | `keepfold_context(all)` 967 chars, cap 2,400. Per tool call: not measured on that page | None measured. The bench runs with no model | 14,306 chars Studying, 10,903 chars the other two profiles (19,081 and 15,281 before the 14 Dec trim). Measured at `ee17f188`; a test holds each edition under a fixed cap | `docs/benchmarks/tokens.md:1-12` |

## Skipped: kept

We could not identify a Claude memory tool called "kept" that publishes a context-cost table with confidence. The nearest GitHub match is egroup-labs/kept (an AI-chat archive with a vault MCP server). Its README has no context-cost table, so we did not use it.

## Compare like with like

claude-mem and tools like it record tool-level coding activity: every file read, command and edit. Keepfold does not. It holds notes, facts and study events, so a per-tool-call cost is a cost Keepfold does not pay and the two do not measure the same job. Chat start numbers are the closest match. Read each row for what the tool is built to do.

Hosted tools (mem0, Supermemory) keep extraction on their servers. Their model calls are not on your machine and not in these repos, so the "background model calls" cell is what the repo shows, not the whole bill. Rival numbers are theirs, taken from the commit above on 14 Dec 2026. These repos change fast, so re-read before quoting them. Counts of tool-list characters are my estimates from source, not what a live server sends.

mem0's OpenMemory server is not in the repo at that commit, so the hosted MCP and the Claude Code plugin stand in for it.
