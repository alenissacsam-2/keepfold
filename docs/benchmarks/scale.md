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

## The rest at 50k

R58 T8 and T8b: the parts of a night and a morning that are not search, on the rich synthetic
vault of `scripts/gen_vault.py`, in fresh processes. Command (the vault is written, its index
built in its own process, then `rest-run` times the rest):

```
uv run python scripts/bench_scale.py rest --pages 10000 --rich --tmp <folder on D:>
uv run python scripts/bench_scale.py rest --pages 50000 --rich --tmp <folder on D:>
```

Machine: Windows 11 AMD64, AMD64 Family 25 Model 68 Stepping 1, AuthenticAMD, 16 logical CPUs,
24 GB RAM, Python 3.14.0, 11 Dec 2026. The box was shared with other builders and a test gate:
the 50k column ran on a loaded box (the numbers are higher than a quiet run's) and the 10k
"after" on a quiet one. "Before" is the first measurement of the previous worker, main at
b8dbb041, also on a loaded box, so ratios are rough.

| step (seconds) | 10k before | 10k after | 50k after (loaded) | gate at 50k |
|---|---|---|---|---|
| dashboard build and render (first build, brain laid out) | 108.9 | 34.0 | 3900 | 300 (T8c) |
| Today.md (planner pass and render) | 3.2 | 0.8 | 5.2 | 8 |
| rollups, first run (writes 134 pages) | 8.5 | 4.1 | 22.8 | 35 |
| rollups, nothing changed | 0.38 | 0.07 | 0.32 | 0.5 |
| lint (`lint_report`) | 117.9 | 7.5 | 57.7 | 90 |
| night lint pass (lint and `worth_a_look`, ledger rows) | 132.6 | 10.4 | 63.9 | 100 |
| night edges pass (first run, logs every edge) | 78.6 | 6.2 | 64.3 | 100 |
| peak private memory of the run, MB | 3825 | 955 | 6248 | not gated |
| peak working set of the run, MB | 2892 | 465 | 5746 | not gated |

The 50k column was run before the last memory fix (`_pairs` in blocks); the same fix gives a
20k first build a 684 MB peak working set, and a second build of the 50k vault (layout stored)
a 1.67 GB peak working set and 1387 s.

### The brain's layout at 50k (R58 T8c)

The dashboard build, first (no stored layout) and second (layout stored, nothing changed), on
the rich synthetic vault, `prof.py`-style runs of `dashboard.build` and `render_html` in a fresh
process; 11 Dec 2026, a box other builders shared (CPU 70-100 % busy while these ran). Wall
seconds, with the process's CPU seconds in brackets:

| pages | first build, T8b | first build, T8c | rebuild, T8b | rebuild, T8c |
|---|---|---|---|---|
| 10k | 34 | 34 (29) | not measured | 10 (9) |
| 20k | not measured | 73 (70) | not measured | 18 (18) |
| 50k | 3900 | 200 (185) | 1387 | 53 (51) |

The plan's 30 s is out of reach for the 50k first build (200 s) and its rebuild (53 s). What is
left of the rebuild is not the brain (about 4 s of it): reading 50k pages from the store, a
`stat` of each, the fold of the events and the rows, together about 50 s.

What T8c changed:

- `brainmap._apart` searched from every point each round, and every big page out to twice the
  largest radius: at 50k that is a million candidate pairs a round. Now a round searches from the
  points that still overlapped (a pair that did not, and whose points did not move, cannot now),
  the bigs in tiers of radius (a big out to its own radius plus the common one), and the bigs
  among themselves. The pairs found are the same ones, so the layout is: `tests/test_brainmap_apart.py`
  compares it with the every-point search on random crowds.
- `free_keep` (a page snapped back takes the clearest of its 24 nearest samples) measured the
  distance to every page for each snap, on N x 3 arrays: 15 ms a snap. Now columns, a box of
  pages round the spots, and a selection of the 24 nearest; the same floats, the same pick.
- A rebuild with nothing changed ran the 60 rounds again, as the stored layout still had touching
  discs, and moved pages each time. The layout now keeps a digest of the page ids and sizes the
  last pass saw (`apart`); the same digest, no new page and none moved by `room`: no pass.
- Pages placed by their links or by chance piled into 7 % of their region at 50k (mean of their
  neighbours), so the push rounds ran out (30 for `room`, 60 for `apart`, 47k of 49k pages
  overlapping every round). From 20,000 such pages in a region (`CROWD_MIN`) they are spread over
  the region's samples rank for rank along a Z-order walk (`_level`) before the push rounds.

Below 20,000 pages in a region the layout is unchanged byte for byte: the 3k and 10k HTML were
compared with the code before T8c (same hashes), and the 10k stored layout equals the old one but
for the new `apart` key. At 50k the layout is different from T8b's (the pile is opened first); it
is deterministic, the same vault giving the same HTML. A first layout still leaves pages touching after the
60 rounds (the last round of the first pass had 8,900 pages in an overlap, of the second 3,200).

What each gate says:

- **dashboard_s**: the first build of the page, which lays out every page of the brain. The
  gate is 1.5 x the 200 s measured; of its 185 CPU seconds, about 135 are the brain's layout
  (the push rounds of `room` and `apart`, each round putting 3,000 to 22,000 pages through
  `settle`) and about 50 the rest of the build, the rebuild's cost.
- **today_s**: the planner's pass and the render of `Today.md`; linear, well inside the plan.
- **rollups_s**: the first run, which writes every rollup page it needs; linear.
- **rollups_noop_s**: the stamp check when nothing changed; a listing of the inputs.
- **lint_s**: about 1.2 ms a page on the loaded box, most of it reading every page from the
  index store (about 0.3 ms a page when quiet), the typed edges, and the events; the plan's 30 s
  needs a bulk read of the store, which this change does not add.
- **night_lint_s**: `lint_report` once more, plus `worth_a_look` (a second walk of the pages)
  and the ledger rows.
- **night_edges_s**: the first night logs every typed edge, 50 to an event, each event
  fsynced and scanned for secrets; later nights log the difference only.

What the T8b fixes were, one line each:

- lint: the unlinked-mention regex was a flat alternation of every concept title, tried at each
  text position (now a trie), and `kinds_of.keys() - {id}` copied every page id for each page
  (O(pages squared)).
- dashboard: `build_data` re-parsed most pages from YAML past 5,000 pages because the parse
  cache's cap evicted the rows the build had seeded (now `read_notes`, the index store); and
  the first layout snapped each page to its nearest of 60,000 samples with a dense matrix,
  GBs of memory and most of the time (now box-pruned groups, exact).
- night edges: one new `EventLog` per batch, each re-reading every event's key before it
  appends (now one for the pass).
- memory: the dense snap matrix and `_pairs`'s candidate arrays (now in blocks).

No `-m perf` test pins these: the lint and edges costs only show at thousands of pages, and a
vault small enough to run in 60 s does not tell the old code from the new. The golden
tests (`tests/test_lint_scale.py`, `tests/test_dashboard_scale.py`) pin the output instead.
