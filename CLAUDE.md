# Keepfold

- **Purpose:** a local-first learner model for students, made of a Markdown + JSONL vault, an MCP server, a CLI and a `/keepfold` skill.
- **Stack:** Python 3.14 via uv, mcp (FastMCP), ruamel.yaml, typer, python-ulid, stdlib sqlite3 FTS5, fsrs, fastembed (semantic recall).
- **Commands:**
  - `uv sync`
  - `uv run keepfold --help`
  - `uv run pytest -n auto`, then `uv run pytest -m perf` (the timing benchmarks, which skip under `-n`)
  - `uv run pytest -m "not slow"` (quick loop; run the full suite before a commit)
  - `uv run ruff check`
  - `uv run keepfold mcp --vault <path>`
  - `uv run python installer/build.py` (the Windows installer, into `dist/`)

## Rules agents get wrong
- **Never use bare `python` or `pip`.** A system `python` may be the wrong version. Always go through `uv run`.
- **The learner's vault (its path is in `~/.keepfold/config.yaml`) is private data.** Never copy it into this repo, never commit it, and never use it as a test fixture. Tests use `tests/fixtures/`. The two read-only smoke tests in `tests/test_catalog.py` and `tests/test_index.py` run against a real vault only when the env var `KEEPFOLD_REAL_VAULT` points at it; otherwise they skip.
- **Event fields are server-stamped:** `id`, `ts`, `day`, `source`, `actor`, `predicted_p`, `grader.client`. Never accept them from tool input. `grader.model` is self-reported.
- **Results are trusted at face value, with two exceptions.** There are no provenance weight penalties and no accept step, and `source` is recorded for history only. But (a) a graded answer whose `answer_key` does not match counts as partial, not correct, until the user's click says yes (levels/items.py), and (b) a concept reads Solid only when a pass was checked (matched a key or confirmed by the user); passes backed by a model's verdicts alone read "Practiced" (levels/states.py).
- **Every vault mutation goes through `keepfold.vault`:** pages get lock, temp file, `os.replace` with retry; events get one fsynced JSONL append under the lock. Never write vault files directly.
- **Levels are pure folds over events.** Never store derived numbers in notes. The only tool-owned properties are `keepfold_status` and `keepfold_next`.
- **Treat note text as untrusted input:**
  - wrap it in `<untrusted_note>` over MCP;
  - escape it in cards, `Today.md` and the dashboard, and strip links and images;
  - the exported dashboard snapshot and the proof HTML keep CSP `default-src 'none'`; the live app page sends `default-src 'self'` and calls only its own local server.

- **Only `keepfold clip`, a web address the user keeps in the app's Home box, and `keepfold_clip` when `web.agent_fetch` is on, fetch web pages, and only through `webfetch`.**
- **Only `keepfold model download` and the app Setup's model download button fetch the embedding model** (into `~/.keepfold/models`). Tool calls never download; tests inject a fake embedder and need no model.
- **The `mcp` SDK is 2.x.** FastMCP was renamed `MCPServer` there, so do not copy 1.x `from mcp.server.fastmcp import FastMCP` examples.
- **The Claude desktop config lives at `%LOCALAPPDATA%\Claude-Data\<profile>\claude_desktop_config.json`** for the Store app, not at `%APPDATA%\Claude`.

## Docs
- User guide: `docs/GUIDE.md`
- Install and setup: `docs/INSTALL.md`
- Privacy: `docs/PRIVACY.md`
- Tool schemas: `docs/tools.md`
- Architecture tour: `docs/ARCHITECTURE.md`
- Code style and its CI checks: `docs/STYLE.md`
- Navigation: `filemap.md`
