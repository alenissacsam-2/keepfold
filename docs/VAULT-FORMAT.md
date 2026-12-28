# Vault format

Your vault is a folder of Markdown pages with YAML front matter, plus an append-only event log. Nothing else is the truth: search indexes and levels are rebuilt from these two. The promise that this only grows is in [STABILITY.md](STABILITY.md).

## Folders

Keepfold stamps the vault with `.keepfold/format.json`: `format: 1` is one folder per kind (`concepts/`, `people/`, `notes/` ...), `format: 2` is the room folders. A newer Keepfold's stamp makes an older one read-only. Page ids and links are the same in both layouts, and `keepfold vault move-to-rooms` moves one into the other (`--undo` goes back).

| Room folder | Holds |
|---|---|
| `1-me/` | the `me/` pages about you: profile, core, setup, goals, preferences, personality, voice, the teaching contract |
| `2-wants/` | `applications/`, `tracks/`, `loops/` |
| `3-projects/` | `projects/`, `decisions/` |
| `4-knowledge/` | `concepts/`, `areas/`, `domains/`, `mistakes/`, `problems/`, `assessments/`, `sessions/` |
| `7-people/` | one page per person |
| `8-episodes/` | `resources/`, `notes/`, `journal/` and `chats/` (saved AI chats) |
| `9-machine/` | `rollups/`, the week, month and year summaries Keepfold writes |

Also in the vault: `browse/` (browsing pages; `browse/private/` is never served), `events/`, `inbox.md`, `catalog.yaml`, `Today.md`, `index.md`, `log.md`, and `.keepfold/` (working files: the index and vector caches, the format stamp, ledgers, backups). A rebuilt cache can be deleted; the pages and `events/` cannot.

## Pages

One file per page, named by its id (`arrays-basics.md`). Front matter always has `id` and `title`; the other keys depend on the kind (a concept has `parent`, `domain`, `aliases`, `requires`, `mistakes`; a loop has `status`, `due`, `blocker`, `remind_at`; a decision has `status`, `review_on`; a page may be `private: true`, and a people page is private unless it says `private: false`). Links are `[[id]]`. A claim line on a me/ page ends with a block id such as `^c-ab2cd`, and a line that was replaced moves to `## Past` with `(until DAY)`.

The only properties Keepfold itself writes into a page are **`keepfold_status`** and **`keepfold_next`**, on concepts. The vault code treats them as tool-owned (`TOOL_PROPS`), and `keepfold sync resolve` ignores them when it compares a conflict copy.

## Events

`events/YYYY/MM/<session>.jsonl`: one JSON object per line, `schema: 1`, appended once under the vault lock and fsynced. A reader skips a torn last line and repairs it on the next append.

| Field | Who sets it |
|---|---|
| `id` (a ULID), `ts` (UTC), `day` (local date, rolling over at 04:00), `session`, `kind`, `mode`, `object`, `ref`, `schema` | the server |
| `source` (`tutor`, `external`, `self`, `imported`, `run`, `safety_net`, `night`; history only, every source counts the same), `predicted_p`, `grader.client` | the server, never from a tool call |
| `actor` (`owner`, `agent`, `import`, `system`; who wrote the event: an AI app's tool call, an importer or a night pass, else the owner's own hand; an event with no `actor` is the owner's; a fold never reads it) | the server, never from a tool call |
| `grader.model` | the AI app, self-reported |
| `payload.claim_id` and `payload.pending_sha` of a `change` event that writes a claim line of `me/` (the id, and the hash of the line's words, `claims.line_sha`) | the server, never from a tool call |
| `verdict`, `question`, `learner_answer`, `confidence`, `hints`, `payload` and the other tool fields | the caller, validated |

A claim line of `me/` is written after its `change` event, never before it: `.keepfold/txn/pending-claim.json` names the claim ids, the hashes, the page and the event; the event is appended, the page is replaced, the marker is deleted. While the marker names an event with a `pending_sha`, it decides the line's tier only once the line's words on the page hash to it (`claims.tiers`), so a crash can leave no AI-written line that reads as typed; after the marker is gone the event decides by claim id, as every event does. The next vault lock settles a marker a crash left: the line is on the page and the event stands, or it is not and the event is voided (reason `crashed_write`).

An event is never edited. A mistake is undone by a `void` event, a renamed concept by a `remap`, and a forget by rewriting the text out and adding a keyed fingerprint to the `redact` ledger (never the text).

## What is derived and never stored

Levels (Not started, Unverified, Learning, Needs refresh, Solid), the next review date, due lists, forecasts, ratings, rollup counts, the Brain's layout and every number on a dashboard are folds over the events, computed when asked. `keepfold replay` recomputes them. The search index (`.keepfold/index.db`) and the vector store are caches built from the pages. A note never holds a derived number, apart from the two tool-owned properties above, which `keepfold_end` rewrites from the same fold.

Every change to the vault goes through `keepfold.vault`: a page is written by lock, temp file and `os.replace`, an event by one appended line under the lock.
