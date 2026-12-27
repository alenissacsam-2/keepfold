# E-WHIT: whitening check on the bench corpus (pre-registration)

Written 27 Dec 2026, before any score of this experiment was read. Branch `lead/pack` (from
origin/main `5ef340b0`). Spec: `docs/design/v12/SEARCH-SOTA-27DEC.md` section 2 item 11 (two-hour
box, expected to fail). Lead decision of 27 Dec: use `scripts/bench_search.py`'s nDCG and
no-answer AUC, the whitening transform on the vecmap vectors cast to float32, rank {16, 32} x
ridge {0.05, 0.1, 0.2} selected on the dev questions, all-but-the-top k = 2 as the third arm.

## Question

Does a whitening transform of the Fast embedder's vectors raise held-out search quality, or make
no-answer detection better without losing answerable recall?

## Readings the brief leaves open (ours; the lead can object before scores are read)

- **First-difference local whitening.** The covariance is taken over first differences of
  adjacent chunk vectors in corpus order: `D = X[i+1] - X[i]`, `C = D^T D / (n - 1)` (as the
  REPLY-ARCH-27DEC question asks: "whitening on first-difference covariance"). Eigendecompose
  `C`, keep the top `rank` directions `V_r` with eigenvalues `lam_r`. Centre by the corpus mean
  `mu` of `X`. Transform `x' = l2norm((x - mu) V_r diag(1 / sqrt(lam_r + ridge * lam_1)))`,
  where `lam_1` is the top eigenvalue (so the ridge is scale-free).
- **All-but-the-top, k = 2.** Centre by `mu`, remove the top 2 principal components of the
  centred corpus `X - mu`, then `l2norm`.
- **Fit data.** Only the vault's own document vectors (raw, the `tests/fixtures/bench` corpus
  `docs.jsonl`, in file order). No question, no held-out and no negative text enters the fit.
  The dev questions choose rank and ridge; the held-out questions and the no-answer set score
  the chosen setting once.

## Data and measures (`scripts/bench_search.py` sets, unchanged)

- Corpus: `tests/fixtures/bench/docs.jsonl`.
- Dev: `questions.jsonl` (selection of rank and ridge, by nDCG@10 mean).
- Held-out: `heldout.jsonl` (nDCG@10 and R@10, the answerable measures).
- No-answer: `negatives-5dec.jsonl`. No-answer AUC = AUC of the top-1 recall score on held-out
  answerable questions (positives) against the same top-1 score on negatives (negatives). Ties
  count half. The AUC for each question is over its own score, so the AUC is paired by
  bootstrap over questions as in the nDCG bar.
- Model: the Fast embedder `bge-small` (`MODELS["bge-small"]` in `bench_search.py`), loaded only
  from the local model cache (`.bench/models`), never downloaded.
- Arms: raw cosine (A); whitening rank {16, 32} x ridge {0.05, 0.1, 0.2} (six configs, one
  selected on dev); all-but-the-top k = 2 (C).
- Paired bootstrap over questions: 10,000 draws, `random.Random(0)`, LB = 2.5th percentile of
  the mean paired difference against raw.

## Kill bar (copied from the spec)

Held-out nDCG LB >= +0.015, **or** no-answer AUC LB >= +0.04 with answerable R@10 LB >= -0.005.
Otherwise the script is deleted and a short section goes in `docs/benchmarks/search.md`.

## Expected (spec)

-0.01 to +0.008 on held-out nDCG. The bar is not expected to clear.
