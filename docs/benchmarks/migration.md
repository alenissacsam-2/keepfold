# Memory migration: what each adapter keeps

`keepfold import --source <tool>` reads another tool's export into memrec records
(`src/keepfold/memrec.py`), and `keepfold export notes DEST --format memrec` writes Keepfold's own
memory in the same shape. This page says, for each adapter, which source fields land in a memrec
field, which go to `extra`, and which are lost. The last row is Keepfold itself: what the export
writes, and what an import of that file does not bring back.

Every adapter drops embeddings, scores and ranking weights, and any key that looks like a
credential. Those are counted in the import receipt and never kept. A source field that no adapter
reads is lost too; the "lost" column names the ones the adapter code or its notes call out.

The last column is counted from the golden records of the fixtures in
`tests/fixtures/memimport/<adapter>/*.records.jsonl` (the poisoned ones left out). It is the number
of records, then the number of records that have each field set. A fixture is small and hand
written, so the counts show which fields an adapter can fill, not how full a real export is.
`tests/test_memrec_roundtrip.py::test_the_doc_has_a_row_per_adapter_with_the_fixtures_counts`
fails when a number here is not the fixtures' number.

| Adapter | Source fields that land in a memrec field | Source fields that go to `extra` | Source fields lost | Fixture counts |
|---|---|---|---|---|
| mem0 | `id` (`source_id`), `memory` or `data` (`text`), `user_id`, `agent_id`, `run_id`, `org_id`, `project_id` (`scope`), `categories` (`tags`, `category`, `kind_hint`; health makes it private), `app_id` (a tag), `created_at` (`source_time`), `timestamp` (`valid_from`), `expiration_date` (`expires`), `synthesized` (`inference`), `is_deleted`, `lifecycle_state`, `replaced_by`, `role`, `actor_id` (`status`), `history` rows (past records) | `updated_at`, each scalar `metadata` value as `meta.<key>` | `hash`, `text_lemmatized`, `structured_attributes`, `score`, `embedding`, `relations`, nested `metadata` values, any other top-level key | 22 records (claim 20, playbook 2); text 22, kind_hint 10, category 9, tags 9, valid_from 1, valid_to 4, source_time 19, expires 1, status 7, supersedes 1, links 1, origin 22, inference 1, tier_hint 1, scope 22, note 3; extra keys: meta.channel, meta.n, meta.topic, updated_at |
| paste | the line (`text`), a leading ISO date (`source_time`), the tool name (`source_tool`, `note`); a hash of the line is the `source_id` | none | the bullet or number, a date that is not ISO, text outside a line (prose, fence marks), a repeated line | 18 records (claim 18); text 18, source_time 9, origin 18, note 18; no extra keys |
| supermemory | `id`, `memory` or `content` (`text`), `createdAt` (`source_time`), the temporal context dates (`valid_from`), `forgetAfter` (`expires`), `userId` (`scope`), the container tag (`scope`), `version` (`source_version`), `isStatic` (`kind_hint`), `isInference` (`inference`), `extends` and `derives` relations (`links`), the version chain ids (`status`, `supersedes`, `valid_to`); documents: `title`, `content` or `summary`, `source` and `type` (`origin`) | other top-level scalars, each scalar `metadata` value as `meta.<key>`, a document's `url` and `status` | `embedding`, `embeddings`, `score`, `similarity`, `vector`, any key with "token" or "key" in its name, nested values, a forgotten memory | 22 records (claim 13, link 4, page 5); text 22, title 4, kind_hint 1, valid_from 2, valid_to 3, source_time 17, expires 1, status 5, supersedes 3, links 8, origin 18, inference 2, scope 5, source_version 11; extra keys: confidence, customId, meta.folder, meta.n, meta.source, meta.src, status, type, url |
| zep | a fact edge: `uuid`, `fact` (`text`), `valid_at` or `created_at` (`valid_from`), `invalid_at` (`status`, `valid_to`), `episodes` (`links`), `user_id`, `graph_id`, `group_id` (`scope`); an entity node: `name` (`title`), `summary` and its facts (`text`), `labels` (`tags`); an episode: `name`, `content`; a thread: its messages (`turns`) | an edge's `created_at`, `expired_at`, `name` (as `relation`); a node's `attributes` as `attr.<key>`; an episode's `source_description` | embeddings and scores, an episode's role (a message episode is not parsed), other node and edge fields | 17 records (chat 2, claim 5, page 10); text 15, title 12, turns 2, kind_hint 10, tags 4, valid_from 8, valid_to 1, status 4, supersedes 1, links 3, origin 12, inference 3, scope 17; extra keys: attr.bio, attr.role, created_at, expired_at, relation, source_description |
| mempalace | a drawer: its text, `room` and `hall` (`tags`), `wing` (`scope`), `filed_at` or the authored time (`valid_from`), `source_file` (grouping into one page); a triple: subject, predicate, object (`text`), `valid_from`, `valid_to` | `source_file`, `source_mtime`, `added_by`, `filed_at`, the chunk count, a triple's `extracted_at` | `drawer_revisions.jsonl`, the Chroma vectors, project-file drawers, a triple's other columns | 19 records (claim 5, page 14); text 19, title 14, kind_hint 7, tags 13, valid_from 10, valid_to 1, status 8, supersedes 1, links 2, origin 15, inference 7, scope 12; extra keys: added_by, chunks, extracted_at, filed_at, source_file, source_mtime |
| basicmem | a note: frontmatter `title` or the first heading (`title`), `tags`, `created` (`source_time`), the body (`text`), its relations (`links`); an observation line (`claim`, `category`, tags from `#tags`); a relation line (a `link` record); the project name (`scope.project`); an AI-naming `source` or `author` key (`origin`) | the note `type`, its `path`, `permalink`, other flat frontmatter keys as `meta.<key>` | nested frontmatter maps, file modified times, task boxes, a `[[link]]` inside prose (it stays in the text only), dotted folders, non-Markdown files | 46 records (claim 20, link 16, page 10); text 46, title 30, kind_hint 9, category 20, tags 12, source_time 16, links 24, origin 5, scope 38; extra keys: meta.author, path, permalink, type |
| cogx | the COGX header: `external_id` (`source_id`), `version` (`source_version`), `scope` (`scope`), `tags`, `created_at` (`source_time`), `valid_from` or `valid_at`, `valid_to` or `invalid_at`, `invalidated_by` (`links`), the evidence roles (`inference`), `ai_involvement` (`origin`), `semantic_kind` (`kind_hint`); a document: `title`, `content`; an episode: its turns; a fact: a claim and a link record; an entity: a page, or a `person` record | `external_system`, `origin` as `system:id`, `mime_type`, each scalar of `metadata` or `attributes` as `meta.<key>` or `attr.<key>`, a fact's `external_id` as `fact`, a block's `limit` | `topological_rank`, `importance_weight`, `feedback_weight`, content hashes, checksums, confidence scores, `permissions.json`, other raw node types | 22 records (chat 1, claim 8, link 4, page 6, person 2, playbook 1); text 21, title 9, turns 1, kind_hint 8, category 5, tags 5, valid_from 4, valid_to 2, source_time 4, status 3, links 5, origin 20, inference 1, tier_hint 1, scope 2, source_version 1; extra keys: attr.year, external_system, fact, limit, meta.owner, mime_type, origin |
| letta | a `human` block: one claim per line (`kind_hint` profile); another block: a page titled `Letta block: <label>` (`category` is the label, `description` is the `note`); an agent's messages (one `chat`: `turns`, `created_at`; its `name` is the `title`, its `id` the `source_id`); a MemFS `skills/` file (a playbook); the agent `id` (`scope.agent`) | a block's `limit` and `read_only` | `tools`, `mcp_servers`, `secrets`, `tool_exec_environment_variables`, `llm_config`, `system`, system and tool messages, group runs, `skills[]`, `files[]` and `sources[]` | 16 records (chat 1, claim 5, page 9, playbook 1); text 15, title 11, turns 1, kind_hint 6, category 14, source_time 2, status 2, links 3, origin 16, scope 5, note 9; extra keys: limit, read_only |
| langmem | `namespace` (`scope.namespace`), `key` (`source_id`), `created_at` (`source_time`), the memory text, a triple's subject, predicate and object, a profile's string fields (`kind_hint` profile), an episode (a held playbook) | `updated_at`, each other scalar of `value` as `value.<key>` | `score`, embeddings, nested values | 13 records (claim 11, page 1, playbook 1); text 13, kind_hint 4, tags 1, source_time 12, status 2, origin 13, scope 13; extra keys: updated_at, value.age, value.context, value.kind |
| memobase | a profile line: `sub_topic: content` (`text`), `topic` and `sub_topic` (`tags`, `kind_hint`), `profile_delta` history (past claims, `supersedes`), `created_at` (`source_time`); a gist or `event_tip` (an episode claim); `event_tags` (`tags` as `tag:value`); a chat blob (`turns`); a doc or summary blob (a page); `user_id` and `project` (`scope`) | a profile's `updated_at`, other `attributes` as `attr.<key>`, a blob's `fields` as `field.<key>` | embeddings, similarity scores, the buffer, code, image, transcript and unknown blobs | 17 records (chat 2, claim 13, page 2); text 15, title 1, turns 2, kind_hint 12, category 10, tags 11, valid_to 2, source_time 10, status 2, supersedes 1, origin 14, inference 13, scope 17, note 2; extra keys: field.pages, field.title, updated_at |
| memos | `memory` (`text`), `metadata.key` (`title`), `tags`, `type` (claim, preference claim, page or held playbook), `status` (`status`), `created_at` (`source_time`), `user_id`, `session_id`, `mem_cube_id` (`scope`), `history` versions (past claims, `valid_to`), PARENT and RELATE_TO edges (`links`), a provenance line (`note`) | `visibility`, `updated_at`, each scalar of `metadata` as `meta.<key>` | embeddings, `confidence`, working and context memory, tool and trajectory memory, parametric and activation memory, FOLLOWS, INFERS and AGGREGATE_TO edges, deleted items | 14 records (claim 11, page 2, playbook 1); text 14, title 8, kind_hint 9, tags 5, valid_to 1, source_time 5, status 6, links 2, origin 14, inference 1, tier_hint 1, scope 6, note 3; extra keys: meta.background, meta.preference_type, meta.type, meta.version, updated_at, visibility |
| redis | `text`, `id` or `memoryId` (`source_id`), `topics` and `entities` (`tags`), `pinned` (a tag), `memory_type` (`status`, `kind_hint`), `created_at` (`source_time`), `event_date` (`valid_from`), `user_id` or `ownerId`, `namespace` or `namespaceId`, `session_id` (`scope`); a working memory: `messages` (`turns`), `session_id` | `updated_at`, `last_accessed`, `extracted_from`, `memory_type` when unknown, `metadata` as `meta.<key>`, `attributes` as `attr.<key>` | vectors, `dist`, scores, hashes, a session's `context` and `data`, a document-managed memory | 20 records (chat 6, claim 14); text 14, turns 6, kind_hint 6, tags 6, valid_from 4, source_time 12, status 2, origin 14, scope 17, note 1; extra keys: attr.event_date, attr.team, extracted_from, last_accessed, memory_type, meta.origin_app, updated_at |
| Keepfold (round trip) | the export: a live `me/` line (`claim`; `kind_hint` from its page, `source_id` its `^c-` id, `valid_from` its since day, `origin` ai for a guess and human for your own line); a note, concept or resource (`page`: `title`, `tags`, `date` as `valid_from`, `text`, `[[id]]` links as `links`, `tier_hint` private only with `--include-private`); a note tagged playbook (`playbook`, its Steps section); a saved chat (`chat`: your turns in UTC to the minute, `source_time`) | none | on export: areas, domains, problems and the other structure pages, sessions, journal, rollups, browse, people, `me/` lines in Past or waiting in Review, events, levels. On import of a record: scope, category, note, extra, source_version, supersedes, valid_to, expires, status, inference, assistant turns, chat title, claim and chat tags, link rel, origin human, origin of pages and chats, source_time of a claim, kind_hint other than preference, goal and profile, turn time seconds, past claims, held claims, deleted claims, private pages, person records, link records | the fixture `roundtrip/records.jsonl`: 15 records in, 8 records out |

## What Keepfold keeps of a record

A record lands in the vault the way `src/keepfold/memwrite.py` says, and the export reads it back
from the pages. So the round trip is not the identity, and these are the reasons.

- **claim.** One line on a `me/` page, as a guess an AI app made (never your own word). Only
  `text`, the page (`kind_hint` preference, goal or profile, else profile) and the since day come
  back. `origin` is always `ai` after an import, so a human origin does not survive. A past,
  held, inferred, private or deleted claim is not a live line and is not exported.
- **page.** One resource page. `title`, `tags`, the date and `text` come back. A page with no date
  gets the day it was imported. `links` come back as the `[[id]]` links in the text, without `rel`.
- **playbook.** One note tagged playbook. `title`, `tags` and `text` come back; headings in the
  text become `###`.
- **chat.** Only your turns land, so only they come back, with their time to the minute. The title
  is the first thing you said.
- **person and link.** Counted and skipped.

`tests/test_memrec_roundtrip.py` proves it. It imports `roundtrip/records.jsonl` into one vault,
exports, imports that export into a second vault and exports again. The two exports are equal byte
for byte, once the ids that Keepfold stamps are set aside: the `^c-` id of a claim (it holds a hash
of the import day) and the page id of a chat (it holds a hash of the import path). A page and a
playbook keep their id. Private pages, hidden pages and forgotten text never reach the export.

## Tested on a real export

Where a real export was made by the real library (synthetic content, own throwaway venv, no key,
no LLM call), the fixture folder holds the script `make_real.py`, the files and a golden. All
other adapters are tested on hand-written fixtures only (see the skips below).

- `basicmem`: basic-memory 1.1.0
- `mem0`: mem0ai 2.2.1
- `langmem`: langmem 0.0.30 (real langgraph InMemoryStore and MemoryStoreManager)
- `mempalace`: mempalace 3.12.0 (real `mine` on the sqlite_exact backend and the real knowledge graph)
- `memos`: MemoryOS 2.0.33 (real `NaiveTextMemory` dump; tree and general memory not covered)
- `redis`: Redis Agent Memory Server (`redislabs/agent-memory-server`, image digest in the fixture README, real working memory written and read back over its REST API, no client package; long-term memory not covered)
- `memobase`: skipped. The real server (`ghcr.io/memodb-io/memobase`) refuses to start without a working LLM (`llm_api_key` required and a startup call to the model); no local OpenAI-compatible endpoint was running, and no key or stub was used. Hand-written fixtures only.
- `zep`: skipped. Zep and Graphiti need a graph database and an LLM or a cloud key to store anything; no local endpoint was running and no key was used. Hand-written fixtures only.

## What is not verified

The Zep and COGX adapters were written from the tools' source and docs, not from a real
export (their module notes say so). A real export may carry fields that these columns do not name.
The MemPalace rule that treats an entity named "user" or "me" as the learner is unverified too: the
real palace has no such entity.
