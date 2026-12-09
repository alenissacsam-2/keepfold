# basicmem fixtures (hand written; no real vault)

- `folder/`: nested folder. `index.md` (frontmatter, list tags, task boxes that are not observations, prose links), `welcome.md` (no frontmatter, heading title, observation tags and context, a relation to a note by title), `people/alice.md` (Person: created date, `- item` tags, observations, relations incl. an unresolved target and a bare `[[X]]`), `decisions/use-sqlite.md` (`source: claude` marks it ai; alias link; fenced block ignored), `notes/plain.md` (prose link only), `notes/empty.md` (frontmatter only, skipped), `.obsidian/` (dot folder ignored), `notes/pic.png` (not Markdown, ignored).
- `single.md`: one note file read on its own.
- Goldens: `folder.records.jsonl`, `single.records.jsonl`.
