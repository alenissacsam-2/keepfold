# E-PACK: MMR and DPP packing of Related (pre-registration)

Written 27 Dec 2026, before the full bench was run. Branch `lead/pack` (from origin/main
`5ef340b0`). Spec: `docs/design/v12/SEARCH-SOTA-27DEC.md` section 2 item 10 and the E-PACK
brief. Metric and data decisions: lead message of 27 Dec (GoldRecall@2k definition; fixture
prompts dropped; held-out prompts from B-HELD's held-out worlds).

One note on the record: a one-world smoke run (`en-1`, 11 prompts, arms caps and mmr:0.7) was
executed to check that the harness works. It printed the scores below and was seen before this
prereg was committed. No arm, grid value or kill bar was changed afterwards. Its numbers are
not part of the result.

## Question

Does a packer that picks Related's lines from the whole ranked pool, by MMR or by a greedy
log-det DPP, put more of the gold evidence inside the first 2,000 characters of `keepfold_prime`
than today's rule (the first `PRIME_RECALLS` = 3 ranked hits)?

## What the code does today

`tools/prime_blocks.related_ids` keeps the X-ray pins, then the first 3 ranked recall hits
(`PRIME_RECALLS`, `tools/limits.py:166`), from a candidate pool of 8 (`PRIME_POOL`). Then
`put_related_and_lately` fits those lines into the 560-character room Related has
(`prime/budget.py:31-33`). Only 3 recall hits are ever candidates, so a packer can only reorder
them. Arms B and C therefore widen the candidate list to the whole pool of 8.

## Metric: GoldRecall@2k (lead decision)

For one prompt, over its memlife evidence items with `role == "required"`: the fraction whose
source page id (the chat page the evidence session became, `adapter._pages`) or lesson playbook
id (`adapter._lessons`, for a session that carries a `lesson`) appears in the first 2,000
characters of the keepfold_prime `context`. The ids are read from `[[id]]` links and
`<untrusted_note id="...">` wraps. Mean over prompts. Paired bootstrap over prompts: 10,000
draws, `random.Random(0)`, LB = 2.5th percentile of the mean difference. Unmapped evidence
items (no page or playbook id) count as misses and are reported; none occurred in the smoke run.

## Data

- memlife v5 dev folder, 24 worlds (`memlife/data/v5/dev/`, dataset hash
  `bc60dc479fa95c1280ea29f1d40c2922a8137d5f1b8f516ad18ec8935b3f1588`, from its MANIFEST.json).
- Prompts: every question whose stratum is S1, S4, S17 or S20 and that has at least one
  `required` evidence item. Count: **264** (S1 96, S4 24, S17 120, S20 24). The brief's "120"
  was the spec's earlier estimate; the lead's decision was to use the v5 memlife prompts. We run
  all 264 scorable prompts rather than pick 120 by an unstated rule. The count and the
  per-stratum split are reported in the results.
- **Dropped:** the 40 fixture prompts over `tests/fixtures/vault_mini` and `prime_golden`. They
  have no gold labels, so GoldRecall cannot be computed on them.
- **Dev and held-out.** This run is dev only: all 24 v5 dev worlds are the fitting set for the
  lambda grid. Held-out prompts come from B-HELD's 24 held-out worlds when the lead sends their
  branch and command. If they do not arrive, the result is reported as dev only, marked.

## Arms (`scripts/bench_pack.py`, switch `keepfold/prime/pack.py` MODE and LAMBDA)

- **A `caps`**: today's rule (shipped).
- **B `mmr:<lambda>`**, lambda in {0.5, 0.7, 0.85}: greedy maximal marginal relevance over the
  pool of 8 (PRIME_POOL), relevance = 1 - rank/len, similarity = TF-IDF cosine over each page's
  title, summary and first 400 body characters. The pins stay first, unchanged.
- **C `dpp`**: greedy log-det DPP over the same pool, kernel L_ij = q_i q_j S_ij with q = relevance
  (Chen et al. 2018).

Each arm runs a fresh ingest of each world (so no arm sees another arm's served-log writes),
then asks the questions in dataset order: after each session, then at `today` after settle.
The bm25 model only: no embedder, no model download.

## Fitting rule

The lambda for B is the one with the highest dev mean GoldRecall@2k. C has no grid. B is then
compared with A, and C with the chosen B.

## Kill bars (copied from the spec)

- MMR over caps: GoldRecall@2k paired LB >= +0.05, packing p95 <= 2 ms.
- DPP over MMR: LB >= +0.04, p95 <= 3 ms.

Packing p95 = the wall time of `pack.order` per prompt (the step the arm adds). Timings are
**provisional, loaded box**: the lead reruns them on a quiet box.

## Expected (spec)

MMR +0.06 to +0.10 over caps; DPP fails. If MMR ships, the prime golden snapshots
(`tests/test_prime_golden.py`) are re-baselined in the same commit. If MMR does not clear its
bar, the MODE switch and the pool code are removed, and the result goes to `prime.md`.

## Amendment 1 (27 Dec, lead decision): fit and held-out split

Written before any fit or held-out score was read (the only score read so far is the `en-1`
smoke run above, a fit world; no parameter changed after it). This supersedes "Data" and
"Fitting rule" above where they differ.

- **Fit worlds:** the v5 dev folder files whose names end `-1.json` or `-2.json` (12 worlds:
  en, hi-deva, hi-roman, ml-mlym, ml-roman, zh-hani, each `-1` and `-2`). Lambda is chosen here,
  on the fit-world GoldRecall@2k mean, from {0.5, 0.7, 0.85}. Fit prompts are the scorable
  S1/S4/S17/S20 prompts of these worlds.
- **Held-out worlds:** the v5 dev folder files ending `-3.json` or `-4.json` (12 worlds) plus
  the 24 worlds of `memlife/data/v5/heldout` (lead's cherry-pick of `lead/held` 26686313, seed
  `memlife-sota-heldout-27dec`). Held-out prompts are the scorable S1/S4/S17/S20 prompts of
  these 36 worlds.
- **Pooling:** world ids repeat across the two folders, so each prompt key is folder-qualified
  (`<folder>/<file>:<question id>`). Paired bootstrap over the pooled held-out prompts (10,000
  draws, seed 0, LB = 2.5th percentile).
- **Held-out tests:** the chosen lambda arm vs caps (kill bar: LB >= +0.05), and DPP vs the
  chosen lambda arm (kill bar: LB >= +0.04). The kill bars and the timing bars are unchanged.
- **Runs:** `scripts/bench_pack.py --worlds memlife/data/v5/dev --only '-[12]\.json$'` (fit,
  all arms), then the held-out run with arms `caps`, the chosen `mmr:<lambda>` and `dpp` over the
  two folders; `scripts/bench_pack.py --analyse fit.json held.json` makes the decision.
- The prompt count is whatever the scorable filter gives on these worlds; the earlier "264"
  is the all-24-worlds count and is not used for the decision.
