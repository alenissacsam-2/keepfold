# Supply-chain check for the S05 rival adapters (11 Dec 2026)

Rivals run only in their own venvs under `$MEMLIFE_RIVALS/<name>/`, never in Keepfold's
`pyproject.toml` or `uv.lock`. Checks: PyPI and GitHub metadata, release age, advisories,
install-time code, transitive count. Not run: a CVE database sweep of the transitive tree
(no `pip-audit`/OSV pass), so transitive advisories are unchecked.

| | MemPalace | Basic Memory |
|---|---|---|
| Pinned | `mempalace==3.12.0` | `basic-memory==1.0.0` |
| Released | 2026-11-12 (29 days old; 22 releases) | 2026-10-29 (43 days old; 1.1.0 of 2026-12-06 skipped as too new) |
| Source | github.com/MemPalace/mempalace, an organisation, created 2026-04-05, about 60.9k stars, MIT | github.com/basicmachines-co/basic-memory, an organisation, created 2024-12-02, about 4.9k stars, AGPL-3.0 |
| PyPI author | `milla-jovovich` | Basic Machines `hello@basic-machines.co` |
| Advisories (GitHub) | GHSA-7qpw-4fjh-7g82 (MCP read-only bypass), fixed in 3.7.0 | GHSA-4gfv-c2mm-mvj2 (DNS rebinding on the SSE transport), GHSA-pqm2-2wxw-p5hx (symlink path probe), both fixed in 0.24.0 |
| Pinned version affected | no | no |
| Install-time code | none: pure-Python wheel; all 85 packages installed `--only-binary :all:` (no sdist, no `setup.py`) | pure-Python wheel; 161 packages, one sdist-only transitive build: `pybars3 0.9.7` (2019, wbond, via `pymeta3`); its `setup.py` was read, plain `distutils.setup()` with no custom commands |
| Transitive packages | 85 | 161 (fastapi, fastmcp, logfire, openai, fastembed, sqlalchemy ...) |
| Network | install once; the MiniLM ONNX model is fetched once from `chroma-onnx-models.s3.amazonaws.com` by `warm` | install once; bge-small via fastembed from Hugging Face by `warm`; `logfire` and `openai` are installed but no key is set and no call is made |
| Verdict | pass | pass with notes: AGPL (used as a separate process, never linked or redistributed here); large tree; sdist build of `pybars3` reviewed |

## Install

    uv venv --python 3.12 $MEMLIFE_RIVALS/mempalace
    uv pip install --python $MEMLIFE_RIVALS/mempalace/Scripts/python.exe --only-binary :all: "mempalace==3.12.0"
    uv venv --python 3.12 $MEMLIFE_RIVALS/basic-memory
    uv pip install --python $MEMLIFE_RIVALS/basic-memory/Scripts/python.exe "basic-memory==1.0.0"
    uv run python -m memlife.adapters.rival_base warm mempalace      # one-time model download
    uv run python -m memlife.adapters.rival_base warm basic-memory
