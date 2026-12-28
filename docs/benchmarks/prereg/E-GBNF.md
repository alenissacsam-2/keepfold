# E-GBNF (E1.8): grammar-constrained answers for the local 2B model (pre-registration)

Written 28 Dec 2026 on branch `lead/e18` (from origin/main `1e37fb77`), before any score of an arm was read.
Spec: `docs/design/v12/EXPERIMENTS-1.0.md` row E1.8 (kill: "misattribution rises or accuracy falls").

## Runtime (read from the code, nothing run yet)

Keepfold's local runner is LM Studio (`localllm.runner: lmstudio`, OpenAI-compatible `/v1/chat/completions`;
Ollama is the other supported kind, `format` key). LM Studio takes `response_format: {type: json_schema}`
(llama.cpp compiles it to a GBNF grammar), not a raw `grammar` key, and refuses `json_object`. A code comment in
`localllm.py` says Qwen 3.5 "thinks forever" under json_schema; the existing empty-think prefill is kept in both
arms, so that claim is one thing this test checks (parse failures).

Model: the 2B already installed in LM Studio (`qwen3.5-2b-...`, 1.9B). One model loaded at a time, never the 4B/9B,
no download.

## Arms

- **off**: today's request (`Runner._request_body`, temperature 0.2, same prompt, `max_tokens` 700). The answer is
  free text; citations are the `[n]` marks `ask.cites` finds.
- **on**: the same request plus `response_format` json_schema
  `{answer: string, cites: array of integer enum 1..N (the passage numbers given), minItems 1}`, all keys required.
  The answer is the `answer` field; cites are `cites`. Same prompt, same prefill, same temperature.

## Data (`scripts/e18_questions.json`, sha256 `47680a93e578fc13aaf73f79766c7f0bd74aaf2e83207c386e6b1ee97997e752`)

20 synthetic questions, 5 each English, Hindi (Devanagari), Malayalam, romanised Hindi, each with one gold page
(holds the key), one rival page (same topic, other value) and 2 distractor gold pages of other questions (the
passages are shuffled with `random.Random(id)`). Passages are rendered by `ask.prompt` with the product system line
and `turn_words.CITE`. Each question runs 3 times per arm (60 trials per arm). No fitting: there is nothing to tune,
so every question is test data. Plus the 60-question `keepfold chat eval` set, run once per arm (model questions
only) if the arm's code is built into the product path (only after the harness arm passes the harness bar).

## Metrics (per trial, then per question mean)

- accuracy: the answer text contains a key (casefold, whitespace-folded).
- misattribution: a trial with any cited number that is out of 1..N or whose page is not the gold page. A trial
  that cites nothing is "uncited" (counted apart, not misattributed).
- parse failure: arm on: the content is not valid schema JSON; arm off: no answer text or no `[n]` mark.
- latency: median seconds per trial (relative only, shared box).

## Bar (exact)

Paired bootstrap over questions (20 clusters, 10,000 draws, seed 0) of the per-question mean difference on - off.

- FAIL (arm removed): point d_accuracy < 0, or point d_misattribution > 0.
- SHIP behind `llm.grammar` (default off) if not FAIL.
- DEFAULT ON only if also: d_accuracy lower 95% bound >= -0.05, d_misattribution upper 95% bound <= +0.05, parse
  failures on = 0 and <= off, median latency on <= 1.25 x off.

## Likeliest failure, smallest test

Likeliest: the 2B emits a plausible `cites` list the model did not really use (forced minItems 1 makes it cite on
every answer, including a rival page), and Qwen 3.5 loops or truncates inside the JSON string (parse failure).
Smallest test: the 60-trial harness above, reading parse failures and the misattributed trials one by one.

## Deviations

none yet.

## Deviations (written before the results were read into a table)

- Under a grammar LM Studio refuses the empty-think prefill (HTTP 400, "grammar stack ... <think>"), and without it
  the Qwen 3.5 thinks until max_tokens (content empty): the code comment was right. Arm on therefore drops the
  prefill and sends `reasoning_effort: none` (measured: 1.6 s, valid JSON). So arm on differs from off in the
  thinking switch as well as the grammar; both skip the thinking.
- The owner allowed a different model. No download (one needs the owner's own yes): the already installed
  `qwen3.5-4b` (4.14 GB, fits the 6 GB GPU) was run as a second row. Never the 9B. One model loaded at a time; mine
  unloaded and the LM Studio server I started stopped at the end.
- `keepfold chat eval` finds no model on this PC (localllm.enabled is false and LM Studio listens on 1235), so its
  `find_model` was patched to the 2B at 1235 in a throwaway driver; flags.llm_grammar was patched per arm. 1 run
  per arm (60 questions, 35 ask the model).
- Chat eval is read as part of the bar: a fall in its pass count or a rise in its wrong-cite count is FAIL.
- Product code commit (removed again): c9b6a275.

## Addendum E1.8b (written 28 Dec 2026 on `lead/e18b`, before any score of arm on-b was read)

E1.8 FAILED on the chat eval (see `docs/benchmarks/localllm.md`): the schema forced `cites` to hold at least one
number, so the 2B cited on every answer and an abstain became a wrong answer (Q45); one answer cited a non-gold
page (Q60). The 4B's latency was x1.82. This addendum tests one new arm. Same bars; E1.8's results stay as they are.

### Arm on-b (the only change from E1.8's arm on)

- Schema `{answer: string (maxLength 500), cites: array of integer enum 1..N, minItems 0}`, both keys required.
  `cites: []` is the abstain path.
- The same user message as arm off plus one sentence appended (arm on-b only): `If no passage bears on the
  question, answer "I don't know from your archive." and set cites to [].` That sentence is Keepfold's own abstain
  wording (`turn_words.NO_ANSWER`), the one `chat_eval._ABSTAIN` reads.
- Shown answer: the `answer` text plus ` [a, b]` for each cite; no marks when `cites` is empty. Chat's later
  `ask.check_cites` and all scoring are unchanged.
- No prefill, `reasoning_effort: none` (as E1.8 on). Not streamed: streaming does not change the time to the whole
  answer; only the `maxLength` cap is tried for latency. A streamed answer field is not built here.
- Arm off: today's request, unchanged (the E1.8 arm off).

### Runs

Models: the installed Qwen 3.5 2B, then the installed 4B (never the 9B; no download); one model loaded at a time,
unloaded after; any LM Studio server I start is stopped at the end. Never the owner's config or vault (a throwaway
driver patches `find_model`, `flags.llm_grammar` and the runner, as in E1.8).

1. Harness (`scripts/e18_grammar.py`, same 20 questions, sha256 `47680a93...e752`): 3 runs per arm per question.
2. `keepfold chat eval` with `runs=3` per arm (model questions only count in the bars below; code questions
   are identical in both arms), pass^3.

### Bars (exact; paired bootstrap over questions, 10,000 draws, seed 0, on - off)

Harness (20 clusters): FAIL if point d_accuracy < 0 or point d_misattribution > 0. Default-on lines: d_accuracy lower
bound >= -0.05; d_misattribution upper bound <= +0.05; parse failures on = 0 and <= off; median latency on <= 1.25 x off.

Chat eval (model questions, clusters = the questions; per-question indicator over the 3 runs):
- passed: pass^3 count on >= off (point); default-on: the lower 95% bound of d_pass^3 rate >= -0.05.
- non-gold cites: the number of model questions whose first-run answer cites a page that is not a gold page
  (questions with a gold page only) on <= off (point); default-on: upper bound of the rate difference <= +0.05.
- each run's total passes (`totals`): the on median >= the off median.
- median latency per model question on <= 1.25 x off (relative only, shared box).

### Decision (kill rule)

Read for the model Keepfold recommends by default (`app/wizard.recommend()` returns the 2B, "owner rule: nothing
larger by default"). Ship behind flag `llm.grammar` (default off) only if every line above (FAIL lines and the
chat-eval point lines) passes for the 2B. Default on only if every default-on line passes for the 2B. Else the arm
is removed and the results kept (kill rule). The 4B row is reported, not decisive.

### Likeliest failure, smallest test

Likeliest: the 2B now abstains too often (cites [] on answerable questions), so accuracy falls; or the grammar's
cost stays near x1.2-1.8 on latency. Smallest test: the 60-trial harness (a trial that abstains counts as wrong and
uncited) before the chat eval.
