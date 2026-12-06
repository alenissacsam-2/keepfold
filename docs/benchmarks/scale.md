# Scale baseline (R53)

Today's code on synthetic vaults of 1,000 to 50,000 pages, the numbers R71 (a persistent
on-disk index and one brain process) must beat. Raw numbers: [scale.json](scale.json).

<!-- table -->
| pages | write s | index build s | build peak WS / private MB | cold start s | find p50 / p95 ms | prime p50 / p95 ms | recall vectors p50 / p95 ms | run peak WS / private MB | vault MB (md / all) |
|---|---|---|---|---|---|---|---|---|---|
| 1,000 | 1.1 | 3.83 | 65 / 535 | 1.84 | 1.9 / 2.6 | 46.4 / 60.3 | 4.4 / 5.4 | 80 / 577 | 2 / 6 |
| 10,000 | 8.1 | 45.12 | 225 / 699 | 3.26 | 2.8 / 6.8 | 69.1 / 147.2 | 13.8 / 17.5 | 211 / 692 | 16 / 62 |
| 50,000 | 43.4 | 208.95 | 921 / 1429 | 12.99 | 6.1 / 25.8 | 247.0 / 1097.2 | 84.7 / 118.4 | 796 / 1281 | 82 / 312 |
| 50,000, 8 GB cap | 38.1 | 194.36 | 920 / 1428 | 13.13 | 6.1 / 22.8 | 256.9 / 1099.0 | 90.5 / 98.6 | 797 / 1283 | 82 / 312 |
<!-- /table -->

- **pages**: synthetic notes and resources of ~1.5 KB each (`scale_vault`: words drawn from a
  4,000-word Zipf vocabulary, linked in chains of ten), plus the small test fixture vault.
- **write s**: writing the pages (the bench's own cost, not Keepfold's).
- **index build s**: `Index(vault, Catalog.load(vault))` in a fresh process, no snapshot yet;
  **build peak**: that process's peak working set and peak private bytes (commit charge).
- **cold start s**: a second fresh process, from `import keepfold.mcp_server` to the first
  `keepfold_find` answer (open the core, its index build from the saved snapshot, one find).
  The script has already imported numpy, so the time leaves out numpy's import (~0.1 s).
  Keepfold's and the venv's bytecode is compiled first (as an installed Keepfold has it), so
  no start compiles source.
- **find / prime**: warm p50 and p95 of `keepfold_find` and `keepfold_prime` (a new chat's full
  prime) over 30 two-word queries of mid-frequency words, after one warm-up. No embedder is
  loaded, so prime's search is its keyword arm.
- **recall vectors**: recall's vector part with a fake 384-dimension embedder (random
  vectors): the cache brought up to date and every chunk scored (`semantic.vectors` +
  `best_chunks`), after the cache's first build.
- **run peak**: the second process's peak working set and private bytes after all of the above.
- **vault MB**: the Markdown pages, then everything incl. `.keepfold` (index snapshot, vectors,
  logs), by file size.
- The 8 GB row runs both processes inside a Windows job object whose per-process committed
  memory is capped at 8 GB (`JOB_OBJECT_LIMIT_PROCESS_MEMORY`): an allocation past it fails.

## Machine and command

Machine: see each row's `machine` in scale.json.

```
set KEEPFOLD_BENCH_TMP=<a temp folder on a data drive>
uv run python scripts/bench_scale.py baseline --pages 1000
uv run python scripts/bench_scale.py baseline --pages 10000
uv run python scripts/bench_scale.py baseline --pages 50000
uv run python scripts/bench_scale.py baseline --pages 50000 --cap-gb 8
```

`--pages 1000000` works (the generator writes about a million files and several GB) but is a
stretch number, not run here.

## What R71 must beat

Taken 6 Dec 2026 on a quiet CPU (Windows 11, AMD Family 25 Model 68, 16 logical CPUs,
24 GB RAM, Python 3.14), on main at 8a7c4fcf.

- **Index build is the wall.** It grows about linearly: 3.8 s at 1k, 45 s at 10k and 209 s at
  50k, about 4 ms a page. A profile of the build puts most of it in ruamel.yaml parsing each
  page's front matter (its scanner and composer), then file opens and stats. R71's persistent
  index must not parse every page on a start, and an unchanged page must never be parsed twice.
- **Cold start**: 1.8 s at 1k, 3.3 s at 10k and 13 s at 50k. At 1k it is mostly importing
  `keepfold.mcp_server`: an `-X importtime` run put its import at 3.5-4.6 s on a busy CPU
  (claims, cascade and reflect the heaviest, about 1.9 s together). At 50k the snapshot load and
  the stale check dominate. To beat: a 50k cold start well under 13 s, and imports that stay
  off the first find's path.
- **Prime does not scale** like find: p50 247 ms and p95 1.1 s at 50k, against find's 6 / 26 ms.
- **Recall's vector part** is a flat scan: 4 ms at 1k, 14 ms at 10k, 85 ms at 50k (100k
  chunks), which puts 1M pages at about 2 s.
- **Memory** is fine: 0.8 GB peak working set and 1.3 to 1.4 GB peak private at 50k. The 8 GB
  cap row matches the uncapped one, so 50k fits an 8 GB machine with room. About 0.5 GB of the
  private bytes is there from the start, before any vault work.
- **Disk**: the vault's `.keepfold` folder (snapshot, vectors, logs) is about 3x the Markdown
  (312 MB against 82 MB at 50k).
