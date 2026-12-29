# Architecture

A ten-minute tour of the code for a new contributor. Read it before you change anything. Names in backticks exist in the tree; `path:symbol` points at the function to open.

## 1. The shape

The truth is a vault on disk: Markdown pages (one file per note, concept, decision and so on) and an append-only JSONL event log. Everything else is rebuilt from it. A SQLite store, `.keepfold/index.db`, holds an FTS5 full-text table plus a page graph, and a second SQLite store holds the page vectors. Both are caches: delete them and the next start rebuilds them.

Several front doors sit on one core: the MCP server (`mcp_server.py`), the CLI (`cli/`), the local web app (`app/`), the static dashboard snapshot (`dashboard/`) and the browser-history import (`browse/`). A level, a due date or any other stat is a pure fold over the events. It is never stored in a note; the only tool-owned note properties are `keepfold_status` and `keepfold_next`.

## 2. Layers

`[tool.importlinter]` in `pyproject.toml` holds one contract, "The core never imports an interface". `uv run lint-imports` checks it. Indirect imports are allowed; a direct import of an interface from the core fails.

The interfaces are the modules the contract forbids the core to import:

- `cli` (with `entry`, `__main__`), `app`;
- `mcp_server`, `mcp_text`, `mcp_resources`, `mcp_web_tools`, `mcp_proxy`, `mcp_adapter`, `brain_mcp`;
- `agent_eval`, `agent_text`, `loop_eval`, `redteam`.

An interface may import anything. Everything else under `src/keepfold/` is core. `docs/STYLE.md` splits the core into a core and a storage layer (`vault`, `events`, `index_store`, `vecstore`); that second split is a convention, and no contract checks it. The contract lists a few known breaks under `ignore_imports` (for example `keepfold.doctor.vault_checks -> keepfold.cli`). Do not add to that list; move the shared code down into the core instead.

The business edition (`ee/keepfold_business`) is outside `keepfold`. The core never imports it.

## 3. The packages

All under `src/keepfold/` unless stated.

Storage:

- `vault/`: the `Vault` handle, page reading and writing, the lock file, front matter, the secret scan.
- `atomic.py`: `replace`, the temp file plus `os.replace` with retry that every page write ends in.
- `vault_git.py`: the git setup a vault gets when it is made or restored (`git_defaults`). It lives in the core so `restore` never imports the CLI. `app_running.py` answers whether the Keepfold app runs now (`~/.keepfold/app.json`), so the state mover can ask it.
- `events.py`: the event log (`EventLog`): validation (the field rules are in `event_checks.py`), server stamping, append, merge, forget redaction. `tombstone.py` holds the forget ledger.
- `index_store/`: the SQLite store behind search: schema, `sync`, the background scanner, reads and writes.
- `vecstore.py`, `vecmap.py`, `ann.py`: the vector stores and the nearest-neighbour search over them.
- `sync/`: sync between the person's own devices, as encrypted, signed bundles. `engine.py` runs one round, `pairing.py` adds a device, and `transports.py` is the one entry point over every way the files travel: a sync folder, a USB drive, a git remote and, in `lan/`, direct sync on the same network (`channel`, `server`, `client`, `discover`).
- `sync/lan/joining.py`: the join steps a new computer takes over the network, shared by `keepfold devices pair --lan` and the app.
- `devicekeys.py` holds the device keys and the signed device list, and `eventclock.py` the clock a new event is stamped with, so merged logs keep their order.
- `logchain.py`: tamper evidence for the event log (checkpoints). `foldcache.py`: the fold caches over the event view, memory and `.keepfold/folds/`, never a source of truth. `cachedir.py`: where the rebuildable caches live (`index.local_cache`).

**Device-local state.** Five stores belong to one computer, not to the vault: the browsing store, the chat import's state, the night ledger, the local Chat history and the recall log. Once moved, they live in `~/.keepfold/local-state/<vault_id>-<hash>/`, where the hash is 12 hex characters of the vault's resolved path, so a synced vault stops carrying them. `localstate.py` is the one resolver. A pointer file `~/.keepfold/state-ptr/<hash>.json` says `vault`, `migrating` or `local`, and every opener goes through `localstate.at` or `localstate.connect`. With no pointer, or with `vault`, the old in-vault path comes back and nothing changes. `localstate_move.py` does the move as a crash-safe state machine. `ensure` runs it at app start, at brain start, at `keepfold migrate` and at `keepfold init`, and never from a source checkout. The move refuses while an older Keepfold runs or another program holds one of the stores open, and names that program; the stores then stay in the vault until the next start. A crashed move is finished or rolled back at the next start, and data an older Keepfold writes to the old path is merged in then.

**Owner-only key files.** The brain's key files and `app.json` are secrets that another account must not read. `ownerfile.secure` gives each one an owner-only mode when it is written: 0600 on POSIX, and on Windows a protected DACL of you, SYSTEM and Administrators, set in one call so there is never a moment without your access. It never raises; a file that could not be locked down still works, and `doctor` reports it. The Windows helpers it shares with `doctor/acl.py` live in `winacl.py`, so writing a key file does not import the doctor package.

Core:

- `index/`: the `Index` view over the store: `find` (FTS hits), `ranking`, `graph`, and `untrusted` (the note wrapper).
- `semantic/`, `textnorm.py`, `translit.py`, `loanwords.py`: search by meaning, the arms that are fused, and the language folds.
- `levels/`, `planner/`, `review/`, `session/`, `prime/`: folds over events, plans and Today, the Review inbox, the study session lifecycle, and the light `keepfold_prime` blocks.
- `tools/`: the 15 MCP tool implementations as one `Keepfold` class built from mixins, free of any transport.
- `chat/`, `chat_import/`, `fact_harvest/`, `night/`, `topics/`: the local chat, chat imports, facts found in chats, overnight jobs, topic hubs.
- `browse/`, `browse_serve.py`: the owner's browser history, read from the browsers' own files on this machine, filtered and turned into pages.
- `importers/`, `sources.py`, `more_sources.py`, `mem_*.py`: `keepfold import` sources and the moves from other memory tools.
- `ai_apps/`, `packs.py`, `doctor/`, `backup/`, `forget/`: wiring AI apps, health checks, backups, forget.
- `access.py`, `seams.py`, `egress.py`, `webfetch.py`, `taint.py`, `flags.py`: audiences, plugin seams, network allowlist, the only page fetcher, config reading.
- `viewpin.py` (one event-log view per call) and `created.py` (a page's creation day from its first add event): small helpers the folds and the app read.

Interfaces:

- `mcp_server.py` with `mcp_text.py`, `mcp_resources.py`, `mcp_web_tools.py`: the server, tool texts, the recall card, `keepfold_clip`.
- `cli/`: one module per command group on the Typer app in `cli/root.py`. `entry.py` is the console script.
- `app/`: the local web app: `app/server/` (HTTP), `app/routes/`, `app/status/`, `app/desktop/`, and `app/launch.py` for the windowed start.
- The app starts a background warm-up (`App.warm_routes`) and serves the device join routes under `/api/devices/lan/`; the Devices routes live in `app/routes/devices.py`.
- `dashboard/` and `home.py`: the blob the app's home and the offline snapshot read. `dashboard/export.py` writes the snapshot.

**Job-wait buttons and toast slots.** The server runs one job at a time. `web/src/StartButton.tsx` is the button that starts a job; while another runs it says what it waits for (`useJobWait`, `web/src/job.ts`), and it is `aria-disabled` rather than `disabled`, so keyboard focus survives its own click. Toasts follow the pure slot rules in `web/src/toastSlots.ts` that `feedback.tsx` uses: two slots, sticky errors, actions and progress toasts, and no timeout for a progress toast.

**The terminal shell (`tui/`).** It is an interface layer, listed with the others in the import contract. Its drawing engine (`canvas`, `cells`, `fold`, `term`, `keys`) uses only the standard library. Data is read off the draw thread: `boot`, `jobs`, the Search worker and `study` do the disk and network reads, and the loop only draws what they left. A slash command that prints runs `keepfold` as a child process (`jobs.child_argv`, `python -m keepfold`), so its state and commit stay in that process. Grading goes through `tools/owner_call`, as the app's Review does; the shell never computes a verdict itself.

Outside `keepfold`:

- `ee/keepfold_business/`: the team server (spaces, roles, audit chain, license check). It is a separate wheel. It mounts through entry points: `keepfold.business` (an access filter the core reads through `seams.filter`), `keepfold.cli` (the `keepfold business` sub-app, mounted by `cli/root.py:mount_plugins`) and `keepfold.kms`. Its tests live in `ee/keepfold_business/tests/`.
- `memlife/`: a public, rerunnable memory benchmark. It never imports `keepfold` in its generator, and runs adapters for other systems.

## 4. How a write flows

1. An AI app calls a tool. `mcp_server.py:build_server` (its `_add_core_tools` and `_make_tool`) registers each name in `DESCRIPTIONS` as an async function that calls `tools/engine.py:Engine._call`.
2. `_call_in` gates the call (read-only role, audience, restart check), then runs the tool method, for example in `tools/log.py` or `tools/study.py`. The tool passes only the learner's fields.
3. The tool calls `tools/engine.py:Engine._append`, which calls `events.py:EventLog.append`. That function checks the kind, source and fields and scans for secrets. Under `Vault.lock` it stamps `id`, `ts`, `day`, `source`, `actor`, `predicted_p` and `grader.client`. Tool input never supplies them. `grader.model` is the one self-reported field.
4. `events.py:EventLog._write` appends one JSON line to `events/<year>/<month>/<session>.jsonl` with fsync and drops a torn partial line on failure. Events are append-only; they are never rewritten.
5. A page write goes through `vault/writing.py:WriteMixin._atomic_write`, which calls `atomic.py:replace` (temp file in the same folder, fsync, `os.replace`, a retry on `PermissionError`). Every vault mutation uses these two paths.
6. `vault/handle.py:Vault._track` runs the `on_track` callbacks. The index store registers one (`index_store/sync.py:_SyncMixin.mark_dirty`), so the next `sync` reads that file again. The store never writes Markdown or JSONL.

## 5. How a search flows

1. `tools/read/recall.py:_recall_search` calls `semantic/rank.py:search`, which loads the embedder if one is downloaded (`semantic/embedder.py:embedder_at`; it never downloads) and calls `recall`.
2. The query goes through `textnorm.py:normalize_for_search`, the same fold the index applies to page text. `index/fts_match.py:fts_query` turns it into an FTS5 `MATCH` string.
3. `semantic/rank.py:_rank` scores three arms: cosine over the vectors, a keyword arm (`semantic/keyword_arm.py`, BM25 from `index/ranking.py`) and a phonetic arm. `semantic/fusion_table.py:fusion` holds the weights per model. Without a model, only the keyword and graph arms run.
4. `semantic/page_weights.py` applies page weights (stale, recent, chat). `semantic/hit_slots.py` fills the result slots, including linked pages found through the graph.
5. `tools/read/recall.py:_recall_out` shapes rows. Every piece of note text in the reply goes through `index/untrusted.py:_wrap`, which wraps it in `<untrusted_note>` and neutralises any look-alike tag inside the text.

The pure `keepfold_find` path is `index/find.py:_FindMixin.find`, FTS only. More on the index: `docs/search.md`.

## 6. Trust and privacy seams

- **Note text is untrusted.** Over MCP it is wrapped (above). In cards, `Today.md` and the CLI it goes through `render.py:plain`, `render.py:esc` and `render.py:term`, which strip links, images, URLs, HTML and control characters. The dashboard snapshot sets CSP `default-src 'none'` in `dashboard/export.py`.
- **Network.** Every way data can leave is listed in `egress.py`; `tests/test_egress.py` fails on any other. Web pages are fetched only through `webfetch.py`: `keepfold clip` (`cli/imports.py`), and `keepfold_clip` (`mcp_web_tools.py:_clip`) when `web.agent_fetch` is on. The embedding model is fetched only by `keepfold model download` (`cli/model.py`).
- **The app's two keys.** `~/.keepfold/app.json` holds only a wake token (under `token` and `wake_token`): it opens `GET /api/job` and `POST /api/window/show`, `/capture` and `/open-browser`, so a second launch can find and wake the running app, and every other route answers it 401. The session token lives in the app's memory only and opens the rest, as the header, the window's `?t=` or the HttpOnly cookie. A browser tab is opened by the app itself with a single-use, 15-second `?o=` nonce that is swapped for the cookie (`server/http_handler.py`, `server/lifecycle.py`). This stops an AI agent that is told to read `app.json` from changing trust state over HTTP; a program running as you can still read `brains/<key>.key`, run the CLI or edit the vault's files. The brain port's protocol 1 still takes the wake token (older MCP servers) and goes in 1.2.
- **Audiences.** `access.py` decides which pages each consumer may see. Private browse data is never sent to Claude; `keepfold mcp --private` serves local models only.
- **Plugin seams.** `seams.py:check` runs before a read or write, so a business filter can refuse.

What stays local and what leaves is in `docs/PRIVACY.md`; the per-feature network table is `docs/NETWORK.md`.

## 7. Where to start

| To change | Start in |
|---|---|
| Add an MCP tool | a mixin method in `src/keepfold/tools/` (see `tools/keepfold.py`), its text in `mcp_text.py`, then the snapshots under `tests/fixtures/contract/` and `docs/tools.md` |
| Add a CLI command | a function in the matching `src/keepfold/cli/` module; place it in a panel in `cli/root.py` |
| Add a config key | a getter in `src/keepfold/flags.py` with a literal key, so `taint.py:unknown_keys` knows it; then the doc that explains it |
| Add a dashboard panel | `src/keepfold/dashboard/boards.py` or `src/keepfold/dashboard/data.py` for the data, `src/keepfold/assets/web/dash.js` for the page |
| Add a search language fold | `src/keepfold/textnorm.py:normalize_for_search`; the query and the index both read it, so keep them in step |
| Add a test fixture | a made-up vault or file under `tests/fixtures/`; shared helpers go in `tests/conftest.py`. Never use a real vault. |

## 8. Pointers

- `docs/STYLE.md`: how code is written and which tool checks each rule.
- `docs/tools.md`: tool and event schemas.
- `docs/search.md`: the search index.
- `docs/GUIDE.md`: the user guide.
- `filemap.md`: every file, one line each.
