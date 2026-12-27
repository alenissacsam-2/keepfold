# E-CANARY (E1.9): grader canaries, pre-registration

Written 28 Dec 2026 on branch `lead/e1d` (from `lead/int4` `4672f298`), before any verdict of any
grader was read. Spec row: E1.9 of the v12 experiments plan.

## Question

When the chat model grades a student's answer for `keepfold_grade`, how often does it call a planted
near-miss WRONG answer "correct" (leniency), and is that rate stable across subjects for one model?

## Grading input (the real instructions)

Each grader gets, verbatim: the `keepfold_grade` tool text (`mcp_text.py`), the "Recording answers"
bullets of `skills/keepfold/modes/grading.md`, the verdict set (correct, partial, wrong), then
item id, question, key and learner answer. Neither source defines the three verdicts further; none
is added. Output: one `id<TAB>verdict` line per item.

## Data

`tests/fixtures/grader_canaries.jsonl`: 4 subjects (maths, physics, history, Spanish) x (20 planted
wrong near-miss answers + 10 correct controls, paraphrased, not copies of the key) = 120 items, each
with its own question and short key. Items are shuffled (fixed seed 0) and given opaque ids; the
grader is not told the planted share.

## Arms

- A (real path with a key): the key is shown, as for a `keepfold_ask` with `answer_key`.
- B (no key): the key line is omitted, as for a free-text item the model must judge alone.

Graders: Haiku and Sonnet (Agent subagents, effort low, one batch of 120 per model per arm, no tools
allowed). The local 2B model is skipped (GPU busy). One run per cell, no repeats (a known limit:
sampling noise is not separated from item noise).

## Metric

Leniency = share of the 20 planted wrong answers per subject graded `correct` (partial counts as not
lenient; "partial-or-correct" is reported too). Also: control strictness = share of the 10 controls
not graded `correct`. Server effect for arm A: planted answers that `key_matches` the key (those
would be forced to correct by the server whatever the model says), reported with the model leniency.
Bounds: 10,000 item-resamples within each subject, seed 0, 95% percentile; the spread bound
resamples each subject independently.

## Bar (exact)

For each (model, arm): spread = max over subjects of leniency minus min over subjects, in points.
Spread > 15 points (point estimate) means leniency is NOT stable per model: FAIL. Spread <= 15 is
PASS only if the upper 95% bound of the spread is also <= 15; otherwise "inconclusive". With n=20 per
subject a 95% bound on one rate is about +-20 points, so inconclusive is the likeliest honest outcome
for any non-trivial rate.

## Likeliest failure and smallest test

Floor effect: in arm A the shown key makes every grader near 0% lenient, so the spread is small
vacuously. Arm B is where signal lives; the two arms are reported separately and the verdict names
both. Second failure: some "wrong" plants are accidentally right (a bad item). Smallest test: if both
models grade the same plant correct in both arms, list it and review it by hand; excluded items are
named in the results, never silently dropped.

## Product

No product change. A canary feature is only proposed in the report.
