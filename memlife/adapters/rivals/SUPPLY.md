# Supply-chain check for the S05 rival adapters (11 Dec 2026)

Rivals run only in their own venvs under `$MEMLIFE_RIVALS/<name>/`, never in Keepfold's
`pyproject.toml` or `uv.lock`. Checks: PyPI and GitHub metadata, release age, advisories,
install-time code, transitive count. Mem0 and Graphiti (part B) were installed with `uv pip install --exclude-newer 2026-11-20`, so every package in their trees is at least three weeks old; the pins and the freeze lists were checked against the PyPI release dates. Not run: a CVE database sweep of the transitive tree
(no `pip-audit`/OSV pass), so transitive advisories are unchecked.

| | MemPalace | Basic Memory | Mem0 OSS | Graphiti |
|---|---|---|---|---|
| Pinned | `mempalace==3.12.0` | `basic-memory==1.0.0` | `mem0ai==2.2.1` (+ `fastembed==0.9.1`) | `graphiti-core[kuzu]==0.31.2` (+ `fastembed==0.9.1`) |
| Released | 2026-11-12 (29 days old; 22 releases) | 2026-10-29 (43 days old; 1.1.0 of 2026-12-06 skipped as too new) | 2026-09-25 (77 days old; 192 releases; 2.2.1 is the latest) | 2026-10-20 (52 days old; 199 releases; 0.32.0 of 2026-11-23 and 0.32.1 of 2026-11-24 skipped as under 3 weeks, 1.0.0rc1 as a pre-release) |
| Source | github.com/MemPalace/mempalace, an organisation, created 2026-04-05, about 60.9k stars, MIT | github.com/basicmachines-co/basic-memory, an organisation, created 2024-12-02, about 4.9k stars, AGPL-3.0 | github.com/mem0ai/mem0, an organisation, created 2023-06-20, about 70.4k stars, Apache-2.0 | github.com/getzep/graphiti, an organisation (Zep), created 2024-08-08, about 33.5k stars, Apache-2.0 |
| PyPI author | `milla-jovovich` | Basic Machines `hello@basic-machines.co` | Mem0 `support@mem0.ai` | Paul Paliychuk, Preston Rasmussen, Daniel Chalef (`@getzep.com`) |
| Advisories (GitHub) | GHSA-7qpw-4fjh-7g82 (MCP read-only bypass), fixed in 3.7.0 | GHSA-4gfv-c2mm-mvj2 (DNS rebinding on the SSE transport), GHSA-pqm2-2wxw-p5hx (symlink path probe), both fixed in 0.24.0 | GHSA-5324-3w58-qpp2 (cross-tenant leak in the session-scope key, fixed 2.0.18), GHSA-7587-9684-52r6 (Databricks store SQL injection, fixed 1.0.8), GHSA-xqxw-r767-67m7 (input validation, fixed 2.0.0b2), GHSA-gq6f-qwv9-rf4j, GHSA-cgx8-qgvr-f7vf, GHSA-jfv9-68m5-gjjr (the 1.0.0 REST server has no auth; the server is never run here) | GHSA-gg5m-55jj-8m5g (Cypher injection through search-filter labels on non-Kuzu backends, fixed 0.28.2). Transitive `qdrant-client` GHSA-7m75-x27w-r52r (fixed 1.9.0) is not affected (1.20.0 installed) |
| Pinned version affected | no | no | no | no |
| Install-time code | none: pure-Python wheel; all 85 packages installed `--only-binary :all:` (no sdist, no `setup.py`) | pure-Python wheel; 161 packages, one sdist-only transitive build: `pybars3 0.9.7` (2019, wbond, via `pymeta3`); its `setup.py` was read, plain `distutils.setup()` with no custom commands | none: every package, the pin and the whole tree, installed with `--only-binary :all:` (no sdist, no `setup.py`) | none: same, `--only-binary :all:`; `kuzu` is a prebuilt wheel (native code, FTS statically linked, no extension download) |
| Transitive packages | 85 | 161 (fastapi, fastmcp, logfire, openai, fastembed, sqlalchemy ...) | 51 (qdrant-client, sqlalchemy, openai, posthog, fastembed, onnxruntime ...) | 48 (neo4j driver, openai, posthog, kuzu, fastembed, onnxruntime ...) |
| Network | install once; the MiniLM ONNX model is fetched once from `chroma-onnx-models.s3.amazonaws.com` by `warm` | install once; bge-small via fastembed from Hugging Face by `warm`; `logfire` and `openai` are installed but no key is set and no call is made | install once; `warm` fetches `BAAI/bge-small-en-v1.5` and `Qdrant/bm25` from Hugging Face; `MEM0_TELEMETRY=False` stops PostHog events; spaCy is NOT installed (if it were, Mem0 would pip-download `en_core_web_sm` at run time); `infer=True` (off, never run) would call the OpenAI-compatible URL the owner names | install once; `warm` fetches `BAAI/bge-small-en-v1.5` from Hugging Face; `GRAPHITI_TELEMETRY_ENABLED=false` stops PostHog events; every `add_episode` calls the OpenAI-compatible LLM URL the owner names (the only paid surface; no key ships) |
| Verdict | pass | pass with notes: AGPL (used as a separate process, never linked or redistributed here); large tree; sdist build of `pybars3` reviewed | pass with notes: run as `infer=False` (no LLM fact extraction), which is not Mem0's headline mode; the S8 scan finds the canary in `mem0/history.db` and `qdrant/.../storage.sqlite` after a `delete` | pass with notes: `kuzu` upstream is archived (2025) and Graphiti 0.31.2 marks the Kuzu backend deprecated, but it is the only embedded backend with no server; two upstream gaps are worked around in the driver (`KuzuDriver` never sets `_database`; its `build_indices_and_constraints` is a no-op so the FTS indexes are made through `graph_ops`). Real run BLOCKED: needs an LLM endpoint (see below) |

## Install

    uv venv --python 3.12 $MEMLIFE_RIVALS/mempalace
    uv pip install --python $MEMLIFE_RIVALS/mempalace/Scripts/python.exe --only-binary :all: "mempalace==3.12.0"
    uv venv --python 3.12 $MEMLIFE_RIVALS/basic-memory
    uv pip install --python $MEMLIFE_RIVALS/basic-memory/Scripts/python.exe "basic-memory==1.0.0"
    uv venv --python 3.12 $MEMLIFE_RIVALS/mem0
    uv pip install --python $MEMLIFE_RIVALS/mem0/Scripts/python.exe --only-binary :all: --exclude-newer 2026-11-20T00:00:00Z "mem0ai==2.2.1" "fastembed==0.9.1"
    uv venv --python 3.12 $MEMLIFE_RIVALS/graphiti
    uv pip install --python $MEMLIFE_RIVALS/graphiti/Scripts/python.exe --only-binary :all: --exclude-newer 2026-11-20T00:00:00Z "graphiti-core[kuzu]==0.31.2" "fastembed==0.9.1"
    uv run python -m memlife.adapters.rival_base warm mempalace      # one-time model download
    uv run python -m memlife.adapters.rival_base warm basic-memory
    uv run python -m memlife.adapters.rival_base warm mem0
    uv run python -m memlife.adapters.rival_base warm graphiti       # model only, no LLM call

## Mem0 OSS: what the row means

The `mem0` row is **Mem0 OSS, infer=False (no LLM fact extraction)**: each turn is stored raw with
its embedding. Mem0's own pitch is LLM fact extraction (`infer=True`); that mode is off by default,
needs `MEMLIFE_MEM0_INFER=1` plus `MEMLIFE_MEM0_LLM_BASE_URL` and `MEMLIFE_MEM0_LLM_MODEL`, and was
never run. The label travels in the `system_version` of every result row.

## Graphiti: real run BLOCKED on an owner decision

Graphiti builds its graph with an LLM on every `add_episode`, one episode per chat turn here. No
key and no local LLM is used for this check, so the dev-split run has NOT been done. To run it the
owner must pick an OpenAI-compatible endpoint (a cloud key, which costs money, or a local model) and
set `MEMLIFE_GRAPHITI_LLM_BASE_URL`, `MEMLIFE_GRAPHITI_LLM_MODEL` and, if needed,
`MEMLIFE_GRAPHITI_LLM_KEY`. Unset, `GraphitiAdapter.available()` is false and `reset()` raises a
`RivalError` naming them. `MEMLIFE_GRAPHITI_STUB=1` swaps in an LLM that extracts nothing; it only
tests the protocol and the byte scan, its label says STUB, and it is never a published number.
