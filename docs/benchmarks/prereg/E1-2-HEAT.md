# E1.2: heat-kernel diffusion in place of the flat per-hop decay (pre-registration)

Written 28 Dec 2026, before any score of an arm was read. Branch `lead/e1a` (from `lead/int4`
`4672f298`; the E1.1 pre-registration is the commit before this one). Spec:
`docs/design/v12/EXPERIMENTS-1.0.md` Wave E1 row E1.2; harness rules of
`docs/design/v12/SEARCH-SOTA-27DEC.md` section 1.

## Question

When `recall` fills the slots it keeps for linked pages, does weighing a neighbour by the heat kernel
of the graph (a seed's score x t^h / h! x the random-walk probability of reaching the page in h steps)
beat the flat `hit_slots.DECAY` = 0.5 per hop?

## What the code does today

`hit_slots._walk_from`: breadth first from each seed (the top `limit - n_linked` pages), a page h hops away
scores seed x 0.5^h whatever the seed's degree; the best `n_linked` = max(1, limit // 4) linked pages
(entity bridges compete for the spare slots) take their slots; `_hit_rows` orders every hit by score.

## Arms (switch `hit_slots.HEAT_T`, default None; the bench sets it in process only)

- **A**: HEAT_T None, the flat decay.
- **H(t)**, t in {0.1, 0.25, 0.4, 0.5, 0.75, 1.0}: a page n reached from a seed through walks of
  1..hops steps scores seed x sum_h (t^h / h!) x P^h(seed -> n), P the random-walk transition over the
  page's edges (1 / degree per edge, the degree counting every edge the index shows, whether or not the
  neighbour is dropped by `quiet` / `keep`), the seed itself excluded. This is exp(-t (I - P)) divided
  by its seed-retention factor exp(-t), so the seed's own score is unchanged and t is the only free
  parameter. The best score over the seeds wins, as today.
  On a graph of degree at most 1 with hops 1, H(t) is seed x t: H(0.5) must reproduce A id for id (a
  control, checked first and reported).

## Models, data, split

As E1.1: Fast = `bge-small`, Best = `gemma2`; fusion `weighted`, `near` True, limit 10, `hops` 1 (as
`bench_search.run`); `tests/fixtures/bench` with the same SHA-256 as E1.1; training = even-numbered
`questions.jsonl` questions, judge = odd ones plus `heldout.jsonl`, read once for A and the one selected
t per model; no-answer = judge zero-hit questions plus `negatives-5dec.jsonl`. `keepfold eval recall`
replays logged recall queries of a real vault, which is owner data the program forbids, so it does not
apply; the bench is the replay.

## Selection (training only)

Per model, the t of the grid with the highest training nDCG@10; ties go to the t closest to 0.5. The
training table of the whole grid is reported.

## Metric, statistic

Recall@5 and nDCG@10 per question, over the judge questions with a non-empty `rel`; paired bootstrap
of A against the selected H(t), 10,000 draws, seed 0.

## Kill bar (the plan's bar, made exact)

The arm ships only if every line holds on BOTH models:

1. **Gain**: the R@5 point gain >= 0.01 and the nDCG@10 point gain >= 0.01 (the plan: killed if the
   gain is under 0.01), each with its 95% lower bound > 0.
2. **Pooled slices, per language**: the lines 2 and 3 of E1.1 (nDCG@10, the same slices, the same
   Holm test).
3. **No-answer**: false-present not above A's.

A passing arm would ship behind `hit_slots.HEAT_T` with its fitted t as the default only if every line
passes; a failing arm's code is removed (its commit hash goes in the results), the script stays.

## Known limit of the data (measured before the run, no score)

The bench vault's graph is 95 `mentions` pairs: 190 pages with exactly one edge, 828 with none, so no
page has degree above 1 and no two-hop path exists. Neither of the heat kernel's two effects, a hub
sharing its mass between many neighbours and the shape over several hops, can show on it; H(t) here
only changes the single hop weight 0.5 to t. A fail on this data is a fail of "t is not 0.5", not a
test of the diffusion; a unit test on a synthetic graph checks the kernel's arithmetic. That limit is
stated in the results.

## Likeliest failure and the smallest test

The weight of one hop is tuned already (0.5 sits where linked pages land just under the seeds), and
linked pages take at most 2 of 10 slots, so any t moves few questions and the gain stays under 0.01.
The smallest test: the training table, t = 0.25 and 1.0 against A, which shows how many questions move
at all.

## Expected (estimated, before any score)

Gain under 0.01 on both models; FAIL.
