# Local model: grammar-constrained answers (E-GBNF, E1.8)

Pre-registration: `prereg/E-GBNF.md` (commit 789d1c56). Script: `scripts/e18_grammar.py` with the 20 synthetic
questions `scripts/e18_questions.json` (5 each English, Hindi, Malayalam, romanised Hindi; 3 runs per arm).
Runtime: LM Studio (OpenAI-compatible; it takes `response_format: json_schema`, which llama.cpp compiles to a
grammar; there is no raw `grammar` key). Models already installed, one at a time, 4096 context:
Qwen 3.5 2B and Qwen 3.5 4B (the 9B was not used). Timings are relative only (shared box).

## Arms

- off: today's request (empty-think prefill, free text, `[n]` marks).
- on: the same prompt under a json_schema `{answer, cites: [1..N], minItems 1}`. LM Studio refuses the prefill under
  a grammar (HTTP 400), and without it Qwen 3.5 thinks until the token limit, so arm on sends
  `reasoning_effort: none` instead (1.6 s, valid JSON). Product code: commit c9b6a275 (removed again, see below).

## Harness results (20 questions x 3 runs; paired bootstrap over questions, 10,000 draws, seed 0)

| Model | Line | off | on | on - off (95% bounds) | Line verdict |
|---|---|---|---|---|---|
| 2B | accuracy | 0.667 | 0.850 | +0.183 (-0.033, +0.400) | pass |
| 2B | misattribution | 0.467 | 0.217 | -0.250 (-0.433, -0.067) | pass |
| 2B | parse failures | 0 | 0 | 0 | pass |
| 2B | median latency | 1.15 s | 1.40 s | x1.22 | pass (<= 1.25) |
| 4B | accuracy | 0.950 | 1.000 | +0.050 (0.000, +0.150) | pass |
| 4B | misattribution | 0.200 | 0.117 | -0.083 (-0.217, +0.017) | pass |
| 4B | parse failures | 0 | 0 | 0 | pass |
| 4B | median latency | 0.98 s | 1.79 s | x1.82 | fail (> 1.25) |

Accuracy is a key string in the answer; a Hindi or Malayalam question answered in English counts as wrong in both
arms (that is most of the 2B's off-arm misses).

## `keepfold chat eval` (2B, 1 run, 60 questions, 35 ask the model)

| Line | off | on | Verdict |
|---|---|---|---|
| passed | 57 / 60 | 56 / 60 | FAIL (falls) |
| answers citing a non-gold page | 0 | 1 (Q60) | FAIL (rises) |
| median latency | 1.33 s | 2.07 s | |

On fixed Q22; broke Q41, Q47 (a one-word answer or an answer missing the entity) and Q45 went from abstained to
wrong. The forced `cites` (minItems 1) makes the model cite something on every answer.

## Verdict

FAIL on the plan's kill bar (accuracy falls and misattribution rises on the chat eval set), although the
synthetic multilingual harness favours the grammar for both models. The arm's product code (flag `llm.grammar`,
`Runner._grammar_answer`) is not merged: it is in c9b6a275 and reverted in the next commit. Nothing ships; no
flag. Not run: a Gemma 3 4B row (a download, which needs the owner's own yes), several runs of chat eval (pass^N).
If revisited: allow `cites: []` and stream the `answer` field.

## E1.8b: arm on-b (empty `cites` allowed, abstain path), 28 Dec 2026

Pre-registration: `prereg/E-GBNF.md`, addendum E1.8b (commit ff0b52db, before any score). Arm code: commit e657500b
(removed again, see Verdict). Schema `{answer (maxLength 500), cites: integers 1..N, may be empty}`, plus the sentence
`If no passage bears on the question, answer "I don't know from your archive." and set cites to [].` on the user message.
Harness: 20 questions x 3 runs, bootstrap over questions (10,000 draws, seed 0). Chat eval: `keepfold chat eval`
runs=3, the 45 model questions (not 35: the set has grown since E1.8), pass^3 per question, bootstrap over questions
(`scripts/e18b_chat_stats.py`). One model loaded at a time.

| Model | Line | off | on-b | on-b - off (95% bounds) | Verdict |
|---|---|---|---|---|---|
| 2B | harness accuracy | 0.683 | 0.950 | +0.267 (+0.100, +0.467) | pass |
| 2B | harness misattribution | 0.333 | 0.083 | -0.250 (-0.400, -0.117) | pass |
| 2B | harness parse failures | 0 | 0 | 0 | pass |
| 2B | harness median latency | 1.01 s | 0.96 s | x0.96 | pass |
| 2B | chat eval pass^3 (of 45) | 39 | 38 | -0.022 (-0.133, +0.089) | FAIL (point falls) |
| 2B | chat eval non-gold cites (of 45) | 20 | 13 | -0.156 (-0.311, 0.000) | pass |
| 2B | chat eval per-run totals (of 60) | 58, 58, 56 | 56, 57, 54 | median 58 -> 56 | FAIL (median falls) |
| 2B | chat eval median latency | 1.50 s | 1.78 s | x1.19 | pass |
| 4B | harness accuracy | 0.933 | 0.983 | +0.050 (-0.033, +0.167) | pass |
| 4B | harness misattribution | 0.250 | 0.117 | -0.133 (-0.267, -0.017) | pass |
| 4B | harness parse failures | 0 | 0 | 0 | pass |
| 4B | harness median latency | 1.42 s | 1.93 s | x1.36 | fail (> 1.25) |
| 4B | chat eval | off only: pass^3 57 / 60 (45 model questions not tabulated) | not run | | stopped on purpose |

Chat eval flips on the 2B: fixed Q15, Q20, Q50; broke Q23, Q41, Q42, Q54. Fewer non-gold cites and a better harness,
but net one fewer question passes every run, and the per-run totals fall. The 4B chat eval on arm on-b was stopped
before it ran (the 2B line already decides; the owner asked to stop). 4B is not the default model.

## E1.8b verdict

The model Keepfold recommends by default is the 2B (`app/wizard.recommend()`). Its chat-eval pass^3 point falls
(39 -> 38) and the per-run median total falls (58 -> 56): FAIL by the pre-registered kill rule. No flag, no default
change. The arm code (`llm.grammar`, `Runner._grammar_answer`, `grammar_schema`) is removed from the product; it is in
e657500b. Kept: `scripts/e18_grammar.py` (now the on-b schema) and `scripts/e18b_chat_stats.py`. The cap on the answer
did not cost latency on the 2B (x0.96 harness, x1.19 chat eval) but the 4B stays x1.36. Not done: a streamed answer
field, a 4B chat-eval on-b run.
