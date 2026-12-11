# basicmem fixtures (hand written; no real vault)

- `folder/`: nested folder. `index.md` (frontmatter, list tags, task boxes that are not observations, prose links), `welcome.md` (no frontmatter, heading title, observation tags and context, a relation to a note by title), `people/alice.md` (Person: created date, `- item` tags, observations, relations incl. an unresolved target and a bare `[[X]]`), `decisions/use-sqlite.md` (`source: claude` marks it ai; alias link; fenced block ignored), `notes/plain.md` (prose link only), `notes/empty.md` (frontmatter only, skipped), `.obsidian/` (dot folder ignored), `notes/pic.png` (not Markdown, ignored).
- `single.md`: one note file read on its own.
- Goldens: `folder.records.jsonl`, `single.records.jsonl`.

## Real export (layer 2, R81 T22, 11 Dec 2026, synthetic data)

- `real_vault/`: notes written by the real `basic-memory` 1.1.0 CLI (`bm tool write`, own throwaway venv, isolated `BASIC_MEMORY_HOME`). Invented people (Asha, Ravi), no real data. Real behaviour seen: permalinks carry the project prefix (`main/people/asha-rao`), `type` is lower case, tags are a YAML list, no `created` field is written (so `time_source` is `none`), relation targets resolve to permalinks when the note exists.
- Script: `make_real.py` (NOT run by the suite). Golden: `real_vault.records.jsonl`.
- It exposed an adapter bug: claim records took `extra.path` from the last relation kind of the note (shadowed `rel`). Fixed; the hand-written goldens were regenerated.
