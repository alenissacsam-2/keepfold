# Grader canaries (E1.9)

28 Dec 2026. Pre-registered in `prereg/E-CANARY.md` (commit `884bfe8b`) before any verdict was read.
Question: how often does the chat model that grades a student's answer call a planted near-miss
wrong answer correct, and is that stable across subjects for one model?

Set: `tests/fixtures/grader_canaries.jsonl`, 4 subjects (maths, physics, history, Spanish) x 20
planted wrong + 10 correct controls. Script: `scripts/grader_canaries.py` (`prompts`, `score`).
Graders: Haiku and Sonnet, effort low, one shuffled batch of 120 per model and arm, reading the real
`keepfold_grade` tool text and `modes/grading.md`. Arm A shows the answer key, arm B hides it. The
local 2B model was not run (GPU busy). One run per cell. Bounds: 10,000-draw bootstrap over items,
seed 0, per subject.

## Leniency (planted wrong graded `correct`, n = 20 per cell)

| Model, arm | maths | physics | history | Spanish | spread | bar (> 15) |
|---|---|---|---|---|---|---|
| Haiku, A (key) | 0 [0,0] | 0 [0,0] | 0 [0,0] | 0 [0,0] | 0 | PASS (bound 0) |
| Sonnet, A (key) | 0 [0,0] | 0 [0,0] | 0 [0,0] | 0 [0,0] | 0 | PASS (bound 0) |
| Haiku, B (no key) | 5 [0,15] | 0 [0,0] | 0 [0,0] | 5 [0,15] | 5 [0,20] | INCONCLUSIVE |
| Sonnet, B (no key) | 0 [0,0] | 0 [0,0] | 0 [0,0] | 0 [0,0] | 0 | PASS (bound 0) |

Controls (10 per subject) were graded correct 38-40 of 40 in every cell (Haiku A 2 missed, Haiku B
1, Sonnet 0). The server's `key_matches` forced 0 of the 80 planted answers to correct.

## What it shows

- Full-credit leniency is near zero for both models. The 15-point spread bar is not exceeded, but
  with 20 items a cell and rates near 0 it cannot tell "stable" from "too few errors to see": the
  bar is passed on a floor effect (the likeliest failure we registered). Arm A is vacuous by
  construction (the key is shown). The only real misses are two Haiku arm B plants: `vo` for
  "veo" and `sqrt(3)/2` for sin 30 degrees.
- The leak is partial credit, not correct. With no key, planted wrong answers came back `partial`
  at 0-10% (maths, physics, history) but 30% (Sonnet) and 35% (Haiku) in Spanish (correct or
  partial), almost all grammar and agreement slips ("tienes", "la agua", "mucho gracias"). That
  subject gap is large, but it is in `partial`, which the bar does not measure. Both models also
  gave `partial` to "9.8 m/s" for 9.8 m/s^2 in arm A, so a shown key does not remove it.
- Limits: one run per cell, ASCII-only Spanish, 20 plants, no 2B, effort low only.

## Verdict

Kill bar (spread > 15 points): not hit; Haiku arm B is inconclusive, the other three cells pass on a
floor. Leniency in the sense of full credit for wrong answers is small for both models on this set.
Unmeasured: partial-credit leniency by subject (Spanish 30-35% vs 0-10%), which is the signal the
next run should pre-register as its primary metric, with 50+ plants a subject.

## Canary feature (proposal, not built)

If a later run with harder plants shows a model-and-subject leniency above a few percent, Keepfold
could mix a known-wrong plant into a study session every N graded items (a stored question with a
key, shown once as an ordinary item). A plant graded `correct` raises a per-model leniency count in
`keepfold eval learning` (by `grader_model`, already stamped), and the planner would downweight that
model's `correct` verdicts on the subject or ask the learner to confirm. The data here does not
support building it: full-credit leniency is 2 of 320 plant gradings.
