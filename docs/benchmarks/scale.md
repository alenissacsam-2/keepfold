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
| 200,000, 8 GB cap | 131.5 | 168.02 | 594 / 1067 | 11.93 | 27.6 / 148.6 | 288.3 / 924.6 | 43.9 / 58.7 | 2086 / 2330 | 327 / 2126 |
| 1,000,000, 16 GB cap | 551.4 | 764.12 | 2756 / 3249 | 56.65 | 151.3 / 615.6 | 1555.3 / 4738.0 | 241.8 / 327.6 | 9332 / 9202 | 1637 / 10623 |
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
  `keepfold.mcp_server`: an `-X importtime` run found claims, cascade and reflect the heaviest
  imports. At 50k the snapshot load and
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
the rich synthetic vault, `prof.py`-style runs of `dashboard.build` and `render_html` (the old
page's renderer; runs from 13 Dec 2026 time `render_dash_snapshot`, so re-baseline) in a fresh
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
  gate is 1.5 x the 98 s measured since T8g (it was 300 s, 1.5 x the 200 s of T8c); of its 94 CPU
  seconds, about 48 are the brain's layout (`room` and the `apart` pass, below) and about 46 the
  rest of the build, the rebuild's cost.
- **today_s**: the planner's pass and the render of `Today.md`; linear, well inside the plan.
- **rollups_s**: the first run, which writes every rollup page it needs; linear.
- **rollups_noop_s**: the stamp check when nothing changed; a listing of the inputs.
- **lint_s**: about 1.2 ms a page on the loaded box, most of it reading every page from the
  index store (about 0.3 ms a page when quiet), the typed edges, and the events; the plan's 30 s
  needs a bulk read of the store. T8d added it (below): 39 s at 50k, the plan's 30 s still not met.
- **night_lint_s**: `lint_report` once more, plus `worth_a_look` and the ledger rows (T8d: the two
  share one walk of the pages). Gate 65 s since T8d (42 s measured).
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

### The brain's first layout at 50k, again (R58 T8g)

The same dashboard build and render in a fresh process on the rich synthetic vault (`gen_vault`,
seed 3), first (no stored layout) and rebuild (layout stored), old and new run one after the
other on a box other builders shared; 11 Dec 2026. Wall seconds, CPU seconds in brackets:

| pages | first, T8c code | first, T8g | rebuild, T8c code | rebuild, T8g |
|---|---|---|---|---|
| 20k | 109 (103) | 93 (90) | 21.2 (20.3) | 21.0 (20.2) |
| 50k | 178 (170) | 98 (94) | 53.1 (51.4) | 52.9 (51.7) |

A second pair of 50k first builds gave 184 (170) and 115 (102). Inside the first build,
`brainmap.build`: 50k 124 s -> 48 s, 20k 87 s -> 74 s. At 50k `room` 7.2 -> 4.9 s, the first
`apart` pass 47.8 -> 20.7 s, the second 20.6 -> 10.9 s. The plan's 30 s is still out of reach:
the rest of the build (reading and folding 50k pages, about 46 s) is not the brain's.

Layout quality at 50k, the same vault (a stored layout read back):

| | T8c code | T8g |
|---|---|---|
| pages overlapping after the first `apart` pass | 5,890 | 5,384 |
| pages overlapping after the second (as drawn) | 1,923 | 1,027 |
| median distance to the nearest page | 0.01164 | 0.01165 |
| pages with a neighbour under 0.35 of the even spacing | 7,945 | 7,209 |
| 0.02-cells holding a page | 35,201 | 35,305 |

(Not every pair can be apart: the hubs' discs, 5 % of the pages, have up to 12 times a page's
radius and fill a share of the region that no packing of spheres reaches, so the 60 rounds do not
reach zero; 1,027 is of 49,500.)

What changed, all in `brainmap.py`:

- `_apart` spent a third of its time in `free_keep`, a page snapped back to its region searching
  the 60,000 samples and every page for its spot, one page after another (3.4 ms a page, about 150
  a round). In a region of CROWD_MIN pages or more the snapped pages of a round now take their
  spots together: the 24 nearest samples from a grid of the region's samples (`_spots`, widening
  the search while a sample may be nearer outside it; exact against the all-samples sort, a test
  checks it), the clearest by a grid of the pages (`_clearest`), no two on one sample. `settle`
  snaps by the same grid. The spots differ from the one-at-a-time search's (a page does not see
  where the others of its round went), the overlap counts above are the proof they are as good.
- `_pairs` found each cell's first point by a binary search; now by a lookup in a table of cell
  starts (while it has at most 4M cells), and sums the squares as `.sum(1)` did. Same pairs in the
  same order (`tests/test_brainmap_crowd.py` keeps the old function and compares over random
  point sets); about 1.8 x faster on its own, and it serves every size.
- The pages placed by their links or by chance (one `settle` call each, 25 s at 50k) in a region
  with a crowd are only given a place to sort by there; `_level` and one `settle` of the crowd
  follow, as before. (The HTML is the same as with a `settle` for each.)
- Tried and dropped: spreading the crowd over a lattice instead of the region's random samples
  (`room` 4.9 -> 0.8 s) left more pages overlapping (6,245 and 1,413), so the code is not kept.

Small vaults: the 3k, 10k and 20k (a 19,600-page region, under CROWD_MIN) first builds give the
same HTML byte for byte before and after (hashes compared with the path of the vault taken out;
3k 402efb41..., 10k 15aaf15a..., 20k 9edd0dc3...), and `tests/test_brainmap_crowd.py` checks that
nothing of the crowd path runs below CROWD_MIN. The 50k layout differs from T8c's and is
deterministic (the same vault gave the same HTML, 69e1c59a..., in five runs). REVISION stays 2:
a stored layout is read back as it is, and only the first layout of a crowd differs.

### The brain's first layout at 50k (R58 T8h)

`brainmap.build(relayout=True)` on `scripts/bench_brainmap.py`'s synthetic vault (`make`, 50,000
pages, 60 lobes, the 8 % unsorted chats), in a fresh process, wall seconds, the old code (T8g,
254dae66) and the new one run one after the other (A B A B); 12 Dec 2026, on a box another
builder's ~60-minute test gate shared (CPU 60 to 100 % busy the whole time, so these are not the
48 s of a quiet box; read the ratio):

| BLAS threads | old runs | new runs | old median | new median |
|---|---|---|---|---|
| 16 (the bench's default) | 154.7, 97.1, 128.4, 96.5 | 83.6, 82.5, 93.0, 69.4 | 112.8 | 83.1 |
| 4 (the cap `taint.cap_blas` sets in every Keepfold process) | 113.6, 105.7, 91.7 | 75.6, 70.0, 65.4 | 105.7 | 70.0 |
| 1, nearest-page and bridge tables read from a file (the part that is not BLAS) | 77.8, 75.7 | 54.0, 52.5 | 76.8 | 53.3 |

So about 0.65 to 0.7 of the old time. The plan's 30 s is **not** shown on this box. The 48 s T8g
measured would be about 31 to 34 s at that ratio; a quiet-box run is what would say.

Output: the same, byte for byte. The digests of the blob (without its mesh), the stored layout,
the nearest-page table and the fibres, of the first build, the one-page edit and the restart
(`bench_brainmap.py --dump`), old and new, sha256 of the digest parts of the dump file:

| pages | old = new |
|---|---|
| 3,000 | 4a6ea0b01bd2... |
| 10,000 | 71dde644627e... |
| 20,000 | 1422409df276... |

At 50k the 8 runs at 16 threads, old and new, all gave blob 79133ad9f379..., layout
77f59b371f4d..., near a7896003ffa0..., fibres dbdb06e7c23d...; the 6 at 4 threads all gave blob
cf28bf7afbb5..., layout 68858ce8009c..., near 0f5b3791865d..., fibres 68b27daf5de5... (the thread
count changes the last bits of the dot products, so each count has its own digest; old and new
agree at each, and a count gives the same digest every run). Nothing
reaches the crowd path in this vault (the biggest region has 5,147 pages), and no stored layout
or rule changed, so REVISION stays 2.

What changed, all in `brainmap.py` (the bit-for-bit kernels are pinned by
`tests/test_brainmap_apart.py::test_volume_and_distance_kernels_give_the_floats_they_gave` and the
`_pairs` tests):

- `_pairs`: the cell hash made of float keys over three rows of coordinates (whole numbers below
  2^53 are exact, so the keys are the int64 ones) in a third of the time, and a cell with its two
  neighbours along z read as one range (nine lookups a query, not 27): the same pairs in the same
  order, 1.3 times faster on 478 calls recorded from the 50k run. `_apart` takes pairs it sorts
  afterwards from an unstable hash, and one hash for the few queries of every tier.
- The brain's field (`_parts`, `_capsule`) at all of a point's parts at once, `_near2` for the
  squared distances of the snap loops, a column a coordinate in `_embed`'s relaxation: the sums
  in the order they were taken before.
- The ring's pages (8 % of the vault) are lowered clear of the cerebellum in one batch (`_lower`;
  a point within 1e-9 of the limit is still decided on its own), 4,000 single-point field
  evaluations at 50k; a ring page's beacons are asked for once, not twice.
- `_spots`: a few rows (a snapped page or two a round, where the grid costs 0.4 ms to walk) scan
  every sample; the grid walk is for many rows.
- The snapped pages of a round take their spots from `_spots` together instead of one scan each
  (exact against the sort of all samples).
- `_bridge_hits` finds the pairs of a block with `flatnonzero` and `divmod` (the 2-D `nonzero` was
  7 times slower on an 8,192 x 1,024 block); `_stable`'s fit casts the vectors to float64 once.

Tried and dropped (measured, not kept): a nearest-page search that merges only what beats a row's
k-th best, tile by tile (the compare and nonzero pass costs as much as the k argmax passes it
replaces: 0.13 s a block either way, and a tile of columns gives different last bits from the
whole block's matmul); skipping the rounds of `room` and `apart` once a state repeats (none does:
the pushed pages keep moving); threads over the lobes and regions (a segfault at 3k pages whose cause
was not found, and on this box a slowdown from the GIL); `_pairs` reading the points in the
hash's order (slower: more calls on small arrays); a brute-force search for few queries (1 s at
most, not kept).

What is left (cProfile, one BLAS thread, tables read from a file, 53 s): the overlap pushes
(`_apart` 25 s, of which `_pairs` 12.6 and the snap and settle step 11.6 with the field 4.8 and the
cell assignment 3.0, and `room` 7.5), `_embed` 6.5 (the relaxation loop 3.3, `eigh` 1.5), the sites 3.4,
the groups 2.5. Most of it is the cost of a numpy call on arrays of hundreds (7 million calls, 7 microseconds
each), not of the arithmetic, so a further cut needs the rounds of all regions run in one
array. With the BLAS threads at the machine's count the box's load decides: `eigh` of a 384 x 384
matrix took 0.36 s on this box and 0.028 s with one thread, so `_embed` was 33 of 114 s and the
nearest-page search another 33; the product's cap of 4 threads avoids most of it, and the bench
(which does not go through `taint.cap_blas`) does not.

### The brain's first layout, the overlap pushes of all regions in one array (R58 T8i)

T8h's profile said most of the layout's time was the number of numpy calls (7 million on arrays
of hundreds), not the arithmetic: every region ran its own `_apart` and `_room`. T8i runs them in
one array. Design: `docs/design/v12/T8I-APART-DESIGN.md` (local history). The output is the same,
byte for byte; REVISION stays 2.

What changed, all in `brainmap.py`:

- `_hashed_seg` and `_pairs_seg`: the grid hash and the pair search of several regions at once.
  A region's cells are a block of keys of its own (its own minimum, counts and base), so a cell
  never mixes two regions and no pair crosses two; a search radius and a cell side a region.
  Inside a block of queries the pairs come query by query, each query's nine ranges in turn, by
  cell key and then by index: the order `_room` adds its pushes in (pinned by a test that compares
  the order, not only the set).
- `_apart_many` (`_apart` is one region of it): each round searches, pushes and keeps every
  region still overlapping in one go. A region with no overlapping pair stops, as the old `break`,
  and leaves the hashes. The few-queries cell cache of the tier searches is gone (it changed only
  speed).
- `_room_many` (`_room` is one region of it): the same for the room pass; the pair order per row
  is today's, so the pushes add up in the same order.
- `settle_rows` and `snap_back` in `build` (`free_keep`, split): the cell assignment, the field
  and the snap of every region's moved rows in one call; the snapped pages' search for the
  clearest spot stays per region and per page. The pass over every page as drawn uses the same
  call. `_field_in` decides a row within 1e-9 of the edge of the margin from its region's own
  batch (a batch may differ from a smaller one in the last bits), so the result holds on any BLAS.
- The ring keeps its own `_apart` call.
- `_embed_many` (`_embed` is one lobe of it): the PCA and the nearest-neighbour search stay per
  lobe, the relaxation loop of every fresh lobe runs in one array (a lobe's pages and links are a
  block of it, its random pages come from its own generator, `np.bincount` sums a bin in entry
  order, so a lobe's sums are its own). The lobes that take the fresh-region branch are decided
  before the placement loop (only a lobe's own pages decide it). About 0.6 to 1 s of the 20k build.

Output, the same byte for byte: the digests of the blob (without its mesh), the stored layout,
the nearest-page table and the fibres of the first build, the one-page edit and the restart
(`bench_brainmap.py --dump`), old (e42ab976) and new equal in all 12 parts at each size, at 4 BLAS
threads (the first build's, first 12 characters):

| pages | blob | layout | near | fibres |
|---|---|---|---|---|
| 3,000 | a4dc4a7c766f | 47d6cdee5fa1 | fc0700e6ed41 | 60743818b497 |
| 10,000 | 50eab668a829 | 19819b367ab8 | c2290069641c | e686e1973b6e |
| 20,000 | c1bebaa1dabc | fbac78a91a95 | e68d7c37d2d3 | a893a3f7f516 |

The test-suite fixture vault (relayout, then a late page; with and without vectors; with and
without `CROWD_MIN` lowered to 20, so the crowd path runs) gave the same positions and stored
layout too. New tests (`tests/test_brainmap_apart.py`): `_pairs_seg` against `_pairs` per region
(same order, same differences, none across regions, the search path over 2^22 cells);
`_apart_many`, `_room_many` and `_embed_many` against a verbatim copy of the T8h `_apart`, `_room`
and `_embed` run on each region (lobe) alone, bit for bit, with the rows and points each `keep`
call gets; a field, a cell
assignment and a row norm of a batch against the parts; the guard band.

Time (this PC, loaded and noisy: other jobs ran at times; not the bar), first build, 4 BLAS
threads, alternating old and new:

| pages | old | new |
|---|---|---|
| 3,000 | 4.59, 4.44 s | 3.59, 3.53 s |
| 10,000 | 11.53, 11.05 s | 8.42, 8.34 s |
| 20,000 | 18.28, 18.04 s | 15.31, 15.46 s |

The one-page edit and the restart did not change (1.6 s and 3.3 s at 20k): they run few regions.
At 20k the regions are small (about 330 pages) and the gain is about 15 %; the call count falls
with the regions times the rounds, so the 50k gain should be larger. **The 50k numbers come
from the quiet box**: `scripts/bench_brainmap_ab.sh` (7 old and 7 new builds, alternating, 4 BLAS
threads, the digests of all 14 compared).

### The brain's first layout, the all-pairs searches pruned (R58 T9)

T8i left the first layout at 58.8 s at 50k against the 30 s bar. A cProfile of the 50k first
build (one process, 4 BLAS threads, a box other builders kept at full load, so read the shares,
not the seconds) put 40 of its 119 s in `_fibres`, and that was two all-pairs matrix products:
`near_table`, the exact nearest-pages search of every page against every page (26.5 s: 49 blocks
of 1,024 rows by 48k columns, then `k` argmax passes over each) and `_bridge_hits` (12.8 s: every
lobe's rows against every later row). Nothing else is quadratic; the rest is the layout's
thousands of small numpy calls, which T8h and T8i already cut.

What changed (`prune.py`, `neighbours.py`, `bridges.py`; REVISION stays 2):

- `prune.make_cells`: pages go into about n / 400 cells (16 to 128) by four rounds of seeded
  spherical k-means on a sample of 12,000, each page to its nearest centre. A cell keeps its
  centre, its largest angle `rho` to a member and its largest norm. The 5 % of pages farthest from
  their centres (outliers stretch a radius to 85 degrees) are kept in one last cell that is never
  skipped.
- `prune.upper`: no member of a cell has a dot product with a page above
  `|page| x (largest norm) x cos(max(angle to the centre - rho, 0))` (the triangle inequality on
  the sphere), plus a slack of 5e-3 rad on every radius and 1e-4 on every bound for float32.
- `_knn_pruned` (the nearest-pages table; `_near` asks for it with `_knn(pruned=True)`, from
  `PRUNE_MIN` = 16,384 rows, with no deadline): for each cell's pages, the cells in order of how
  much they can reach, each searched only for the pages whose k-th best so far is at or below the
  bound, a block merged into the running best by entry when few of its entries reach it. The
  neighbours are the dense search's (ties by index). A lobe's own relaxation (`_block`) keeps the
  dense search: its dot products feed the layout.
- `_bridge_hits`: the same cells; a block of a lobe's rows is searched against the live cells'
  later rows only. The pairs and their order are the dense search's.
- Both give the dense search back, before or after a first look, when the cells would skip too
  little (more than 60 % of the dense work) or a vector is not finite. Clustered vectors
  (a vault's lobes) prune; a flat cloud does not, and then the cost is the dense search's plus
  the cells (about 1 s at 50k).

Output. A smaller matrix product differs from the dense one in the last bit of a float32 dot
product, so the 20k first build (the first size that prunes) is no longer byte for byte: the
layout is (sha256 3a349840733f... old and new, 20,000 pages), and the 3,000 and 10,000 builds
are equal in all of blob, layout, near table and fibres. At 20k the near table differs in 2 of
19,970 rows (1 as a set: a tie at the eighth place), the fibres are the same 39,476 edges (599 in
another order among equal scores), so the blob digest changes (0b3c77e2e8de -> 99c1784c887f).
`tests/test_brainmap_prune.py`: the bound holds for every pair (with norms and zero rows), the
pruned search equals the dense one (ids equal but where two dot products are within 1e-6), the
bridge pairs and their order equal the dense ones, and the dense search comes back for an
unclustered or non-finite matrix.

Time, 20,000 pages, one first build in a fresh process, 4 BLAS threads, a box at full load
(28 Dec 2026): old 64.3 s wall (36.7 s CPU), new 43.7 s wall (21.8 s CPU).

At 50k: the cProfile above, run again after the change on the same loaded box, put `_fibres` at
38 of 183 s (21 %, down from 34 %), before the k-means sample and the cheaper bound made the
cells cost less. The 50k wall seconds of the bench's own command, old (`lead/int4`) against new,
alternating, were **not measured**: every timing slot (`bench.lock3`) stayed taken by other
builders' benches for more than two hours. Run them on a quiet box with
`OLD_REV=<the commit before T9> bash scripts/bench_brainmap_ab.sh`; the R58 bar (30 s) is
**not shown met** by this change alone: the layout's own small-call cost (the relaxation, the
overlap pushes, `eigh`) is untouched.

#### Round 2 (R58b): the profile is flat, three exact cuts

A cProfile of the 50k first build with one BLAS thread and the CPU clock (so a loaded box does
not move the shares; 75 s of CPU) put the cost in: the overlap pass `apart_pass` 33 % (the grid
pair searches `_pairs_seg` / `_hashed_seg` 17 %, the snap-back loop `snap_back` 12 %), the
placement 20 % (the in-lobe relaxation 10 %, the pages with no vector, which were settled one at
a time: 2,500 `settle_rows` calls), `_fibres` 14 % (the pruned near table 9 %), the room pass 12 %,
`eigh` of the lobes' PCA 2.5 %, `_capacity` 3.8 % (a fixed 60,000 samples, so it does not grow
with the pages). No single piece is above a third, and none is a loop that does not need to run
(the relaxation is a fixed 100 rounds, the overlap passes stop per set already).

What changed (the layout, the blob, the near table and the fibres are **byte for byte** the
same: sha256 of all four equal across old and new for the 20k bench's full build, one-page edit
and restart, and for the 50k full build):

- `placement._place_by_links`: a page with no vector is placed from the places of its linked
  pages that come before it in the placing order, so the pages that do not read each other
  (a wave, `_link_waves`) are computed together and settled in one `settle_rows` call, each page
  a region of its own so its field and its snap are what it would alone. 1,002 calls at 20k
  became a few dozen (`_assign` 1,005 calls to 113).
- `neighbours._merge`: the lexsort of three keys became one int64 sort (row, the score flipped
  to sort descending, index + 1) when the scores are float32 without NaN (else the lexsort):
  3 to 4 times faster, the same order.
- `settling._clearance`: the pages in a box are found on the first axis, then tested on the
  other two among those (a test of every page on all three axes was a quarter of a snap).
- `store._stamp_born`: today's date is found once, and only for a page with no day of its own.

Time on a box at full load (28 Dec 2026, other builders' jobs on all 16 CPUs), the same
command old (`lead/r58`) against new, alternating: 20,000 pages, one BLAS thread, CPU seconds
17.6 / 17.1 / 17.2 old, 16.8 / 16.5 / 16.7 new (3 % to 4 %), wall 27.4 / 27.7 / 27.7 old,
21.2 / 19.8 / 21.3 new (the wall difference is the box's load, not CPU: do not read it as 25 %);
50,000 pages, 4 BLAS threads, one run each: old 101.8 s wall (75.2 s CPU), new 98.9 s (71.9 s).
The R58 bar (30 s) is **not met**, and no number here shows it met: the box was never quiet.
The next costs, in order: the overlap pass's grid searches (a hash is built per tier and
round), the snap-back loop, the relaxation (a fixed 100 rounds, 7 s of 75), the PCA `eigh`
(60 calls of 384 x 384; a different solver may flip an eigenvector's sign and so mirror a lobe,
so it was not touched). Early stopping the relaxation or the overlap rounds would move
positions, and was left out because the golden tests demand the same ones.

#### Round 3 (R58c): positions may move once; the bar is still missed

The lead allowed the layout to change once, if the map's quality held. The pre-registration is
`docs/benchmarks/prereg/R58C.md` (written before any change); the measure is
`scripts/bench_brainmap_quality.py` (the bench's vault, `relayout=True`, one BLAS thread, CPU
seconds of the build; overlaps, neighbour preservation, lobe and group labels, determinism).
Old = `lead/r58b`. Box at full load (28 Dec 2026), so the CPU seconds carry a few seconds of noise:
old was run once at 50k, new twice.

What was kept (one commit): `settling.snap_back` puts the pages it snapped back all at once
(`nearest._clearest`, the crowd path, no two on one sample) from `SNAP_BATCH` = 3 snapped pages of
a region, not only from `CROWD_MIN` pages in the region. Before, each snapped page was a search
of its own (18,500 of them at 50k, 0.65 ms each). A page's spot is chosen against the pages as they
were, not after each earlier snap, so positions move: at 10k 0.06 % of the pages (a region
rarely has 3 snapped pages in a round), at 50k 79 % (the change is chaotic: a different snap in
round 5 shifts later pushes; the median move is 0.009 layout units).

| line | 10k old | 10k new | 50k old | 50k new |
|---|---|---|---|---|
| 1 overlapping page discs after the overlap pass | 0 | 0 | 427 | 123 |
| 2 neighbour preservation (10 by vector in 30 on the map, 4,000 pages, mean) | 0.6277 | 0.6278 | 0.2237 | 0.2275 |
| 2 paired delta (new - old), bar -0.01 | | +0.0001 | | +0.0038 |
| 3 lobe labels equal / group ARI (bar 0.98) | | yes / 1.0 | | yes / 1.0 |
| 4 same positions twice (same process, same seed) | yes | yes | not run | yes |
| CPU seconds of the first build | 11.4 | 10.1, 11.0 | 65.2 | 61.5, 62.9 |

All four lines hold. The cProfile of the 50k build (CPU clock, one BLAS thread) went from 80.7 s
to 73.2 s: `apart_pass` 29.3 to 23.2, `snap_back` 12.4 to 8.7 (`_clearest` is 5 ms a call:
it builds a grid of the region's pages each time). Golden tests changed: **none** (every golden
and parity fixture is small enough that no region has 3 snapped pages in a round; the 169 tests of
the brain suites pass). New test: `tests/test_brainmap_crowd.py`, `snap_back` takes `_clearest`
from `SNAP_BATCH` snapped pages and not below, and lands each on a sample of its own. The stored
layout's parameter hash is not changed, so a stored layout stays as it is; only a first layout or
a relayout takes the new snaps.

Tried and **not kept** (numbers measured, no quality line failed except where said):

- **Early stop of the relaxation** (`inlobe._relax`, a lobe stops when no page moves more than
  EPS, each lobe as it would alone, so a block's result does not depend on the others). The largest
  step of a round in a lobe is the learning rate `(1 - e/100)` times forces clipped at 4, and the
  random repelling pages keep it large: 2.3, 2.0, 0.9, 0.6, 0.16, 0.014 at rounds 10, 30, 50, 70,
  90, 99. There is no point at which the movement is small before the schedule ends. At 10k
  (neighbour preservation, paired delta against old): EPS 0.5 gives -0.0405, 0.25 gives -0.0219
  (both fail line 2), 0.1 gives -0.0027, 0.05 gives -0.0024 (hold, but stop only in the 90s of 100
  rounds: about 6 % of the relaxation, 0.6 % of the build), while every page moves a little. Moving
  every position for 0.6 % is not worth it.
- **A prefilter in the pair search** (`_pairs_seg` hashes only the points near the queries when
  they are under a sixth of the points; exact, the 50k layout stays `a8e97f46a2dd0bad`): the hash
  fell from 7.1 to 3.4 s of the profile and the filter cost 4.2 s; the 50k CPU was 72.2 s against
  65.2. The same filter once a round, in `_apart_many` (the bigs kept, the near points of each
  asked page at its own radius): the layout is the same again, CPU 66.7 s, profile 78.3 against
  80.7 s. The pair search's cost is not the hash: it is the candidate pairs of the bigs' wide tier
  searches, which both versions still make.
- **Fewer overlap rounds** (`APART_ROUNDS` 60 to 40 and 45, with the snap change): CPU 59.6 and
  61.1 s, but overlaps 455 and 479 against old's 427 (line 1 fails), while at 60 rounds the same
  code leaves 123. How many discs are left at a cap moves erratically from one change to the next,
  so a cap lower than 60 was not kept. At 50k the overlap passes never reach "no overlap left"
  inside the cap, so there is no earlier stop to take.

Result: **30 s is not reached**. 50k first build, CPU, one BLAS thread: 65 s before this round,
about 62 s after (a box at full load; the best case seen was 59.6 s with a cap that fails line 1).
The profile is flat (the overlap pass 23 s of 73, the placement 14, the fibres 12, the room pass
10, the relaxation 6, the lobe groups 3.5); the next gain is a persistent pair
structure across rounds or a different overlap algorithm (a sweep, not a hash rebuilt each round),
which is a rewrite, not a cut.

### The page walk at 50k (R58 T8d)

The read-only walk (`vault.read_notes`) read the store with one SQL point query and one `stat`
per page. Now: one query a kind (`index_ro.page_rows`: the open, settled rows of that kind; a
walk holds the rows of the kind it is in only), the stat from the directory listing
(`os.DirEntry.stat`, free on Windows) and a sort on the case-folded path string, not on `Path`s.
A page that would be read from its file before (stat changed, new, private, unconfirmed, a time
of day in its fields, no store) still is: `tests/test_bulk_walk.py` (hypothesis) gives the same
ids, kinds, paths, fields, bodies and order from the bulk walk, the per-page lookup and the file
walk, over fresh, edited-outside (the size kept, too), private, unconfirmed, time-of-day, new and
removed pages, and over a parse cache seeded from the store as the dashboard does. A page in
`_PARSED` with an inode in its key still takes `path.stat()`. Two more cuts in `lint.py`: a
finding's text is built only for the findings the cut keeps (a 50k vault finds 340,000 of them,
and `plain()` of each was 15 % of the run), and the night pass walks the pages once for
`lint_report` and `worth_a_look`.

Profile of a 20k rebuild before (cProfile, tottime, one box shared with other builders):
`levels._Items.item` 6.0 s (238k calls), `dict.get` 5.6, `os.stat` 2.8 (46k calls), a regex
`search` 2.0, `dashboard._row` 1.3; `vault.iter_notes` 10.8 s cumulative of 61.7 s, the
`levels.fold` pair 12.6. Of `lint_report` (38 s under the profiler): `iter_notes` 9.4,
`findall` of the mention regex 6.4, `render.plain` 5.6, the link scan 2.9, events 3.1.
After: the dashboard's `iter_notes` 4.6 s cumulative of 41.5; lint's `findall` 5.9 is now its top
cost, then the link scan 2.1, then `page_rows` 1.2.

Wall seconds (CPU in brackets), a fresh process each, the store built, the layout stored, a box
other builders shared:

| step | 20k before | 20k after | 50k before | 50k after |
|---|---|---|---|---|
| the walk alone (`iter_notes(readonly=True)`) | 4.1 (3.8) | 2.4 (2.2) | not measured | not measured |
| dashboard rebuild (`build` + `render_html`) | 24.8 (23.4) | 24.8 (23.0) | 62.7 (59.1) | 61.0 (58.0) |
| `lint_report` | 20.0 (19.1) | 15.5 (14.7) | 54.6 (51.6) | 39.0 (36.8) |
| night lint pass (first run, fresh ledger) | 25.7 (24.0) | 17.0 (15.4) | 67.7 (65.2) | 42.3 (39.8) |
| peak working set, rebuild, MB | 577 | 607 | 1302 | 1383 |
| peak working set, lint, MB | 363 | 255 | 947 | 556 |

(The night pass "after" at 50k includes the shared walk; with the two cuts but separate walks it
was 50.0 s.) The 50k first build of the dashboard (layout) took 195 s, as in T8c.

The plan's bars: lint 39 s against 30 s, not met. The dashboard rebuild 61 s against 30 s, not
met, and the walk was not where its time is: the walk is about 2.5 s of a 20k rebuild, and the
rest is `levels.fold` (run twice, the second to a cut day for the "before" board), the
confidence mirror, `planner.today` and `last_active`, the event view and `brainmap.build` (4 s),
none in a file T8d may edit. The next cut is the fold in `levels.py`: `_Items.item` resolves each
event's concept (`follow`, `concept_of`, `linked`): 238k calls and 9.6 million `dict.get` calls
in a 20k rebuild under the profiler, and the dashboard runs it for the fold, the cut fold and again for the mirror and
the evidence. Lint's floor is the mention regex (a trie over every concept title, run over every
page's text) at about a quarter of it.

### The mention scan at 50k (R58 T8f)

`lint._mention_scanner` replaces `mention[0].findall(...)`: the page text is lowercased once and
matched by the same trie **without** `re.IGNORECASE`. The flag is what made the scan slow: with
it sre cannot skip positions by a first-character set, so the regex ran at every position
(`findall` over a 20k vault's text: 7.1 s with the flag, 3.3 s lowercased; both measured in one
process on the same bodies). A word-token scan (a dict of casefolded titles by word n-gram) was
tried first and dropped: `re.findall(r"\w+")` over the same text costs 2.7 s, as much as the
regex it would replace. Two more cuts: the link strip and the wikilink scan (`_out_edges`) are
skipped for a body with no `[[`.

The scan is exact, not approximate. sre's ignore-case match of a literal is `lower(text char)
== lower(title char)`, except for the case partners in `re._casefix._EXTRA_CASES` (dotless i,
long s, Greek variants, old Cyrillic forms, ...). So the scanner sends a text to the
old regex when it holds a partner of any character of any title, when `.lower()` changes its
length (U+0130), or when a title holds sigma (contextual lowering); and for the whole run when
`re._casefix` is missing or a title character is not a `.lower()` fixed point.
`tests/test_lint_mentions.py` (hypothesis, 1,000 generated cases of Unicode letters, partners,
Indic marks, digits, `_`, `-`, `'`, prefix titles, repeated and adjacent mentions, stripped links)
gives the same keys and matched text as the old regex; one test checks the Unicode facts over all
1.1 million code points. With the fallback removed the test fails (`ab ı` vs `ab i`).

`lint_report`, a fresh process each, the store built, the box shared (CPU in brackets; wall of a
busy box varies by 10 s, CPU is the steadier number), the best of two:

| step | 20k before | 20k after | 50k before | 50k after |
|---|---|---|---|---|
| `lint_report` | 18.5 (15.9) | 17.1 (14.1) | 52.8 (40.4) | 41.2 (36.2) |

Same findings (the report's hash is equal at both sizes). 36 s of CPU at 50k against the plan's
30 s: **not met**, about 10 % off. What is left at 20k under the profiler: the scan 4.9 s, the
wikilink scan (`relink.TOKEN_RE`, not in lint.py) 2.6 s, `page_rows` 1.4 s, building the
report's 350,000 findings 1 s. The scan's floor is 100 ns a character: 32 million characters of
page text. The gates stay (lint 60 s, night lint 65 s): the 50k wall on this box ranged 41 to 81 s.

### The dashboard rebuild's repeated passes (R58 T8e)

A rebuild resolved the event log once per pass: `levels.fold` for today, `levels.fold` again to
the cut day for the "before" board, `levels._items` for the evidence, the confidence mirror,
`planner.today`, `last_active` and `calibrated`. Each ran `placed` (a sort), the remap map and
`_Items.item` (`follow`, `concept_of`, `linked`) over every event: 238k `item` calls for a 20k
vault's 40k events. Now `dashboard.build_data` opens `levels.sharing()`, and inside it:

- `levels._stream` resolves the log once: the placed events, each one's `_Item` and the
  `_Items` state. `_items` and `fold` read it while the events are the same objects (a list
  copy and an `is` check per event, not equality) and the problem concepts equal; any other
  call resolves its own events and leaves the shared stream alone.
- The "before" board needs only the mistakes as of the cut day (`levels.mistakes_as_of`), and
  those are a fold of the items alone. When the items of the events up to the cut day are the
  first ones of the whole log's (the events are a prefix of the placed list, the remap map and
  the asks their grades name are the same: a later void, remap, regrade or ask, or a clock
  that put a day out of order, fails the check) they come from the shared stream; else that
  slice is resolved by itself. No FSRS pass, no second `result`.
- `planner.hidden` walks the vault once (three calls in a rebuild).

`_row` took each page's `mtime` with a `stat`; a folder's listing now gives them all
(`dashboard._mtime`, one `scandir` per folder, the page's own `stat` when the listing lacks
it). `_Items.follow` returns at once for an object no remap names.

Equivalence: `tests/test_dashboard_fold_reuse.py` (hypothesis over `foldgen.histories`: voids,
regrades, remap chains and cycles, problem links, skewed clocks) gives the shared items, the
fold, a fold of a filtered copy or a generator, and the cut-day mistakes (inside and outside a
block, from the stream and from the slice) equal to the old code copied into
`test_levels_resume.py` (`old_items`, `old_fold`), by hand the cases that must not read the
stream, and a dashboard built both ways equal. On the 20k and 50k vaults below the blob (every
key but the shipped help text, which the old source tree lacked) hashes the same before and
after (sha256 over the sorted JSON, 20k: 46,127,748 bytes, 50k: 114,393,476).

Wall seconds (CPU in brackets), a fresh process each, `build` + `render_html`, the store built,
the layout stored, a box other builders kept at full load (the old column is `c0c78128`'s
source on the same vault, runs interleaved):

| vault | before | after |
|---|---|---|
| 20k pages (40k events) | 26.5 (23.2), 21.0 (20.3), 23.0 (22.2) | 16.6 (16.0), 16.9 (16.3), 16.5 (15.9) |
| 50k pages (100k events) | 57.2 (54.9), 55.6 (53.9), 57.4 (55.4) | 40.1 (38.6), 41.0 (39.6) |

Under cProfile, a 20k rebuild: `levels._Items.item` 238k calls (T8d) to 40k; the `levels.fold`
pair 12.6 s (T8d) to 5.4 s cumulative (of it the stream 2.5 s, FSRS `result` 2.1 s), and the
cut-day board 1.0 s on top; the `os.stat` calls (2.3 s, 21k of them) became one listing a folder. What is left at 50k (cProfile, so about 1.7x the wall): the
page rows (`_row` 15 s: the link scan, `page_date`, `plain`), the walk 12 s, the
fold 12 s (`item` 4.0, `placed` 2.8 twice, `result` 4.7 of FSRS for 2,955 concepts), the event
files 6 s, the brain 6 s. The plan's bar is 30 s: not met (40 s), and the page rows and the walk
are not in the fold's files. `dashboard_s` in `scripts/bench_scale.py` (300 s) is the first
build, with the brain's layout (195 s in T8c), which this does not touch: not tightened.

## Prefetched lookup (R56)

Plan target: a prefetched lookup with a p75 under 15 ms. Today the brain answers the hook's
`prime`, and the AI's first MCP call after it (`keepfold_prime(prompt, related_only=true)`, which
`prime_hook.NEXT` tells it to make; `NUDGE` the same with `related_only` false) used to compute its
selection on arrival. Now `keepfold.prefetch` computes that selection after the hook's answer is
sent and keeps it in a 64-entry, 10-minute cache of the brain; the MCP call then runs everything
around the selection (chat log, tags, X-ray row, next line) and skips the selection itself. What
makes an entry valid, and what is deliberately not cached, is in `src/keepfold/prefetch.py`.

`uv run python scripts/bench_scale.py prefetch --pages 10000 --tmp <folder on D:>` (the scale
vault, its store built, no embedder loaded, so the search is its keyword arm, as `prime` above):
the tool call as the brain serves it (`build_server(..., call_lock=...)`, the SDK's in-memory
client, request in to result out), 40 two-word prompts, each timed as a miss (cache empty) and as a
hit (`prefetch._run` first, as the brain does). The hit is asserted to compute no selection and to
return the miss's result. Milliseconds:

| pages | hit p50 / p75 / p95 | miss p50 / p75 / p95 |
|---|---|---|
| 10,000, run 1 | 9.6 / 10.0 / 12.5 | 37.6 / 52.9 / 70.8 |
| 10,000, run 2 | 10.5 / 11.3 / 28.6 | 45.5 / 67.3 / 152.1 |
| 10,000, run 3 | 9.6 / 10.3 / 11.2 | 37.8 / 51.7 / 77.9 |
| 2,000 (`tests/test_prefetch_perf.py`, `-m perf`) | 9.0 / 11.4 / 25.0 | 58.0 / 61.4 / 115.5 |

12 Dec 2026, Windows 11, Python 3.14, on a loaded box (other builders and a test gate, CPU 59 %
busy during the runs; the miss column in particular is higher than a quiet run's). The first
prefetch of a brain's life also builds its prefetch core: 0.1 to 0.5 s here. About 6 ms of a hit
is the tool call's fixed work around the selection (the index's refresh, the marker, the chat and
X-ray parts, the next line); the rest is the SDK's framing and the worker-thread hop.

Three things shaped the numbers:

- A hit scans no page files. At 10k pages a call's stat scan (`RESCAN_S`, every 1.5 s) costs 0.1
  to 1 s, which alone is over the target. Writes through Keepfold (the CLI, the app, another
  server) are caught by the write token (`.keepfold/writes`, replaced by `Vault._track`); a page
  an outside editor changed waits for the next call that scans.
- `semantic.stamp` (the vector store's change stamp) opens the store and parses `config.yaml`
  on every call; the marker stats the store's files instead.
- A store that is new keeps a thread filling its name keys (`keepfold-graph-fill`) for a while,
  and that thread shares the GIL: before the bench waited for it, hit p75 was 100 to 190 ms, with
  the same code. A vault in use has no such thread running.

## A late sync bundle (E1.7, 28 Dec 2026)

`scripts/bench_late_sync.py`, pre-registered in `docs/benchmarks/prereg/E-LATE.md`. A synthetic vault
of 50,000 pages and a 2-year event log (`bench_folds.build` mix); a warm process holds the view and
the levels fold; a bundle of 2,000 events stamped 30 days before the log's end goes through
`sync.apply.apply_bundle`; then the next `levels._folded` (the view it needs included) is timed, and
its result and the view are compared byte for byte with a full replay (fold cache off, new process).
Relative timings on a loaded box (other builders running).

Before the fix, a late older event made `EventLog.view()` sort and re-index the whole log from
position 0 (hashing every id twice, rebuilding every per-kind position list), however late it was.
Now `events._rewind` keeps the index up to the digest block that holds the insert, so the work is
proportional to the events after it.

| log | concepts | next view, before / after | next fold, before / after | next total, before / after | equals full replay |
|---|---|---|---|---|---|
| 100,000 events (the plan's scale: this file's 50k-page row has 100k events) | 3,000 | 1.2 s (300 concepts, run 0) / 0.12 s | 0.9 s / 0.89 s | not run / 1.01 s | yes |
| 1,000,000 events (stress) | 300 | 12.0 s / 1.35 s | 13.6 s / 9.6 s | 25.6 s / 10.9 s | yes |

Bar (next fold over 1.5 s, or a difference from full replay): the 100k row passes after the fix (it
failed on the view alone before: the 1M run, 25.6 s). The 1M stress row still fails the time bar
(10.9 s): the late events touch every one of 300 concepts, and each concept's FSRS schedule is
replayed from its first day (`levels.cells._record`: one card per concept, no per-day checkpoint),
about 9 s of the 9.6. It is equal to the full replay. Left as it is: a log of 3,300 events a concept
is denser than a real learner's; a day-level card checkpoint is the next step if one needs it.

A new process after the late bundle (cold, the older slot on disk) took 10.2 s at 100k and 76.6 s
at 1M: `foldcache._tail` refuses a slot when an event sorts inside what it folded, so the process
parsed the whole log and folded it again, as a full replay does (6.7 s and 105 s).

### The cold start after a late bundle (E1.7b, 28 Dec 2026)

The fold writes its older in-memory checkpoints next to `levels-latest` as checkpoint slots
(`levels-c<n>.json.z`, the newest 6 kept). A checkpoint slot is a state at an earlier position of
the same log with the same manifest, plus `closed`: the event files whose every event is before the
state. A process with no view reads the files that are not closed whole (events after the state
only), the new files' events, and folds those on the state, so a late event that sorts after the
state resumes from it; a late event before every slot, a void, remap or regrade in the new events, or
an ask after its grade still ends in the full replay. The levels fold hands each checkpoint the newer
state's schedule memo (`_Levels.carry`; a memo entry is keyed by its items, so it is exact for any
log), so only the concepts a late event touched have their FSRS schedule folded again.
`_new_scheduler` is now one object per retention (it holds parameters only).

`scripts/bench_late_sync.py --events 100000 --pages 5000 --concepts 3000 --runs 3`, one box shared
with other builders (relative timings): the cold next fold is the median of 3 new processes, with the
checkpoint slots and with them set aside (the behaviour before), on the same vault; the result and
the view's ids equal the full replay's every time.

| log | concepts | warm next (view + fold) | cold next, before | cold next, after | full replay | equals |
|---|---|---|---|---|---|---|
| 100,000 events (the plan's scale) | 3,000 | 0.94 s | 7.86 s | 1.33 s | 8.56 s | yes |
| 100,000 events | 300 | 2.56 s | 11.67 s | 2.15 s | 7.81 s | yes |

The bar (next fold of 1.5 s) now holds for the cold start at the plan's scale. At 300 concepts (333
events a concept) the late bundle touches every concept and each one's FSRS schedule is folded from
its first day again, as in the warm path; the box was also busier in that run (the view alone took
9.0 s). Not done: a day-level card checkpoint, which would need a per-concept card state at several
days kept in the memo and found again from the older memo entry (a large change to `levels.cells`);
the 1M stress row was not run again.

Disk (28 Dec 2026, `levels-latest` and `levels-c<n>` after a full fold, flushed): at 100,000 events
and 3,000 concepts latest is 0.96 MB and the four checkpoint slots 0.72, 0.80, 0.86 and 0.94 MB
(3.3 MB, 3.5 times latest; 4.3 MB in all). At 1,000,000 events and 300 concepts latest is 3.67 MB
and the four are 2.29, 2.61, 3.00 and 3.48 MB (11.4 MB, 3.1 times latest; 15.1 MB in all). A
checkpoint is never larger than the state after it, so the 6 kept stay under 6 times latest, and
the slots live in `.keepfold/folds/` like latest: outside every backup, export, sync bundle and git
commit, and in this computer's `~/.keepfold/cache/<id>/folds/` when the vault is in a sync client's
folder.

Equality is also a test at a few hundred events (`tests/test_late_bundle.py`: the index start, the
digests, the per-kind positions and sums, and the levels fold after a late bundle equal a fresh
replay).

## 1M-page baseline after the sliced save (S16 rerun, 30 Dec 2026)

The first S16 run (8 GB cap, `main` before this change) died with `MemoryError` in
`semantic.vector_fill._save`. A full first fill kept every embedded page in the unsaved set and
saved all of them at the end, in one call that built a path map of the whole vault
(`{id: path}` over the 1,000,000 index ids) and one dict of every row's manifest for a single
`vecstore.put`. `_save` now writes `vector_fill.SAVE_SLICE` (20,000) rows at a time, in id order
inside a slice, and a full fill saves each time that many rows are unsaved (so a stopped first
fill keeps its rows, as a `newest` build already did). Test:
`tests/test_vector_fill_slices.py` (no `vecstore.put` gets more than a slice, every row lands).

Command (the same flags as the first run; only the cap differs in the second attempt):

```
uv run python scripts/bench_scale.py baseline --pages 1000000 --tmp <scratch folder> --cap-gb 8
uv run python scripts/bench_scale.py baseline --pages 1000000 --tmp <scratch folder> --cap-gb 16
```

Machine: the same Windows 11 box as above (AMD64, 16 logical CPUs, 24 GB RAM, Python 3.14).
Idle CPU before each start, five 2-second samples: 15.5, 10.6, 15.8, 10.4, 17.4 % and 14.5, 15.7,
16.6, 19.3, 11.0 % (the Claude app and Keepfold running, no bench). Nothing else of ours ran
during either attempt; the box's other background processes stayed on, so the timings are
relative. The cap is a per-process committed-memory limit (`--cap-gb`); the R71 gate's memory
bar is the 16 GB server budget, so the second attempt uses that cap and changes no bar.

### The 200,000-page check (same flags before and after, `--cap-gb 8`)

| code | run peak private / WS | first vector fill | whole bench |
|---|---|---|---|
| before (`main`) | 2,599 / 2,226 MB | 98.0 s | 24 min 56 s |
| after (sliced save) | 2,330 / 2,086 MB | 107.9 s | 17 min 26 s |

The peak falls by 270 MB (10 %), which is the one-call save's working set at 200,000 pages
(about 1.3 KB a page, so about 1.3 GB at 1M). The fill itself takes about 10 % longer (the
rows are written in 10 slices per pass instead of once). The whole-bench time is not a
comparison: the generator, the name-key fill and the box's load differed between the two runs.
A phase profile of the fixed fill on that vault with its vector store removed (private MB):
1,132 before the fill, 1,501 after the chunk-0 pass, 1,941 after the tail pass, and the final
save and read-back raised the peak by 24 MB only (1,949 to 1,973), so the save's own working set
is flat now.

### The 1M-page runs

| step | 8 GB cap | 16 GB cap | bar (R71, 1M) | verdict |
|---|---|---|---|---|
| generate 1,000,000 pages | 622.2 s | 551.4 s | none | recorded |
| index build, fresh process | 785.8 s; peak private 3,248 MB | 764.1 s; peak WS 2,756 MB, peak private 3,249 MB | none | recorded |
| name-key fill (`graph.fill_later`) | not timed (the run failed) | 2,396 s | none | recorded |
| first full vector fill | `MemoryError` in `_embed_tails` | 862.1 s, 2,000,011 chunks | none | recorded |
| cold start (import, open, first find) | not reached | 56.6 s | reopen under 30 s | FAIL |
| find p50 / p95 | not reached | 151.3 / 615.6 ms | p95 under 100 ms | FAIL |
| prime p50 / p95 (keyword arm) | not reached | 1,555 / 4,738 ms | none | recorded |
| recall vector part p50 / p95 | not reached | 241.8 / 327.6 ms | none | recorded |
| refresh | not run (`baseline` does not time it; `incremental` does) | not run | under 200 ms | not measured |
| peak memory of the run | over the 8 GB cap | peak private 9,202 MB, peak WS 9,332 MB | within 16 GB | PASS |

The 1M row is in the table above (16 GB cap) and in [scale.json](scale.json).

What this shows:

- The save is no longer where the 1M fill stops. With the slices the 8 GB attempt got through
  the chunk-0 pass and its saves, and died later, inside the tail pass, on `changes.changed.add`:
  the process had run out of committed memory just holding the rows (84 minutes in all). The
  in-memory copy of a first fill is float32: measured at 200,000 pages it takes about 1.85 KB a
  page after chunk 0 and 2.2 KB more after the tail chunk, about 4 KB a page, on top of the index
  and the name keys (about 3 GB of working set before the fill starts at 1M). That is about 7 to
  8 GB of steady state at 1M before any transient, so the 8 GB cap does not hold. Not changed
  (the cache is not redesigned here).
- With the 16 GB cap the run completes and the memory bar holds: peak private 9.2 GB at the top
  of the first fill, 5.6 GB after it, once the rows are views of the mapped float16 file.
- The R71 time bars do not hold at 1M with today's code: cold start 56.6 s against 30 s, find
  p95 616 ms against 100 ms. Find p50 is 151 ms; the 200,000-page row is 27.6 / 148.6 ms, so
  find scales about linearly with pages here, not flat.
- The name-key fill is the longest step after generation and build (40 minutes at 1M, 9 minutes
  at 200,000).
- Refresh was not measured (see the table).

Verdict: S16's 1M row is measured now (16 GB cap): memory PASS, reopen FAIL, find p95 FAIL,
refresh not measured. At the 8 GB cap the first vector fill still fails at 1M, in the cache
rather than the save. Left open: a float16 (or mapped-file) form for rows already saved, which
would cut the first fill's resident rows by half or more; the `incremental` bench for refresh.

## The cold start at 1M, profiled at 200,000 and 400,000 pages (30 Dec 2026)

The 1M row above reopens in 56.6 s against the R71 bar of 30 s. The reopen was profiled on
synthetic vaults of 200,000 and 400,000 pages (`scale_vault`, an index built by `baseline-build`,
a fresh process, the first `keepfold_find` run inside `callgate.running()` as the server runs it).
The 1M build was not repeated.

Where a reopen's first find spent its time at 200,000 pages (`cProfile` and a timer on each phase):

| | cost at 200,000 pages | what it is |
|---|---|---|
| 1 | 5 to 8 s, with the store's lock held | `IndexStore.files()`, which the scan thread called at open (`scan_outside`) and which `sync(outside=...)` called on every scan: three maps of every page's `Path` (600,000 entries; `Path.__hash__` normalises the string each time). The first find waited on the lock in `edges_into_kinds` (0.2 s to 6 s) |
| 2 | 1.6 to 6 s | `cascade.pages` built `status` for every page, a `json.loads` of each lazy row's fields, though a rule asks for a few pages (plans, the ends of an edge) |
| 3 | 1.7 to 2.8 s | `IndexStore._load_rows`: the scan of the pages table (the body is inline in the row, so the whole table is read) |
| 4 | 10 s and more, ungated only | the name-key fill (`graph.step`) on the scan thread, sharing the GIL with a find that has no call gate (the bench calls the tools without it; the server does not) |
| 5 | about 1 to 4 s, flat | first-use regex compiles (`dates._pack_rules`) and the imports (1.2 s) |

Fixed: 1 (the scan reads `(mtime_ns, size)` by `rel` from the table, `IndexStore.stat_by_rel`, and
`_outside_picture` asks only for the rels it was given; the Path maps are built when a reader of
`Index._ids` or `_stats` asks) and 2 (`cascade._Status` reads a page's status on the first ask).
Tests: `tests/test_index_scan_thread.py::test_a_scan_finds_the_edits_without_building_the_path_maps`,
`tests/test_cascade.py::test_pages_reads_the_fields_of_the_pages_it_judges_only`.

Before and after, same vault, alternating processes (the box was busy with other work, so the
wall time has a wide spread; process CPU seconds, which count every thread, are steadier):

| pages | code | first find, wall s (best of runs) | process CPU s (all runs) |
|---|---|---|---|
| 200,000 | before | 11.1 to 15.7 (3 runs gated) | 13.5, 16.7 |
| 200,000 | after | 3.8 to 5.2 (3 runs gated) | 5.0, 6.2 |
| 400,000 | before | 34 to 146 (disk-bound runs) | 29.3, 31.7 |
| 400,000 | after | 17 to 45 | 13.3, 13.9 |

The first find at 200,000 pages is about 3 times faster (import 1.2 s extra on both). The CPU
seconds at 400,000 fall to 0.45 of before. Scaled to 1M by the 400,000 CPU ratio, the 56.6 s
reopen would be about 25 s; by the 200,000 and 400,000 growth it is 25 to 35 s. That is at the
bar, not clearly under it, and it was not measured at 1M. What is left and still linear is
cause 3 (the table scan, 9 to 14 s at 1M by the 200,000 figures) and the `LazyRow` build in the
same load; a covering index of the columns `_load_rows` reads, or the body in its own table,
would remove the scan of the bodies and needs a store schema change (a rebuild of every store).

## Find at scale: the first query of a hot word (30 Dec 2026)

The 1M row's find p50 / p95 (151 / 616 ms against the R71 bar of p95 under 100 ms) was profiled on
a 200,000-page synthetic vault (`scripts/bench_scale.py`'s `scale_vault`, its 31 two-word
queries of Zipf ranks 20-400; each word is a prefix, `"word"*`).

Profile. A query word on at least `hot_df` pages (1 %) is answered from its stored postings
(`keepfold.hot`: exact BM25 with numpy, about 12 ms a find here); a word with no entry yet goes to
FTS5, which walks every posting of the word for its IDF (140 ms to 280 ms a word at 200,000 pages),
and the entry was built by the scan thread only after a query had asked for it. So in a fresh
store each query word's first find was the slow one: with the hot table emptied, 24 of 31 queries
took the FTS5 path, and the slowest were the most frequent words. The other candidates were not
the cause: the window cut is already `LIMIT`ed in SQL, no body is loaded for the candidates, and
the per-hit work is on the 8 winners.

Change: the idle scan thread now also builds the entries of the most frequent words before any
query asks (`Hot.step(seed=True)`, at most `SEED_WORDS` words and `SEED_BYTES` of entries, most
pages first, once per store). Entries are exact, so results do not change: the 32 queries'
whole answers (ids, order, snippets) are byte-identical before and after. Tests:
`tests/test_hot_postings.py` (the seed tests). `bench_scale.py baseline` waits for the seeds
(`hot_seed_s`) before it times find, as it does for the name-key fill.

Same vault, same queries, one fresh process each; the box was at 100 % CPU from other jobs, so
the wall times swing and the CPU time of the call (15.6 ms clock steps) is the steadier column:

| code | state | find p50 / p95 wall | find p50 / p95 CPU |
|---|---|---|---|
| before | hot table emptied (3 runs) | 50-95 / 285-323 ms | 47 / 209-228 ms |
| after | seeded (5 runs) | 11-74 / 21-174 ms | 16 / 22-47 ms |

The quietest runs: before 50 / 285 ms, after 11.5 / 21 ms. The seeding takes 160-190 s of idle
time at 200,000 pages (512 entries, 75 MB).

At 1M this change is not enough on its own. The seeded words fit `SEED_BYTES` (200 MB); at 1M
pages the top 400 words alone need about 375 MB (6 bytes a page, five times the 200,000-page
figure), so the seeds cover about the top 170 words, and the bench's ranks 20-400 stay mostly on
FTS5 (a two-word query is fast only when both words are seeded: about one in six). Expect the 1M
p50 to fall (the seeded half of the words, about five times the 200,000-page 12 ms) but the p95
to stay near the FTS5 walk until `CAP_BYTES`, `CACHE_BYTES` and `SEED_BYTES` rise to about
700 MB, 512 MB and 500 MB. That is a disk and memory budget to decide, not a code change; not made
here, and 1M was not rebuilt.

## The first fill's in-memory rows as float16 (VEC16, 30 Dec 2026)

The 1M run above died in the 8 GB cap inside the first fill, which held every row as float32
(about 4 KB a page). Bar, written before any measurement: memory per page down at least 30 % at
50,000 pages, and the same ranking on the search bench (`scripts/bench_search.py --models
bge-small --paths`, paired against the commit before: every top-10 id list equal).

The change: a pass that saves holds each embedded batch as float16 (`vector_fill._held`), which is
what the store keeps and what every score reads back, and after the read-back each entry's
manifest is the index's own tuple instead of a parsed copy. A dry run keeps float32.

Measured with `tracemalloc` over `semantic.vectors` on a synthetic 50,000-page vault (100,011
chunks, random 384-d vectors, `bench_scale_env.FastEmbed`), the bytes a page costs:

| code | peak, default slice (20,000) | peak, slice 1,000 | resident after |
|---|---|---|---|
| before | 4,463 | 3,587 | 760 |
| float16 held, manifests shared | 2,927 (-34.4 %) | 2,526 (-29.6 %) | 563 (-26 %) |
| float16 only at save, no manifest change (tried, dropped) | 3,541 (-20.7 %) | 2,721 (-24.1 %) | 761 |

The slice-1,000 column is the 1M ratio of slice to pages (20,000 of 1,000,000 is 1,000 of 50,000),
so it is the closer guess for 1M: just under the bar, not over it. The peak that remains is the
read-back (about 120 MB of 126) and the mapped-file build in `_publish`; the rows held during the
fill are 102 MB at 50,000 pages. A fingerprint of the top 10 of 20 random unit queries over the
final stack is the same before and after (`1339fb96...`). The search bench (`bge-small --paths`,
4,900 ranked lists over both modes) gives the same ids, the same order and the same scores before
and after, so the ranking bar holds with nothing to bound. Verdict: bar met at the default slice
(-34.4 % on the peak). Not measured at 1M: whether the 8 GB cap now holds there.

## The one-page refresh, profiled at 100,000 pages (30 Dec 2026)

Bar: `incremental`'s refresh (edit one page through the vault, `refresh(scan=False)`) under 200 ms.
Measured earlier at 200,000 pages: refresh median 225.5 ms, find 18.6 ms, on a box at about 99 %
CPU from other jobs. The refresh was profiled on a 100,000-page synthetic vault (`scale_vault`)
with cProfile and a per-statement timer around the store's connection, and compared with a
10,000-page vault.

Cost of one refresh at 100,000 pages (quiet moments of a busy box; wall ms, one edited page):

| phase | ms at 100k | ms at 10k | grows with pages? |
|---|---|---|---|
| detect the change (`pending()`, the dirty set; no stat scan) | under 0.1 | n/m | no |
| read and parse the page (ruamel front matter, `derive`, phonetic columns) | 8 | n/m | no |
| row, FTS5, phon, phw, nodes and edges statements (about 30, one page) | 1.5 | 1.5 | no |
| hot-postings log (`hot_chg` insert, only when the table is on) | under 0.1 | n/m | no |
| `COMMIT` (WAL fsync) | 20-27 | 22-25 | no (the disk) |
| `wal_checkpoint(TRUNCATE)` on a second connection (the old text must leave the WAL) | 17 | n/m | no (the disk) |
| `poll()`: `PRAGMA data_version` after that checkpoint | 6 | 1.3 | yes: the other connection's WAL restart drops this connection's page cache |
| settle the withheld set, row-map apply | under 0.5 | n/m | no |
| total refresh | 46-54 | 50-82 (median 53) | almost flat |
| the next find (not part of the refresh) | 6-10 | 6 | slightly |

(n/m: not measured apart at 10,000 pages; the 10,000 run timed the statements and the whole refresh.)

Cause. No phase walks all rows, re-stats the files, rebuilds a cache or folds a log: one edit
writes one page. The time is the commit and the truncating checkpoint, both disk syncs, plus the
cache drop that the checkpoint causes. That cache drop is the only part found that grows with the
store (1.3 ms at 10k, 6 ms at 100k). It happens on the refresh path only for a store without the
background scan thread: the engine (`tools/engine.py`) starts that thread for 20,000 pages and
more (`BG_SCAN_PAGES`), and then the truncate runs in its idle step, off the refresh. With the
scan thread started, a refresh at 100,000 pages was 27-33 ms (median 29), against 40-50 ms
without it. `bench_scale.py incremental` does not start the thread, so it times the slower path.
Moving the truncate to the store's own connection would avoid the cache drop but gives up the
no-wait property `_checkpoint` has, for a 6 to 12 ms gain at most; not made. No code changed, so
the answers are unchanged.

Official bench, run twice apart from the profile (`scripts/bench_scale.py incremental --pages N
--cap-gb 16`, the box busy with a 400,000-page run):

| pages | refresh median | find median |
|---|---|---|
| 100,000 | 111.8 ms | 16.3 ms |
| 200,000 | 142.7 ms | 21.3 ms |

Both are under 200 ms; the 225.5 ms of the earlier 200,000 run is within this box's load noise
(single refreshes in the profile ranged from 27 to 490 ms, the spread is the two syncs). The
refresh does not need a code change for the 200 ms bar. Not measured: 400,000 pages (another run
holds it).

## The first fill's peak, second pass (VEC16B, 30 Dec 2026)

VEC16 left a peak of about 2,927 bytes a page at 50,000 pages. Bar, written before any
measurement: a further drop of at least 20 % in the `tracemalloc` peak per page at 50,000 pages,
and every ranked list on the search bench (`bge-small --paths --dump`, paired against the commit
before) equal, with the largest score difference reported.

Per phase (same synthetic vault and harness as VEC16; peak above the start of the phase, MB at
50,000 pages):

| phase | before | after |
|---|---|---|
| embed heads | 76.7 | 59.5 |
| embed tails (the whole-fill peak) | 146.4 | 112.1 |
| save and read-back | 120.3 | 101.3 |
| publish | 126.5 | 111.7 |
| whole fill, per page | 2,927 B | 2,241 B (-23.4 %) |

Three changes, each on a transient, none on the rows held:
- `vecstore.put` hands `executemany` a generator, so a slice's float16 bytes are made a row at a
  time and not as a second copy of the slice (the embed-phase peak: 146.4 to 112.1).
- `vector_fill._save_slice` advances the pass's store stamp when its own put was the only change
  to the store (gen up by at most one, epoch and dels the same), so the read-back no longer reads
  back every row the pass just wrote (it parsed a manifest and held a bytes copy of each). Another
  writer in the gap moves gen by two, the stamp stays, and the read-back reads as before.
- `vecmap.Matrix._load` reads `matseg` a segment at a time instead of `fetchall`, and
  `_sync_in_tx` appends 256 pages at a time, not 2,048 (the publish peak).

Ranking: 4,900 ranked lists over both modes, the dump is byte-identical to the commit before (max
score difference 0). Fingerprint of the top 10 of 20 random queries over the final stack is the
same (`1339fb96...`). The bar is met. Not measured at 1M, so whether the 8 GB cap now holds there
is still open; the rows held during the fill (about 2 KB a page) are untouched, so what is left
at 1M is that held set plus one slice.
