# EMBEDPERF: chunk embedding speed and peak memory (pre-registration)

Written before any timed run of the change. Motivation: L48 (`docs/benchmarks/ideas-1.0.md`) embedded 550
chunks of a 3 MB chat export at 6.6 chunks/s with a 2.35 GB peak; expected 30 to 100/s and at most 1.5 GB.

## Findings from reading the code (no run)

1. L48 did not use the product path: `scripts/exp_l48_chunks.py` loads fastembed `TextEmbedding` with
   default session options (CPU arena on, no thread cap). The product loads `_Light`
   (`semantic/model_load.py`, ARENA False, `model_optimized.onnx`), so the bench peak overstates it.
2. `_embed_heads` (`semantic/vector_fill.py`) batched chunk-0 texts in page order, unsorted. onnxruntime pads
   a batch to its longest text (head chunks reach ~1,580 characters, about 400 tokens) while a median head is
   far shorter, and attention buffers grow with batch x length squared. `embed_all` already sorts by length
   ("1.4x faster"); the vault build path did not. FIX (committed): sort by length inside windows of
   `HEAD_WINDOW` (8) batches, vectors unchanged. Only for a pass that is not `newest`: the
   `keepfold model build` order (me/ pages, near-test concepts, by need) and its per-batch saves stay as they
   were (tests/test_search_presets.py, tests/test_work_order.py), so A1 does not speed that command. The L48
   fixture calls `vectors` without `newest`, so it is measured.
3. Tail chunks (`_embed_page_tail`) are embedded per page: with 1.5 chunks per page, most calls hold 1
   text, so the model runs about 185 near-empty batches. NOT changed (needs a cross-page batching rework of
   the budget and save logic). Candidate fix 2, expected up to 2x on the tail share.
4. Batch 64 x 512 tokens x 12 heads x 4 bytes is about 800 MB per attention tensor: the main memory cost.
   `BATCH` 32 or 16 would cut the peak roughly in proportion at small speed cost. NOT changed; arm below.
5. The GPU provider is never used on the CPU path (`PROVIDERS` stays CPU unless the GPU worker sets it).
   No per-call reload: one `_Held` session. Threads are uncapped in the foreground, capped in `background()`.

## Arms (L48 fixture: `scripts/exp_l48_chunks.py gen`, seed 0, 550 chunks)

- A0: main before the change, product loader.
- A1: this branch (length-sorted head windows).
- A2 (only if A1 misses both bars): A1 with `vector_fill.BATCH` = 16, set by the script, not committed.

Measure with the product loader (fix the bench loader to the product `_Light` path first, or run with the
model folder copied so the pinned-size check passes). Three runs each, fresh temp vault, both bench slots held.
Report median chunks/s (embed phase, model load apart) and `PeakWorkingSetSize` after embedding.

## Bars (per arm vs A0, medians)

- PASS: chunks/s >= 2.0x A0, OR peak MB <= 0.70 x A0.
- Equality: every stored vector within 1e-6 (max abs) of A0's for the same chunk, same model, 384 dims.
- Otherwise: report INFO and keep the change only if chunks/s >= 1.0x A0 and peak MB <= A0 (no regression).

## Expected

A1: 1.3 to 2x faster on heads, little memory change; A2: peak 0.4 to 0.6 x. Likeliest failure: bge-small
dynamic quantised ONNX is compute-bound at about 400 tokens, so sorting gains under 1.3x.

## Outcome (29 Dec; numbers in docs/benchmarks/ideas-1.0.md)

A1 1.22x chunks/s (kept). A3 (packed tails) 1.14x, slower than A1 in every run: removed. A2 `BATCH` 16: 1.27x chunks/s, peak 0.342x, which passes the memory bar: shipped as `vector_fill.BATCH`. Vectors identical in every arm.
